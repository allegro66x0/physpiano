"""音ごとのパラメータ(担当: 励振・音域パラメータ)。

ハンマー(質量・フェルト)、打弦位置、インハーモニシティ、減衰、弦の質量を
f0 の連続関数として決める。微分音でも同じ式が使えるよう、鍵盤番号ではなく f0 で書く。
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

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
# 音域カーブ: 実際のグランドピアノの値を代表音で置き、log f0 – log 値 の
# 単調3次補間(PCHIP)でつなぐ。f0 の滑らかな関数なので微分音でもそのまま使える。
# 範囲外は端の値で止める。
#
# 根拠にした文献(値は文献の代表値を丸めたもの):
#   Conklin, "Design and tone in the mechanoacoustic piano" I–III, JASA 1996
#       … 弦長・線密度・張力(→ 特性インピーダンス)、ハンマー質量、打弦位置
#   Askenfelt & Jansson, "From touch to string vibrations" II, JASA 1990/1991
#       … 接触時間(低音 ~4 ms → 中音 ~2 ms → 高音 <1 ms)、ハンマー速度 ~1–5 m/s
#   Chaigne & Askenfelt, JASA 1994 … C2/C4/C7 の K, p, M_H(FDTD のパラメータ)
#   Hall & Askenfelt 1988, Stulov 1995, Giordano & Winans 2000
#       … フェルトの指数 p ≈ 2.2(低音)〜 3.5(高音)、高音ほど硬い
#   Fletcher 1964, Bank 2000(博士論文) … インハーモニシティ B と倍音ごとの T60
# ----------------------------------------------------------------------------
_F_ANCH = np.array([27.5, 55.0, 110.0, 261.63, 523.25, 1046.5, 2093.0, 4186.0])
_LOGF = np.log(_F_ANCH)


def _curve(values):
    from scipy.interpolate import PchipInterpolator
    ip = PchipInterpolator(_LOGF, np.log(np.asarray(values, dtype=float)), extrapolate=False)

    def f(f0):
        x = float(np.clip(math.log(f0), _LOGF[0], _LOGF[-1]))
        return float(math.exp(ip(x)))
    return f


#                      A0     A1     A2     C4      C5      C6      C7      C8
# 弦1本の特性インピーダンス Z = √(Tρ) [kg/s]。巻線の低音弦は重く、中高音はほぼ一定
_Z = _curve([14.0, 7.0, 3.6, 2.2, 2.0, 1.9, 1.8, 1.6])
# ハンマーの「弦1本あたり」の質量 [kg](ハンマー全体の質量 / 打つ弦の本数)
# 全体: 低音 ~11 g → 中音 ~8.5 g → 高音 ~5 g。低音は1〜2本、中音から上は3本
_MH = _curve([11.0e-3, 5.5e-3, 3.6e-3, 2.9e-3, 2.5e-3, 2.0e-3, 1.7e-3, 1.4e-3])
# フェルトの非線形指数 p(高音ほど大きい = 強く叩いたときの硬化が強い)
_ALPHA = _curve([2.3, 2.4, 2.6, 3.0, 3.1, 3.2, 3.3, 3.5])
# フェルトを 1 mm 押し込んだときの力 [N](K はここから決める)。高音ほど硬い
# 最低音域(1本打ち)は弦が重く(Z ≈ 14)ハンマーがすぐ跳ね返されるので、大きく柔らかいフェルトにする
_F1MM = _curve([5.0, 25.0, 35.0, 50.0, 70.0, 110.0, 200.0, 400.0])
# 打弦位置(弦長比)。中低音 ~1/8、高音へ行くほど弦端寄り
_XH = _curve([0.122, 0.122, 0.12, 0.115, 0.10, 0.08, 0.07, 0.06])
# インハーモニシティ B(巻線の低音域で最小、高音域で急増)
_B = _curve([2.5e-4, 1.3e-4, 1.0e-4, 3.5e-4, 9.0e-4, 2.2e-3, 5.5e-3, 1.3e-2])
# 基音の T60 [s](一段目と二段目をならした値)
_T60L = _curve([28.0, 24.0, 18.0, 12.0, 7.0, 4.0, 2.2, 1.0])
# 高い倍音(f_high)の T60 [s]。中音域でも数 kHz の倍音が 2 s 前後は残る
_T60H = _curve([1.6, 1.7, 1.8, 2.0, 1.6, 1.1, 0.6, 0.3])


def n_strings_for(f0):
    """1音あたりの弦の本数の目安(低音 1、中低音 2、それより上 3)。strings.py 用のヒント。"""
    return 1 if f0 < 40.0 else (2 if f0 < 90.0 else 3)


@dataclass
class NoteParams:
    f0: float
    B: float = None  # type: ignore[assignment]          # インハーモニシティ
    T60_low: float = None  # type: ignore[assignment]    # 基音付近の残響時間 [s]
    T60_high: float = None  # type: ignore[assignment]   # f_high での残響時間 [s]
    f_high: float = None  # type: ignore[assignment]     # T60_high を測る周波数 [Hz]
    m_s: float = None  # type: ignore[assignment]        # 弦(1本)の質量 [kg]
    M_H: float = None  # type: ignore[assignment]        # ハンマーの質量(弦1本あたり) [kg]
    K_H: float = None  # type: ignore[assignment]        # フェルトの硬さ [N/m^alpha]
    alpha_H: float = None  # type: ignore[assignment]    # フェルトの非線形指数
    x_hammer: float = None  # type: ignore[assignment]   # 打弦位置(弦長比)
    x_out: float = 0.93      # 振動を拾う位置(駒の近く)
    T60_release: float = 0.25  # ダンパーが降りたあとの残響
    n_strings: int = None  # type: ignore[assignment]   # 1音の弦の本数の目安(ヒント)
    # 整音(ボイシング)のつまみ。範囲 -1.5〜+1.5、既定 0(文献どおりのフェルト)。
    #   + : フェルトを硬く(+1 で中高音 ×10)、高い倍音を長く → 明るくキラッとした音
    #   - : フェルトを柔らかく(-1 で ×1/10)、高い倍音を短く → くぐもった柔らかい音
    # 調律師がフェルトを針で刺して柔らかくしたり、硬化剤で硬くしたりするのと同じ操作。中高音ほど強く効く。
    voicing: float = 0.0
    # ---- 音色の候補のつまみ(聴き比べ用。tone_lab.py)。既定値なら出力はビット単位で以前と同じ ----
    # どれも「音域カーブから決める値」にかける倍率で、その値を直接渡したとき(B= など)は効かない
    # (dataclasses.replace で作り直しても二重にかからないように)。
    # sustain     : 余韻の長さ。基音の T60(T60_low)と高い倍音の T60(T60_high)にかける倍率。
    #               1.6 で余韻が 1.6 倍に伸び、0.6 で短く乾いた音になる
    sustain: float = 1.0
    # detune      : ユニゾン(複弦)のずれ幅にかける倍率(strings.unison_layout の d)。0 で完全にそろい
    #               うなりと二段減衰の「二段目」が消える。大きいとうなりが速く深くなる(ホンキートンク寄り)
    detune: float = 1.0
    # prompt      : 二段減衰の初期の速さ(None なら strings.PROMPT = 0.6)。複弦が同位相で駒を押す間の
    #               T60 = prompt × T60_low。小さいほど最初が速く減って、そのあと余韻(AFTER × T60_low)が残る。
    #               0 < prompt < strings.AFTER(= 1.5)。単弦(最低音域)には効かない
    prompt: float = None  # type: ignore[assignment]
    # strike      : 打弦位置(x_hammer)にかける倍率。小さいほど弦の端寄りを打つ(高い倍音が増えて硬い音)、
    #               大きいほど中央寄り(その位置に節がある倍音が抜けて丸い音。1/8 付近の第8倍音の抜けが動く)
    strike: float = 1.0
    # inharm      : インハーモニシティ B にかける倍率(弦の硬さ)。大きいほど高い倍音が上にずれて
    #               金属的・ベル的になる。基音の音程は tune_scheme が合わせ直すので変わらない
    inharm: float = 1.0
    # hammer_mass : ハンマーの質量(M_H)にかける倍率。重いと接触が長く、弦に渡すエネルギーが増える
    #               (同じ速さで音が大きく、接触が長い分だけ高い倍音は丸くなる)
    hammer_mass: float = 1.0

    def __post_init__(self):
        f0 = self.f0
        if self.B is None:
            self.B = _B(f0) * self.inharm
        if self.T60_low is None:
            self.T60_low = _T60L(f0) * self.sustain
        if self.f_high is None:
            self.f_high = max(3000.0, 2.5 * f0)
        # 整音の効き方: 低音ほど控えめ(A1 で 0.3 倍)、C4 以上で全量
        vw = float(np.clip(np.interp(math.log(f0), [math.log(55.0), math.log(261.63)], [0.3, 1.0]), 0.3, 1.0))
        v = float(np.clip(self.voicing, -1.5, 1.5)) * vw
        if self.T60_high is None:
            # 高い倍音の伸び: +1 で 1.6 倍(上限も基音の 0.5 → 0.8 倍)、-1 で 0.5 倍
            scale = (1 + 0.6 * v) if v >= 0 else 2.0 ** v
            cap = (0.5 + 0.3 * v) if v >= 0 else 0.5
            self.T60_high = min(_T60H(f0) * scale * self.sustain, cap * self.T60_low)
        if self.m_s is None:
            # Z = ρc、c = 2 L f0 より 弦の質量 m_s = ρL = Z / (2 f0)
            self.m_s = _Z(f0) / (2.0 * f0)
        if self.M_H is None:
            self.M_H = _MH(f0) * self.hammer_mass
        if self.alpha_H is None:
            self.alpha_H = _ALPHA(f0)
        if self.K_H is None:
            # 整音: voicing=+1 で中高音のフェルト ×10、-1 で ×1/10(低音は控えめ)
            self.K_H = _F1MM(f0) * 10 ** v / (1e-3) ** self.alpha_H
        if self.x_hammer is None:
            self.x_hammer = _XH(f0) * self.strike
        if self.n_strings is None:
            self.n_strings = n_strings_for(f0)


# ----------------------------------------------------------------------------
# 弦の物性(幾何学的な非線形 = 張力の揺れ・縦振動 に使う。strings.render_note(nonlinear=...))
#
# 既存の曲線(_Z など)から張力 T0 = Z·c = 2 Z L f0 が決まるので、足すのは「長さ」と「芯線の太さ」だけ。
#   Conklin 1996 III … 弦長(コンサートグランド: A0 ~2.0 m、C4 ~0.64 m、C8 ~5 cm)、芯線の径
#   Bank & Sujbert 2005 … 縦の固有振動数 f_L1 = (1/2L)√(EA/μ)。巻線弦は巻線が質量だけ増やして
#                         硬さはほぼ芯線だけなので、横との比は f_L1/f0 = √(EA_芯/T0)(≈ 12〜17)
# ヤング率はピアノ線(鋼)の E = 2.0e11 Pa。
# ----------------------------------------------------------------------------
E_STEEL = 2.0e11  # [Pa]
#                      A0     A1     A2     C4      C5      C6      C7      C8
# 振動する部分の弦長 [m]
_LEN = _curve([2.00, 1.65, 1.20, 0.64, 0.37, 0.19, 0.098, 0.052])
# 芯線の径 [mm](巻線弦は芯線。中高音は裸のピアノ線の径そのもの)
_DCORE = _curve([1.60, 1.45, 1.20, 1.00, 0.95, 0.90, 0.85, 0.80])


@dataclass
class StringPhys:
    """弦の物性(f0 の連続関数)。L [m]、EA [N](芯線)、T0 [N](既存の Z と L から)。"""

    L: float
    EA: float
    T0: float

    @property
    def long_ratio(self):
        """縦の第1モードの周波数 / 横の基音 = √(EA/T0)。"""
        return math.sqrt(self.EA / self.T0)


def string_phys(f0) -> StringPhys:
    L = _LEN(f0)
    d = _DCORE(f0) * 1e-3
    EA = E_STEEL * math.pi * d * d / 4
    T0 = 2.0 * _Z(f0) * L * f0
    return StringPhys(L=L, EA=EA, T0=T0)
