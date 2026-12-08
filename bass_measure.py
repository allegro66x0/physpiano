"""低音の倍音の測り方(bass_strings.py と tests_tone_version.py が使う)。

    head_levels  … 最初の 0.3 秒の倍音レベル [dB](render_note → bridge_coupling → to_audio(wet=0)、最大を 0)
    partial_env  … 倍音ごとの包絡 [dB](弦の出力 = 駒の力を、倍音の周波数で復調して低域通過)
    partial_t60  … 倍音ごとの T60 [s](初期 0.05〜1.0 s と余韻 3〜7 s の傾きから)
    contributions … 弦の内部損失だけ・駒の損失だけ・両方の T60 を分けて測る
"""
from __future__ import annotations

from dataclasses import replace
import math

import numpy as np
from scipy.signal import butter, sosfiltfilt

from params import FS, NoteParams
from strings import Bridge, default_bridge, render_note, unison_layout
from body import bridge_coupling, to_audio


def partial_freqs(f0, B, n):
    k = np.arange(1, n + 1)
    return k * f0 * np.sqrt(1 + B * k * k)


def head_levels(f0, vel, p=None, n_partials=16, t1=0.3, x=None, fs=FS):
    """最初の t1 秒の倍音レベル [dB](最大を 0)。x(弦の力)を渡せば計算しなおさない。"""
    p = p or NoteParams(f0)
    if x is None:
        x = render_note(f0, vel, max(t1 + 0.2, 1.0), params=p, fs=fs)
    y = to_audio(bridge_coupling(x, f0, fs=fs), fs=fs, wet=0.0, normalize=False)
    seg = np.asarray(y).mean(axis=1)[: int(t1 * fs)]
    nfft = 1 << 18
    X = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), nfft))
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    lv = []
    for fn in partial_freqs(f0, p.B, n_partials):
        m = (fr > fn - 0.3 * f0) & (fr < fn + 0.3 * f0)
        lv.append(X[m].max() if m.any() else 1e-30)
    lv = 20 * np.log10(np.array(lv) + 1e-30)
    return lv - lv.max()


def partial_env(x, f0, B, n_partials=16, hop=0.01, fs=FS):
    """倍音ごとの包絡 [dB](行 = 倍音、列 = 時刻)と時刻 [s]。
    複弦の分かれた山(数 Hz 以内)はまとめて1つの倍音として測る。"""
    t = np.arange(len(x)) / fs
    fc = min(0.25 * f0, 20.0)
    sos = butter(4, fc, "lowpass", fs=fs, output="sos")
    step = int(hop * fs)
    rows = []
    for fn in partial_freqs(f0, B, n_partials):
        if fn > 0.45 * fs:
            rows.append(np.full(len(x[::step]), -300.0))
            continue
        z = x * np.exp(-2j * np.pi * fn * t)
        e = np.abs(sosfiltfilt(sos, z.real) + 1j * sosfiltfilt(sos, z.imag))
        rows.append(20 * np.log10(e[::step] + 1e-30))
    return np.array(rows), t[::step]


def _slope_t60(db, t, a, b):
    m = (t >= a) & (t <= b)
    if m.sum() < 5:
        return float("nan")
    s = np.polyfit(t[m], db[m], 1)[0]
    return float(-60.0 / s) if s < 0 else float("inf")


def partial_t60(x, f0, B, n_partials=16, early=(0.05, 1.0), late=(3.0, 7.0), drop=(1.5, 2.5), fs=FS):
    """倍音ごとの (初期 T60, 余韻 T60, drop 区間の減り [dB])。"""
    env, t = partial_env(x, f0, B, n_partials, fs=fs)
    T_e = [_slope_t60(r, t, *early) for r in env]
    T_l = [_slope_t60(r, t, *late) for r in env]

    def lev(r, a, b=None):
        m = (t >= a - 0.05) & (t <= a + 0.05)
        return float(np.mean(r[m]))
    d = [lev(r, drop[1]) - lev(r, drop[0]) for r in env]
    return np.array(T_e), np.array(T_l), np.array(d)


def contributions(f0, vel=3.0, dur=8.0, p=None, n_partials=16, fs=FS):
    """内部損失だけ(駒を動かさない)・駒の損失だけ(内部損失なし)・両方 の倍音ごとの (初期, 余韻) T60。"""
    p = p or NoteParams(f0)
    S = len(unison_layout(p.f0, p.n_strings))
    br = default_bridge(p.f0, p, S)
    out = {}
    x = render_note(f0, vel, dur, params=p, bridge=br, fs=fs)
    out["both"] = partial_t60(x, f0, p.B, n_partials, fs=fs)
    # 内部損失だけ: 駒の抵抗を非常に大きく(駒がほぼ動かない = 損失なし)
    rigid = Bridge(M=br.M, K=br.K, R=br.R * 1e6)
    x = render_note(f0, vel, dur, params=p, bridge=rigid, fs=fs)
    out["internal"] = partial_t60(x, f0, p.B, n_partials, fs=fs)
    # 駒の損失だけ: 弦の内部損失をほぼ 0 に(T60 を非常に長く)
    pl = replace(p, T60_low=1e5, T60_high=1e5)
    x = render_note(f0, vel, dur, params=pl, bridge=br, fs=fs)
    out["bridge"] = partial_t60(x, f0, p.B, n_partials, fs=fs)
    # 駒の損失だけ・単弦(複弦の位相のずれがないとき)
    x = render_note(f0, vel, dur, params=pl, bridge=br, detune_cents=[0.0], fs=fs)
    out["bridge_1str"] = partial_t60(x, f0, p.B, n_partials, fs=fs)
    return out


