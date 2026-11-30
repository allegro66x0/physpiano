"""偽の physpiano Link(docs/app_design.md §6.1)。DAW なしで、エンジンの共有バッファと HTTP を突き合わせる。

    python tools/fake_link.py                         # 今のプロジェクトを 4 秒、DAW の sample_rate = エンジンと同じで再生して wav に
    python tools/fake_link.py --seconds 8 --sr 48000  # DAW が 48 kHz のつもり(エンジンが 48 kHz で計算し直すのを待ってから鳴らす)
    python tools/fake_link.py --project docs/schema/examples/project_full.json   # このプロジェクトを DAW のソングから読んだつもりで attach
    python tools/fake_link.py --offline               # バウンスのつもり: ブロックが本番(2)になるまで need を書いて待つ
    python tools/fake_link.py --out out/fake_link.wav --start-beat 4

本物の Link と同じことをする: engine.json を読んで POST /link/attach → GET /link/status でバッファの場所 → メモリマップ →
状態の場所(7168〜)に playing・ppq・bpm・sample_rate・heartbeat を書きながら、ppq をバッファのテンポ表で秒 → サンプルにして読む。
heartbeat は別のスレッドが 10 ms ごとに進める(本物の Link の processBlock の代わり)。
"""
from __future__ import annotations

import argparse
import json
import mmap
import os
import struct
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.buffer import (BLOCK, FINAL, HEADER_FMT, LINK_FMT, LINK_OFF, STATE_DTYPE, STATES_OFF, TEMPO_OFF,  # noqa: E402
                           layout)


def state_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "physpiano"


