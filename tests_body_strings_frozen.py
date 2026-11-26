# body の試験用に凍結した弦モデル(分割前の v1 カーネル、出力を駒の力に変更)。編集しない。
"""物理モデリングのピアノ(差分法 FDTD 版・最初のプロトタイプ)

モデル(弦の長さで正規化した座標 x ∈ [0,1]、両端単純支持):

    u_tt = γ² u_xx − κ² u_xxxx − 2σ0 u_t + 2σ1 ∂t u_xx + (F_ext / m_s) δ(x − x_F)

    γ = 2 f0(理想弦なら基音 f0)
    κ = γ √B / π(B = インハーモニシティ係数。f_n ≈ n f0 √(1 + B n²))
    σ0, σ1 = 周波数に依存する減衰(低音側と高音側の T60 から決める)
    m_s = 弦の質量 [kg]、u は変位 [m]、F は力 [N]

ハンマー: 質量 M_H、フェルトの力 F = K · max(η − u, 0)^α
プリペアド: 弦の1点に
    - 地面へのばね+ダンパー(ゴム・フェルトを挟む)
    - 質量を持つ物体(ボルト等)。隙間 gap > 0 にすると当たったり離れたりしてビビる
を置ける。

微分音: f0 を好きな値で渡すだけ。離散化による音程のずれは解析的に補正して、
目標の f0 にぴったり合わせている(tune_scheme)。
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
from numba import njit

FS = 44100


# ----------------------------------------------------------------------------
# プリペアド用の物体
# ----------------------------------------------------------------------------
@dataclass
class Prep:
    """弦の1点に置く物体。

    pos   : 弦上の位置(0〜1)
    K     : 地面へのばね [N/m](ゴムを挟んで押さえるイメージ)
    R     : 地面へのダンパー [N·s/m](フェルト・消音)
    mass  : 付ける物体の質量 [kg](0 なら物体なし)
    Kc    : 物体と弦の接触の硬さ [N/m^alpha]
    Rc    : 接触中の減衰 [N·s/m]
    gap   : 遊び [m]。0 なら常にくっつく(重り)、>0 だとビビる(ボルト・クリップ)
    alpha : 接触の非線形性(1 = 線形ばね)
    """

    pos: float
    K: float = 0.0
    R: float = 0.0
    mass: float = 0.0
    Kc: float = 0.0
    Rc: float = 0.0
    gap: float = 0.0
    alpha: float = 1.0


# ----------------------------------------------------------------------------
# 音ごとのパラメータ(f0 の連続関数にしてあるので、どんな音高でも作れる)
# ----------------------------------------------------------------------------
@dataclass
class NoteParams:
    f0: float
    B: float = None  # type: ignore[assignment]          # インハーモニシティ
    T60_low: float = None  # type: ignore[assignment]    # 基音付近の残響時間 [s]
    T60_high: float = None  # type: ignore[assignment]   # f_high での残響時間 [s]
    f_high: float = 4000.0
    m_s: float = None  # type: ignore[assignment]        # 弦の質量 [kg]
    M_H: float = None  # type: ignore[assignment]        # ハンマーの質量 [kg]
    K_H: float = None  # type: ignore[assignment]        # フェルトの硬さ
    alpha_H: float = None  # type: ignore[assignment]    # フェルトの非線形指数
    x_hammer: float = 0.12   # 打弦位置(弦長比)
    x_out: float = 0.93      # 振動を拾う位置(駒の近く)
    T60_release: float = 0.25  # ダンパーが降りたあとの残響

    def __post_init__(self):
        r = self.f0 / 261.63  # C4 を基準にした比
        # 値は Chaigne & Askenfelt (1994) の C4 を基準に、音域でゆるく変える
        if self.B is None:
            self.B = float(np.clip(3.0e-4 * r ** 1.2, 5e-5, 1.5e-2))
        if self.T60_low is None:
            self.T60_low = float(np.clip(9.0 * r ** -0.7, 0.6, 30.0))
        if self.T60_high is None:
            self.T60_high = float(min(0.5 * r ** -0.3, self.T60_low * 0.4))
        if self.m_s is None:
            self.m_s = float(np.clip(2.44e-3 * r ** -1.0, 3e-4, 6e-2))
        if self.M_H is None:
            self.M_H = float(np.clip(2.97e-3 * r ** -0.35, 2e-3, 1.2e-2))
        if self.K_H is None:
            self.K_H = 4.5e9 * r ** 0.6
        if self.alpha_H is None:
            self.alpha_H = float(np.clip(2.5 + 0.35 * math.log2(r), 2.2, 3.5))


# ----------------------------------------------------------------------------
# 離散化の設計: 格子幅・減衰係数・音程補正
# ----------------------------------------------------------------------------
def _loss_coeffs(gamma, kappa, T60_low, f_low, T60_high, f_high):
    """Bilbao "Numerical Sound Synthesis" (7.29) の σ0, σ1。"""
    def xi(f):
        w = 2 * math.pi * f
        return (-gamma**2 + math.sqrt(gamma**4 + 4 * kappa**2 * w**2)) / (2 * kappa**2)

    # 振幅の減衰率 σ(ω) = σ0 + σ1 ξ(ω)、T60 = 3 ln10 / σ
    x1, x2 = xi(f_low), xi(f_high)
    L = 3 * math.log(10)
    c = L / (x2 - x1)
    s0 = c * (x2 / T60_low - x1 / T60_high)
    s1 = c * (-1 / T60_low + 1 / T60_high)
    if s0 < 0:  # 2点を同時に満たせないときは基音の T60 を優先
        s0 = 0.0
        s1 = L / (T60_low * x1)
    return s0, max(s1, 0.0)


@dataclass
class Scheme:
    k: float
    os: int
    N: int
    h: float
    gamma: float
    kappa: float
    s0: float
    s1: float
    f1_discrete: float


def tune_scheme(p: NoteParams, fs=FS, min_points=30, max_os=8) -> Scheme:
    """安定条件ぎりぎりの格子を作り、離散系の基音が p.f0 に合うよう γ, κ を補正する。"""
    os = 1
    while True:
        k = 1.0 / (fs * os)
        gamma = 2 * p.f0
        ratio = math.sqrt(p.B) / math.pi  # κ/γ を一定に保つ(= B を保つ)
        for _ in range(8):
            kappa = gamma * ratio
            s0, s1 = _loss_coeffs(gamma, kappa, p.T60_low, p.f0, p.T60_high, max(p.f_high, 2 * p.f0))
            a = gamma**2 * k**2 + 4 * s1 * k
            hmin = math.sqrt((a + math.sqrt(a * a + 16 * kappa**2 * k**2)) / 2)
            N = int(math.floor(1.0 / hmin))
            h = 1.0 / N
            lam = (4 / h**2) * math.sin(math.pi * h / 2) ** 2  # 離散ラプラシアンの第1固有値
            arg = (k / 2) * math.sqrt(gamma**2 * lam + kappa**2 * lam**2)
            f1 = 2 * math.asin(min(arg, 1.0)) / k / (2 * math.pi)
            gamma *= p.f0 / f1
        if N >= min_points or os >= max_os:
            return Scheme(k, os, N, h, gamma, kappa, s0, s1, f1)
        os *= 2


# ----------------------------------------------------------------------------
# 時間発展(numba)
# ----------------------------------------------------------------------------
@njit(cache=True)
def _pot(d, K, a, gap, onesided):
    """接触のポテンシャルエネルギー V(d)。力は V'(d) = K·(|d|−gap)^a。"""
    x = (d - gap) if onesided else (abs(d) - gap)
    if x <= 0:
        return 0.0
    return K / (a + 1) * x ** (a + 1)


