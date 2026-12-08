"""音ごとのパラメータ(担当: 励振・音域パラメータ)。

ハンマー(質量・フェルト)、打弦位置、インハーモニシティ、減衰、弦の質量を
f0 の連続関数として決める。微分音でも同じ式が使えるよう、鍵盤番号ではなく f0 で書く。
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

import defaults as _defaults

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
    strings : どの弦に置くか。None = 全弦(既定)。1 から数えた弦の番号の tuple(例 (1, 2))。
              その音の弦の本数(1〜3)より大きい番号は無視する(strings.render_note)
    """

    pos: float
    K: float = 0.0
    R: float = 0.0
    mass: float = 0.0
    Kc: float = 0.0
    Rc: float = 0.0
    gap: float = 0.0
    alpha: float = 1.0
    strings: tuple | None = None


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


def _curve(values, freqs=None):
    """代表音の値を log f0 – log 値 の PCHIP でつなぐ。freqs を省くと _F_ANCH(A0 A1 A2 C4 C5 C6 C7 C8)。"""
    from scipy.interpolate import PchipInterpolator
    lf = _LOGF if freqs is None else np.log(np.asarray(freqs, dtype=float))
    ip = PchipInterpolator(lf, np.log(np.asarray(values, dtype=float)), extrapolate=False)
    lo, hi = float(lf[0]), float(lf[-1])

    def f(f0):
        x = float(np.clip(math.log(f0), lo, hi))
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


