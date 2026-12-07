"""下書き(docs/app_design.md §3.6): 本番の計算を待たずにすぐ鳴らすための、音ごとの力の見本。

- 鍵の周波数 × 強さ 5 段(vel 20, 45, 70, 95, 120)× 4 秒の `F_audio`(= bridge_coupling(render_note(...)))を
  float32 で持つ。響板の前(力の段)なので、部屋・蓋・明るさを変えても作り直さなくてよい。
- 1 音を鳴らすとき(note_force):
    - 強さは近い 2 段を混ぜる(段の外は端の段を音量だけ変えて使う)
    - 周波数が合わないもの(`cents`、音律を変えた直後、まだ下書きのない鍵)は、近い周波数の下書きを
      再生速度で変えて使う(1 オクターブ以内)
    - ダンパー: 降りるサンプルから先に T60 = 0.25 s(instrument.tone.damper_t60)の減衰をかけ、1 秒か T60 の 1.5 倍
      (−90 dB)の長いほうで切る(本番と同じ render.release_len_s)。降りなければ最後の 0.5 秒をフェード
- 共鳴弦・ソフトペダル・仕込みは入らない(下書きの限界)。
- メモリだけに持つ(LRU)。ディスクに残すのは後回し。

鍵: (f0 を相対 1e-6 で丸めたもの, 段, その鍵の整音, fs, エンジンの版, 既定の指紋, 調律の狂い, 弦のつまみ(音色の版も),
     縦振動の倍率, 弦の非線形, 響板の版)。弦の非線形・音色の版・響板の版はプロジェクトで選べる(instrument.tone。
     省けばエンジンの既定)。力は駒の結合(body.bridge_coupling)のあとなので、響板の版を変えると作り直す。
"""
from __future__ import annotations

import math
import threading
from collections import OrderedDict

import numpy as np

from . import ENGINE_VERSION

LEVELS = (20, 45, 70, 95, 120)
DRAFT_S = 4.0
RELEASE_T60 = 0.25   # params.NoteParams.T60_release と同じ
FADE_S = 0.5
MAX_RATE_OCT = 1.0   # 再生速度で変えてよい幅 [オクターブ]


def round_f0(f0: float) -> float:
    return float(f"{float(f0):.7g}")


def bracket(vel: int):
    """vel を挟む2段と、上の段の重み。"""
    if vel <= LEVELS[0]:
        return LEVELS[0], LEVELS[0], 0.0
    if vel >= LEVELS[-1]:
        return LEVELS[-1], LEVELS[-1], 0.0
    for lo, hi in zip(LEVELS, LEVELS[1:]):
        if lo <= vel <= hi:
            return lo, hi, (vel - lo) / (hi - lo)
    raise AssertionError(vel)