@njit(cache=True)
def _phi(r, dm, K, a, gap, R, k, onesided):
    """接触力。r = 次の時刻の相対変位 d⁺、dm = 前の時刻の d⁻(d = 物体 − 弦)。
    離散勾配 (V(d⁺) − V(d⁻)) / (d⁺ − d⁻) で評価する。こうすると数値的な
    エネルギーが増えないことが保証され、どれだけ硬くしても発散しない。"""
    dd = r - dm
    if abs(dd) > 1e-14:
        F = (_pot(r, K, a, gap, onesided) - _pot(dm, K, a, gap, onesided)) / dd
    else:
        x = 0.5 * (r + dm)
        xx = (x - gap) if onesided else (abs(x) - gap)
        F = 0.0 if xx <= 0 else K * xx ** a * (1.0 if (onesided or x > 0) else -1.0)
    if F != 0.0:
        F += R * dd / (2 * k)  # 接触中だけ効く減衰
    return F


@njit(cache=True)
def _solve_contact(dfree, dm, M, K, a, gap, R, k, onesided):
    """r − dfree + M·Φ(r) = 0 を二分法で解く(左辺は r について単調増加)。"""
    F0 = _phi(dfree, dm, K, a, gap, R, k, onesided)
    if F0 == 0.0:
        return 0.0
    lo = min(dfree, dfree - M * F0)
    hi = max(dfree, dfree - M * F0)
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        g = mid - dfree + M * _phi(mid, dm, K, a, gap, R, k, onesided)
        if g > 0:
            hi = mid
        else:
            lo = mid
    r = 0.5 * (lo + hi)
    return _phi(r, dm, K, a, gap, R, k, onesided)