# ----------------------------------------------------------------------------
# 音色の版(低音の「弦の音そのまま・三味線のベンベン」感の見直し。あとで聴き比べて採用を決める)
# 4 つの直しを別々に入れ替えられる:
#   loss2   : 弦の減衰。strings.py の「駒のコンダクタンスの周波数特性」(END_FC)を足して、低音の
#             中くらいの倍音(150 Hz〜1.5 kHz)が基音より長く残らないようにする(f0 と f_high の T60 は同じ)
#   hammer2 : ハンマー。質量を「ハンマー全体 / 打つ弦の本数」で決める(以前は弦1本あたりの曲線で、
#             2本 → 3本に変わる 90 Hz でハンマー全体が 1.5 倍に跳んでいた)。A1〜A2 のフェルトを硬めに
#             (Chaigne & Askenfelt 1994 の C2 ≈ 50 N/mm に近づける)、非線形指数を少し大きく、
#             打弦位置を 1/8.2 → 1/8.6 へ(8 番目の倍音だけが深く消えないように)
#   beta_H  : フェルトのヒステリシス β [s](Stulov 1995 の近似 F = K[c^α + β d(c^α)/dt])。0 なら完全弾性
#   strike_spread : 複弦を打つ時刻のずれ [s](1本目から最後の弦まで。0 なら同時)
# TONE_VERSION はその組み合わせの名前(TONE_PRESETS)。NoteParams(tone=) で音ごとにも選べ、
# NoteParams(loss2=…, hammer2=…, beta_H=…, strike_spread=…) で1つずつ上書きできる。
#   1 : 以前の音(2026-11-27 まで の既定。ビット単位で以前と同じ)
#   2 : 損失 + ハンマー
#   3 : 損失 + ハンマー + 打つ時刻のずれ 0.15 ms(ヒステリシスは G2 のアタックの 2〜5 kHz を減らさず、
#       持続音を暗くするだけだったので入れない。bass_strings.py の report.md)
#   4 : 損失 + 打弦位置だけ(hammer_pos2)+ 打つ時刻のずれ 0.15 ms。版 3 の hammer2 は 1〜6 kHz を
#       +2〜5 dB 上げて腰高にしていた(フェルトを硬く・1本あたりを軽くした分。balance.py の report.md)ので、
#       質量・フェルト・指数は版 1 のまま、8 番目の倍音が消えないようにする打弦位置 1/8.6 だけを残す
#       (2026-11-27 の聴き比べで決めた)
#   5 : 4 + 高音のフェルト(hammer_treble5)+ 音域ごとの二段減衰(two_stage5)。ruler.py で Salamander Grand
#       (Yamaha C5 の録音)と比べて決めた(2026-12-01。docs/ruler.md)
#   6 : 5 + 弦ごとの B のばらつきを 6 % → 1.5 %(中音のシャラシャラを減らす)+ 高音の二段減衰をゆるやかに(two_stage6)
#       + 中音域のフェルトを 0.6 倍にやわらかく(mid_felt。曲にすると中音域が薄かった)
#       + 低音〜中低音の弦の硬さ B を Steinway B(Iowa)に合わせる(inharm_iowa。F2〜A#2 で 1.65 倍)。
#       Iowa(Steinway B)・Ravel・Salamander と聴き比べて決めた(2026-12-04。docs/ruler.md「版 6」)
#   7 : 6 の値のうち、市販の音源(UAD Ravel)を測って決めたものを Iowa・Salamander だけで測り直した値に(remeasure7。
#       docs/ravel_free_audit.md の (a))。変わるのは中高音の弦の硬さの C5 の点(_INHARM7。1.45 → 1.6)と、二段減衰の初期の
#       A#3 の点(_PROMPT7。0.45 → 0.54)だけ。ほかの点(C4・C6 の弦の硬さ、A3 の初期、t60_high5)は測り直しても同じ値だった
#       (既定。2026-12-08)
# hammer_pos2 : 打弦位置だけを版 2 の値(_XH2)にする(hammer2 が True なら hammer2 のほうが効く)
# sym_tune2   : 共鳴弦(sympathetic.build_bank)の倍音の周波数を弾いた弦の格子にそろえる(版 4。
#               版 1〜3 の共鳴弦は基音が f0·√(1+B) と高く、格子の分散も入っていない)
#   版 4 の共鳴弦は loss2 も弾いた弦と同じ形(perform.render_performance が tone の版から選ぶ)
# ----------------------------------------------------------------------------
TONE_VERSION = _defaults.TONE_VERSION   # 既定の値は defaults.py に書く。実行中に変えて試すときはこの名前に書く
TONE_PRESETS = {
    1: dict(loss2=False, hammer2=False, beta_H=0.0, strike_spread=0.0),
    2: dict(loss2=True, hammer2=True, beta_H=0.0, strike_spread=0.0),
    3: dict(loss2=True, hammer2=True, beta_H=0.0, strike_spread=0.15e-3),
    4: dict(loss2=True, hammer2=False, hammer_pos2=True, beta_H=0.0, strike_spread=0.15e-3, sym_tune2=True),
    5: dict(loss2=True, hammer2=False, hammer_pos2=True, beta_H=0.0, strike_spread=0.15e-3, sym_tune2=True,
            hammer_treble5=True, two_stage5=True, inharm5=True, b_spread=0.06, t60_high5=2.0),
    6: dict(loss2=True, hammer2=False, hammer_pos2=True, beta_H=0.0, strike_spread=0.15e-3, sym_tune2=True,
            hammer_treble5=True, two_stage5=True, inharm5=True, b_spread=0.015, t60_high5=2.0, two_stage6=True,
            mid_felt=0.6, inharm_iowa=1.0),
}
TONE_PRESETS[7] = dict(TONE_PRESETS[6], remeasure7=True)
TONE_PRESETS[8] = dict(TONE_PRESETS[7], felt8=True)

# 版 2 のハンマー(hammer2。A0〜C4 を見直し、C5 から上は版 1 と同じ値。C4 はフェルトだけ 50 → 55 N で、
# A2 → C4 で硬さが単調に増えるようにした)
#                          A0      A1      A2      C4      C5      C6      C7      C8
# ハンマー全体の質量 [kg](Conklin 1996: 低音 ~11 g → C4 ~8.7 g)。弦1本あたり = これ / 弦の本数
_MH_TOTAL2 = _curve([11.0e-3, 10.4e-3, 9.7e-3, 8.7e-3, 7.5e-3, 6.0e-3, 5.1e-3, 4.2e-3])
_ALPHA2 = _curve([2.3, 2.5, 2.7, 3.0, 3.1, 3.2, 3.3, 3.5])
_F1MM2 = _curve([5.0, 32.0, 50.0, 55.0, 70.0, 110.0, 200.0, 400.0])
# 打弦位置 1/8.6: 消える倍音(1/x_h の倍数)が 8.6、17.2、25.8 番目と整数から離れる
# (1/8.5 だと 17 番目がちょうど消える。版 1 の 0.122 ≈ 1/8.2 では 8 番目が −18 dB)
_XH2 = _curve([1 / 8.6, 1 / 8.6, 1 / 8.6, 0.115, 0.10, 0.08, 0.07, 0.06])

