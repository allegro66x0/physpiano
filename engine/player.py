"""スタンドアロン再生(sounddevice)。

- 計算のスレッドが作った再生用のバッファ(ステレオ float32、曲の頭から)を、再生位置から切り出して流す。
- 試聴(audition)の音は、再生中でも混ぜて鳴らす。同じ鍵の前の試聴は 10 ms で切る。
- コールバックの中では重い処理をしない: 先に作った numpy 配列を切り出して足すだけ。ロックも取らない
  (外からの指示は SimpleQueue に入れ、コールバックが取り出す。バッファは参照の差し替えだけ)。
- バッファが差し替わったら、そのブロックの中で古いバッファから新しいバッファへクロスフェードする。
- 音声の出力装置がなければ open() が例外を出す(呼ぶ側が error を返す)。
"""
from __future__ import annotations

import queue
import threading
import time

import numpy as np


class Player:
    def __init__(self, fs: int, blocksize: int = 512, device=None):
        self.fs = int(fs)
        self.blocksize = blocksize
        self.device = device
        self.stream = None
        self.buffer = np.zeros((0, 2), np.float32)   # 再生用のバッファ(差し替えるだけ)
        self.playing = False
        self.pos = 0                                  # 次に出すサンプル(コールバックが進める)
        self.latency_s = 0.0
        self.time_at_pos = 0.0                        # pos を読んだときの time.monotonic()
        self._cmd = queue.SimpleQueue()
        self._voices = []                             # コールバックだけが触る: [key, 配列, 位置, フェード]
        self._cur = None                              # コールバックが今使っているバッファ
        self._lock = threading.Lock()
        self.ended = False                            # バッファの終わりまで再生した
        self.errors = 0

    # --- 装置 -----------------------------------------------------------------
    def open(self):
        if self.stream is not None:
            return
        import sounddevice as sd
        st = sd.OutputStream(samplerate=self.fs, channels=2, dtype="float32", blocksize=self.blocksize,
                             device=self.device, latency="high", callback=self._callback)
        st.start()
        self.stream = st
        lat = st.latency
        self.latency_s = float(lat if not isinstance(lat, (tuple, list)) else lat[-1])   # sounddevice の出力の遅れ

    def close(self):
        st, self.stream = self.stream, None
        if st is not None:
            try:
                st.stop()
                st.close()
            except Exception:
                pass

    @staticmethod
    def default_samplerate(device=None):
        """出力装置の既定のサンプルレート(装置がなければ None)。"""
        try:
            import sounddevice as sd
            info = sd.query_devices(device, kind="output")
            return int(info["default_samplerate"])
        except Exception:
            return None

    # --- 外から(どのスレッドからでも) -----------------------------------------
    def set_buffer(self, buf):
        self.buffer = buf

    def play(self, pos: int):
        self.open()
        self.ended = False
        self.pos, self.time_at_pos = int(max(0, pos)), time.monotonic()
        self._cmd.put(("play", int(max(0, pos))))
        self.playing = True

    def stop(self):
        self._cmd.put(("stop", None))
        self.playing = False

    def audition(self, key, audio):
        self.open()
        self._cmd.put(("voice", (key, audio)))

    def audition_stop(self):
        self._cmd.put(("voices_off", None))

    def position(self):
        """(出力したサンプルの位置, その時刻 time.monotonic())(§8.5: transport.beat は engine_time の時点で
        出力した位置。聞こえる位置はそれより latency_s 遅れる)。再生中はコールバックがブロックを出した瞬間の値。"""
        if self.playing:
            return self.pos, self.time_at_pos
        return self.pos, time.monotonic()

    # --- コールバック(音声のスレッド) ------------------------------------------
    def _callback(self, out, frames, time_info, status):
        try:
            self._fill(out, frames)
        except Exception:
            self.errors += 1
            out.fill(0)

    def _fill(self, out, frames):
        while True:
            try:
                cmd, arg = self._cmd.get_nowait()
            except queue.Empty:
                break
            if cmd == "play":
                self.pos = arg
                self._cur = self.buffer
            elif cmd == "stop":
                pass
            elif cmd == "voice":
                key, audio = arg
                for v in self._voices:
                    if v[0] == key and v[3] == 0:
                        v[3] = 1   # フェードアウトを始める
                self._voices.append([key, audio, 0, 0])
            elif cmd == "voices_off":
                for v in self._voices:
                    if v[3] == 0:
                        v[3] = 1
        out.fill(0)
        if self.playing:
            buf = self.buffer
            p = self.pos
            seg = _slice(buf, p, frames)
            if self._cur is not None and buf is not self._cur:
                old = _slice(self._cur, p, frames)
                w = np.linspace(0.0, 1.0, frames, dtype=np.float32)[:, None]
                seg = old * (1 - w) + seg * w
            self._cur = buf
            out += seg
            self.pos = p + frames
            if self.pos >= len(buf) + self.fs:   # 終わりから 1 秒たったら止める
                self.playing = False
                self.ended = True
        self.time_at_pos = time.monotonic()
        if self._voices:
            fade_n = max(1, int(0.010 * self.fs))
            keep = []
            for v in self._voices:
                key, audio, vp, fd = v
                seg = _slice(audio, vp, frames)
                if fd:
                    g = 1.0 - (fd - 1 + np.arange(frames, dtype=np.float32)) / fade_n
                    seg = seg * np.clip(g, 0.0, 1.0)[:, None]
                    v[3] = fd + frames
                out += seg
                v[2] = vp + frames
                if v[2] < len(audio) and (not fd or v[3] <= fade_n):
                    keep.append(v)
            self._voices = keep
        np.clip(out, -1.0, 1.0, out=out)


def _slice(buf, p, frames):
    seg = np.zeros((frames, 2), np.float32)
    if p < len(buf):
        m = min(frames, len(buf) - p)
        seg[:m] = buf[p:p + m]
    return seg