class DraftBank:
    def __init__(self, fs: int, max_bytes: int = 512 << 20):
        self.fs = int(fs)
        self.max_bytes = max_bytes
        self._d: OrderedDict = OrderedDict()   # 鍵 → float32 の F_audio
        self._bytes = 0
        self._lock = threading.Lock()
        self.renders = 0
        self.mistune = (1.0, 0)   # 調律の狂い (強さ, 種)。エンジンが今のプロジェクトの値を入れる
        self.tone = ()            # 弦の音色のつまみと音色の版・弦の非線形(project.read_tone)。エンジンが今のプロジェクトの値を入れる
        self.board = None         # 響板の版(Compiled.board。None = body.BOARD)。〃

    # --- 鍵と出し入れ -------------------------------------------------------
    def key(self, f0, level, voicing):
        from .project import tone_kwargs, tone_long, tone_value
        from .render import tone_sig
        mis = (float(self.mistune[0]), int(self.mistune[1]))
        # ダンパー(T60_release)は鳴らすときにかけるので、鍵には入れない。音色の版は tk に入る(NoteParams の tone)
        tk = tuple(sorted(tone_kwargs(self.tone, release=False).items()))
        return (round_f0(f0), int(level), round(float(voicing), 6), self.fs, ENGINE_VERSION, tone_sig(), mis, tk,
                tone_long(self.tone), tone_value(self.tone, "nonlinear"), self.board)

    def has(self, f0, level, voicing) -> bool:
        with self._lock:
            return self.key(f0, level, voicing) in self._d

    def _put(self, k, x):
        with self._lock:
            if k in self._d:
                return
            self._d[k] = x
            self._bytes += x.nbytes
            while self._bytes > self.max_bytes and len(self._d) > 1:
                _, old = self._d.popitem(last=False)
                self._bytes -= old.nbytes

    def __len__(self):
        with self._lock:
            return len(self._d)

    def render(self, f0, level, voicing):
        """1 つ作って入れる(スレッドから呼んでよい。strings._simulate は nogil)。"""
        from body import bridge_coupling
        from midi_io import velocity_to_speed
        from params import NoteParams
        from strings import render_note
        from .project import tone_nonlinear
        k = self.key(f0, level, voicing)
        with self._lock:
            if k in self._d:
                return
        f = k[0]
        p = NoteParams(f, voicing=voicing, mistune=k[6][0], mistune_seed=k[6][1], **dict(k[7]))
        x = render_note(f, velocity_to_speed(level), DRAFT_S, fs=self.fs, params=p, nonlinear=tone_nonlinear(self.tone))
        x = bridge_coupling(x, f, fs=self.fs, board=k[10], speed=velocity_to_speed(level)).astype(np.float32)
        self.renders += 1
        self._put(k, x)

    def missing(self, items):
        """[(f0, 段, 整音)] のうち、まだないもの(重なりを除く)。"""
        out, seen = [], set()
        with self._lock:
            for f0, lv, v in items:
                k = self.key(f0, lv, v)
                if k not in self._d and k not in seen:
                    seen.add(k)
                    out.append((k[0], lv, v))
        return out

    # --- 鳴らす --------------------------------------------------------------
    def _source(self, f0, level, voicing):
        """(段 level の下書き, その f0)。同じ鍵・同じ整音のものがなければ、1 オクターブ以内でいちばん近いもの。"""
        k = self.key(f0, level, voicing)
        with self._lock:
            x = self._d.get(k)
            if x is not None:
                self._d.move_to_end(k)
                return x, k[0]
            best, bd = None, None
            lf = math.log2(f0)
            for kk, xx in self._d.items():
                if kk[1] != level or kk[3] != self.fs or kk[6:] != k[6:]:
                    continue
                d = abs(math.log2(kk[0]) - lf) + (0.0 if kk[2] == k[2] else 0.01)
                if d <= MAX_RATE_OCT and (bd is None or d < bd):
                    best, bd = (xx, kk[0]), d
            return best if best is not None else (None, None)

    def can_play(self, f0, vel, voicing) -> bool:
        lo, hi, _ = bracket(vel)
        return self._source(f0, lo, voicing)[0] is not None and self._source(f0, hi, voicing)[0] is not None

    def exact(self, f0, vel, voicing) -> bool:
        lo, hi, _ = bracket(vel)
        return self.has(f0, lo, voicing) and self.has(f0, hi, voicing)

    def note_force(self, f0, vel, voicing, hold_n=None):
        """1 音の力(float64)。鳴らせなければ None。hold_n: 打鍵からダンパーが降りるまでのサンプル数。"""
        from midi_io import velocity_to_speed
        lo, hi, w = bracket(vel)
        parts = []
        for lv, g in ((lo, 1.0 - w), (hi, w)):
            if g <= 0:
                continue
            x, fsrc = self._source(f0, lv, voicing)
            if x is None:
                return None
            parts.append((x, fsrc, g))
        y = None
        for x, fsrc, g in parts:
            r = f0 / fsrc
            if abs(r - 1.0) > 1e-7:
                m = int((len(x) - 1) / r)
                x = np.interp(np.arange(m) * r, np.arange(len(x)), x)
            else:
                x = x.astype(np.float64)
            y = g * x if y is None else (y[: len(x)] + g * x[: len(y)])
        # 段の外は音量だけ(ハンマーの速さの比)
        if vel < LEVELS[0] or vel > LEVELS[-1]:
            ref = LEVELS[0] if vel < LEVELS[0] else LEVELS[-1]
            y = y * (velocity_to_speed(vel) / velocity_to_speed(ref))
        fs = self.fs
        if hold_n is not None and hold_n < len(y):
            from .render import release_len_s
            # 以前は 1 秒で切っていて、damper_t60 を長くすると減りきる前に切れた
            end = min(len(y), hold_n + int(release_len_s(self.tone) * fs))
            t = np.arange(end - hold_n) / fs
            y = y[:end].copy()
            from .project import tone_release
            y[hold_n:] *= np.exp(-3 * math.log(10) * t / tone_release(self.tone))
        else:
            nf = min(len(y), int(FADE_S * fs))
            y = y.copy()
            y[-nf:] *= 0.5 * (1 + np.cos(np.linspace(0, np.pi, nf)))
        return y