# 版 5 の直し(2026-12-01。ruler.py で Salamander Grand と比べた。docs/ruler.md「最初の測定」)
#                        A0    A1    A2    C4    C5    C6    C7    C8
# hammer_treble5: C6 より上のハンマーを軽く(実効の質量)・フェルトを硬く。版 4 は高音の pp でハンマーの接触が弦の周期の
#   2〜4 倍に伸びて基音が打ち消され、pp(MIDI 30)→ ff(124)の幅が C7 で 34 dB、C8 で 35 dB あった(録音は 27・19 dB)。
#   フェルトの非線形指数を下げても幅は縮むが、第 2・3 倍音が強くなって超高音がキンキンした(2026-12-01 に試してやめた)。
#   軽く・硬くすると接触が短くなり、倍音の釣り合いは版 4 と同じくらいのまま幅が縮む(C7 23 dB、C8 22 dB)。
#   質量は「弦 1 本あたりの実効の値」で、C7 で版 4 の 0.45 倍、C8 で 0.35 倍(C6 から下は版 4 と同じ)
_MH5 = _curve([11.0e-3, 5.5e-3, 3.6e-3, 2.9e-3, 2.5e-3, 2.0e-3, 0.77e-3, 0.49e-3])
_F1MM5 = _curve([5.0, 25.0, 35.0, 50.0, 70.0, 110.0, 300.0, 4000.0])
# felt8(版 8 の候補。2026-12-08): 中高音〜高音のフェルトの非線形指数 α を下げる。強く弾いたときの明るくなり方が録音より大きい
#   (倍音 n の「ff − pp」から基音の「ff − pp」を引いた値が、A4〜F#5 の 3 kHz より上で録音より 10〜20 dB、C7・C8 の第 2・3 倍音で
#   25〜35 dB 大きい。Iowa・Salamander のどちらでも。board_fix_lab の倍音ごとの値)。α が大きいほど、強く弾いてフェルトがつぶれるほど
#   急に硬くなる。版 5 で α を下げてやめた(上の hammer_treble5)のは、1 mm のつぶれの力(_F1MM)を変えずに下げたので、つぶれが
#   1 mm より小さい高音でフェルトが硬くなってキンキンしたから。版 8 は、mf のときの最大のつぶれ c_ref での力を変えずに α だけを
#   下げる(K' = K · c_ref^(α − α'))。mf の色はほぼそのままで、pp は明るく、ff は暗くなる(C4〜F#5 の mf の倍音は ±2 dB、
#   C6 より上は第 2 倍音が +2〜4 dB。基音の大きさは ±1.7 dB)
#   c_ref は「弦を止めたままハンマーがつぶれきるところ」の見積もり((α+1) M v² / 2K)^(1/(α+1))(v = mf の 2.25 m/s、版 7 の値)。
#   A0〜A2 は α を変えない(録音と physpiano の強さによる明るさの変わり方が合っている)
#                        A0    A1    A2    C4    C5    C6    C7    C8
_ALPHA8 = _curve([2.3, 2.4, 2.6, 2.7, 2.4, 2.4, 2.3, 2.5])
_CREF8 = _curve([2.42, 1.21, 1.0, 1.0, 0.89, 0.68, 0.44, 0.23])    # [mm]
# two_stage5: 二段減衰を音域ごとに(strings.two_stage_ratios)。初期の T60 / T60_low と、余韻の T60 / T60_low。
#   版 4 は全音域で 0.6 と 1.5。録音の中高音は最初の 1 秒で 30 dB ほど落ち(C4 の初期の T60 ≈ 2 s)、そのあと
#   長い余韻が残る(C4 ≈ 45 s、A4 ≈ 28 s、F#5 ≈ 16 s)。C6 より上は全体に速く消える(打鍵から 1 秒で C6 −37 dB、
#   C7・C8 −55〜−59 dB)ので、初期も余韻も短くした(2026-12-01、高音が澄んで鳴り続けてキンキンすると聴いて直した)。
#   低音(A2 まで)は版 4 のまま
#   A3 までは速い初期の段を入れない(録音 2 つの A3 の初期の T60 は 8.5〜11 s で、C4 で 2〜3.4 s に急に変わる。版 5 の初版は
#   A2〜C4 をなめらかにつないで A3 が 2.9 s になり、低中音の芯が細くなった。2026-12-02)
#                        A0     A2     A3     A#3    C4      C5      C6      C7      C8
_PROMPT5 = _curve([0.6, 0.6, 0.6, 0.45, 0.21, 0.24, 0.10, 0.11, 0.2],
                  [27.5, 110.0, 220.0, 233.08, 261.63, 523.25, 1046.5, 2093.0, 4186.0])
