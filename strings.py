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

プリペアド(preps)は既定で「すべての弦」に同じものを1つずつ置く(ゴムを各弦に挟む、
ボルトを各弦に1個ずつ、のイメージ)。Prep.strings(1 から数えた弦の番号の tuple)を書くと、その弦にだけ置く
(実物の仕込み表と同じく、3 本のうち 2 本にゴム、1 本にだけボルト、など)。弦の本数より大きい番号は無視。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np
from numba import njit

import defaults as _defaults
from params import FS, NoteParams, Prep, n_strings_for  # noqa: F401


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


def two_stage_ratios(p, prompt: float | None = None) -> tuple[float, float]:
    """二段減衰の (初期の T60 / T60_low, 余韻の T60 / T60_low)。
    版 4 まで: (prompt か PROMPT, AFTER)。版 5(p.two_stage5): 音域ごとの params._PROMPT5・_AFTER5 で、
    prompt(引数か p.prompt)は音域の値にかける倍率 prompt / PROMPT として効く(0.6 = 音域の値のまま)。
    初期は余韻の 0.95 倍より短くする。"""
    if prompt is None:
        prompt = getattr(p, "prompt", None)
    # after_mul(NoteParams。2026-12-03 の候補): 余韻の比(弦の内部損失の T60 / T60_low)にかける倍率。初期の段の T60 は
    # 変えずに、駒の受け持つ損失を増やす(内部損失が小さくなる分、default_bridge の R が小さくなる)
    am = float(getattr(p, "after_mul", None) or 1.0)
    if getattr(p, "two_stage5", False):
        import params as _pm
        t6 = bool(getattr(p, "two_stage6", False))      # 版 6(params._PROMPT6・_AFTER6。C6 より上がゆるやか)
        af = (_pm._AFTER6 if t6 else _pm._AFTER5)(p.f0) * am
        # 版 7(remeasure7): A#3 の点を測り直した値に。_PROMPT7_LO は _PROMPT5 の A#3 だけを変えたもの(C4 から上は同じ)
        r7 = bool(getattr(p, "remeasure7", False))
        fn = (_pm._PROMPT7 if t6 else _pm._PROMPT7_LO) if r7 else (_pm._PROMPT6 if t6 else _pm._PROMPT5)
        pr = fn(p.f0) * (1.0 if prompt is None else float(prompt) / PROMPT)
        return min(pr, 0.95 * af), af
    return (PROMPT if prompt is None else float(prompt)), AFTER * am


def internal_params(p: NoteParams) -> NoteParams:
    """弦の内部損失に使う T60(余韻の長さ)を入れた NoteParams。"""
    T_low = two_stage_ratios(p)[1] * p.T60_low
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
    pr, af = two_stage_ratios(p, prompt)
    if not 0.0 < pr < af:
        raise ValueError(f"prompt は 0 より大きく余韻の比 ({af:.3g}) より小さく: {pr}")
    Z0 = 2.0 * p.m_s * f0
    T = p.T60_low
    if n_strings >= 2:
        T_b = n_strings * T * (1.0 / (1.0 / pr - 1.0 / af))  # = n·T(版 4: PROMPT=0.6, AFTER=1.5)
    else:
        T_b = 1.0 / (1.0 / T - 1.0 / (af * T))
    R = 2.0 * f0 * Z0 * T_b / (3.0 * math.log(10))
    M = 0.2
    if getattr(p, "two_stage5", False):
        from params import _BRIDGE_M5
        M = _BRIDGE_M5(f0)      # 版 5: 高音の駒を軽く(params._BRIDGE_M5)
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


def end_loss_modal(p: NoteParams, br: Bridge, gamma, kappa, s0, s1):
    """end_loss_layer のモード版(共鳴弦 sympathetic.build_bank 用。格子のない連続の弦)。

    端の減衰層 A·exp(−(1 − x)/w) の倍音 n の損失は、連続の極限で A·w·s(n f0)
    (s(f) = (f/f_c)²/(1 + (f/f_c)²)、w = f0/(2π f_c))。A の決め方(f_high までの倍音で end_loss_target に
    最小二乗)と、f0 と f_high の2点で版 1 と同じ減衰に戻す σ0・σ1 の直し方は end_loss_layer と同じ。
    戻り値: (s0', s1', extra)。extra(n) が倍音 n(実数でよい)に足す損失 [1/s]。"""
    f0 = p.f0
    w = f0 / (2 * math.pi * END_FC)
    s = lambda f: (f / END_FC) ** 2 / (1 + (f / END_FC) ** 2)
    u_of = lambda nn: w * s(np.asarray(nn, dtype=float) * f0)
    f_high = max(p.f_high, 2 * f0)
    nmax = max(2, int(f_high / f0))
    n = np.arange(1, nmax + 1)
    u = u_of(n)
    fn = n * f0 * np.sqrt(1 + p.B * n * n)
    Z0 = 2.0 * p.m_s * f0
    e = end_loss_target(f0, Z0, br.R, fn)
    du = u - u[0]
    A = float(np.dot(du, e) / np.dot(du, du)) if np.dot(du, du) > 0 else 0.0
    A = max(A, 0.0)
    nh = float(n[-1])
    for _ in range(20):
        nh = (f_high / f0) / math.sqrt(1 + p.B * nh * nh)
    uh = float(u_of(nh))
    x1, xh = _xi(gamma, kappa, f0), _xi(gamma, kappa, f_high)
    a1 = (uh - u[0]) / (xh - x1)
    a0 = a1 * x1 - u[0]
    if a1 > 0:
        A = min(A, s1 / a1)
    if a0 < 0:
        A = min(A, s0 / -a0)
    return max(s0 + A * a0, 0.0), max(s1 - A * a1, 0.0), (lambda nn: A * float(u_of(nn)))


# ----------------------------------------------------------------------------
# 駒から見た響板のモード(NoteParams.board_modal。2026-12-03)
# ----------------------------------------------------------------------------
# 版 5 までの駒は 1 つの質量・ばね・抵抗で、弦から見たアドミタンス Y(f) が周波数になめらか。弦の倍音 n の駒での
# 減衰は σ_n = 2 f0 Z0 Re Y(f_n)、周波数のずれは Δf_n = −f0 Z0 Im Y(f_n) / π なので、倍音の減り方も番号に沿って
# なめらかになり、複弦のうなり(駒のリアクタンスで弦どうしが結合する強さ)もどの倍音でも同じになる。
# 録音は隣り合う倍音で T60 が 1.5〜1.7 倍違い(A1〜A2。partial_lab.py の step)、揺れない倍音と大きく揺れる倍音が
# 入り混じる。実物の響板の駆動点アドミタンスは 1 kHz くらいまでモードの山と谷が並ぶ(モードの重なり n·f·η が 1 より小さい)。
# そこで Y にモードの和を足す:
#     Y(f) = Y_駒(f) / (1+α) + Σ_m φ_m² · jω / (m (ω_m² − ω² + j ω ω_m / Q_m))
#   - Y_駒 / (1+α) は駒の振動子の M・K・R をそろって (1+α) 倍にしたもの(R だけを大きくすると、質量のリアクタンスが
#     R より大きい高音の駒では Re Y がかえって増える)
#   - ω_m・Q_m は放射の響板(body._modes、seed は body._soundboard_pair と同じ 7)と同じ。よく鳴る倍音ほど早く減る
#   - φ_m² = 2 sin²(π κ_m x + θ_m): 駒の上の位置 x(f0 の対数で 0〜1)でのモードの形の 2 乗(平均 1)。
#     κ_m = MODAL_KAPPA √(f_m / 100 Hz)(板の曲げ波の波数は √f に比例)。隣の鍵どうしでは低いモードの重みがほぼ同じで、
#     遠い鍵ほど違う(f0 の連続関数なので微分音でもそのまま)
#   - m は、モードの和のコンダクタンスの周波数での平均 n(f)·φ²/(4m) が α/(1+α) · Re Y_駒(f) になる値。
#     つまり周波数でならしたコンダクタンス(二段減衰の較正)は版 5 と同じで、山と谷だけが入る。α = モードが受け持つ割合
MODAL_FMAX = 3000.0   # これより上のモードは入れない(重なりが 1 を大きく超えて、アドミタンスはほぼなめらか)
MODAL_FMIN = 0.5      # f0 のこの倍より下のモードは入れない
MODAL_KAPPA = 3.0     # 100 Hz のモードが駒の上につくる半波長の数
MODAL_SEED = 7        # body._soundboard_pair の seed
MODAL_DENSITY = 0.05  # body._modes のモード密度 [1/Hz]
MODAL_PHI_MIN = 0.02  # φ² がこれより小さいモードは駒をほとんど動かさないので入れない


