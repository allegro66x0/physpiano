"""弦の時間発展(担当: 弦)。

硬い弦の FDTD、ハンマー・プリペアド物体との接触、複弦と駒の連成、出力(駒に加わる力)。

複弦と駒(Weinreich 1977 の考え方):
  1音は 1〜3 本の弦(f0 の関数、unison_layout)。各弦はわずかにデチューンする。
  すべての弦の x=1 端は 1 つの駒(質量 M_b・ばね K_b・抵抗 R_b)につながっていて、
  駒は弦から受ける力で動き、その動きがまた弦の端を動かす。
    - 弦が同位相で振れる成分(ハンマー直後)は駒を強く押して、抵抗 R_b でエネルギーを
      失う → 速い初期減衰(prompt sound)
    - デチューンで位相がずれていくと、駒を押し合って打ち消す成分(逆位相)が増え、
      駒にほとんどエネルギーを渡さない → 長い余韻(aftersound)
  R_b は響板の入力インピーダンス(実数部)にあたる。params の T60_low/T60_high は
  弦そのものの内部損失として扱い、駒での損失はそれに上乗せされる。

離散化:
  弦の内部は以前と同じ陽解法。駒の変位 w は弦の端の境界値として使い(u[N] = w)、
  駒自身のばね・抵抗は半陰的(台形)、弦からの力は陽的に与える。駒の質量は1格子点ぶんの
  弦の質量よりはるかに大きいので、この結合は安定(念のため render_note で条件を確認)。

プリペアド(preps)は「すべての弦」に同じものを1つずつ置く(ゴムを各弦に挟む、
ボルトを各弦に1個ずつ、のイメージ)。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np
from numba import njit

from params import FS, NoteParams, Prep  # noqa: F401


# ----------------------------------------------------------------------------
# 複弦と駒のパラメータ(f0 の連続関数。微分音でもそのまま使える)
# ----------------------------------------------------------------------------
@dataclass
class Bridge:
    """駒(+響板の入力インピーダンス)。

    M : 実効質量 [kg]      — 高い周波数で駒が重く(動きにくく)なる → 高次倍音が駒で失われにくい
    K : ばね [N/m]          — 低い周波数での響板の剛性
    R : 抵抗 [N·s/m]        — 響板にエネルギーを渡す(初期減衰の速さを決める)
    """

    M: float
    K: float
    R: float


# params の T60_low は「初期の減衰と余韻をならした値」。複弦では次のように割り振る:
#   初期(n 本が同位相、駒で強く失う)の T60 = PROMPT × T60_low
#   余韻(弦の内部損失だけ)の T60         = AFTER  × T60_low
# 単弦は余韻の段がないので、全体が T60_low になるようにする。
PROMPT = 0.6
AFTER = 1.5
HIGH_AFTER = 1.2  # 高い倍音(T60_high)の内部損失の伸ばし方(駒の質量で高域は駒損失が小さい)


def internal_params(p: NoteParams) -> NoteParams:
    """弦の内部損失に使う T60(余韻の長さ)を入れた NoteParams。"""
    T_low = AFTER * p.T60_low
    T_high = min(HIGH_AFTER * p.T60_high, 0.5 * T_low)
    return replace(p, T60_low=T_low, T60_high=T_high)


def default_bridge(f0: float, p: NoteParams | None = None, n_strings: int = 3,
                   prompt: float | None = None) -> Bridge:
    """駒(響板の入力インピーダンス)を、弦の特性インピーダンス Z0 との比で決める。

    抵抗 R で終端された弦1本の振幅の減衰率は σ_b ≈ 2 f0 Z0 / R(Z0 = μc = 2 m_s f0)。
    「駒だけによる1本あたりの T60」を T_b として R = 2 f0 Z0 T_b / (3 ln10)。
    n 本が同位相のときの減衰は n/T_b + 1/T_内部 なので、
        n ≥ 2: T_b = n·T60_low とすると 初期 = PROMPT·T60_low(0.6)、余韻 = AFTER·T60_low(1.5)
        n = 1: 1/T_b + 1/(AFTER·T60_low) = 1/T60_low となる T_b(= 3·T60_low)
    Z0 が大きい低音の巻線弦でも T60 の比が保たれる(R が Z0 に比例する)。
    M = 0.2 kg、K は駒の共振が 40 Hz になる値。高い周波数では質量が効いて駒が重くなり、
    高次倍音は駒でエネルギーを失いにくくなる。
    prompt : 初期の減衰の T60 / T60_low(二段減衰の一段目)。None なら p.prompt、それも None なら PROMPT。
             小さいほど R が小さく(駒が響板に速くエネルギーを渡す)、最初が速く減る。0 < prompt < AFTER
    """
    p = p or NoteParams(f0)
    if prompt is None:
        prompt = getattr(p, "prompt", None)
    pr = PROMPT if prompt is None else float(prompt)
    if not 0.0 < pr < AFTER:
        raise ValueError(f"prompt は 0 より大きく AFTER ({AFTER}) より小さく: {pr}")
    Z0 = 2.0 * p.m_s * f0
    T = p.T60_low
    if n_strings >= 2:
        T_b = n_strings * T * (1.0 / (1.0 / pr - 1.0 / AFTER))  # = n·T(PROMPT=0.6, AFTER=1.5)
    else:
        T_b = 1.0 / (1.0 / T - 1.0 / (AFTER * T))
    R = 2.0 * f0 * Z0 * T_b / (3.0 * math.log(10))
    M = 0.2
    K = M * (2 * math.pi * 40.0) ** 2
    return Bridge(M=M, K=K, R=float(R))


# ----------------------------------------------------------------------------
# 版 2(params.TONE_VERSION = 2)の損失: 駒のコンダクタンスの周波数特性
# ----------------------------------------------------------------------------
# 版 1 の駒は抵抗 R(f0 で二段減衰が合うように決めた値)で、弦1本あたりの駒の損失 σ_b は
# 倍音によらずほぼ一定。ところが低音では
#   - 基音・2倍音は複弦が長く同位相のまま(うなりが 0.1 Hz 程度とゆっくり)で、駒の損失を n 倍受ける
#     (初期 T60 = PROMPT·T60_low)
#   - 5〜9 番目の倍音は数百 ms で位相がずれる(倍音のずれは n 倍になる)ので駒の損失は1本ぶんだけ、
#     内部損失(σ0 + σ1 ξ ∝ f² で、f0 と 3 kHz の2点で合わせている)も 500〜900 Hz ではまだ小さい
# ため、最初の数秒は中くらいの倍音のほうが基音より長く残る(減り方が逆になる)。
# σ0 + σ1 ξ の形のままで中音域を短くすると 2〜3 kHz の倍音まで短くなりすぎる(文献の範囲を外れる)。
#
# 実物の響板の駒の駆動点は、低い周波数ではばね的(コンダクタンスが小さい)で、ある周波数 f_c より上で
# 抵抗的になる(Conklin 1996 II、Giordano 1998 の駆動点インピーダンスは低い周波数ほど大きい)。
# ばね K と抵抗 R の駒なら Re Y(f) = (1/R)·s(f)、s(f) = (f/f_c)² / (1 + (f/f_c)²)、f_c = K / (2πR)。
# R は f0 での値(版 1 の R)のまま、f0 より上で増える分
#     Δσ(f) = σ_b0 · E · (s(f) − s(f0)) / (1 − s(f0)),   σ_b0 = 2 f0 Z0 / R(弦1本あたり)
#     E = min((f_c / f0)², END_E_MAX)(f ≫ f_c での増え方。f0 ≥ f_c の中高音では小さい)
# を弦ごとの損失として足す(複弦の共有の駒には入れない: 駒のリアクタンスを足すと音程とうなりが
# 変わってしまうので、損失の周波数特性だけを入れる)。
# 実装は駒の端に置いた指数の減衰層(_simulate の地面ダンパー gb。式の形は変えない):
#     σ(x) = A·exp(−(1 − x)/w),  w = f0 / (2π f_c)
# の倍音ごとの損失は連続の極限で A·w·s(f_n)(Lorentz 形で、単調に増えて f_c より上で一定)。
# 基音の分 A·w·s(f0) は σ0 から引くので、基音の減衰(と二段減衰)は版 1 と同じ。
END_FC = 120.0          # 駒のコンダクタンスが抵抗的になる周波数 f_c [Hz]
# 増え方 E の上限。f0 が f_c より低い音(G2 ≈ 98 Hz で E = 1.5)では、中くらいの倍音の
# 「弦1本ぶんの駒 + 内部」の T60 が、基音の初期の T60(PROMPT·T60_low)と同じくらいまで短くなる。
# 最低音域で E をそのまま大きくすると中音域の T60 が文献(Chaigne & Askenfelt 1994 の C2 で
# 300〜900 Hz が 10〜13 s、Bensa ら 2003 ではもっと長い)より短くなりすぎるので、ここで止める
END_E_MAX = 1.5


def end_loss_target(f0, Z0, R, freqs):
    """版 2 で足す損失 Δσ(f) [1/s](上の式)。"""
    sb0 = 2.0 * f0 * Z0 / R
    E = min((END_FC / f0) ** 2, END_E_MAX)
    s = lambda f: (f / END_FC) ** 2 / (1 + (f / END_FC) ** 2)
    f = np.asarray(freqs, dtype=float)
    return sb0 * E * (s(f) - s(f0)) / (1 - s(f0))


def _xi(gamma, kappa, f):
    """周波数 f の固有モードの ξ(_loss_coeffs と同じ式)。"""
    w = 2 * math.pi * f
    return (-gamma**2 + math.sqrt(gamma**4 + 4 * kappa**2 * w**2)) / (2 * kappa**2)


def end_loss_layer(p: NoteParams, sc: "Scheme", br: Bridge):
    """版 2: 駒の端の減衰層 σ_l [1/s](格子点 0..N)と、σ0・σ1 の直した値 (prof, s0, s1)。

    層の強さ A は、格子のモード sin(nπ l/N) で計算した倍音ごとの損失が end_loss_target に
    合うように(f_high までの倍音で最小二乗)決める。足した分を σ0 と σ1 から引いて、
    基音(f0)と f_high の2点での弦1本の減衰は版 1 と同じにする(合わせる点は版 1 と同じ2点で、
    そのあいだの 150 Hz〜1.5 kHz あたりの倍音だけが短くなる)。"""
    N = sc.N
    x = np.arange(N + 1) / N
    w = p.f0 / (2 * math.pi * END_FC)
    prof = np.exp(-(1.0 - x) / w)
    prof[0] = prof[N] = 0.0
    f_high = max(p.f_high, 2 * p.f0)
    nmax = max(2, int(f_high / p.f0))
    n = np.arange(1, nmax + 1)
    lgrid = np.arange(N + 1)

    def u_of(nn):  # 単位の強さの層の、倍音 nn(実数でよい)の損失
        return (2.0 / N) * (np.sin(np.pi * np.outer(np.atleast_1d(nn), lgrid) / N) ** 2) @ prof

    u = u_of(n)
    fn = n * p.f0 * np.sqrt(1 + p.B * n * n)
    Z0 = 2.0 * p.m_s * p.f0
    e = end_loss_target(p.f0, Z0, br.R, fn)
    du = u - u[0]
    A = float(np.dot(du, e) / np.dot(du, du)) if np.dot(du, du) > 0 else 0.0
    A = max(A, 0.0)
    # f_high に当たる倍音の番号(インハーモニシティ込み)
    nh = float(n[-1])
    for _ in range(20):
        nh = (f_high / p.f0) / math.sqrt(1 + p.B * nh * nh)
    uh = float(u_of(nh)[0])
    x1, xh = _xi(sc.gamma, sc.kappa, p.f0), _xi(sc.gamma, sc.kappa, f_high)
    # σ0' + σ1' ξ + A u = σ0 + σ1 ξ を f0 と f_high で満たす(σ0'・σ1' は A の1次式)
    a1 = (uh - u[0]) / (xh - x1)          # σ1' = σ1 − A a1
    a0 = a1 * x1 - u[0]                   # σ0' = σ0 + A a0
    if a1 > 0:                            # σ1' ≥ 0(足す損失が f_high での内部損失を超えない)
        A = min(A, sc.s1 / a1)
    if a0 < 0:                            # σ0' ≥ 0
        A = min(A, sc.s0 / -a0)
    return A * prof, max(sc.s0 + A * a0, 0.0), max(sc.s1 - A * a1, 0.0)


def unison_layout(f0: float, n: int | None = None, detune: float = 1.0) -> list[float]:
    """各弦のデチューン [セント]。本数 n を省くとグランドピアノの張り方に合わせて
    E1(41 Hz)未満は1本、G2(約 100 Hz)未満は2本、それより上は3本。
    デチューン幅 d は中音域で約 1 セント、高音ほど少し広く(上限 2 セント)。
    ただし周波数差で最低 0.1 Hz は離す(低音でセントだけで決めると、うなりの周期が
    数十秒になって余韻の段が音の中に現れないため)。上限 3 セント。
    3本は対称にせず少しずらす(実際の調律でも完全にはそろわない)。
    detune : 上で決めた d にかける倍率(NoteParams.detune)。0 で全弦が完全にそろう(うなりなし)。"""
    d = float(np.clip(1.0 + 0.3 * math.log2(f0 / 261.63), 0.5, 2.0))
    d_floor = 1200 * math.log2(1 + 0.1 / f0)
    d = min(max(d, d_floor), 3.0) * detune
    if n is None:
        n = 1 if f0 < 41.0 else (2 if f0 < 100.0 else 3)
    if n <= 1:
        return [0.0]
    if n == 2:
        return [-0.5 * d, 0.5 * d]
    base = [-d, 0.15 * d, 0.85 * d]
    return base + [(-0.5 + 0.37 * i) * d for i in range(n - 3)]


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


def _tune_at(p: NoteParams, fs, os, f_target=None) -> Scheme:
    f_target = p.f0 if f_target is None else f_target
    k = 1.0 / (fs * os)
    gamma = 2 * f_target
    ratio = math.sqrt(p.B) / math.pi  # κ/γ を一定に保つ(= B を保つ)
    N = 2
    h = 0.5
    kappa = s0 = s1 = f1 = 0.0
    for _ in range(8):
        kappa = gamma * ratio
        s0, s1 = _loss_coeffs(gamma, kappa, p.T60_low, f_target, p.T60_high, max(p.f_high, 2 * f_target))
        a = gamma**2 * k**2 + 4 * s1 * k
        hmin = math.sqrt((a + math.sqrt(a * a + 16 * kappa**2 * k**2)) / 2)
        N = max(int(math.floor(1.0 / hmin)), 2)
        h = 1.0 / N
        lam = (4 / h**2) * math.sin(math.pi * h / 2) ** 2  # 離散ラプラシアンの第1固有値
        arg = (k / 2) * math.sqrt(gamma**2 * lam + kappa**2 * lam**2)
        f1 = 2 * math.asin(min(arg, 1.0)) / k / (2 * math.pi)
        gamma *= f_target / f1
    return Scheme(k, os, N, h, gamma, kappa, s0, s1, f1)


def tune_scheme(p: NoteParams, fs=FS, min_points=30, max_os=8) -> Scheme:
    """安定条件ぎりぎりの格子を作り、離散系の基音が p.f0 に合うよう γ, κ を補正する。"""
    os = 1
    while True:
        sc = _tune_at(p, fs, os)
        if sc.N >= min_points or os >= max_os:
            return sc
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
def _phi(r, dm, K, a, gap, R, k, onesided, beta=0.0):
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
        # 接触中だけ効く減衰。beta > 0 ならフェルトのヒステリシス(Stulov の近似
        # F = K[c^a + β d(c^a)/dt])として β K a c^(a−1) の減衰を足す。
        # c は前の時刻の値で評価するので r について線形 → 二分法の単調性が保たれる
        Rt = R
        if beta > 0.0:
            cm = (dm - gap) if onesided else (abs(dm) - gap)
            if cm > 0:
                Rt += beta * K * a * cm ** (a - 1)
        F += Rt * dd / (2 * k)
        # フェルトは弦を引っぱれない: 離れぎわに減衰の項で力が負になったら 0 にする
        # (r について単調非減少のままなので二分法はそのまま。0 にした分はエネルギーが減る向き)
        if beta > 0.0 and onesided and F < 0.0:
            F = 0.0
    return F


@njit(cache=True)
def _solve_contact(dfree, dm, M, K, a, gap, R, k, onesided, beta=0.0):
    """r − dfree + M·Φ(r) = 0 を二分法で解く(左辺は r について単調増加)。"""
    F0 = _phi(dfree, dm, K, a, gap, R, k, onesided, beta)
    if F0 == 0.0:
        return 0.0
    lo = min(dfree, dfree - M * F0)
    hi = max(dfree, dfree - M * F0)
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        g = mid - dfree + M * _phi(mid, dm, K, a, gap, R, k, onesided, beta)
        if g > 0:
            hi = mid
        else:
            lo = mid
    r = 0.5 * (lo + hi)
    return _phi(r, dm, K, a, gap, R, k, onesided, beta)


@njit(cache=True, nogil=True)  # nogil: perform.py で音ごとに別スレッドで回せるように
def _simulate(S, Ns, nsteps, k, hs, g2s, kap2s, s0s, s1s, s0rels, rel_step, m_s,
              ga, gb,
              c_str, c_idx, c_w, c_m, c_K, c_a, c_gap, c_R, c_one, c_beta, c_y, c_y1, n_hammer,
              Mb, Kb, Rb, os, exact_div=True):
    """S 本の弦(長さの違う格子 Ns[s]、配列は最大長でとる)+ 共有の駒。

    ga, gb : (S, Nmax+1) 各格子点の地面ばね・ダンパーの係数(半陰的)
    c_*    : 接触する物体。c_str = どの弦か。先頭 n_hammer 個がハンマー(各弦に1つ)。
             位置は格子点 c_idx と c_idx+1 の線形補間(重み c_w と 1−c_w)。力の配り方と
             変位の読み方を同じ重みにしているのでエネルギー的に整合する
    exact_div : True なら半陰的な係数で割る(以前と同じ丸め)。False なら逆数を掛ける(約2倍速いが、
             丸めが 1e-16 ほど変わる。ボルトのビビりのように当たったり離れたりする物体があると、
             このずれが育って波形が変わるので、そのときは True にする)
    戻り値 : 駒に加わる力 [N](全弦の合計)、ハンマー1つあたりの平均の力 [N]
    """
    Nmax = 0
    for s in range(S):
        if Ns[s] > Nmax:
            Nmax = Ns[s]
    u = np.zeros((S, Nmax + 1))
    u1 = np.zeros((S, Nmax + 1))
    un = np.zeros((S, Nmax + 1))
    wu = np.zeros((S, Nmax + 1))
    wu1 = np.zeros((S, Nmax + 1))
    # 半陰的な減衰・地面ばねの係数は時間によらないので、離す前と後の2組を先に作っておく
    # (毎ステップ計算していたのと同じ式・同じ順番なので、exact_div なら結果はビット単位で以前と同じ)
    Dh = np.ones((S, Nmax + 1))
    Ph = np.zeros((S, Nmax + 1))
    Dr = np.ones((S, Nmax + 1))
    Pr = np.zeros((S, Nmax + 1))
    iDh = np.ones((S, Nmax + 1))
    iDr = np.ones((S, Nmax + 1))
    for s in range(S):
        s0kh = s0s[s] * k
        s0kr = s0rels[s] * k
        for l in range(1, Ns[s]):
            Dh[s, l] = 1 + s0kh + ga[s, l] + gb[s, l]
            Ph[s, l] = 1 - s0kh + ga[s, l] - gb[s, l]
            Dr[s, l] = 1 + s0kr + ga[s, l] + gb[s, l]
            Pr[s, l] = 1 - s0kr + ga[s, l] - gb[s, l]
            iDh[s, l] = 1.0 / Dh[s, l]
            iDr[s, l] = 1.0 / Dr[s, l]
    out = np.zeros(nsteps // os + 1)
    hf = np.zeros(nsteps // os + 1)

    C = c_idx.shape[0]
    y = c_y.copy()
    y1 = c_y1.copy()

    # 駒
    w = 0.0
    w1 = 0.0
    bA = Mb / (k * k) + 0.5 * Kb + 0.5 * Rb / k
    T = np.zeros(S)  # 弦の張力(正規化座標で T/L に相当: 力 = T · ∂u/∂x')
    for s in range(S):
        T[s] = m_s * g2s[s]

    oi = 0
    for n in range(nsteps):
        released = n >= rel_step
        D = Dr if released else Dh
        P = Pr if released else Ph
        iD = iDr if released else iDh

        # 1) 各弦を、物体がないとして進める(端 u[N] = w)
        for s in range(S):
            N = Ns[s]
            h = hs[s]
            ih2 = 1.0 / (h * h)
            gk2 = g2s[s] * k * k
            kk2 = kap2s[s] * k * k
            s1 = s1s[s]
            u[s, N] = w
            for l in range(1, N):
                wu[s, l] = (u[s, l + 1] - 2 * u[s, l] + u[s, l - 1]) * ih2
            wu[s, 0] = 0.0
            wu[s, N] = 0.0
            if exact_div:
                for l in range(1, N):
                    ww = (wu[s, l + 1] - 2 * wu[s, l] + wu[s, l - 1]) * ih2
                    A = 2 * u[s, l] + gk2 * wu[s, l] - kk2 * ww + 2 * s1 * k * (wu[s, l] - wu1[s, l])
                    un[s, l] = (A - P[s, l] * u1[s, l]) / D[s, l]
            else:
                for l in range(1, N):
                    ww = (wu[s, l + 1] - 2 * wu[s, l] + wu[s, l - 1]) * ih2
                    A = 2 * u[s, l] + gk2 * wu[s, l] - kk2 * ww + 2 * s1 * k * (wu[s, l] - wu1[s, l])
                    un[s, l] = (A - P[s, l] * u1[s, l]) * iD[s, l]

        # 2) 接触する物体(ハンマー・ボルト・重り)の力を陰的に解いて補正
        F_hammer = 0.0
        for i in range(C):
            s = c_str[i]
            j = c_idx[i]
            cw0 = c_w[i]
            cw1 = 1.0 - cw0
            cell = m_s * hs[s]
            yfree = 2 * y[i] - y1[i]
            dfree = yfree - (cw0 * un[s, j] + cw1 * un[s, j + 1])
            dm = y1[i] - (cw0 * u1[s, j] + cw1 * u1[s, j + 1])
            M = k * k * (cw0 * cw0 / (cell * D[s, j]) + cw1 * cw1 / (cell * D[s, j + 1]) + 1 / c_m[i])
            F = _solve_contact(dfree, dm, M, c_K[i], c_a[i], c_gap[i], c_R[i], k, c_one[i], c_beta[i])
            un[s, j] += k * k * F * cw0 / (cell * D[s, j])
            un[s, j + 1] += k * k * F * cw1 / (cell * D[s, j + 1])
            y1[i] = y[i]
            y[i] = yfree - k * k * F / c_m[i]
            if i < n_hammer:
                F_hammer += F / n_hammer

        # 3) 駒: M w'' = −K w − R w' + Σ T (u[N−1] − w)/h
        Fs = 0.0
        for s in range(S):
            Fs += T[s] * (u[s, Ns[s] - 1] - w) / hs[s]
        wn = (Mb * (2 * w - w1) / (k * k) - 0.5 * Kb * w1 + 0.5 * Rb * w1 / k + Fs) / bA
        w1 = w
        w = wn
        for s in range(S):
            un[s, Ns[s]] = w

        if n % os == 0:
            Fo = 0.0
            for s in range(S):
                Fo += T[s] * (un[s, Ns[s] - 1] - w) / hs[s]
            out[oi] = Fo
            hf[oi] = F_hammer
            oi += 1

        # 時刻を1つ進める(コピーせず配列を入れ替える。un は次のステップで全部書き直される)
        u1, u, un = u, un, u1
        wu1, wu = wu, wu1
    return out, hf


# ----------------------------------------------------------------------------
# 公開関数
# ----------------------------------------------------------------------------
SOFT_FELT = 0.5  # ソフトペダルを踏み切ったときに柔らかくなる量(整音 −0.5 相当)


def render_note(f0, velocity=2.0, duration=3.0, hold=None, preps=(), fs=FS,
                params: NoteParams | None = None, return_info=False,
                detune_cents=None, bridge: Bridge | None = None, hammer_spread=0.01,
                hammer_beta=None, una_corda=0.0):
    """1音を合成して、弦が駒に加える力 [N](全弦の合計)を返す(body.to_audio に渡す)。

    f0       : 音高 [Hz](微分音なら好きな値)
    velocity : ハンマーの速さ [m/s](0.5 = pp、2 = mf、5 = ff くらい)
    duration : 書き出す長さ [s]
    hold     : 鍵盤を離す時刻 [s](None なら鳴らしっぱなし)
    preps    : Prep のリスト(すべての弦に1つずつ置かれる)
    detune_cents : 各弦のデチューン [セント] のリスト(None なら unison_layout(f0))。
                   [0.0] にすると単弦。p.n_strings があればそれも尊重する
    bridge   : Bridge(None なら default_bridge(f0))
    params   : NoteParams(None なら NoteParams(f0))。音色の候補のつまみ(sustain・detune・prompt・
               strike・inharm・hammer_mass・T60_release)はここから効く
    hammer_spread : 弦ごとのハンマー速度のばらつき(実際のハンマーは複数の弦に
                   完全に同時には当たらない)。1% 程度
    hammer_beta : フェルトのヒステリシス β [s](Stulov の近似。1e-5〜1e-4 程度で効く)。
                   None なら p.beta_H(なければ 0)
    音色の版(params.TONE_PRESETS)は params から効く:
      p.loss2         … 駒のコンダクタンスの周波数特性(end_loss_layer。弦ごとの端の減衰層)
      p.strike_spread … 複弦を打つ時刻のずれ [s](1本目 0 〜 最後の弦 spread、等間隔)。高い倍音が
                        最初から同位相にそろわなくなり、アタックの 2〜5 kHz の一瞬の山が減る
    una_corda : ソフトペダルの深さ 0〜1(打鍵した瞬間の値。MIDI の CC67/127)。
                アクションが横にずれて
                  - 3本弦: 1本目(いちばん低くずらした弦)を打たなくなる(u に比例して浅く)
                  - 2本弦: 2本目を浅く打つ(u=1 で深さ 0.4)
                  - 浅く打つ弦はフェルトの端だけが当たる → 硬さを深さに比例して弱める
                  - ハンマー全体の質量は同じなので、打つ弦が減った分 1本あたりの質量が増える
                  - 普段弦が当たらない溝のない柔らかい面で打つ → フェルト ×10^(−SOFT_FELT·u)
                打たれない弦も駒を通じて共鳴して鳴る(una corda 独特の響き)。

    ハンマー・物体・ゴムの位置は、隣り合う2つの格子点に線形補間で配る(格子が粗い高音でも
    打弦位置が連続的に変わる)。

    ハンマーは弦ごとに1つずつ(質量 M_H・硬さ K_H はそれぞれ「弦1本あたり」の値として使う)。
    return_info=True なら (out, p, sc, hf)。sc は1本目の弦の Scheme、hf はハンマー1つあたりの
    平均の力 [N]。
    """
    p = params or NoteParams(f0)
    dt = float(getattr(p, "detune", 1.0))  # ユニゾンのずれ幅の倍率(NoteParams.detune)
    cents = list(detune_cents) if detune_cents is not None else unison_layout(p.f0, detune=dt)
    ns = getattr(p, "n_strings", None)
    if detune_cents is None and ns:
        cents = unison_layout(p.f0, int(ns), detune=dt)
    # フェルトのヒステリシス係数 β [s](params に beta_H があれば使う。既定 0 = 従来どおり)
    beta_H = float(getattr(p, "beta_H", 0.0) or 0.0) if hammer_beta is None else float(hammer_beta)
    S = len(cents)
    # 複弦を打つ時刻のずれ [s](NoteParams.strike_spread)。1本目を 0、最後の弦を spread として等間隔に
    # (ハンマーの傾き・弦の高さの不揃い。実物は 0.1〜0.5 ms 程度)
    # 中高音では基音どうしの位相まで最初からずれて二段減衰の初期の段そのものが変わるので、ここ(低音の直し)では
    # C4 まで全量、C5 で 0 になるように弱める
    spread = float(getattr(p, "strike_spread", 0.0) or 0.0)
    if spread > 0:
        spread *= float(np.clip(math.log2(523.25 / p.f0), 0.0, 1.0))
    t_strike = [spread * s / (S - 1) if S > 1 else 0.0 for s in range(S)]
    br = bridge or default_bridge(p.f0, p, S)
    pi = internal_params(p)  # 弦の内部損失(余韻)

    # 全弦で共通の時間刻み(os は一番細かいものに合わせる)
    os = max(tune_scheme(replace(pi, f0=p.f0 * 2 ** (c / 1200))).os for c in cents)
    schemes = [_tune_at(pi, fs, os, p.f0 * 2 ** (c / 1200)) for c in cents]
    k = schemes[0].k
    nsteps = int(duration * fs) * os
    rel_step = nsteps + 1 if hold is None else int(hold * fs) * os

    # 駒の結合の安定性(陽的な結合): k² Σ(T/h)/M_b が十分小さいこと
    stiff = sum(p.m_s * sc.gamma**2 / sc.h for sc in schemes)
    if k * k * stiff / br.M > 0.5:
        raise ValueError("駒の質量が小さすぎて不安定: M を大きくしてください")

    # ソフトペダル: 弦ごとの打つ深さ(1 = いつもどおり、0 = 打たない)
    u = float(np.clip(una_corda, 0.0, 1.0))
    depth = [1.0] * S
    if S >= 3:
        depth[0] = 1.0 - u
    elif S == 2:
        depth[1] = 1.0 - 0.6 * u
    n_eff = sum(depth)
    M_strike = p.M_H * S / n_eff                    # 打つ弦が減った分、1本あたりのハンマーが重くなる
    K_soft = p.K_H * 10 ** (-SOFT_FELT * u)         # 溝のない柔らかい面

    Nmax = max(sc.N for sc in schemes)
    ga = np.zeros((S, Nmax + 1))
    gb = np.zeros((S, Nmax + 1))
    s0s = [sc.s0 for sc in schemes]
    s1s = [sc.s1 for sc in schemes]
    if getattr(p, "loss2", False):
        # 版 2: 駒のコンダクタンスの周波数特性(弦ごとの端の減衰層)。f0 と f_high では版 1 と同じ減衰
        for s, sc in enumerate(schemes):
            prof, s0s[s], s1s[s] = end_loss_layer(p, sc, br)
            gb[s, :sc.N + 1] += k * prof
    s0rels = []
    hammers, others = [], []
    for s, sc in enumerate(schemes):
        s0_rel, _ = _loss_coeffs(sc.gamma, sc.kappa, p.T60_release, p.f0, p.T60_release * 0.5,
                                 max(p.f_high, 2 * p.f0))
        s0rels.append(max(s0_rel, s0s[s]))

        def loc(x, N=sc.N):
            """位置 x → (格子点 j, j の重み)。j と j+1 に線形補間で配る。"""
            pos = float(np.clip(x * N, 1.0, N - 1.0))
            j = min(int(math.floor(pos)), N - 2)
            return j, 1.0 - (pos - j)

        cell = p.m_s * sc.h
        v = float(velocity) * (1 + hammer_spread * (((s * 7) % 3) - 1))  # 決まったばらつき
        jh, wh = loc(p.x_hammer)
        if depth[s] > 0.02:
            # 打つ時刻のずれ: 弦 s のハンマーを v·t_s だけ下から出発させる(t_s 遅れて当たる)
            y0 = -v * t_strike[s] if t_strike[s] > 0 else 0.0
            hammers.append((s, jh, wh, M_strike, K_soft * depth[s], p.alpha_H, 0.0, 0.0, True, beta_H,
                            y0, y0 - v * k))
        for q in preps:
            j, wq = loc(q.pos)
            for jj, ww in ((j, wq), (j + 1, 1.0 - wq)):
                ga[s, jj] += ww * k**2 * q.K / (2 * cell)
                gb[s, jj] += ww * k * q.R / (2 * cell)
            if q.mass > 0:
                others.append((s, j, wq, q.mass, q.Kc, q.alpha, q.gap, q.Rc, False, 0.0, 0.0, 0.0))
    cols = list(zip(*(hammers + others)))
    c_str = np.array(cols[0], dtype=np.int64)
    c_idx = np.array(cols[1], dtype=np.int64)
    c_w, c_m, c_K, c_a, c_gap, c_R = (np.array(c, dtype=np.float64) for c in cols[2:8])
    c_one = np.array(cols[8], dtype=np.bool_)
    c_beta, c_y, c_y1 = (np.array(c, dtype=np.float64) for c in cols[9:12])

    f64 = lambda xs: np.array(xs, dtype=np.float64)
    out, hf = _simulate(S, np.array([sc.N for sc in schemes], dtype=np.int64), nsteps, k,
                        f64([sc.h for sc in schemes]), f64([sc.gamma**2 for sc in schemes]),
                        f64([sc.kappa**2 for sc in schemes]), f64(s0s),
                        f64(s1s), f64(s0rels), rel_step, p.m_s,
                        ga, gb, c_str, c_idx, c_w, c_m, c_K, c_a, c_gap, c_R, c_one, c_beta, c_y, c_y1, len(hammers),
                        br.M, br.K, br.R, os, len(others) > 0)
    out = out[: int(duration * fs)]
    if return_info:
        return out, p, schemes[0], hf[: int(duration * fs)]
    return out