_AFTER5 = _curve([1.5, 1.5, 1.5, 2.2, 3.8, 3.1, 2.5, 2.5, 2.5],
                 [27.5, 110.0, 220.0, 233.08, 261.63, 523.25, 1046.5, 2093.0, 4186.0])
# two_stage6(版 6): C6 より上の二段減衰をゆるやかに(2026-12-04)。版 5 の C6・C7 の基音は、初期の段(0.4・0.24 s)で
#   打鍵から 0.25 s に −27〜−29 dB まで落ち、そのあと余韻(10・5.5 s)が −35〜−40 dB で 1 秒以上ほとんど減らない。聴くと
#   「高音の残響が長い」(部屋の残響が、早く消えた弦の音より大きくなる)。録音(Iowa ff・Salamander)の基音は 0.25 s で −11〜−21 dB、
#   そのあとも 1 秒で 10〜20 dB ずつ減り続ける(余韻の台がない)。そこで C6〜C8 の初期を 3 倍前後に延ばし、余韻を 1/3 に縮める
_PROMPT6_HI = _curve([0.6, 0.6, 0.6, 0.45, 0.21, 0.24, 0.30, 0.55, 0.5],
                     [27.5, 110.0, 220.0, 233.08, 261.63, 523.25, 1046.5, 2093.0, 4186.0])
_AFTER6_HI = _curve([1.5, 1.5, 1.5, 2.2, 3.8, 3.1, 0.9, 1.4, 2.0],
                    [27.5, 110.0, 220.0, 233.08, 261.63, 523.25, 1046.5, 2093.0, 4186.0])


def _PROMPT6(f0):
    """C5 までは版 5(_PROMPT5)とまったく同じ、C5 より上は _PROMPT6_HI(C5 で同じ値につながる)"""
    return _PROMPT5(f0) if f0 <= 523.25 else _PROMPT6_HI(f0)


def _AFTER6(f0):
    return _AFTER5(f0) if f0 <= 523.25 else _AFTER6_HI(f0)


# remeasure7(版 7。2026-12-08): 初期の T60(0.15〜1 s の基音)を Iowa の mf(半音ずつ)と Salamander で測り直した
#   (ravel_free_lab.py。docs/ravel_free_audit.md の 3)。A3 は 2 台を合わせて 0.62(Iowa 0.45・Salamander 0.80。0.6 のまま)、
#   A#3 は Iowa だけで 0.54。点は _PROMPT5 と同じ並びで A#3 だけ違う(PCHIP なので A3〜C4 の間も動く。C4 は谷なので C4 から上は同じ)。
#   C5 より上は版 6 と同じ(_PROMPT6_HI)。余韻(_AFTER6)は測り直していないので版 6 のまま
#                        A0     A2     A3     A#3    C4      C5      C6      C7      C8
_PROMPT7_LO = _curve([0.6, 0.6, 0.6, 0.54, 0.21, 0.24, 0.10, 0.11, 0.2],
                     [27.5, 110.0, 220.0, 233.08, 261.63, 523.25, 1046.5, 2093.0, 4186.0])


