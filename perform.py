"""演奏(音の並び + サスティンペダル)を書き出す。

    notes = [Note(t=0.0, f0=261.63, vel=2.5, dur=0.4), ...]
    pedal = [(0.0, 1.0), (3.0, 0.0)]          # (時刻 [s], 値 0〜1)。MIDI の CC64 を 127 で割ったもの
    y = render_performance(notes, pedal)       # ステレオ
    save_wav("out.wav", y)

- ダンパー: 鍵を離した時刻のあとで、ペダルが上がっている最初の時刻に降りる(ペダル 0.5 未満で「上がっている」)。
- 共鳴弦: 弾いていない弦(既定は 88 鍵の 12 平均律)が駒を通じて鳴る。ペダルを踏むと全部のダンパーが上がり、
  押さえている鍵の弦も上がる。強さは resonance で調整(物理どおり = 1)。
- ソフトペダル(una corda): soft=[(時刻, 0〜1)] か Note.una_corda。打つ弦が減り、フェルトの柔らかい面で打つ。
- 微分音: Note.f0 は自由。共鳴弦の並び(string_f0s)も自由に渡せる(例: 19 平均律のピアノ)。
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np
from scipy.signal import fftconvolve

from body import bridge_coupling, to_audio
from params import FS, NoteParams
from strings import render_note
from sympathetic import BLOCK, build_bank, piano_keys, render_sympathetic


@dataclass
class Note:
    t: float            # 打鍵の時刻 [s]
    f0: float           # 音高 [Hz]
    vel: float = 2.5    # ハンマーの速さ [m/s]
    dur: float = 0.5    # 鍵を押さえている長さ [s]
    preps: tuple = field(default_factory=tuple)
    una_corda: float | None = None  # ソフトペダル 0〜1(None なら soft の値を打鍵した瞬間に読む)


def _pedal_array(pedal, n, fs):
    P = np.zeros(n)
    for t, v in sorted(pedal):
        P[int(t * fs):] = float(np.clip(v, 0.0, 1.0))
    return P


def _damper_time(t_off, P, fs, n):
    """鍵を離したあと、ペダルが上がっている最初の時刻(なければ None)。"""
    i = int(t_off * fs)
    if i >= n:
        return None
    up = np.nonzero(P[i:] < 0.5)[0]
    return None if len(up) == 0 else (i + up[0]) / fs


_BANK_CACHE: dict = {}

WORKERS = None  # 弦の計算に使うスレッドの数(None なら CPU の数、1 なら1つずつ)


def _workers(n_notes):
    w = WORKERS if WORKERS is not None else (os.cpu_count() or 1)
    return max(1, min(int(w), n_notes))


def render_performance(notes, pedal=(), length=None, fs=FS, voicing=0.0, resonance=1.0,
                       string_f0s=None, tail=3.0, return_parts=False, soft=(), **audio_kw):
    """notes と pedal から音を書き出す(ステレオ)。audio_kw は body.to_audio にそのまま渡す。
    soft: ソフトペダル [(時刻 [s], 値 0〜1), ...](MIDI の CC67)。打鍵した瞬間の値で効く。"""
    if length is None:
        length = max(n.t + n.dur for n in notes) + tail
    n = int(length * fs)
    P = _pedal_array(pedal, n, fs)
    U = _pedal_array(soft, n, fs)

    if string_f0s is None:
        _, string_f0s = piano_keys()
    string_f0s = np.asarray(string_f0s, float)
    key = (tuple(np.round(string_f0s, 4)), fs, voicing)
    if key not in _BANK_CACHE:
        _BANK_CACHE[key] = build_bank(string_f0s, fs, voicing)
    bank = _BANK_CACHE[key]
    G = len(string_f0s)
    nb = (n + BLOCK - 1) // BLOCK

    # 押さえている鍵(ダンパーが上がっている)と、差分法で鳴らしている鍵(共鳴弦の入力を止める)
    held = np.zeros((G, nb))
    active = np.zeros((G, nb))

    F_raw = np.zeros(n)     # 駒を揺する力(弾いた弦の合計)
    F_audio = np.zeros(n)   # 音にする力(1音ずつ駒の位置の結合をかけたもの)
    # 音ごとの弦の計算は互いに独立なので、スレッドで並べて回す(_simulate は nogil)。
    # 足し込むのはあとで notes の順に行うので、結果は1つずつ計算したときとビット単位で同じ
    pool = ThreadPoolExecutor(_workers(len(notes)))
    pending = []
    for nt in notes:
        i0 = int(nt.t * fs)
        if i0 >= n:
            continue
        td = _damper_time(nt.t + nt.dur, P, fs, n)
        hold = None if td is None else td - nt.t
        p = NoteParams(nt.f0, voicing=voicing)
        # ダンパーが降りたら 1 秒で十分消える(T60_release 0.25 s)ので、そこで計算を打ち切る
        dur = (n - i0) / fs if td is None else min((n - i0) / fs, td - nt.t + 1.0)
        uc = nt.una_corda if nt.una_corda is not None else float(U[i0])
        pending.append((i0, nt.f0, pool.submit(render_note, nt.f0, nt.vel, dur, hold=hold, preps=nt.preps,
                                                params=p, una_corda=uc)))
        # いちばん近い共鳴弦(5 セント以内)を、その音の弦とみなす
        cents = 1200 * np.abs(np.log2(string_f0s / nt.f0))
        g = int(np.argmin(cents))
        if cents[g] < 5.0:
            b0 = i0 // BLOCK
            b_off = int((nt.t + nt.dur) * fs) // BLOCK
            b_damp = nb if td is None else int((td + 0.5) * fs) // BLOCK  # ダンパーが効き切るまで
            held[g, b0:b_off] = 1.0
            active[g, b0:b_damp] = 1.0
    for i0, f0, fut in pending:
        x = fut.result()
        F_raw[i0:i0 + len(x)] += x
        F_audio[i0:i0 + len(x)] += bridge_coupling(x, f0)
    pool.shutdown()

    Pb = P[::BLOCK][:nb]
    engage = (1.0 - np.maximum(Pb[None, :], held)).clip(0.0, 1.0)  # ダンパーのかかり具合
    gate = 1.0 - active
    F_sym = render_sympathetic(F_raw, bank, engage, gate, fs, resonance) if resonance > 0 else np.zeros(n)

    # 共鳴弦は駒の別の位置(別の鍵)につながっているので、響板の応答も違う(モードの振幅・符号が違う)。
    # 同じ1点に足すと、弾いた弦と一致する倍音で逆位相に打ち消し合ってしまうため、
    # 別の駆動点の響板(同じ目標特性で、モードの細かい並びが違う)に通してから足す。
    normalize = audio_kw.pop("normalize", True)
    y = to_audio(F_audio, fs=fs, normalize=False, **audio_kw)
    if np.any(F_sym):
        kw2 = dict(audio_kw)
        kw2["seed"] = audio_kw.get("seed", 7) + SYM_SEED_OFFSET
        Fd = fftconvolve(F_sym, _decorrelator(fs))[: len(F_sym)]
        y = y + to_audio(Fd, fs=fs, normalize=False, **kw2)
    if normalize:
        y = y * (0.9 / (np.max(np.abs(y)) + 1e-12))
    if return_parts:
        return y, F_audio, F_sym
    return y


SYM_SEED_OFFSET = 1000  # 共鳴弦用の響板(別の駆動点)を作る乱数のずらし
_DECOR: dict = {}


def _decorrelator(fs, length=0.046, seed=11):
    """振幅が平らで位相がランダムな短い FIR(駆動点が違うと、周波数ごとに位相がばらばらに変わる)。
    低域では響板の細かい山谷を小さく絞ってあるので、別の乱数の響板だけでは位相がほぼそろってしまい、
    弾いた弦と打ち消し合う。これを通すと、平均して音色を変えずに打ち消しだけを消せる。"""
    key = (fs, length, seed)
    if key not in _DECOR:
        n = int(length * fs)
        nfft = 1 << int(np.ceil(np.log2(n)))
        rng = np.random.default_rng(seed)
        ph = rng.uniform(-np.pi, np.pi, nfft // 2 + 1)
        ph[0] = 0.0
        ph[-1] = 0.0
        h = np.fft.irfft(np.exp(1j * ph), nfft)[:n] * np.hanning(2 * n)[n:]
        _DECOR[key] = h / np.sqrt(np.sum(h**2))
    return _DECOR[key]