@dataclass
class BridgeModes:
    base: Bridge        # 残りのなめらかな駒(M・K・R を (1+α) 倍)
    m: np.ndarray       # モードの質量 [kg]
    k: np.ndarray       # ばね [N/m]
    c: np.ndarray       # 抵抗 [N·s/m]
    f: np.ndarray       # 周波数 [Hz]


def _bridge_Y(f, M, K, R):
    w = 2 * np.pi * np.asarray(f, dtype=float)
    return 1j * w / (K - M * w * w + 1j * w * R)


def bridge_position(f0):
    """駒の上の位置 0(A0)〜1(C8)。f0 の対数で"""
    return float(np.clip(math.log(f0 / 27.5) / math.log(4186.0 / 27.5), 0.0, 1.0))


def bridge_modes(p: NoteParams, br: Bridge, alpha: float, board=None) -> BridgeModes:
    """駒から見た響板のモード(上の説明)。alpha > 0"""
    import body
    fm, Q = body._modes(FS, MODAL_SEED, board=board or body.BOARD)
    rng = np.random.default_rng(MODAL_SEED + 1000)
    theta = rng.random(len(fm)) * np.pi                      # モードごとに決まった位相(全部の鍵で同じ)
    x = bridge_position(p.f0)
    phi2 = 2.0 * np.sin(np.pi * MODAL_KAPPA * np.sqrt(fm / 100.0) * x + theta) ** 2
    sel = (fm >= MODAL_FMIN * p.f0) & (fm <= MODAL_FMAX) & (phi2 >= MODAL_PHI_MIN)
    fm, Q, phi2 = fm[sel], Q[sel], phi2[sel]
    a1 = 1.0 + alpha
    dG = alpha / a1 * np.real(_bridge_Y(fm, br.M, br.K, br.R))
    m = MODAL_DENSITY / (4.0 * dG * phi2)    # 駒の位置での有効質量(モードの形の 2 乗が大きいほど軽い)
    wm = 2 * np.pi * fm
    return BridgeModes(base=Bridge(M=a1 * br.M, K=a1 * br.K, R=a1 * br.R), m=m, k=m * wm * wm, c=m * wm / Q, f=fm)


def bridge_admittance(f, br: Bridge, bm: BridgeModes | None = None):
    """駒から見たアドミタンス Y(f) [m/(N·s)](bm があればモードの和を足す)"""
    if bm is None:
        return _bridge_Y(f, br.M, br.K, br.R)
    w = 2 * np.pi * np.asarray(f, dtype=float)[..., None]
    Ym = (1j * w / (bm.k - bm.m * w * w + 1j * w * bm.c)).sum(axis=-1)
    return _bridge_Y(f, bm.base.M, bm.base.K, bm.base.R) + Ym


# ユニゾンのずれの下限 [Hz](unison_layout)。0.1 だと G3 より下でセントの曲線より広くなり、A1 で 3 セント・A2 で 1.6 セント。
#   低音の第 1〜3 倍音が録音より深く(揺れ 3〜6 dB、録音 0.6〜1.8 dB)うなり、基音が 2〜3 s で急に落ちた(2026-12-04)
DETUNE_FLOOR_HZ = 0.1


def unison_layout(f0: float, n: int | None = None, detune: float = 1.0) -> list[float]:
    """各弦のデチューン [セント]。本数 n を省くと params.n_strings_for(NoteParams.n_strings と同じ。グランドピアノの
    張り方で、40 Hz 未満 = D#1 までは1本、90 Hz 未満 = F2 までは2本、F#2 から上は3本)。以前はここだけ 41 / 100 Hz で、
    F#2・G2 を2本にしていた(エンジン・render_note は NoteParams.n_strings を渡すので、音には出ていなかった)。
    デチューン幅 d は中音域で約 1 セント、高音ほど少し広く(上限 2 セント)。
    ただし周波数差で最低 0.1 Hz は離す(低音でセントだけで決めると、うなりの周期が
    数十秒になって余韻の段が音の中に現れないため)。上限 3 セント。
    3本は対称にせず少しずらす(実際の調律でも完全にはそろわない)。
    detune : 上で決めた d にかける倍率(NoteParams.detune)。0 で全弦が完全にそろう(うなりなし)。"""
    d = float(np.clip(1.0 + 0.3 * math.log2(f0 / 261.63), 0.5, 2.0))
    d_floor = 1200 * math.log2(1 + DETUNE_FLOOR_HZ / f0)
    d = min(max(d, d_floor), 3.0) * detune
    if n is None:
        n = n_strings_for(f0)
    if n <= 1:
        return [0.0]
    if n == 2:
        return [-0.5 * d, 0.5 * d]
    base = [-d, 0.15 * d, 0.85 * d]
    return base + [(-0.5 + 0.37 * i) * d for i in range(n - 3)]


# 調律の狂い(NoteParams.mistune)。m = 1 で以前と同じ(ずれ 0)
MISTUNE_KEY_CENTS = 2.5      # 鍵全体のずれの標準偏差 [セント] / (m − 1)
MISTUNE_STRING_CENTS = 0.8   # 弦ごとの不揃いの標準偏差 [セント] / (m − 1)


def mistune_spread(m: float) -> float:
    """調律の狂い m → ユニゾンのずれ幅にかける倍率。0 → 0.3(調律したて)、1 → 1、2 → 4.5、3 → 11。"""
    m = max(0.0, float(m))
    if m <= 1.0:
        return 0.3 + 0.7 * m
    e = m - 1.0
    return 1.0 + 2.0 * e + 1.5 * e * e


def mistune_offsets(f0: float, n: int, m: float, seed: int = 0) -> list[float]:
    """調律の狂い m > 1 で各弦に足すずれ [セント](鍵全体のずれ + 弦ごとの不揃い)。m ≤ 1 なら 0。
    乱数は (seed, f0 を 1 セント刻みにした番号) で決まるので、同じ鍵はいつも同じずれになる
    (cents で 1 セント近く動かした音は、隣の番号の乱数になることがある)。"""
    e = max(0.0, float(m) - 1.0)
    if e == 0.0:
        return [0.0] * n
    b = int(round(1200 * math.log2(f0 / 440.0))) + 100000
    rng = np.random.default_rng([int(seed) & 0xFFFFFFFF, b])
    key = rng.normal(0.0, MISTUNE_KEY_CENTS * e)
    per = rng.normal(0.0, MISTUNE_STRING_CENTS * e, size=8)[:n]
    if n > 1:
        per = per - per.mean()   # 弦ごとの不揃いは鍵の高さを動かさない(鍵全体のずれは key だけ)
    else:
        per = per * 0.0
    return [float(key + c) for c in per]