def _PROMPT7(f0):
    """C5 までは _PROMPT7_LO(A#3 の点だけ版 6 と違う)、C5 より上は _PROMPT6_HI(C5 で同じ値につながる)"""
    return _PROMPT7_LO(f0) if f0 <= 523.25 else _PROMPT6_HI(f0)


# inharm5: 中高音の弦の硬さ B を大きく(_B にかける倍率)。物差しで測った B が、録音 2 つ(Salamander・Ravel)の A4〜C6 の
#   0.6〜0.75 倍、C4 で 0.8 倍だった(倍音の並びが整いすぎて、弦の張りが弱い)。低音は録音と合っているので 1 のまま
#                      A0   A1   A2   C4    C5    C6    C7    C8
_INHARM5 = _curve([1.0, 1.0, 1.0, 1.2, 1.45, 1.35, 1.25, 1.2])
# remeasure7(版 7。2026-12-08): 同じ当てはめを Iowa・Salamander だけでし直した(ravel_free_lab.py。docs/ravel_free_audit.md の 4)。
#   2 台を合わせて C4 1.18・C5 1.60・C6 1.36(Iowa 1.28・1.89・1.45、Salamander 1.13・1.43・1.34)。C4・C6 は版 5 と同じ値。
#   C7・C8 は録音の倍音が少なく(雑音の床より上は 2〜4 本)当てはめられないので、C6 からゆるく下げた版 5 の値のまま。
#   点は C5 だけ違う(PCHIP なので A2〜C7 の間も少し動く。A4 で 1.09 倍、E4 で 1.03 倍、G3・F6 は 0.99 倍)
#                      A0   A1   A2   C4    C5    C6    C7    C8
_INHARM7 = _curve([1.0, 1.0, 1.0, 1.2, 1.6, 1.35, 1.25, 1.2])
# inharm_iowa(版 6 は 1。2026-12-04): 低音〜中低音の B を Steinway B(Iowa)に寄せる倍率。倍音の周波数から当てはめた B を半音ずつ
#   比べると、Iowa / physpiano が A1 1.0、C2〜E2 1.2〜1.3、F2〜A#2 1.6〜1.8、C3〜D3 1.4、E3〜F3 1.3、G#3 から上 1.0
#   (Ravel の A2 も 1.6。Salamander = Yamaha C5 は 0.8〜1.0)。巻線から鋼線に変わるあたりの Steinway の弦の硬さ
_INHARM_IOWA = _curve([1.0, 1.0, 1.25, 1.22, 1.65, 1.65, 1.4, 1.25, 1.12, 1.0, 1.0],
                      [27.5, 55.0, 65.41, 82.41, 87.31, 116.54, 130.81, 164.81, 196.0, 220.0, 4186.0])   # E2 → F2 で段
# b_spread・t60_high5(2026-12-02):「エレキギターのクリーントーンのような、弦の音そのまま」と聴いたので、倍音ごとの包絡を
#   Ravel・Salamander と比べた。physpiano は (1) 高い倍音(第 8〜12)の T60 が半分(A3 で 3.6 s、録音 6.2 s)で、打鍵のあと
#   すぐ丸い弦の音だけが残る、(2) 同じ鍵の弦がみな同じ B なので、どの倍音も同じようにうなる(録音はほとんど揺れない倍音と
#   大きく揺れる倍音が入り混じる)。高い倍音の T60 を 2 倍、弦ごとの B を標準偏差 6 % でばらつかせた(聴き比べで両方の版)。
#   まだ「エレキギター感が残る」(次に詰める)
#   2026-12-08: t60_high5 を Iowa・Salamander だけで測り直すと、A2〜C4 の中央値で 2.07(Iowa 2.6、Salamander 2.15)。
#   2.0 のままでよい(docs/ravel_free_audit.md の 5。版 7 も 2.0)
# two_stage5 では C4 より上の複弦のずれ(セント)も狭める(strings.string_cents)。高音でずれ(Hz)が駒の結合より大きいと
#   3 本がばらばらに減って(弦 1 本ぶんの駒の損失で)余韻が残らない。C6 で 1.6 → 0.5 セント(0.3 Hz)
_DETUNE5 = _curve([1.0, 1.0, 1.0, 1.0, 0.6, 0.6, 0.5, 0.5])
# two_stage5 では高音の駒の実効の質量を軽くする(strings.default_bridge。版 4 は全音域 0.2 kg)。0.2 kg のままだと
#   2 kHz で駒のリアクタンス(ωM ≈ 2500 kg/s)が抵抗 R より大きく、弦のエネルギーが響板へ速く移れない。録音の
#   C6〜C8 は打鍵から 0.1 s で基音が 12〜22 dB 落ちる(高音の駒は細く、響板の端で動きやすい)。[kg]
_BRIDGE_M5 = _curve([0.2, 0.2, 0.2, 0.2, 0.2, 0.05, 0.04, 0.02])