class FakeLink:
    def __init__(self, engine_json: Path | None = None):
        d = json.loads(Path(engine_json or state_dir() / "engine.json").read_text(encoding="utf-8"))
        self.base = f"http://127.0.0.1:{d['port']}"
        self.token = d["token"]
        self.instance = str(uuid.uuid4())
        self.mm = None
        self._f = None
        self.path = None
        self.hdr = None
        self.fields = {"playing": 0, "offline": 0, "sample_rate": 0, "ppq": 0.0, "bpm": 120.0,
                       "need_start_s": -1.0, "need_end_s": -1.0}
        self.heartbeat = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._th = None

    # --- HTTP(本物の Link と同じく X-Physpiano-Token ヘッダ) ---------------------------------
    def _req(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        r = urllib.request.Request(self.base + path, data=data, method=method,
                                   headers={"X-Physpiano-Token": self.token, "Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=30) as res:
            return json.loads(res.read().decode("utf-8") or "{}")

    def attach(self, project=None):
        return self._req("POST", "/link/attach", {"instance": self.instance, "project": project})

    def status(self):
        return self._req("GET", f"/link/status?instance={self.instance}")

    def project(self):
        return self._req("GET", "/link/project")

    def detach(self):
        return self._req("POST", "/link/detach", {"instance": self.instance})

    # --- バッファ ----------------------------------------------------------------
    def open(self, path):
        """バッファを開く(開いていたら閉じて開き直す)。"""
        self.close_buffer()
        self.path = Path(path)
        self._f = open(self.path, "r+b")
        self.mm = mmap.mmap(self._f.fileno(), 0)
        h = struct.unpack_from(HEADER_FMT, self.mm, 0)
        assert h[0] == b"PPBF", h[0]
        self.hdr = {"version": h[1], "sample_rate": h[2], "channels": h[3], "frames": h[4], "block": h[5],
                    "generation": h[7]}
        cap, n_blocks, audio_off, size = layout(self.hdr["frames"])
        self.n_blocks, self.audio_off = n_blocks, audio_off
        self.states = np.ndarray((n_blocks,), STATE_DTYPE, buffer=self.mm, offset=STATES_OFF)
        self.audio = np.ndarray((cap, 2), "<f4", buffer=self.mm, offset=audio_off)

    def close_buffer(self):
        if self.mm is None:
            return
        with self._lock:
            self.states = self.audio = None
            mm, self.mm = self.mm, None
            mm.close()
            self._f.close()

    def tempo(self):
        for _ in range(10):
            s1 = struct.unpack_from("<Q", self.mm, 56)[0]
            if s1 % 2:
                time.sleep(0.001)
                continue
            n = struct.unpack_from("<I", self.mm, TEMPO_OFF)[0]
            arr = np.frombuffer(self.mm, "<f8", count=3 * n, offset=TEMPO_OFF + 8).reshape(n, 3).copy()
            if struct.unpack_from("<Q", self.mm, 56)[0] == s1:
                return arr
        raise RuntimeError("テンポ表が読めない")

    def sec_of(self, ppq, tt=None):
        tt = self.tempo() if tt is None else tt
        if len(tt) == 0:
            return ppq * 0.5
        i = max(0, np.searchsorted(tt[:, 0], ppq, side="right") - 1)
        return tt[i, 1] + (ppq - tt[i, 0]) * 60.0 / tt[i, 2]

    def beat_of(self, sec, tt=None):
        tt = self.tempo() if tt is None else tt
        if len(tt) == 0:
            return sec * 2.0
        i = max(0, np.searchsorted(tt[:, 1], sec, side="right") - 1)
        return tt[i, 0] + (sec - tt[i, 1]) * tt[i, 2] / 60.0

    def read(self, start, n):
        """start サンプルから n 個(ブロックごとに seqlock を確かめる。状態 0・合わなければ無音)→ (音, 状態の並び)"""
        out = np.zeros((n, 2), np.float32)
        sts = []
        a = start
        while a < start + n:
            bi = a // BLOCK
            b = min(start + n, (bi + 1) * BLOCK)
            if bi >= self.n_blocks:
                sts.append(0)
                a = b
                continue
            s1 = int(self.states["seq"][bi])
            st = int(self.states["state"][bi])
            if s1 % 2 == 0 and st != 0:
                seg = self.audio[a:b].copy()
                if int(self.states["seq"][bi]) == s1:
                    out[a - start:b - start] = seg
            sts.append(st)
            a = b
        return out, sts

    def block_states(self, start, n):
        i0, i1 = start // BLOCK, min(self.n_blocks, -(-(start + n) // BLOCK))
        return [int(x) for x in self.states["state"][i0:i1]]

    # --- 状態の場所に書く(本物の Link の processBlock の代わり) -----------------------------
    def _write_status(self):
        with self._lock:
            if self.mm is None:
                return
            self.heartbeat += 1
            f = self.fields
            seq = struct.unpack_from("<I", self.mm, LINK_OFF)[0]
            seq = seq + 1 if seq % 2 == 0 else seq + 2
            struct.pack_into("<I", self.mm, LINK_OFF, seq)
            struct.pack_into(LINK_FMT, self.mm, LINK_OFF, seq, 1, int(f["playing"]), int(f["offline"]),
                             int(f["sample_rate"]), 0, float(f["ppq"]), float(f["bpm"]), time.monotonic(),
                             self.heartbeat, float(f["need_start_s"]), float(f["need_end_s"]))
            struct.pack_into("<I", self.mm, LINK_OFF, seq + 1)

    def start_heartbeat(self):
        def run():
            while not self._stop.is_set():
                self._write_status()
                time.sleep(0.01)
        self._stop.clear()
        self._th = threading.Thread(target=run, daemon=True)
        self._th.start()

    def stop_heartbeat(self):
        self._stop.set()
        if self._th is not None:
            self._th.join(timeout=1)

    def follow(self, sr=None, timeout=60.0):
        """status を見てバッファを開く(sr があれば、エンジンがその sample_rate のバッファにするまで待つ)。→ status"""
        t0 = time.monotonic()
        while True:
            st = self.status()
            if st.get("buffer") and (self.path is None or Path(st["buffer"]) != self.path):
                self.open(st["buffer"])
            if self.mm is not None and (sr is None or self.hdr["sample_rate"] == sr):
                return st
            if time.monotonic() - t0 > timeout:
                raise TimeoutError(f"sample_rate {sr} のバッファにならない(今 {st})")
            time.sleep(0.1)

    def play(self, seconds, sr=None, start_beat=0.0, offline=False, block=512, realtime=True, wait_final_s=30.0):
        """DAW の再生のつもりで seconds 秒ぶん読む → ステレオ float32。offline ならブロックが本番になるまで待つ。"""
        st = self.follow()
        sr = int(sr or self.hdr["sample_rate"])
        self.fields.update(sample_rate=sr, playing=0, offline=int(offline))
        if self._th is None or not self._th.is_alive():
            self.start_heartbeat()
        self.follow(sr)                       # DAW と違う sample_rate なら、エンジンが計算し直すのを待つ
        tt = self.tempo()
        self.fields.update(bpm=float(tt[0, 2]) if len(tt) else 120.0)
        t = self.sec_of(start_beat, tt)
        n_total = int(seconds * sr)
        out = np.zeros((n_total, 2), np.float32)
        self.fields["playing"] = 1
        wall0 = time.monotonic()
        pos = 0
        while pos < n_total:
            n = min(block, n_total - pos)
            ppq = self.beat_of(t, tt)
            self.fields.update(ppq=ppq)
            s0 = int(np.floor(t * sr))
            if offline:
                # バウンス: このブロックが本番になるまで need を書いて待つ
                t_wait = time.monotonic()
                while any(x != FINAL for x in self.block_states(s0, n)):
                    self.fields.update(need_start_s=t, need_end_s=t + n / sr)
                    if time.monotonic() - t_wait > wait_final_s:
                        print(f"  {wait_final_s} 秒待っても本番にならない(t = {t:.2f} s)。今あるもので続ける")
                        break
                    time.sleep(0.005)
                    st = self.status()
                    if st.get("buffer") and Path(st["buffer"]) != self.path:
                        self.open(st["buffer"])
                self.fields.update(need_start_s=-1.0, need_end_s=-1.0)
            a, _ = self.read(s0, n)
            out[pos:pos + n] = a
            pos += n
            t += n / sr
            if realtime and not offline:
                lag = wall0 + pos / sr - time.monotonic()
                if lag > 0:
                    time.sleep(lag)
        self.fields["playing"] = 0
        time.sleep(0.05)
        return out, sr

    def close(self):
        self.stop_heartbeat()
        self.close_buffer()


def main(argv=None):
    ap = argparse.ArgumentParser(description="偽の physpiano Link(DAW なしで共有バッファを読む)")
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--sr", type=int, default=None, help="DAW のサンプルレートのつもり(省くとエンジンと同じ)")
    ap.add_argument("--project", default=None, help="DAW のソングから読んだつもりで attach するプロジェクト(JSON)")
    ap.add_argument("--offline", action="store_true", help="バウンスのつもり(本番になるまで待つ)")
    ap.add_argument("--start-beat", type=float, default=0.0)
    ap.add_argument("--out", default=str(ROOT / "out" / "fake_link.wav"))
    a = ap.parse_args(argv)
    fl = FakeLink()
    proj = json.loads(Path(a.project).read_text(encoding="utf-8")) if a.project else None
    r = fl.attach(proj)
    print(f"attach: project {r['project_id']}  rev {r['rev']}  buffer {r['buffer']}")
    try:
        y, sr = fl.play(a.seconds, sr=a.sr, start_beat=a.start_beat, offline=a.offline)
    finally:
        fl.detach()
        fl.close()
    from scipy.io import wavfile
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    wavfile.write(a.out, sr, y)
    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    print(f"書いた: {a.out}  {sr} Hz  {len(y) / sr:.2f} 秒  ピーク {peak:.4f}")


if __name__ == "__main__":
    main()