def string_cents(p, n: int | None = None) -> list[float]:
    """NoteParams p の各弦のずれ [セント](ユニゾンの並び × detune × 調律の狂い + 狂いの乱数)。
    render_note と共鳴弦(sympathetic.build_bank)で同じものを使う。mistune = 1 なら unison_layout と同じ。"""
    m = float(getattr(p, "mistune", 1.0))
    dt = float(getattr(p, "detune", 1.0))
    if getattr(p, "two_stage5", False):
        from params import _DETUNE5
        dt *= _DETUNE5(p.f0)      # 版 5: 高音のユニゾンを狭く(余韻の段が残るように)
    if n is None:
        ns = getattr(p, "n_strings", None)
        n = int(ns) if ns else None
    if m == 1.0:
        return unison_layout(p.f0, n, detune=dt)
    base = unison_layout(p.f0, n, detune=dt * mistune_spread(m))
    off = mistune_offsets(p.f0, len(base), m, int(getattr(p, "mistune_seed", 0)))
    return [c + o for c, o in zip(base, off)]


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


# 差分法の数値分散の直し(2026-12-03 の候補。どちらも既定はオフ = 以前とビット単位で同じ)。
# 弦の格子の点の数 N は安定条件のぎりぎりから弦ごとに決まるので、複弦の弦どうしで 1 つずれる(A3 は 74 と 75)。
# 高い倍音ほど格子の周波数は連続の式より低く(A3 の第 30 倍音で −264 Hz、A4 の第 20 倍音で −661 Hz)、そのずれ方が
# N で違うので、同じ鍵の弦の高い倍音が 10〜90 Hz 開いて速くうなる(A3 の第 14 倍音で 12 Hz、A4 で 76 Hz)。
# 録音の高い倍音は 1 本の線なのに、physpiano の A3 は倍音の外(2〜6 kHz)が録音より 10 dB 以上多く、
# 聴いても中音域が「シャラシャラ」した(hybrid_lab.py・2026-12-03)。
# SAME_GRID   : 同じ鍵の弦の N をそろえる(いちばん少ない N に)。弦どうしの高い倍音の開きは調律のずれと b_spread の分だけになる
# DISP_REF_HZ : κ を、基音に加えてこの周波数の近くの倍音でも連続の式に合うように決める(None なら κ = γ√B/π)。
#               中高音の B を大きくする版 5 の inharm5 は、この数値分散を測っていた分の手当てだったので、併せて見直す
SAME_GRID = False
DISP_REF_HZ = None


def _disc_freq(n, gamma, kappa, h, k):
    """損失なしの陽解法の第 n モードの周波数 [Hz](分散関係 (4/k²)sin²(ωk/2) = γ²λ + κ²λ²、λ = (4/h²)sin²(nπh/2))"""
    lam = (4 / h**2) * math.sin(n * math.pi * h / 2) ** 2
    arg = (k / 2) * math.sqrt(gamma**2 * lam + kappa**2 * lam**2)
    return 2 * math.asin(min(arg, 1.0)) / k / (2 * math.pi)