def n_strings_for(f0):
    """1音あたりの弦の本数の目安(低音 1、中低音 2、それより上 3)。strings.py 用のヒント。"""
    return 1 if f0 < 40.0 else (2 if f0 < 90.0 else 3)


# ----------------------------------------------------------------------------
# 既定の値の指紋(計算のキャッシュの鍵に入れる)
# ----------------------------------------------------------------------------
# params・strings・body・sympathetic のモジュールに置いた大文字の名前(TONE_VERSION・LONG_FADE_PHYS3・DETUNE_FLOOR_HZ・
# EVEN_DB・BOARD_SPECS など)は、どれも音を決める既定の値。聴き比べのスクリプトはこれを書き換えて鳴らすので、キャッシュ
# (engine.render の弦・共鳴弦・下書き、perform の共鳴弦、tuning のストレッチ)の鍵に名前を 1 つずつ足す代わりに、全部の
# 値の指紋を入れる(以前は足し忘れた名前があり、設定を変えても前の結果が返った)。
_SIG_MODULES = ("params", "strings", "body", "sympathetic")
_SIG_SKIP = frozenset({"NONLINEAR_DOC", "PAR_MIN_THREADS"})   # 説明の文と、速さだけの切り替え(音は変わらない)
_SIG_DATA = (bool, int, float, str, type(None), tuple, list, dict)
_sig_names: dict = {}   # モジュール名 → (モジュールの vars, その大きさ, 名前の並び)
_sig_memo: dict = {}    # モジュール名の tuple → (値の参照, その id の tuple, 指紋)


def _sig_sources(modules):
    """[(モジュール名, vars, 大文字の名前の並び)]。名前の並びは、モジュールに名前が増えたときだけ作り直す。"""
    out = []
    for mn in modules:
        nn = _sig_names.get(mn)
        if nn is None or nn[1] != len(nn[0]):
            import importlib
            d = vars(importlib.import_module(mn))
            names = sorted(n for n in list(d) if n[:1].isupper() and n == n.upper() and n not in _SIG_SKIP)
            nn = _sig_names[mn] = (d, len(d), names)
        out.append((mn, nn[0], nn[2]))
    return out