@njit(cache=True)
def _simulate(N, nsteps, k, h, g2, kap2, s0, s1, s0_rel, rel_step, m_s,
              ga, gb,
              c_idx, c_m, c_K, c_a, c_gap, c_R, c_one, c_y, c_y1,
              lo_out, os):
    """ga, gb : 各格子点の地面ばね・ダンパーの係数(半陰的)
    c_*    : 接触する物体(0番がハンマー)。y = 物体の変位"""
    u = np.zeros(N + 1)
    u1 = np.zeros(N + 1)   # 1ステップ前
    un = np.zeros(N + 1)   # 次
    wu = np.zeros(N + 1)   # D_xx u
    wu1 = np.zeros(N + 1)  # 1ステップ前の D_xx u
    D = np.ones(N + 1)     # 各点の更新式の分母
    out = np.zeros(nsteps // os + 1)
    hf = np.zeros(nsteps // os + 1)  # ハンマーの力(確認用)

    C = c_idx.shape[0]
    y = c_y.copy()
    y1 = c_y1.copy()
    cell = m_s * h  # 1格子点ぶんの弦の質量

    gk2 = g2 * k * k
    kk2 = kap2 * k * k
    ih2 = 1.0 / (h * h)

    oi = 0
    for n in range(nsteps):
        s0k = (s0 if n < rel_step else s0_rel) * k

        # D_xx u(端は u=0, u_xx=0)
        for l in range(1, N):
            wu[l] = (u[l + 1] - 2 * u[l] + u[l - 1]) * ih2
        wu[0] = 0.0
        wu[N] = 0.0

        # 1) 物体がないとして弦を進める(地面ばね・ダンパーは半陰的に込み)
        for l in range(1, N):
            ww = (wu[l + 1] - 2 * wu[l] + wu[l - 1]) * ih2
            A = 2 * u[l] + gk2 * wu[l] - kk2 * ww + 2 * s1 * k * (wu[l] - wu1[l])
            D[l] = 1 + s0k + ga[l] + gb[l]
            un[l] = (A - (1 - s0k + ga[l] - gb[l]) * u1[l]) / D[l]

        # 2) 接触する物体(ハンマー・ボルト・重り)の力を陰的に解いて補正
        F_hammer = 0.0
        for i in range(C):
            j = c_idx[i]
            yfree = 2 * y[i] - y1[i]
            dfree = yfree - un[j]
            dm = y1[i] - u1[j]
            M = k * k * (1 / (cell * D[j]) + 1 / c_m[i])
            F = _solve_contact(dfree, dm, M, c_K[i], c_a[i], c_gap[i], c_R[i], k, c_one[i])
            un[j] += k * k * F / (cell * D[j])
            y1[i] = y[i]
            y[i] = yfree - k * k * F / c_m[i]
            if i == 0:
                F_hammer = F

        if n % os == 0:
            out[oi] = m_s * g2 * un[N - 1] / h  # 駒に加わる力 [N]
            hf[oi] = F_hammer
            oi += 1

        for l in range(N + 1):
            u1[l] = u[l]
            u[l] = un[l]
            wu1[l] = wu[l]
    return out, hf


# ----------------------------------------------------------------------------
# 響板(仮): 減衰する共鳴をたくさん重ねた合成インパルス応答
# ----------------------------------------------------------------------------
_SB_CACHE = {}


def soundboard_ir(fs=FS, length=0.35, seed=1):
    key = (fs, length, seed)
    if key in _SB_CACHE:
        return _SB_CACHE[key]
    rng = np.random.default_rng(seed)
    t = np.arange(int(length * fs)) / fs
    ir = np.zeros_like(t)
    # 低いほどまばらで、高いほど密なモード。高いモードほど早く減衰する
    freqs = np.exp(rng.uniform(np.log(70), np.log(9000), 400))
    for fm in freqs:
        tau = 0.08 * (200 / fm) ** 0.5
        amp = (fm / 200) ** -0.4 * rng.uniform(0.3, 1.0)
        ir += amp * np.exp(-t / tau) * np.sin(2 * np.pi * fm * t + rng.uniform(0, 2 * np.pi))
    ir /= np.max(np.abs(ir))
    _SB_CACHE[key] = ir
    return ir


# ----------------------------------------------------------------------------
# 公開関数
# ----------------------------------------------------------------------------
def render_note(f0, velocity=2.0, duration=3.0, hold=None, preps=(), fs=FS,
                params: NoteParams | None = None, return_info=False):
    """1音を合成して弦の生の出力(駒付近の速度)を返す。

    f0       : 音高 [Hz](微分音なら好きな値)
    velocity : ハンマーの速さ [m/s](0.5 = pp、2 = mf、5 = ff くらい)
    duration : 書き出す長さ [s]
    hold     : 鍵盤を離す時刻 [s](None なら鳴らしっぱなし)
    preps    : Prep のリスト
    """
    p = params or NoteParams(f0)
    sc = tune_scheme(p, fs)
    nsteps = int(duration * fs) * sc.os

    s0_rel, _ = _loss_coeffs(sc.gamma, sc.kappa, p.T60_release, p.f0, p.T60_release * 0.5,
                             max(p.f_high, 2 * p.f0))
    s0_rel = max(s0_rel, sc.s0)
    rel_step = nsteps + 1 if hold is None else int(hold * fs) * sc.os

    def idx(x):
        return int(np.clip(round(x * sc.N), 1, sc.N - 1))

    cell = p.m_s * sc.h
    ga = np.zeros(sc.N + 1)
    gb = np.zeros(sc.N + 1)
    # 接触する物体: 0番はハンマー(弦に触れた位置から速度 velocity で当たる)
    objs = [(idx(p.x_hammer), p.M_H, p.K_H, p.alpha_H, 0.0, 0.0, True, 0.0, -float(velocity) * sc.k)]
    for q in preps:
        j = idx(q.pos)
        ga[j] += sc.k**2 * q.K / (2 * cell)
        gb[j] += sc.k * q.R / (2 * cell)
        if q.mass > 0:
            objs.append((j, q.mass, q.Kc, q.alpha, q.gap, q.Rc, False, 0.0, 0.0))
    cols = list(zip(*objs))
    c_idx = np.array(cols[0], dtype=np.int64)
    c_m, c_K, c_a, c_gap, c_R = (np.array(c, dtype=np.float64) for c in cols[1:6])
    c_one = np.array(cols[6], dtype=np.bool_)
    c_y, c_y1 = (np.array(c, dtype=np.float64) for c in cols[7:9])

    out, hf = _simulate(sc.N, nsteps, sc.k, sc.h, sc.gamma**2, sc.kappa**2, sc.s0, sc.s1, s0_rel, rel_step,
                        p.m_s, ga, gb, c_idx, c_m, c_K, c_a, c_gap, c_R, c_one, c_y, c_y1,
                        idx(p.x_out), sc.os)
    out = out[: int(duration * fs)]
    if return_info:
        return out, p, sc, hf[: int(duration * fs)]
    return out


def to_audio(x, fs=FS, wet=0.7):
    """弦の出力に響板をかけて、聞ける音にする。"""
    from scipy.signal import fftconvolve, butter, sosfilt
    sos = butter(2, 30, "highpass", fs=fs, output="sos")
    x = sosfilt(sos, x)
    y = fftconvolve(x, soundboard_ir(fs))[: len(x)]
    y = y / (np.max(np.abs(y)) + 1e-12)
    xd = x / (np.max(np.abs(x)) + 1e-12)
    return wet * y + (1 - wet) * xd


def save_wav(path, x, fs=FS, peak=0.9):
    from scipy.io import wavfile
    x = np.asarray(x, dtype=np.float64)
    x = x / (np.max(np.abs(x)) + 1e-12) * peak
    wavfile.write(path, fs, (x * 32767).astype(np.int16))