def _tune_at(p: NoteParams, fs, os, f_target=None, top=None, N_fixed=None, disp_ref=None) -> Scheme:
    """top: None なら安定条件ぎりぎりの格子(以前どおり)。0〜1 の値なら、格子のいちばん高いモードが
    ナイキスト周波数(fs·os/2)の top 倍以下になるまで N を減らす(非線形のとき。_nl_top を参照)。
    N_fixed: 格子の点の数をこの値にする(安定条件から決まる N 以下のときだけ。同じ鍵の弦の格子をそろえる SAME_GRID)。
    disp_ref: 数値分散の補正(DISP_REF_HZ)。この周波数に近い倍音 n_ref でも、格子の上の周波数が連続の式
    n f0 √(1 + B n²) に合うように κ を決める(None なら κ = γ √B / π のまま = 以前どおり)。"""
    f_target = p.f0 if f_target is None else f_target
    k = 1.0 / (fs * os)
    gamma = 2 * f_target
    ratio = math.sqrt(p.B) / math.pi  # κ/γ を一定に保つ(= B を保つ)
    kfac = 1.0                        # 数値分散の補正で κ にかける倍率
    N = 2
    h = 0.5
    kappa = s0 = s1 = f1 = 0.0
    for _ in range(8 if disp_ref is None else 16):
        kappa = gamma * ratio * kfac
        s0, s1 = _loss_coeffs(gamma, kappa, p.T60_low, f_target, p.T60_high, max(p.f_high, 2 * f_target))
        a = gamma**2 * k**2 + 4 * s1 * k
        hmin = math.sqrt((a + math.sqrt(a * a + 16 * kappa**2 * k**2)) / 2)
        N = max(int(math.floor(1.0 / hmin)), 2)
        if N_fixed is not None:
            N = max(min(N, int(N_fixed)), 2)
        h = 1.0 / N
        if top is not None:
            while N > 2:
                lt = (4 / h**2) * math.sin(math.pi * (N - 1) * h / 2) ** 2   # いちばん高いモード
                at = (k / 2) * math.sqrt(gamma**2 * lt + kappa**2 * lt**2)
                if 2 * math.asin(min(at, 1.0)) / math.pi <= top:
                    break
                N -= 1
                h = 1.0 / N
        lam = (4 / h**2) * math.sin(math.pi * h / 2) ** 2  # 離散ラプラシアンの第1固有値
        arg = (k / 2) * math.sqrt(gamma**2 * lam + kappa**2 * lam**2)
        f1 = 2 * math.asin(min(arg, 1.0)) / k / (2 * math.pi)
        gamma *= f_target / f1
        if disp_ref is not None:
            # 倍音 n_ref の (2πf)² ≈ 波の項 + κ² の項。κ の項だけを、連続の式に合うまで伸ばす
            n_ref = int(min(max(round(disp_ref / f_target), 2), max(N // 3, 2)))
            want = n_ref * f_target * math.sqrt(1 + p.B * n_ref * n_ref)
            have = _disc_freq(n_ref, gamma, kappa, h, k)
            wave = _disc_freq(n_ref, gamma, 0.0, h, k)
            if have > wave * (1 + 1e-9) and want > wave:
                kfac *= math.sqrt((want**2 - wave**2) / (have**2 - wave**2))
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


@njit(cache=True, nogil=True, fastmath=True)
def _dot(a, b, i0, i1):
    """Σ_{i0 ≤ l < i1} a[l] b[l](非線形の計算だけで使う)。fastmath で和の順番を入れ替えてベクトル化する。
    同じ入力なら毎回同じ結果(決定的)。既定(非線形なし)の計算には使わないので、以前の音は変わらない。"""
    s = 0.0
    for l in range(i0, i1):
        s += a[l] * b[l]
    return s


@njit(cache=True, nogil=True)  # nogil: perform.py で音ごとに別スレッドで回せるように
def _simulate(S, Ns, nsteps, k, hs, g2s, kap2s, s0s, s1s, s0rels, rel_step, m_s,
              ga, gb,
              c_str, c_idx, c_w, c_m, c_K, c_a, c_gap, c_R, c_one, c_beta, c_y, c_y1, n_hammer,
              Mb, Kb, Rb, bm_m, bm_k, bm_c, os, exact_div=True,
              nl=False, nl_beta=None, nl_nk=None, nl_cos=None, nl_c1=None, nl_c2=None, nl_zs=None,
              nl_kc=None, diag=None):
    """S 本の弦(長さの違う格子 Ns[s]、配列は最大長でとる)+ 共有の駒。

    ga, gb : (S, Nmax+1) 各格子点の地面ばね・ダンパーの係数(半陰的)
    c_*    : 接触する物体。c_str = どの弦か。先頭 n_hammer 個がハンマー(各弦に1つ)。
             位置は格子点 c_idx と c_idx+1 の線形補間(重み c_w と 1−c_w)。力の配り方と
             変位の読み方を同じ重みにしているのでエネルギー的に整合する
    exact_div : True なら半陰的な係数で割る(以前と同じ丸め)。False なら逆数を掛ける(約2倍速いが、
             丸めが 1e-16 ほど変わる。ボルトのビビりのように当たったり離れたりする物体があると、
             このずれが育って波形が変わるので、そのときは True にする)
    nl     : 幾何学的な非線形(張力の揺れ・縦振動)を入れるか。False なら nl_* と diag は読まず、
             計算は以前とビット単位で同じ(非線形の計算は別のループに分けてある)。式は NONLINEAR_DOC
    nl_beta: (S,) Kirchhoff–Carrier の係数 β = EA/(2 m_s L³)(u_tt = (γ² + β∫u_x'²) u_x'x')
    nl_nk  : (S,) 縦のモードの数 K(0 なら縦振動なし)
    nl_cos : (S, Kmax, Nmax+1) cos(kπ x_{l+1/2})(縦のモード k への射影)
    nl_c1, nl_c2 : (S, Kmax) 縦のモードの2次の共振器の係数 2r·cos(ω_d k)、r²
    nl_zs  : (S,) 縦のモードの静的な応答の係数 −EA/L²(z_k^s = nl_zs·ĉ_k)
    nl_kc  : (S,) 一様な張力の増え ΔT = nl_kc · ∫u_x'²(= EA/(2L²))
    bm_m, bm_k, bm_c : (モードの数,) 駒から見た響板のモードの質量・ばね・抵抗(bridge_modes)。駒の変位は
             駒の振動子(Mb・Kb・Rb)とモードの変位の和(同じ力で動く = アドミタンスの和)。長さ 0 なら以前とビット単位で同じ
    diag   : (行, 出力の長さ) 書き出す中身。行0 = 縦の力(全弦、駒の位置の張力の揺れ)[N]、
             行1 = 1本目の弦の一様な張力の増え ΔT [N]、行2(あれば)= 1本目の弦の離散エネルギー [J]
             (駒が動かず損失がなければ、ハンマーが離れたあと一定になる)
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

    # 駒(w = 駒の変位 = 駒の振動子の変位 wb + 響板のモードの変位 q の和)
    w = 0.0
    wb = 0.0
    wb1 = 0.0
    bA = Mb / (k * k) + 0.5 * Kb + 0.5 * Rb / k
    nbm = bm_m.shape[0]
    q = np.zeros(nbm)
    q1 = np.zeros(nbm)
    qA = np.zeros(nbm)
    for jm in range(nbm):
        qA[jm] = bm_m[jm] / (k * k) + 0.5 * bm_k[jm] + 0.5 * bm_c[jm] / k
    T = np.zeros(S)  # 弦の張力(正規化座標で T/L に相当: 力 = T · ∂u/∂x')
    for s in range(S):
        T[s] = m_s * g2s[s]

    # 幾何学的な非線形の状態(nl のときだけ使う)
    nb_ = np.zeros(S)        # b = ⟨D u^n, D μt· u⟩ ≈ ∫u_x'² dx'(一様な張力の増えに比例)
    nden = np.ones(S)        # 1 + (h k² β / 2) Σ wu²/D(b を陰的に解くときの分母)
    Teff = np.zeros(S)       # 張力の揺れを入れた T/L
    Kmax = 1
    if nl:
        Kmax = max(nl_cos.shape[1], 1)
    zL = np.zeros((S, Kmax))   # 縦のモード k の「ひずみ × EA」[N]
    zL1 = np.zeros((S, Kmax))
    cacc = np.zeros(Kmax)      # 縦のモードへの射影 Σ (Δu)² cos(kπx)
    dsq = np.zeros(Nmax + 1)   # 区間ごとの (Δu)²(全弦の和)
    vD = np.zeros((S, Nmax + 1) if nl else (1, 1))   # wu / D(張力の揺れが弦を動かす向き)
    share = False              # 全弦で格子と縦のモードがそろっている → 1組の共振器で解く
    if nl:
        share = True
        for s in range(1, S):
            if Ns[s] != Ns[0] or nl_nk[s] != nl_nk[0]:
                share = False
    nrow = diag.shape[0] if nl else 0
    FL = 0.0
    dT0 = 0.0
    H0 = 0.0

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
            if nl:
                # 1') 張力の揺れ(Kirchhoff–Carrier)。δtt u = … + β b δxx u^n、b = ⟨D u^n, D (u^{n+1}+u^{n-1})/2⟩。
                #     b は u^{n+1} に線形なので、u^{n+1} = u_free + b v(v = k²β wu/D)を代入して閉じた形で解く
                #     (階数1の陰解法。分母は 1 以上なので必ず解ける)。離散エネルギー
                #     H = H_線形 + β/4 ⟨D u^n, D u^{n+1}⟩² が保存する(損失があれば減る)。
                be = nl_beta[s]
                for l in range(1, N):
                    vD[s, l] = wu[s, l] * iD[s, l]
                ws = wu[s]
                sb0 = _dot(ws, un[s], 1, N) + _dot(ws, u1[s], 1, N)
                sww = _dot(ws, vD[s], 1, N)
                den = 1.0 + 0.5 * h * k * k * be * sww
                bb = -0.5 * h * sb0 / den
                cb = bb * k * k * be
                for l in range(1, N):
                    un[s, l] += cb * vD[s, l]
                nb_[s] = bb
                nden[s] = den
                if s == 0 and nrow >= 3:
                    # 1本目の弦の離散エネルギー H^{n-1/2}(駒が動かないとき厳密)[J]
                    # (σ1 を後退差分で入れているので、増えないのは Bilbao の修正エネルギー
                    #  H − (σ1 k/2)‖δx+ δt− u‖²。安定条件の 4σ1k の項がこれを非負にする)
                    ek = 0.0
                    ep = 0.0
                    es = 0.0
                    ed = 0.0
                    for l in range(N):
                        dv = u[s, l + 1] - u1[s, l + 1]
                        ek += dv * dv
                        ep += (u[s, l + 1] - u[s, l]) * (u1[s, l + 1] - u1[s, l])
                        dd = dv - (u[s, l] - u1[s, l])
                        ed += dd * dd
                    for l in range(1, N):
                        es += wu[s, l] * wu1[s, l]
                    r = ep / h
                    H0 = m_s * h * (0.5 * ek / (k * k) + 0.5 * g2s[s] * ep / (h * h)
                                    + 0.5 * kap2s[s] * es - 0.5 * s1s[s] * k * ed / (h * h * k * k)) \
                        + m_s * 0.25 * be * r * r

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
            X = 0.0
            if nl:
                # 接触の力も b を変える(張力が増えて押し返す)。その分を弦の柔らかさから引いて
                # 接触と張力の揺れを同時に解く(1本の弦に同時に触れている物体が1つなら厳密)
                X = cw0 * vD[s, j] + cw1 * vD[s, j + 1]
                M -= 0.5 * hs[s] * k * k * k * k * nl_beta[s] * X * X / (cell * nden[s])
            F = _solve_contact(dfree, dm, M, c_K[i], c_a[i], c_gap[i], c_R[i], k, c_one[i], c_beta[i])
            un[s, j] += k * k * F * cw0 / (cell * D[s, j])
            un[s, j + 1] += k * k * F * cw1 / (cell * D[s, j + 1])
            if nl and F != 0.0:
                db = -0.5 * hs[s] * (k * k * F / cell) * X / nden[s]
                nb_[s] += db
                cb = db * k * k * nl_beta[s]
                for l in range(1, Ns[s]):
                    un[s, l] += cb * vD[s, l]
            y1[i] = y[i]
            y[i] = yfree - k * k * F / c_m[i]
            if i < n_hammer:
                F_hammer += F / n_hammer

        # 3) 駒: M w'' = −K w − R w' + Σ T (u[N−1] − w)/h
        #    張力の揺れがあるときは、弦が駒を引く力も T0 + ΔT で(同じ b を使う)
        Fs = 0.0
        if nl:
            for s in range(S):
                Teff[s] = m_s * (g2s[s] + nl_beta[s] * nb_[s])
                Fs += Teff[s] * (u[s, Ns[s] - 1] - w) / hs[s]
        else:
            for s in range(S):
                Fs += T[s] * (u[s, Ns[s] - 1] - w) / hs[s]
        wn = (Mb * (2 * wb - wb1) / (k * k) - 0.5 * Kb * wb1 + 0.5 * Rb * wb1 / k + Fs) / bA
        wb1 = wb
        wb = wn
        #    響板のモード: m q'' = −k q − c q' + Fs(駒の振動子と同じ離散化)
        for jm in range(nbm):
            qn = (bm_m[jm] * (2 * q[jm] - q1[jm]) / (k * k) - 0.5 * bm_k[jm] * q1[jm]
                  + 0.5 * bm_c[jm] * q1[jm] / k + Fs) / qA[jm]
            q1[jm] = q[jm]
            q[jm] = qn
            wn += qn
        w = wn
        for s in range(S):
            un[s, Ns[s]] = w

        if nl:
            # 4) 縦振動(Bank & Sujbert 2005 の一方向の結合、Bank 2010 の「一様な張力 + 動的な応答」の形)。
            #    駒の位置の張力の揺れ F_L = ΔT_一様 + Σ_k (−1)^k (z_k − z_k^s)
            #      z_k   : 縦のモード k(ひずみ × EA)。z̈ + 2σ ż + ω² z = ω² z^s
            #      z_k^s : その静的な応答 = −(EA/L²) ĉ_k、ĉ_k = ∫ u_x'² cos(kπx') dx'
            #    K より上のモードは準静的(z = z^s)として和から落ちる。縦から横へは戻さない
            #    複弦の弦は物性が同じなので縦のモードも同じ(デチューンは張力の差で、縦の周波数にはほぼ効かない)。
            #    格子もそろっていれば(ふつうそう)、u_x² を全弦で足してから1回だけ射影して、1組の共振器で解く
            #    (線形なので和の応答 = 応答の和)
            FL = 0.0
            for s in range(S):
                dTs = nl_kc[s] * nb_[s]
                if s == 0:
                    dT0 = dTs
                FL += dTs
            for g in range(S if not share else 1):
                nk = nl_nk[g]
                if nk == 0:
                    continue
                Ng = Ns[g]
                for l in range(Ng):
                    dsq[l] = 0.0
                for s in range(S):
                    if share or s == g:
                        for l in range(Ng):
                            d = u[s, l + 1] - u[s, l]
                            dsq[l] += d * d
                for kk in range(nk):
                    cacc[kk] = _dot(dsq, nl_cos[g, kk], 0, Ng)
                ih = 1.0 / hs[g]
                for kk in range(nk):
                    zs = nl_zs[g] * cacc[kk] * ih
                    zn = nl_c1[g, kk] * zL[g, kk] - nl_c2[g, kk] * zL1[g, kk]                         + (1.0 - nl_c1[g, kk] + nl_c2[g, kk]) * zs
                    zL1[g, kk] = zL[g, kk]
                    zL[g, kk] = zn
                    if kk % 2 == 0:   # k = kk + 1 が奇数 → (−1)^k = −1
                        FL -= zn - zs
                    else:
                        FL += zn - zs

        if n % os == 0:
            Fo = 0.0
            if nl:
                for s in range(S):
                    Fo += Teff[s] * (un[s, Ns[s] - 1] - w) / hs[s]
                diag[0, oi] = FL
                diag[1, oi] = dT0
                if nrow >= 3:
                    diag[2, oi] = H0
            else:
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


# ----------------------------------------------------------------------------
# 幾何学的な非線形(張力の揺れ・縦振動・ファントム倍音)
# ----------------------------------------------------------------------------
NONLINEAR_DOC = """
方式: (c) 両方 = Kirchhoff–Carrier の一様な張力の揺れ(横に戻す)+ Bank & Sujbert の縦のモード(駒の力に足す)。

理由:
  - ファントム倍音(横の倍音の和・差の周波数 f_m ± f_n)は、横の振れの2乗 u_x² が縦振動を駆動し、
    その縦の力が駒に伝わって生まれる(Conklin 1999、Bank & Sujbert 2005)。一様な張力(Kirchhoff–Carrier)
    だけだと、u_x² を弦全体で平均するので倍音どうしの積が直交性で消え、駒の力には直流と 2 f_n しか残らない
    (Bank & Sujbert 2005 の付録)。和・差の成分には縦のモードの慣性が要る → (b) が本体。
  - ピッチグライド(強く弾いた直後の上ずり)は、横の波が感じる張力の増えなので、横の式に戻す (a) が要る。
    縦の速さは横の約 15 倍なので、横から見た張力は弦全体でほぼ一様 → Kirchhoff–Carrier の近似で足りる。
  - 縦 → 横の戻り(ξ_x u_x の項)は Bank & Sujbert が「影響は小さい」とした一方向の近似どおり落とす。
    一様な部分(∫ξ_x dx = 0 なので平均すると消える)は (a) がすでに持っている。

式(x' = x/L、u [m]、γ² = T0/(m_s L)):
  横:  u_tt = (γ² + β ∫₀¹ u_x'² dx') u_x'x' − κ² u_x'x'x'x' − 損失、 β = EA / (2 m_s L³)
       (ΔT = EA/(2L²) ∫u_x'² が一様な張力の増え。駒を引く力も (T0 + ΔT) u_x)
  縦:  ξ = Σ_k ξ_k sin(kπx')、z_k = EA (kπ/L) ξ_k [N] とおくと
       z̈_k + 2σ_k ż_k + ω_k² z_k = ω_k² z_k^s,  z_k^s = −(EA/L²) ∫₀¹ u_x'² cos(kπx') dx'
       ω_k = kπ √(EA/(m_s L))(巻線弦も芯線の EA。f_L1/f0 = √(EA/T0) ≈ 12〜17)
  駒の位置の張力の揺れ(Bank 2010 の「一様な張力 + 動的な応答」の形。K より上のモードは準静的):
       F_L = ΔT + Σ_{k≤K} (−1)^k (z_k − z_k^s)
  響板へは F_long = g · H_l(F_L) を横の力に足す(Bank & Sujbert: 縦の力は響板への入り方が違うので
  簡単なハイパス H_l を通して足す)。g = long_gain、H_l は long_hp [Hz] の2次のハイパス。

離散化と安定性:
  横の項は δtt u = … + β b δxx u^n、b = ⟨D u^n, D (u^{n+1} + u^{n−1})/2⟩(D = 前進差分)。
  b は u^{n+1} について線形なので、階数1の陰解法(Sherman–Morrison と同じ形)で O(N) で閉じて解ける。
  このとき離散エネルギー H = H_線形 + β/4 ⟨D u^n, D u^{n+1}⟩² が厳密に保存(損失があれば減る)し、
  H_線形 ≥ 0 は今の安定条件のままなので、振幅によらず発散しない(格子は今のまま、安定条件ぎりぎりでよい)。
  ハンマー・物体との接触も、b の変化を弦の柔らかさに入れて同時に解く(1本の弦に同時に触れている物体が
  1つなら厳密)。駒の結合はもとから陽的で、これは変えていない。
  縦のモードは横から一方向に駆動される減衰のある2次の共振器(z の更新は無条件に安定)で、
  その力は出力に足すだけ(駒・横には戻さない)なので、全体の安定性に影響しない。

  ただし張力の揺れを入れると、ナイキストのすぐ下のモードがパラメトリックに励振されてカオス的になる
  (発散はしないが丸めのずれが育つ)ので、格子のいちばん高いモードを 0.85 × ナイキスト以下にする(_nl_top)。

切り替え(nonlinear_config): "long" = 縦振動だけ(横の弦はオフとビット単位で同じ → ピッチグライドなし)、
  "tension" = 張力の揺れだけ(ピッチグライド。駒の力には一様な張力の 2 f_n だけ)、True / "both" = 両方。

音程: 線形の部分の補正(±1 セント)はそのまま。張力の揺れは振幅とともに消えるので、減衰したあとの音程は
  オフと同じ。強く弾いた直後だけ上ずる(これが物理のピッチグライド)。
"""


@dataclass
class Nonlinear:
    """幾何学的な非線形の設定(render_note(nonlinear=Nonlinear(...)))。くわしくは NONLINEAR_DOC。

    tension      : 一様な張力の揺れ(Kirchhoff–Carrier)を横の式に入れる(ピッチグライド)
    longitudinal : 縦のモードを解いて駒の力に足す(ファントム倍音・縦の共振)
    long_gain    : 縦の力を響板に入れる重み(Bank & Sujbert は横の力と同じ重みで足し、ハイパスで形を変える)
    long_hp      : 縦の力のハイパス [Hz](2次)。駒を縦に押す力は低い周波数で響板をほとんど鳴らさない
    long_f_max   : 解く縦のモードの上限 [Hz](これより上は準静的として一様な張力に含まれる)
    long_k_max   : 解く縦のモードの数の上限
    long_T60     : 縦のモードの T60 [s](1 kHz での値。f^−1/2 で短くなる)
    """

    tension: bool = True
    longitudinal: bool = True
    long_gain: float = 1.0
    long_hp: float = 250.0
    long_f_max: float = 10000.0
    long_k_max: int = 16
    long_T60: float = 0.4
    long_fade: tuple | None = None  # (f_全量, f_ゼロ) [Hz]: f0 がこの間で縦の重みを 1 → 0 に(対数で cos)。None なら全音域で同じ。
    #                                 ((f, 倍率), ...) の点の列なら f の対数で直線につなぐ(long_fade_weight)
    grid_top: float = 0.85  # 格子のいちばん高いモード / ナイキストの上限(_nl_top)
    energy: bool = False   # 診断用: 1本目の弦の離散エネルギーも書き出す(遅くなる)


# "soft"(tension + 弱めた long)の縦の重み。long_gain = 1 では縦の力が 2.5〜6 kHz を +13〜25 dB 足して
# (balance.py の report.md)、聴いた感想でも「強すぎる」だったので、聴き比べの 3 段(0.1 / 0.2 / 0.35)から
# いちばん弱い 0.1 を選んだ(2026-11-27。「tension は欲しい、long は 0.1」)
LONG_GAIN_SOFT = 0.1
# "soft" の縦の重みを音域で弱める: A3(220 Hz)以下は全量、A4(440 Hz)から上はなし(縦振動を解かない)。
# 中高音では縦のモード(f_L1 ≈ 13 f0 で 6〜9 kHz)の鳴りが、ピッチのブレたノイズに聞こえた(2026-11-27、
# C5・E5 の聴き比べ long_c5_lab.py で「縦振動なしで消える、10 倍で明らかに大きくなる」)。
# ファントム倍音が効くのは低音〜中低音なので、そこは残す
LONG_FADE_SOFT = (220.0, 440.0)

# "physical": 縦の重みを物理どおり(1)にし、音域の弱め方は "soft" と同じ(A3 まで全量、A4 から上はなし)。
# 2026-12-02、低音を UAD Ravel(手元の音源)と比べると、倍音から外れた縦振動の山(A1 で 819・1233・1592 Hz など、基音の
# 15〜17 倍の帯域)が基音と同じくらい強く鳴っていて、それが低音のクリアさ(「抜け」)だった。physpiano は "soft"(0.1)で
# 13 dB ほど少なく、響板 v4 の低音のローパスがさらに消していた。重み 0.1・1.0・2.5 を聴き比べて 1.0 を選んだ
# (2.5 は「音によって倍音が制御できていない」)。"soft" の 2026-11-27 の「強すぎる」は、高域を持ち上げる響板 v3 のとき
LONG_GAIN_PHYSICAL = 1.0

# "physical2"(2026-12-03 の候補): 縦の重みは物理どおりのまま、音域の弱め方を録音に合わせた点の列にする。
# hybrid_lab.py で単音を倍音と「倍音の外」に分けて録音(Salamander・Ravel)と比べると、2〜6 kHz の倍音の外のエネルギーが
# A2 で 7 dB、A3・C4 で 20 dB 以上多かった(縦振動を外すと C4 は録音と同じ)。聴いても A3 で「シャラシャラしたノイズが上で鳴る」。
# 録音に合う倍率: A1 で 1(録音のほうが多いくらい)、C2〜A2 で 0.3〜0.45、A3 で 0.08 以下、C4 で 0.04 以下
# (Bank & Lehtonen 2010 の聴感実験でも、縦振動の差は A3 より上でごくわずか)
LONG_FADE_PHYS2 = ((55.0, 1.0), (70.0, 0.4), (110.0, 0.4), (220.0, 0.07), (262.0, 0.04), (440.0, 0.0))
# "physical3"(2026-12-04 から既定): Steinway B(Iowa)を半音ずつ比べると、A♯2〜G♯3 で倍音の外(2〜6 kHz)が physical2 より
# 約 4 dB 少なかったので、その範囲を 0.6 倍に。A1〜E2 はそのまま(Iowa のほうが多いくらい。聴いても「今くらいでいい」)
LONG_FADE_PHYS3 = ((55.0, 1.0), (70.0, 0.4), (110.0, 0.4), (117.0, 0.22), (208.0, 0.06), (220.0, 0.04), (262.0, 0.025),
                   (440.0, 0.0))

# 既定の非線形(render_note・render_performance の nonlinear="default" がこれになる)。
# False にすると以前(2026-11-27 まで)の既定と同じオフ。"soft" は 2026-11-27〜12-02、"physical" は 12-02〜12-04 の既定
NONLINEAR = _defaults.NONLINEAR   # 既定の値は defaults.py に書く。実行中に変えて試すときはこの名前に書く


def nonlinear_config(x):
    """render_note(nonlinear=x) の x → Nonlinear か None(オフ)。
    False / None / "off" … オフ(以前とビット単位で同じ)
    True / "both"        … 両方(張力の揺れ + 縦振動)
    "default"            … NONLINEAR(今の既定。defaults.py の NONLINEAR = "physical3")
    "soft"               … 両方、縦の重みを LONG_GAIN_SOFT(0.1)に弱め、LONG_FADE_SOFT で中高音(A4 から上)は縦なし
    "physical"           … 両方、縦の重みは物理どおり(LONG_GAIN_PHYSICAL)、音域の弱め方は "soft" と同じ
    "physical2"          … "physical" の音域の弱め方を録音に合わせた点の列 LONG_FADE_PHYS2 に(2026-12-03 の候補)
    "physical3"          … LONG_FADE_PHYS3(A♯2〜G♯3 を physical2 の 0.6 倍。既定。2026-12-04)
    "long"               … 縦振動だけ(Bank & Sujbert。横の弦はオフとビット単位で同じ → ピッチグライドなし)
    "tension"            … 張力の揺れだけ(Kirchhoff–Carrier。ピッチグライドと 2 f_n、ファントム倍音はほぼなし)
    Nonlinear(...)       … そのまま"""
    if isinstance(x, str) and x == "default":
        if isinstance(NONLINEAR, str) and NONLINEAR == "default":
            raise ValueError('strings.NONLINEAR に "default" は入れられない')
        return nonlinear_config(NONLINEAR)
    if x is None or x is False or (isinstance(x, str) and x == "off"):
        return None
    if x is True or x == "both":
        return Nonlinear()
    if x == "soft":
        return Nonlinear(long_gain=LONG_GAIN_SOFT, long_fade=LONG_FADE_SOFT)
    if x == "physical":
        return Nonlinear(long_gain=LONG_GAIN_PHYSICAL, long_fade=LONG_FADE_SOFT)
    if x == "physical2":
        return Nonlinear(long_gain=LONG_GAIN_PHYSICAL, long_fade=LONG_FADE_PHYS2)
    if x == "physical3":
        return Nonlinear(long_gain=LONG_GAIN_PHYSICAL, long_fade=LONG_FADE_PHYS3)
    if x in ("long", "longitudinal"):
        return Nonlinear(tension=False)
    if x == "tension":
        return Nonlinear(longitudinal=False)
    if isinstance(x, Nonlinear):
        return x   # 両方 False でも診断(energy)に使える
    raise ValueError(f"nonlinear: {x!r}(False / True / 'both' / 'long' / 'tension' / Nonlinear(...))")


def long_fade_weight(f0, fade):
    """long_fade = (f_全量, f_ゼロ) のときの縦の重みの倍率(f0 の対数で cos のなめらかな 1 → 0)。
    long_fade = ((f, 倍率), ...) の点の列なら、f の対数で直線につなぐ(両端より外は端の値)。"""
    if fade is None:
        return 1.0
    if isinstance(fade[0], (tuple, list)):
        fs_, gs = zip(*fade)
        return float(np.interp(math.log(f0), np.log(fs_), gs))
    a, b = fade
    if f0 <= a:
        return 1.0
    if f0 >= b:
        return 0.0
    t = math.log(f0 / a) / math.log(b / a)
    return 0.5 * (1.0 + math.cos(math.pi * t))


def _with_long_fade(cfg, f0):
    """long_fade を、この音の long_gain に畳み込む。重みが 0 なら縦振動を解かない(速くなる)。"""
    if cfg is None or not cfg.longitudinal or cfg.long_fade is None:
        return cfg
    w = long_fade_weight(f0, cfg.long_fade)
    if w <= 0.0:
        return replace(cfg, longitudinal=False, long_fade=None)
    return replace(cfg, long_gain=cfg.long_gain * w, long_fade=None)


def _nl_top(cfg):
    """張力の揺れを入れるときの格子の上限(いちばん高いモード / ナイキスト)。

    張力 b(t) が低い周波数 f_m で揺れると、離散時間ではナイキストのすぐ下(fs/2 − f_m/2)のモードが
    パラメトリックに励振される(ωk ≈ π のモードは、2ωk ≡ 2π − 2δ なので低い周波数の揺れと共鳴する)。
    エネルギーは保存するので発散はしないが、丸めのずれが指数的に育って音がカオス的になる
    (安定条件ぎりぎりの格子で、高めにデチューンした弦ほど上のモードがナイキストに近く、起きやすかった)。
    いちばん高いモードを 0.85 × ナイキスト以下にすると、共鳴に要る揺れが 6 kHz 以上になって消える。
    N が数 % 減るだけ(G2: 158 → 152)で、音程は γ の補正でそのまま合う。"""
    if cfg is None or not cfg.tension:
        return None
    return cfg.grid_top


def _long_path(FL, fc, fs):
    from scipy.signal import butter, sosfilt
    if fc <= 0:
        return FL - FL[0]
    return sosfilt(butter(2, fc, "highpass", fs=fs, output="sos"), FL)


def _nl_setup(nonlinear, p, schemes, k, os, fs, Nmax, nsteps):
    """_simulate の非線形の引数を作る。オフのときは型だけそろえた空の配列(nl=False なら読まれない)。"""
    from params import string_phys
    S = len(schemes)
    if not nonlinear:
        z1 = np.zeros(1)
        args = (False, z1, np.zeros(1, dtype=np.int64), np.zeros((1, 1, 1)), np.zeros((1, 1)),
                np.zeros((1, 1)), z1, z1, np.zeros((2, 1)))
        return dict(on=False, args=args)
    cfg = nonlinear
    ph = string_phys(p.f0)
    L, EA, m_s = ph.L, ph.EA, p.m_s
    beta = np.full(S, EA / (2 * m_s * L**3) if cfg.tension else 0.0)
    gL = math.sqrt(EA / (m_s * L))                       # 縦の γ_L(正規化座標)
    fL = [kk * gL / 2 for kk in range(1, 200)]
    f_max = min(cfg.long_f_max, 0.45 * fs * os)
    K = 0
    if cfg.longitudinal:
        K = min(sum(1 for f in fL if f < f_max), int(cfg.long_k_max))
    Km = max(K, 1)
    nk = np.full(S, K, dtype=np.int64)
    cos_t = np.zeros((S, Km, Nmax + 1))
    c1 = np.zeros((S, Km))
    c2 = np.zeros((S, Km))
    for s, sc in enumerate(schemes):
        x = (np.arange(sc.N) + 0.5) * sc.h
        for kk in range(K):
            cos_t[s, kk, :sc.N] = np.cos((kk + 1) * math.pi * x)
            w = 2 * math.pi * fL[kk]
            T60 = float(np.clip(cfg.long_T60 * (1000.0 / fL[kk]) ** 0.5, 0.03, 2.0))
            r = math.exp(-3 * math.log(10) / T60 * k)
            c1[s, kk] = 2 * r * math.cos(w * k)
            c2[s, kk] = r * r
    zs = np.full(S, -EA / L**2)
    kc = np.full(S, EA / (2 * L**2))
    diag = np.zeros((3 if cfg.energy else 2, nsteps // os + 1))
    return dict(on=True, cfg=cfg, phys=ph, f_long=fL[:K], diag=diag,
                args=(True, beta, nk, cos_t, c1, c2, zs, kc, diag))


def render_note(f0, velocity=2.0, duration=3.0, hold=None, preps=(), fs=FS,
                params: NoteParams | None = None, return_info=False,
                detune_cents=None, bridge: Bridge | None = None, hammer_spread=0.01,
                hammer_beta=None, una_corda=0.0, nonlinear="default"):
    """1音を合成して、弦が駒に加える力 [N](全弦の合計)を返す(body.to_audio に渡す)。

    f0       : 音高 [Hz](微分音なら好きな値)
    velocity : ハンマーの速さ [m/s](0.5 = pp、2 = mf、5 = ff くらい)
    duration : 書き出す長さ [s]
    hold     : 鍵盤を離す時刻 [s](None なら鳴らしっぱなし)
    preps    : Prep のリスト(Prep.strings が None なら全弦に1つずつ、番号の tuple ならその弦にだけ)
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
    nonlinear : 幾何学的な非線形(張力の揺れ・縦振動・ファントム倍音)。"default"(既定)なら NONLINEAR
                (= "soft")。False なら以前とビット単位で同じ。True / "both" で両方、"soft" で両方(縦の重み LONG_GAIN_SOFT)、"long" で縦振動だけ(ピッチグライドなし)、
                "tension" で張力の揺れだけ、Nonlinear(...) で細かく(nonlinear_config、NONLINEAR_DOC)。
                return_info=True のときは (out, p, sc, hf, nl) を返し、nl は縦の力などの dict

    ハンマー・物体・ゴムの位置は、隣り合う2つの格子点に線形補間で配る(格子が粗い高音でも
    打弦位置が連続的に変わる)。

    ハンマーは弦ごとに1つずつ(質量 M_H・硬さ K_H はそれぞれ「弦1本あたり」の値として使う)。
    return_info=True なら (out, p, sc, hf)。sc は1本目の弦の Scheme、hf はハンマー1つあたりの
    平均の力 [N]。
    """
    p = params or NoteParams(f0)
    # 各弦のずれ(ユニゾンの並び × NoteParams.detune、調律の狂い NoteParams.mistune。string_cents)
    cents = list(detune_cents) if detune_cents is not None else string_cents(p)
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
    # 駒から見た響板のモード(NoteParams.board_modal = α。0 なら以前とビット単位で同じ)。
    # 版 2 の端の減衰層(loss2)は版 5 の駒(br)のまま決める
    alpha = float(getattr(p, "board_modal", 0.0) or 0.0)
    bm = bridge_modes(p, br, alpha) if alpha > 0 else None
    pi = internal_params(p)  # 弦の内部損失(余韻)

    # 全弦で共通の時間刻み(os は一番細かいものに合わせる)
    # 複弦の弦ごとの硬さ B のばらつき(NoteParams.b_spread。版 5)。同じ鍵の 2〜3 本でも B はわずかに違い、倍音 n のずれは
    # n³ で効くので、倍音によってうなりが打ち消し合ったり強め合ったりする(実物は「ほとんど揺れない倍音」と「大きく揺れる
    # 倍音」が入り混じる。すべての弦を同じ B にすると、どの倍音も同じようにうなって「弦の音そのまま」に聞こえた)
    pis = [pi] * len(cents)
    bs = float(getattr(p, "b_spread", 0.0) or 0.0)
    if bs > 0 and len(cents) > 1:
        rng_b = np.random.default_rng([int(round(1200 * math.log2(p.f0 / 440.0))) + 100000, 7])
        u = rng_b.standard_normal(len(cents))
        u -= u.mean()
        pis = [replace(pi, B=pi.B * (1.0 + bs * float(v))) for v in u]
    os = max(tune_scheme(replace(q, f0=p.f0 * 2 ** (c / 1200))).os for q, c in zip(pis, cents))
    nl_cfg = _with_long_fade(nonlinear_config(nonlinear), p.f0)
    top = _nl_top(nl_cfg)
    schemes = [_tune_at(q, fs, os, p.f0 * 2 ** (c / 1200), top, disp_ref=DISP_REF_HZ) for q, c in zip(pis, cents)]
    if SAME_GRID:
        # 同じ鍵の弦の格子の点の数をそろえる(いちばん少ない N に。どの弦も安定条件を満たす)
        for _ in range(3):
            Nc = min(sc.N for sc in schemes)
            if all(sc.N == Nc for sc in schemes):
                break
            schemes = [_tune_at(q, fs, os, p.f0 * 2 ** (c / 1200), top, N_fixed=Nc, disp_ref=DISP_REF_HZ)
                       for q, c in zip(pis, cents)]
    k = schemes[0].k
    nsteps = int(duration * fs) * os
    rel_step = nsteps + 1 if hold is None else int(hold * fs) * os

    # 駒の結合の安定性(陽的な結合): k² Σ(T/h)/M_b が十分小さいこと(モードがあれば 1/M_b + Σ 1/m)
    stiff = sum(p.m_s * sc.gamma**2 / sc.h for sc in schemes)
    inv_m = 1.0 / br.M if bm is None else 1.0 / bm.base.M + float(np.sum(1.0 / bm.m))
    if k * k * stiff * inv_m > 0.5:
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
            if q.strings is not None and (s + 1) not in q.strings:
                continue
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
    nlp = _nl_setup(nl_cfg, p, schemes, k, os, fs, Nmax, nsteps)
    out, hf = _simulate(S, np.array([sc.N for sc in schemes], dtype=np.int64), nsteps, k,
                        f64([sc.h for sc in schemes]), f64([sc.gamma**2 for sc in schemes]),
                        f64([sc.kappa**2 for sc in schemes]), f64(s0s),
                        f64(s1s), f64(s0rels), rel_step, p.m_s,
                        ga, gb, c_str, c_idx, c_w, c_m, c_K, c_a, c_gap, c_R, c_one, c_beta, c_y, c_y1, len(hammers),
                        *((br.M, br.K, br.R) if bm is None else (bm.base.M, bm.base.K, bm.base.R)),
                        *((np.zeros(0),) * 3 if bm is None else (bm.m, bm.k, bm.c)),
                        os, len(others) > 0, *nlp["args"])
    n_out = int(duration * fs)
    out = out[:n_out]
    if nlp["on"]:
        nlc = nlp["cfg"]
        FL = nlp["diag"][0, :n_out]
        F_long = nlc.long_gain * _long_path(FL, nlc.long_hp, fs) if nlc.longitudinal else np.zeros(n_out)
        F_trans = out
        out = out + F_long
        if return_info:
            info = dict(F_long=F_long, F_trans=F_trans, F_L=FL, dT=nlp["diag"][1, :n_out], f_long=nlp["f_long"],
                        phys=nlp["phys"], energy=nlp["diag"][2, :n_out] if nlp["diag"].shape[0] > 2 else None)
            return out, p, schemes[0], hf[:n_out], info
    if return_info:
        return out, p, schemes[0], hf[:n_out]
    return out