def defaults_sig(modules=_SIG_MODULES) -> str:
    """modules に置いた既定の値の指紋(16 桁の 16 進)。値が同じなら、別のプロセスでも同じ指紋になる。

    毎回すべての値を文字にすると 0.4 ms かかる(下書きの鍵などで何千回も呼ぶ)ので、値の参照が前と同じなら前の指紋を
    返す。名前に別の値を入れたとき(params.TONE_VERSION = 5 など)と、dict の 1 段目の値を入れ替えたとき
    (body.BOARD_SPECS["v8"] = {...}、body.V4_ACTION["gain"] = 2 など)に計算し直す。dict の中の dict をその場で
    書き換えたとき(BOARD_SPECS["v8"]["fix"] = …)は気づかないので、書き換えるなら 1 段目ごと入れ替える。"""
    modules = tuple(modules)
    srcs = _sig_sources(modules)
    refs = [d.get(n) for _, d, names in srcs for n in names]
    for v in [v for v in refs if type(v) is dict]:
        refs += v.values()
    ids = tuple(map(id, refs))
    memo = _sig_memo.get(modules)
    # 前の参照を memo に持っているので、その間に同じ id が別のものに使い回されることはない
    if memo is not None and memo[1] == ids:
        return memo[2]
    import hashlib
    vals = [(mn, n, d[n]) for mn, d, names in srcs for n in names if isinstance(d.get(n), _SIG_DATA)]
    sig = hashlib.blake2b(repr(vals).encode("utf-8"), digest_size=8).hexdigest()
    _sig_memo[modules] = (refs, ids, sig)
    return sig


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
    # mistune     : 調律の狂い(エディタの表のつまみ。strings.string_cents)。0 = 調律したて(ユニゾンのずれ 0.3 倍)、
    #               1 = ふつう(既定。以前とビット単位で同じ)、2 = しばらく調律していない、3〜4 = ホンキートンク。
    #               1 より上では、ユニゾンのずれが広がるのに加えて、鍵ごと・弦ごとに決まった乱数のずれが乗る
    #               (同じ鍵はいつも同じずれ。共鳴弦も同じずれ)。detune の倍率はユニゾンのずれにさらにかかる
    mistune: float = 1.0
    # mistune_seed: 調律の狂いの乱数の種(ピアノの個体。種を変えると、どの鍵がずれるかが変わる)
    mistune_seed: int = 0
    # prompt      : 二段減衰の初期の速さ(None なら strings.PROMPT = 0.6)。複弦が同位相で駒を押す間の
    #               T60 = prompt × T60_low。小さいほど最初が速く減って、そのあと余韻(AFTER × T60_low)が残る。
    #               0 < prompt < strings.AFTER(= 1.5)。単弦(最低音域)には効かない。
    #               版 5(two_stage5)では音域ごとの値(_PROMPT5)にかける倍率 prompt / 0.6 として効く
    #               (0.6 = 音域の値のまま。小さいほど最初が速い。strings.two_stage_ratios)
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
    # ---- 音色の版(TONE_PRESETS)。None なら版の値 ----
    tone: int = None  # type: ignore[assignment]          # 音色の版(None なら TONE_VERSION)
    loss2: bool = None  # type: ignore[assignment]        # 弦の減衰の直し(strings.end_loss_layer)
    hammer2: bool = None  # type: ignore[assignment]      # ハンマーの直し(_MH_TOTAL2 など)
    beta_H: float = None  # type: ignore[assignment]      # フェルトのヒステリシス β [s]
    strike_spread: float = None  # type: ignore[assignment]  # 複弦を打つ時刻のずれ [s]
    hammer_pos2: bool = None  # type: ignore[assignment]  # 打弦位置だけ版 2 の値(_XH2)に
    sym_tune2: bool = None  # type: ignore[assignment]    # 共鳴弦の倍音を弾いた弦の格子にそろえる
    hammer_treble5: bool = None  # type: ignore[assignment]  # 高音のハンマー(_MH5・_F1MM5)
    two_stage5: bool = None  # type: ignore[assignment]   # 音域ごとの二段減衰(_PROMPT5・_AFTER5)
    two_stage6: bool = None  # type: ignore[assignment]   # 版 6 の二段減衰(_PROMPT6・_AFTER6。two_stage5 と一緒に)
    inharm5: bool = None  # type: ignore[assignment]      # 中高音の弦の硬さ B を大きく(_INHARM5)
    remeasure7: bool = None  # type: ignore[assignment]   # 版 7: Iowa・Salamander で測り直した値(_INHARM7・_PROMPT7)
    felt8: bool = None  # type: ignore[assignment]        # 版 8: 中高音〜高音のフェルトの指数を下げる(_ALPHA8・_CREF8)
    b_spread: float = None  # type: ignore[assignment]    # 複弦の弦ごとの B のばらつき(標準偏差、比。strings.render_note)
    t60_high5: float = None  # type: ignore[assignment]   # 高い倍音(f_high)の T60 にかける倍率(版 5 は 2)
    # board_modal : 駒から見た響板のモードの割合 α(strings.bridge_modes。2026-12-03 の候補)。None・0 = 版 5 の駒(なめらか)。
    #               周波数でならした駒のコンダクタンスは同じまま、モードの山と谷で倍音ごとの減り方・うなりがばらつく
    board_modal: float = None  # type: ignore[assignment]
    # after_mul   : 余韻の比(弦の内部損失の T60 / T60_low。strings.two_stage_ratios)にかける倍率(2026-12-03 の候補)。
    #               None・1 = 版 5。大きいほど弦そのものの損失が小さく、駒(響板)の受け持つ損失が大きい(初期の段の T60 は同じ)
    after_mul: float = None  # type: ignore[assignment]
    # mid_felt    : 中音域(A3〜D#5 で全量、G2・C6 で 0)のフェルトの硬さ K_H にかける倍率(版 6 は 0.6。0.3 は「やわらかすぎ」)。1 = そのまま。
    #               中音域の倍音の釣り合いが録音 3 つより上の倍音(第 4〜8)で 5〜8 dB 強く、基音が細かった(「中音域が薄い」)
    mid_felt: float = None  # type: ignore[assignment]
    # inharm_iowa : 低音〜中低音の B を Iowa(Steinway B)に寄せる強さ(_INHARM_IOWA ** inharm_iowa。版 6 は 1)。0 = そのまま
    inharm_iowa: float = None  # type: ignore[assignment]

    def __post_init__(self):
        f0 = self.f0
        if self.tone is None:
            self.tone = TONE_VERSION
        for key, val in TONE_PRESETS[self.tone].items():
            if getattr(self, key) is None:
                setattr(self, key, val)
        v2 = bool(self.hammer2)
        if self.n_strings is None:
            self.n_strings = n_strings_for(f0)
        if self.B is None:
            self.B = _B(f0) * self.inharm * ((_INHARM7 if self.remeasure7 else _INHARM5)(f0) if self.inharm5 else 1.0)
            if self.inharm_iowa:
                self.B *= _INHARM_IOWA(f0) ** float(self.inharm_iowa)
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
            hi5 = float(self.t60_high5) if self.t60_high5 else 1.0
            self.T60_high = min(_T60H(f0) * scale * self.sustain * hi5, cap * self.T60_low)
        if self.m_s is None:
            # Z = ρc、c = 2 L f0 より 弦の質量 m_s = ρL = Z / (2 f0)
            self.m_s = _Z(f0) / (2.0 * f0)
        t5 = bool(self.hammer_treble5) and not v2
        if self.M_H is None:
            self.M_H = (_MH_TOTAL2(f0) / max(int(self.n_strings), 1) if v2 else _MH5(f0) if t5 else _MH(f0))                 * self.hammer_mass
        a_old = None    # felt8 で α を変えたときの、変える前の α
        if self.alpha_H is None:
            self.alpha_H = (_ALPHA2 if v2 else _ALPHA)(f0)
            if self.felt8:
                a_old, self.alpha_H = self.alpha_H, float(_ALPHA8(f0))
        if self.K_H is None:
            # 整音: voicing=+1 で中高音のフェルト ×10、-1 で ×1/10(低音は控えめ)
            a_k = self.alpha_H if a_old is None else a_old
            self.K_H = (_F1MM2 if v2 else _F1MM5 if t5 else _F1MM)(f0) * 10 ** v / (1e-3) ** a_k
            if self.mid_felt is not None and self.mid_felt != 1.0:
                # 中音域のフェルト(K_H を渡したときはかけない)
                w = float(np.interp(math.log(f0), np.log([98.0, 220.0, 622.25, 1046.5]), [0.0, 1.0, 1.0, 0.0]))
                self.K_H = self.K_H * float(self.mid_felt) ** w
            if a_old is not None:
                # 版 8: α を変えても、つぶれ c_ref での力は変えない
                self.K_H = self.K_H * (float(_CREF8(f0)) * 1e-3) ** (a_old - self.alpha_H)
        if self.x_hammer is None:
            self.x_hammer = (_XH2 if (v2 or self.hammer_pos2) else _XH)(f0) * self.strike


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