def model_t60(f0, tone=1, n_partials=16, fs=FS, **kw):
    """損失のモデルから計算した倍音ごとの T60 [s](うなりを含まない、式の値)。
    internal = 弦の内部損失(σ0 + σ1 ξ、版 2 は端の層も含む)、bridge1 = 駒の損失だけ(弦1本)、
    prompt = 複弦が同位相(内部 + n 本 × 駒)、dephased = 位相がずれたあと(内部 + 1本 × 駒)。"""
    import strings as st
    p = NoteParams(f0, tone=tone, **kw)
    cents = unison_layout(p.f0, p.n_strings)
    S = len(cents)
    br = default_bridge(p.f0, p, S)
    pi = st.internal_params(p)
    os_ = st.tune_scheme(pi).os
    sc = st._tune_at(pi, fs, os_)
    s0, s1 = sc.s0, sc.s1
    A_u = lambda n: 0.0
    if p.loss2:
        prof, s0, s1 = st.end_loss_layer(p, sc, br)
        N = sc.N
        lg = np.arange(N + 1)
        A_u = lambda n: float((2.0 / N) * np.sum(prof * np.sin(np.pi * n * lg / N) ** 2))
    Z0 = 2.0 * p.m_s * p.f0
    sb0 = 2.0 * p.f0 * Z0 / br.R
    L = 3 * math.log(10)
    rows = {"internal": [], "bridge1": [], "prompt": [], "dephased": []}
    for n, fn in enumerate(partial_freqs(f0, p.B, n_partials), start=1):
        si = s0 + s1 * st._xi(sc.gamma, sc.kappa, fn) + A_u(n)
        sb = sb0 / (1 + (2 * math.pi * fn * br.M / br.R) ** 2)
        rows["internal"].append(L / si)
        rows["bridge1"].append(L / sb)
        rows["prompt"].append(L / (si + S * sb))
        rows["dephased"].append(L / (si + sb))
    return {k: np.array(v) for k, v in rows.items()}, S


BANDS = [(20, 500), (500, 2000), (2000, 5000), (5000, 10000), (10000, 22050)]
WINDOWS = [(0.005, 0.020), (0.020, 0.060), (0.060, 0.200)]


def attack_bands(y, fs=FS, bands=BANDS, windows=WINDOWS, ref=(0.060, 0.200)):
    """時間の区間ごと・帯域ごとのエネルギー [dB](区間の長さで割った平均パワー)。
    ref の区間で最大の帯域を 0 dB にする。行 = 区間、列 = 帯域。"""
    y = np.asarray(y, dtype=float)
    if y.ndim > 1:
        y = y.mean(axis=1)

    def bandpow(a, b):
        seg = y[int(a * fs):int(b * fs)]
        nfft = 1 << 16
        X = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), nfft)) ** 2 / len(seg)
        fr = np.fft.rfftfreq(nfft, 1 / fs)
        return np.array([X[(fr >= lo) & (fr < hi)].sum() for lo, hi in bands]) + 1e-300
    r = bandpow(*ref).max()
    return np.array([10 * np.log10(bandpow(a, b) / r) for a, b in windows])


def centroid(y, t0, t1, fs=FS):
    y = np.asarray(y, dtype=float)
    if y.ndim > 1:
        y = y.mean(axis=1)
    seg = y[int(t0 * fs):int(t1 * fs)]
    X = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) ** 2
    fr = np.fft.rfftfreq(len(seg), 1 / fs)
    return float((X * fr).sum() / X.sum())


def note_audio(f0, vel, p, dur=2.5, fs=FS):
    """render_note → bridge_coupling → to_audio(wet=0)(ユーザーの測り方)。(音, 弦の力, ハンマーの力)"""
    x, _, _, hf = render_note(f0, vel, dur, params=p, return_info=True, fs=fs)[:4]
    y = to_audio(bridge_coupling(x, f0, fs=fs), fs=fs, wet=0.0, normalize=False)
    return y, x, hf


def midi_hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


NOTE_NAMES = {"A0": 21, "C1": 24, "G1": 31, "A1": 33, "C2": 36, "G2": 43, "C3": 48, "C4": 60}


def hz(name):
    return midi_hz(NOTE_NAMES[name])


def fmt_row(vals, w=5, prec=0):
    out = []
    for v in vals:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            out.append("—".rjust(w))
        elif math.isinf(v) or v > 999:
            out.append("∞".rjust(w))
        else:
            out.append(f"{v:{w}.{prec}f}")
    return " ".join(out)
