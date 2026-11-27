"""響板・筐体・部屋(担当: 響板)。

入力: 弦が駒に加える力 [N](strings.render_note の出力、モノラル)
出力: 聞ける音声(ステレオ (n, 2))

信号の流れ
    駒の力 F ──▶ 響板(モーダル合成: 駒→響板の速度→放射)──▶ 筐体・蓋の反射 ──▶ 出力
                       │
                       └──▶ 部屋の残響(初期反射 + 後部残響)× wet ──────────────▶ 出力

響板のモデル(文献値に寄せた形)
  - モード: 最初のモードは約 55 Hz。モード密度はほぼ一定で約 0.05 個/Hz(間隔 約 20 Hz)。
    直交異方性の平板としての理論値と、Conklin (1996)・Giordano (1997) の測定(500 Hz 以下に
    20〜30 個)に合わせた値。間隔は少しランダムにずらす(実際の響板は不規則)。
  - 減衰: 損失係数 η = 1/Q が 0.02〜0.1。Q(f) = 45·(f/100 Hz)^-0.25(10〜60 に制限)。
    低いモードほど長く鳴り(55 Hz で約 0.3 s)、高いほど重なり合って滑らかになる。
  - 振幅: 各モードの振幅は「なめらかな周波数特性 T(f)」から逆算する。モード1個のエネルギーは
    a²τ に比例し、帯域あたりのモードの数は n(f) なので、a = T(f)·√(1/(n τ)) とすると
    パワースペクトルの包絡がちょうど T(f)² になる。細かい山谷(響板の個性)は、モードごとの
    乱数の振幅と位相で残る。
  - T(f) は「駒の力を微分したもの」(= 速度出力)に対する比で決める。
      ・45 Hz 以下: 2次のハイパス(最初のモードより下)
      ・150 Hz 以下: 双極子の打ち消しで -6 dB/oct(グランドの響板は裏も開いている)
      ・70〜800 Hz: 平ら(v1 のような低中域の盛り上がりを作らない)
      ・800 Hz〜3 kHz: +1 dB/oct(放射効率がコインシデンス周波数に向かって上がる)
      ・3〜8 kHz: 平ら(コインシデンスより上。放射効率はほぼ 1)
      ・8 kHz 以上: -6 dB/oct、14 kHz 以上: -12 dB/oct(リブ間の振動の減少・空気吸収)
  - L/R は駒側のモード形(=共通)はそのままで、聞く位置側のモード形(振幅・符号)だけが
    違うとして、別の乱数で作る → 自然なステレオの広がり。

筐体・蓋: 蓋と側板からの初期反射を数本(2〜11 ms)。蓋を閉じる(lid=0)と弱く暗くなる。
部屋: 中規模の部屋(RT60 約 1.3 s)。オクターブ帯域ごとに残響時間を変えたノイズで作る。

響板の版(BOARD / to_audio(board=)。既定 "v1" はここまでの説明のとおりで、音は変えていない)
  "v2": 低音が「弦の音そのまま」に聞こえるのを直す実験。実物(Ege ら 2013 など)に寄せて
    - モードの損失係数 η ≈ 2.3 %(Q ≈ 43、ばらつきあり)。低いモードは T60 が 1 s 前後鳴る(ボディの鳴り)
    - 低中音域の山谷を、山は +12 dB まで・谷は −5 dB までの非対称に残す(倍音が1本だけ消えない)
    - 300 Hz より下に放射効率の傾き(+2 dB/oct)
    - ノックの結合を f0 になめらかに(低音は 1.4 倍)
  測定と聴き比べは tests_bass_board.py(out/bass_board/report.md)、既定が変わらないことは tests_board.py。
  "v3": v2 の「味」(モードの Q・300 Hz より上の山谷)を残して、腰高・ドンシャリの原因を外したもの
    - v2 の全帯域 +4 dB の音量合わせをやめ、周波数ごとの音量合わせ(V3_MAKEUP。1.6 kHz より上は v1 と同じか少し低い)
    - 放射効率の傾きを外す(基音を下げない)、ノックは v1 に近く(低音 1 → 110〜220 Hz で 0.25)
    - いちばん低いモードだけ山を低く・損失を大きく(V3_PEAK_LOW・V3_ETA_LOW。C2・C3 の 131 Hz の飛び出し)
  中身は BOARD_SPECS(v2・v3 は同じ組み立て _soundboard_pair_v2 を、値を変えて使う)。切り分けは balance.py。
"""
from __future__ import annotations

import numpy as np
from numba import njit
from scipy.signal import butter, fftconvolve, sosfilt

from params import FS

_CACHE: dict = {}


# ----------------------------------------------------------------------------
# 響板
# ----------------------------------------------------------------------------
WARMTH_DB = 3.0  # 100〜300 Hz のふくらみ [dB](0 で平ら)の既定値。to_audio(warmth_db=) で音ごとに変えられる

# 響板の版。to_audio(board=) で音ごとに、ここを書き換えれば全体で選べる(bridge_coupling も従う)。
#   "v1": 以前の響板(2026-11-27 までの既定。音はビット単位で以前と同じ)
#   "v2": 低中音域を実物に寄せた響板(モードの山谷を深く・非対称に、モードの減衰を Ege ら 2013 の
#         η ≈ 2.3 % に、低い周波数ほど放射しにくい放射効率、ノックの結合を f0 になめらかに)
#   "v3": v2 のモードの響きと山谷を残し、高域の持ち上げ・中低音のドン・基音を下げる放射効率を外したもの
#         (既定。2026-11-27 の聴き比べで決めた。BOARDS は下の BOARD_SPECS から作る)
BOARD = "v3"

# --- v2 の定数 ---------------------------------------------------------------
V2_ETA = 0.023        # モードの損失係数の平均(Ege, Boutillon, Rébillat 2013: 1〜3 %、平均 2.3 %)。Q ≈ 43
V2_ETA_DOF = 6        # 損失係数のばらつき(η = V2_ETA·r、r は自由度 6 のカイ二乗 / 6。実測のばらつき 1〜3 % 程度)
V2_PEAK_DB = 12.0     # 低中音域(600 Hz 以下)のモードの山の上限 [dB](局所の対数平均から)
V2_DIP_DB = 5.0       # 低中音域の谷の下限 [dB](倍音が1本だけ消えないよう、谷は浅く)
V2_SMOOTH_MIX = 0.2   # なめらかな成分(駒・枠の共鳴しない放射)の振幅比。v1 の 0.8 より小さくして山谷を残す
V2_RAD_DB_OCT = 2.0   # 放射効率: V2_RAD_F より下でこの傾き [dB/oct] で放射が弱まる(サブソニックの板。Suzuki 1986)
V2_RAD_F = 300.0      # 〃 の折れ点 [Hz](下は 60 Hz まで。その下は双極子とハイパスに任せる)
V2_GAIN_DB = 4.0      # 音量合わせ: 山を鋭く谷を浅くすると、倍音の多くが乗る「床」がパワー平均より下がり、
                      # 単位エネルギーのままだと v1 より約 4 dB 小さく聞こえる(A1〜C6 の 11 音の平均 −3.8 dB)ので戻す
V2_LENGTH = 2.0       # モードを足す長さ [s](低いモードは T60 が 1.5 s 前後になるので v1 の 1.5 s より長く)
V2_KNOCK_F = (110.0, 440.0)  # ノック(準静的な力)の結合: この2つの f0 の間で V2_KNOCK_BASS → knock になめらかに下げる
V2_KNOCK_BASS = 1.4   # 低音(f0 ≤ 110 Hz)のノックの倍率。駒の力の準静的な成分に、アクション・鍵盤の底・フレームから
                      # 響板と側板に伝わる打撃(Askenfelt 1993 の knock / thump。弦のモデルには入っていない)を
                      # 同じ形の力として足す近似(+3 dB)

# --- v3 の定数(v2 の「味」= モードの響きと山谷は残し、腰高・ドンシャリの原因を外す。balance.py の report.md) ---
# v2 で高域が +3〜4 dB 上がっていたのは、音量合わせの +4 dB(V2_GAIN_DB)が全帯域にかかっていたため
# (山谷を鋭くして「床」が下がるのは 1 kHz より下だけで、1 kHz より上は v1 と同じ ±6 dB の山谷のまま)。
# v3 は音量合わせを「床が下がる低中音域だけ」にかけ(V3_MAKEUP)、1 kHz より上は v1 と同じ高さにする。
V3_RAD_DB_OCT = 0.0   # 放射効率の傾きは外す(G2・A1 の基音を 2.7〜4.5 dB 下げて、基音の細い小さいスピーカーの音にしていた)
V3_KNOCK_BASS = 1.0   # ノックの倍率は低音で 1(v1 と同じ。v2 の 1.4 は外す)
V3_KNOCK_F = (110.0, 220.0)  # 1 → 0.25 に下げる f0 の範囲(v1 は 150 Hz で段。v2 の 440 Hz まで引っぱると中音域にドンが乗る)
# いちばん低いモードだけ(倍音がまばらで、1つのモードが1つの音の基音を持ち上げる帯域)山を低く・損失を大きく。
# seed 7 の響板は 131.0 Hz に Q 67 のモードがあって、C3 の基音・C2 の2倍音だけが +8.5 dB 飛び出していた
# (「ドン」と C2・C3 の 40〜150 Hz +5〜7 dB の正体)。300 Hz より上の山谷(v2 の「味」)はそのまま
V3_PEAK_LOW = (150.0, 300.0, 2.5)   # (f1, f2, dB): f1 以下は山を +2.5 dB まで、f2 で V2_PEAK_DB に戻す
V3_ETA_LOW = (80.0, 180.0, 0.04)    # (f1, f2, η): f1 以下の損失係数の平均 4 %(Ege ら 2013 の範囲の上側)、f2 で V2_ETA
# 周波数ごとの音量合わせ [(周波数 Hz, dB), ...](対数の周波数で折れ線、外側は端の値)。v2 の山谷の響板は、
# 単位エネルギーにそろえると 300 Hz〜1.25 kHz が v1 より 2〜4.6 dB 低く、1.6 kHz より上は v1 と同じ高さ
# (balance.py の report.md)。v2 はこれを全帯域の +4 dB で戻していたので高域まで +4 dB 上がっていた。
# v3 は低中音域だけ戻し、160〜300 Hz は少し多め(低音の深み)、150 Hz 以下は控えめ(ドンを足さない)、
# 2.5 kHz より上は −1.5 dB(弦の打つ時刻のずれで上がる分をならして「今」と同じか少し暗め)
V3_MAKEUP = ((63.0, 1.5), (100.0, 1.5), (160.0, 3.5), (300.0, 4.0), (800.0, 4.0), (1000.0, 2.0),
             (1250.0, 1.0), (1600.0, 0.0), (2500.0, -1.5))

# 響板の版ごとの中身(v1 以外)。キーは _soundboard_pair_v2 などが読む:
#   eta        : モードの損失係数の平均(None なら v1 の Q)
#   peak, dip  : 低中音域(600 Hz 以下)の山の上限・谷の下限 [dB]
#   smooth_mix : なめらかな成分の振幅比
#   rad        : 放射効率の傾き (dB/oct, 折れ点 Hz)。傾き 0 なら足さない
#   knock      : ノックの (低音の倍率, (f0 の下, 上))
#   gain_db    : 全帯域の音量合わせ [dB]
#   makeup     : 周波数ごとの音量合わせ [(Hz, dB), ...](None ならなし。1 kHz より上の高さは変えない使い方)
#   length     : モードを足す長さ [s]
BOARD_SPECS = {
    "v2": dict(eta=V2_ETA, peak=V2_PEAK_DB, dip=V2_DIP_DB, smooth_mix=V2_SMOOTH_MIX,
               rad=(V2_RAD_DB_OCT, V2_RAD_F), knock=(V2_KNOCK_BASS, V2_KNOCK_F), gain_db=V2_GAIN_DB,
               makeup=None, length=V2_LENGTH),
    "v3": dict(eta=V2_ETA, peak=V2_PEAK_DB, dip=V2_DIP_DB, smooth_mix=V2_SMOOTH_MIX,
               rad=(V3_RAD_DB_OCT, V2_RAD_F), knock=(V3_KNOCK_BASS, V3_KNOCK_F), gain_db=0.0,
               makeup=V3_MAKEUP, length=V2_LENGTH, peak_low=V3_PEAK_LOW, eta_low=V3_ETA_LOW),
}
BOARDS = ("v1",) + tuple(BOARD_SPECS)


def _board(board):
    b = BOARD if board is None else str(board)
    if b != "v1" and b not in BOARD_SPECS:
        raise ValueError(f"board は {('v1',) + tuple(BOARD_SPECS)} のどれか(渡されたのは {board!r})")
    return b


def _spec(board):
    return BOARD_SPECS[board]


def _target_db(f, brightness=0.0, warmth_db=None, board="v1"):
    """響板の周波数特性 T(f) [dB]: 駒の力 → 音圧 の全体(これ以上の ×ω はかからない)。

    実測のグランド(駒の力 → 音圧)はおおむね 100 Hz〜数 kHz で平らに近く、
    そこにモードの山谷が乗る。v2 初版は速度段で T をかけた後さらに微分していたため、
    全体で +6 dB/oct の右上がりになり、低音の基音が埋もれて腰高になっていた。
      ・40 Hz 以下: 2次のハイパス(最初のモードより下)
      ・70 Hz 以下: 双極子の打ち消しで -6 dB/oct(最低音域の基音は弱く放射される)
      ・100〜400 Hz: 平ら(低音の深みの帯域を削らない)
      ・400 Hz〜1.2 kHz: +3 dB/oct、1.2〜6 kHz: +6 dB/oct(放射効率の上昇。高域のキラッとした成分)
      ・8 kHz 以上: -6 dB/oct、14 kHz 以上: -12 dB/oct
    """
    f = np.maximum(np.asarray(f, dtype=np.float64), 1.0)
    db = np.zeros_like(f)
    lo = 40.0
    db += 10 * np.log10(1 / (1 + (lo / f) ** 4))           # 2次のハイパス
    fd = 70.0
    db += 10 * np.log10((f / fd) ** 2 / (1 + (f / fd) ** 2))  # 双極子: これより下で -6 dB/oct
    db += np.clip(np.log2(f / 400.0), 0, np.log2(1200 / 400)) * 3.0   # 400 Hz〜1.2 kHz で +3 dB/oct
    db += np.clip(np.log2(f / 1200.0), 0, np.log2(6000 / 1200)) * 6.0  # 1.2〜6 kHz で +6 dB/oct(キラッとした帯域)
    db -= np.clip(np.log2(f / 8000.0), 0, None) * 6.0      # 8 kHz 以上 -6 dB/oct
    db -= np.clip(np.log2(f / 14000.0), 0, None) * 6.0     # 14 kHz 以上さらに -6 dB/oct
    db += brightness * np.clip(np.log2(f / 1000.0), -3, 4)  # 好みの傾き(dB/oct)
    # 低音の深み: 響板の低いモード群がよく鳴る 100〜300 Hz を少し持ち上げる(warmth_db、省けば WARMTH_DB)
    w = WARMTH_DB if warmth_db is None else float(warmth_db)
    db += w * np.exp(-0.5 * (np.log2(f / 160.0) / 0.9) ** 2)
    if board != "v1":
        # 放射効率: コインシデンス(1〜2 kHz)より下の板は放射しにくく、低いほど弱い(Suzuki 1986 の
        # 小型グランドの測定)。400 Hz 以上の上がり(+3・+6 dB/oct)は v1 と同じで、それより下の
        # 平らだった帯域に傾き(v2 は V2_RAD_DB_OCT)を足す(60 Hz より下は双極子・ハイパスに任せる)
        slope, rf = _spec(board)["rad"]
        if slope:
            db -= slope * np.clip(np.log2(rf / f), 0, np.log2(rf / 60.0))
    return db


def _velocity_target_db(f, brightness=0.0, warmth_db=None, board="v1"):
    """速度段(微分して音圧にする前)の目標 = T(f) − 20log10(f/1kHz)。"""
    f = np.maximum(np.asarray(f, dtype=np.float64), 1.0)
    return _target_db(f, brightness, warmth_db, board) - 20 * np.log10(f / 1000.0)


def _modes(fs, seed, fmax=16000.0, f1=55.0, density=0.05, board="v1"):
    """モードの周波数と Q。L/R で共通。"""
    rng = np.random.default_rng(seed)
    fm = [f1]
    while fm[-1] < fmax:
        fm.append(fm[-1] + (0.5 + rng.random()) / density)
    fm = np.array(fm)
    fm = fm[fm < min(fmax, fs * 0.45)]
    eta = None if board == "v1" else _spec(board)["eta"]
    if eta is not None:
        # 実測の損失係数(Ege ら 2013、アップライトの響板の 55 個のモード): 1〜3 %、平均 2.3 %、
        # 周波数による系統的な変化は小さく、ばらつきが大きい。→ η = V2_ETA·r(r はカイ二乗 / 自由度)
        r = np.random.default_rng(seed + 50).chisquare(V2_ETA_DOF, len(fm)) / V2_ETA_DOF
        el = _spec(board).get("eta_low")
        if el:
            # いちばん低いモードだけ損失を大きく: (f1, f2, η) で f1 以下 η → f2 で eta(対数で)
            f1, f2, e1 = el
            eta = np.interp(np.log(fm), np.log([f1, f2]), [e1, eta])
            return fm, 1.0 / np.clip(eta * r, 0.015, max(0.05, 2.0 * e1))
        Q = 1.0 / np.clip(eta * r, 0.015, 0.05)
        return fm, Q
    # 低いモードは Q を下げて帯域を広げる(Q=40 だと 55 Hz で帯域 1.4 Hz しかなく、
    # たまたまモードに当たった倍音だけが +20 dB 飛び出していた)
    Q = np.clip(14.0 * (fm / 100.0) ** 0.25, 10.0, 30.0)
    return fm, Q


@njit(cache=True)
def _sum_modes(n, fs, fm, tau, a, ph):
    """Σ a·e^{-t/τ}·sin(2π f t + φ) を2次の漸化式で作る(速い)。"""
    h = np.zeros(n)
    for m in range(fm.shape[0]):
        r = np.exp(-1.0 / (tau[m] * fs))
        th = 2 * np.pi * fm[m] / fs
        c1 = 2 * r * np.cos(th)
        c2 = r * r
        y2 = a[m] * np.sin(ph[m])
        y1 = a[m] * r * np.sin(th + ph[m])
        h[0] += y2
        if n > 1:
            h[1] += y1
        lim = n
        # 振幅が -140 dB を切ったら打ち切る
        cut = int(tau[m] * fs * 16.0) + 2
        if cut < lim:
            lim = cut
        for i in range(2, lim):
            y = c1 * y1 - c2 * y2
            h[i] += y
            y2 = y1
            y1 = y
    return h


def _smooth_db(H, fr, frac=6):
    """|H| を 1/frac オクターブで平滑化した dB。"""
    P = np.abs(H) ** 2
    cs = np.concatenate([[0.0], np.cumsum(P)])
    lo = np.searchsorted(fr, fr * 2 ** (-0.5 / frac))
    hi = np.searchsorted(fr, fr * 2 ** (0.5 / frac), side="right")
    hi = np.maximum(hi, lo + 1)
    return 10 * np.log10((cs[hi] - cs[lo]) / (hi - lo) + 1e-300)


SMOOTH_MIX = 0.8  # なめらかな成分の振幅比(モード成分 = 1)
FINE_LIMIT_DB = 6.0  # 響板の細かい山谷を、目標特性からこの dB 程度に収める(1 kHz 以上)
LOW_LIMIT_DB = 1.5   # 300 Hz 以下での山谷の上限(低音の倍音が1本だけ消えたり飛び出したりしないように)


def _limit_fine_structure(h, fs, limit_db, brightness=0.0, warmth_db=None):
    """細かい山谷(1/3 オクターブ平滑からのずれ)を limit_db·tanh(dev/limit_db) に圧縮する。

    モードの打ち消しでできる深い谷(例: 131 Hz で −20 dB)に倍音が落ちると、その倍音だけ
    消えて音色が崩れる。位相はそのまま、振幅だけを直す。"""
    # ゼロ位相で振幅だけ直すと、補正の「負の時刻」側がバッファの末尾に回り込み、谷が戻る。
    # そこで、山谷を圧縮した振幅から最小位相の応答を作り直す(因果的で、先行エコーなし)。
    nfft = 1 << 18
    H = np.fft.rfft(h, nfft)
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    mag = 20 * np.log10(np.abs(H) + 1e-300)
    # 基準は目標特性 T(f)(低音域はモードがまばらで、平滑した包絡自体が目標から凹むことがある)
    tgt = _target_db(np.maximum(fr, 1.0), brightness, warmth_db)
    band = (fr > 200) & (fr < 4000)
    tgt = tgt + np.median(mag[band] - tgt[band])
    dev = mag - tgt
    # 低音域(倍音がまばらに並ぶ)は山谷を小さく、高域は響板の個性として大きめに残す
    lim = np.interp(np.log(np.maximum(fr, 1.0)), np.log([300.0, 1000.0]), [LOW_LIMIT_DB, limit_db])
    new_db = tgt + lim * np.tanh(dev / lim)
    logmag = np.maximum(new_db, tgt.max() - 120) / 20 * np.log(10)
    c = np.fft.irfft(logmag, nfft)          # 実ケプストラム
    fold = np.zeros(nfft)
    fold[0] = c[0]
    fold[1:nfft // 2] = 2 * c[1:nfft // 2]
    fold[nfft // 2] = c[nfft // 2]
    hmin = np.fft.irfft(np.exp(np.fft.rfft(fold)), nfft)
    return hmin[: int(2.0 * fs)]


def _min_phase(new_db, nfft, floor_db):
    """振幅 [dB](rfft の並び)から最小位相のインパルス応答を作る(実ケプストラムを折り返す)。"""
    logmag = np.maximum(new_db, floor_db) / 20 * np.log(10)
    c = np.fft.irfft(logmag, nfft)          # 実ケプストラム
    fold = np.zeros(nfft)
    fold[0] = c[0]
    fold[1:nfft // 2] = 2 * c[1:nfft // 2]
    fold[nfft // 2] = c[nfft // 2]
    return np.fft.irfft(np.exp(np.fft.rfft(fold)), nfft)


def _smooth_logdb(db, fr, frac=2):
    """dB の値そのものを 1/frac オクターブで平均する(対数平均。山に引っぱられにくい「床」の高さ)。"""
    cs = np.concatenate([[0.0], np.cumsum(db)])
    lo = np.searchsorted(fr, fr * 2 ** (-0.5 / frac))
    hi = np.searchsorted(fr, fr * 2 ** (0.5 / frac), side="right")
    hi = np.maximum(hi, lo + 1)
    return (cs[hi] - cs[lo]) / (hi - lo)


def _shape_fine_structure_v2(h, fs, brightness=0.0, warmth_db=None, out_len=None, board="v2"):
    """v2: 山谷を「山は深く・谷は浅く」の非対称に整えて、包絡を目標 T(f) に戻す。

    実物の響板は低中音域(100〜600 Hz)でモードがまばら(モードの重なり 30〜70 %、Ege ら 2013)で、
    駆動点の特性に ±10 dB 前後の山谷がある。ただ谷に倍音が落ちて1本だけ消えると音色が崩れる
    (v1 の 131 Hz の谷)ので、局所の対数平均(1/2 オクターブ)からのずれ dev を
        山: V2_PEAK_DB·tanh(dev/V2_PEAK_DB)(+12 dB まで残す)
        谷: V2_DIP_DB ·tanh(dev/V2_DIP_DB) (−5 dB で止める)
    に圧縮する(1 kHz より上は v1 と同じ ±FINE_LIMIT_DB)。そのあと 1/3 オクターブの
    パワーの包絡が目標 T(f) に合うよう、なめらかな補正をかけ、最小位相の応答を作り直す。"""
    nfft = 1 << 18
    H = np.fft.rfft(h, nfft)
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    frc = np.maximum(fr, 1.0)
    mag = 20 * np.log10(np.abs(H) + 1e-300)
    sp = _spec(board)
    tgt = _target_db(frc, brightness, warmth_db, board)
    floor = _smooth_logdb(mag, fr, frac=2)
    dev = mag - floor
    lf = np.log(frc)
    hi = np.interp(lf, np.log([600.0, 1000.0]), [sp["peak"], FINE_LIMIT_DB])
    lo = np.interp(lf, np.log([600.0, 1000.0]), [sp["dip"], FINE_LIMIT_DB])
    if sp.get("peak_low"):
        # いちばん低いモード(倍音のまばらな最低音域・ノック)だけ山を低く: (f1, f2, dB) で f1 以下 dB → f2 で peak
        f1, f2, pl = sp["peak_low"]
        hi = np.minimum(hi, np.interp(lf, np.log([f1, f2]), [pl, sp["peak"]]))
    new_db = floor + np.where(dev > 0, hi * np.tanh(dev / hi), lo * np.tanh(dev / lo))
    # 包絡(パワーの 1/3 オクターブ平均)を目標に戻す。補正は 1/2 オクターブでならして山谷を崩さない
    for _ in range(2):
        env = _smooth_db(10 ** (new_db / 20), fr, frac=3)
        band = (fr > 200) & (fr < 4000)
        corr = tgt - env
        corr -= np.median(corr[band])
        new_db = new_db + _smooth_logdb(np.clip(corr, -30, 30), fr, frac=2)
    hmin = _min_phase(new_db, nfft, tgt.max() - 120)
    return hmin[: int((out_len or 2.0) * fs)]


def _smooth_component(fs, brightness, ntaps=2047, warmth_db=None, board="v1"):
    """目標 T(f) の振幅特性を持つ最小位相 FIR。"""
    from scipy.signal import firwin2, minimum_phase
    fr = np.linspace(0, fs / 2, 512)
    g = 10 ** (_target_db(np.maximum(fr, 1.0), brightness, warmth_db, board) / 20)
    g[0] = 0.0
    lin = firwin2(ntaps, fr, g, fs=fs)
    return minimum_phase(lin, method="homomorphic", n_fft=1 << 16)


def _soundboard_pair(fs=FS, seed=7, length=None, brightness=0.0, warmth_db=None, board=None):
    """L/R の響板のインパルス応答(駒の力 → 音圧)。単位エネルギーに正規化(v2 は × V2_GAIN_DB)。

    1) モードを足し合わせて(漸化式)響板の速度の応答を作る
    2) 実測した 1/3 オクターブの包絡が目標 T(f) に合うよう、各モードの振幅を補正する
       (細かい山谷=響板の個性はそのまま残る)
    3) 微分して音圧にする(T(f) は「微分した力」に対する特性なので、全体で力 → 音圧 = T·ω)
    board: "v1"(None なら BOARD)/ "v2" / "v3"。length は省くと v1 = 1.5 s、v2・v3 = BOARD_SPECS の length
    """
    board = _board(board)
    if board != "v1":
        return _soundboard_pair_v2(fs, seed, _spec(board)["length"] if length is None else length, brightness,
                                   warmth_db, board)
    length = 1.5 if length is None else length
    warmth_db = WARMTH_DB if warmth_db is None else float(warmth_db)
    key = ("sb", fs, seed, length, brightness, warmth_db)
    if key in _CACHE:
        return _CACHE[key]
    fm, Q = _modes(fs, seed)
    tau = Q / (np.pi * fm)
    density = 0.05
    env = 10 ** (_velocity_target_db(fm, brightness, warmth_db) / 20) * np.sqrt(1.0 / (density * tau))
    n = int(length * fs)
    nfft = 1 << int(np.ceil(np.log2(n)))
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    target = _velocity_target_db(fr, brightness, warmth_db)  # 速度の段階での目標(音圧はこのあと ×ω で T(f) になる)
    fade = np.ones(n)
    nf = int(0.1 * fs)
    fade[-nf:] = 0.5 * (1 + np.cos(np.linspace(0, np.pi, nf)))
    # 各モードの複素振幅(聞く位置でのモード形 × 位相)。低いモードほど L/R で似ている
    rng = np.random.default_rng(seed * 101)
    cplx = lambda: (rng.standard_normal(len(fm)) + 1j * rng.standard_normal(len(fm))) / np.sqrt(2)
    zc = cplx()
    rho = np.interp(np.log(fm), np.log([300.0, 3000.0]), [0.9, 0.3])
    zs = [rho * zc + np.sqrt(1 - rho**2) * cplx() for _ in range(2)]
    out = []
    for ch in range(2):
        a = env * np.abs(zs[ch])
        ph = np.angle(zs[ch])
        # モードの振幅そのものを補正して包絡を目標に合わせる(因果的なまま。3回くり返す)
        mi = np.searchsorted(fr, fm)
        for _ in range(4):
            h = _sum_modes(n, float(fs), fm, tau, a, ph)
            H = np.fft.rfft(h, nfft)
            dev = _smooth_db(H, fr, frac=3) - target
            dev -= np.median(dev[(fr > 200) & (fr < 4000)])
            a = a * 10 ** (-np.clip(dev[mi], -30, 30) / 20)
        h = _sum_modes(n, float(fs), fm, tau, a, ph)
        h = np.diff(h, prepend=0.0) * fs * fade  # 響板の速度 → 音圧(×jω)
        out.append(h)
    out = np.stack(out, axis=1)
    # なめらかな成分(最小位相の短い FIR。目標 T(f) そのもの)を同じエネルギーで混ぜて、
    # モードの谷を埋める。共鳴しない駒・枠の直接放射に相当
    smooth = _smooth_component(fs, brightness, warmth_db=warmth_db)
    lim = []
    for ch in range(2):
        out[:, ch] /= np.sqrt(np.sum(out[:, ch] ** 2))
        out[: len(smooth), ch] += SMOOTH_MIX * smooth / np.sqrt(np.sum(smooth**2))
        lim.append(_limit_fine_structure(out[:, ch], fs, FINE_LIMIT_DB, brightness, warmth_db))
    out = np.stack(lim, axis=1)
    out[-nf:] *= fade[-nf:, None]
    out /= np.sqrt(np.sum(out**2) / 2)
    _CACHE[key] = out
    return out


def _makeup_fir(fs, points, ntaps=2047):
    """周波数ごとの音量合わせ [(Hz, dB), ...] の最小位相 FIR(対数の周波数で折れ線、外側は端の値)。"""
    from scipy.signal import firwin2, minimum_phase
    fr = np.linspace(0, fs / 2, 512)
    fx = np.log([p[0] for p in points])
    gx = [p[1] for p in points]
    g = 10 ** (np.interp(np.log(np.maximum(fr, 1.0)), fx, gx) / 20)
    # minimum_phase(homomorphic)は振幅の平方根を返すので、2乗した特性で設計する
    lin = firwin2(ntaps, fr, g ** 2, fs=fs)
    return minimum_phase(lin, method="homomorphic", n_fft=1 << 16)


def _soundboard_pair_v2(fs, seed, length, brightness, warmth_db, board="v2"):
    """v1 以外の響板(_soundboard_pair の流れは同じ。中身は BOARD_SPECS[board])。v2 で v1 と違うのは:
      - モードの Q: 実測の損失係数 η ≈ 2.3 %(ばらつきあり)。v1 は Q 10〜30(低いほど小さく)
      - 目標 T(f): 300 Hz より下に放射効率の傾き(V2_RAD_DB_OCT)
      - なめらかな成分を少なく(V2_SMOOTH_MIX)
      - 山谷は非対称に整える(_shape_fine_structure_v2。v1 は 300 Hz 以下を ±1.5 dB に潰していた)
      - 全帯域の音量合わせ V2_GAIN_DB
    v3 はこのうち放射効率の傾きを外し、音量合わせを低中音域だけ(makeup)にする。
    makeup は「なしで単位エネルギーに正規化した」応答にかける(1 kHz より上の高さが makeup で動かない)。
    """
    sp = _spec(board)
    warmth_db = WARMTH_DB if warmth_db is None else float(warmth_db)
    key = ("sb", board, fs, seed, length, brightness, warmth_db)
    if key in _CACHE:
        return _CACHE[key]
    fm, Q = _modes(fs, seed, board=board)
    tau = Q / (np.pi * fm)
    density = 0.05
    vt = lambda f: _velocity_target_db(f, brightness, warmth_db, board)
    env = 10 ** (vt(fm) / 20) * np.sqrt(1.0 / (density * tau))
    n = int(length * fs)
    nfft = 1 << int(np.ceil(np.log2(n)))
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    target = vt(fr)
    rng = np.random.default_rng(seed * 101)
    cplx = lambda: (rng.standard_normal(len(fm)) + 1j * rng.standard_normal(len(fm))) / np.sqrt(2)
    zc = cplx()
    rho = np.interp(np.log(fm), np.log([300.0, 3000.0]), [0.9, 0.3])
    zs = [rho * zc + np.sqrt(1 - rho**2) * cplx() for _ in range(2)]
    smooth = _smooth_component(fs, brightness, warmth_db=warmth_db, board=board)
    out_len = length + 0.5
    nout = int(out_len * fs)
    nf = int(0.1 * fs)
    fade = 0.5 * (1 + np.cos(np.linspace(0, np.pi, nf)))
    mi = np.searchsorted(fr, fm)
    res = []
    for ch in range(2):
        a = env * np.abs(zs[ch])
        ph = np.angle(zs[ch])
        for _ in range(4):
            h = _sum_modes(n, float(fs), fm, tau, a, ph)
            dev = _smooth_db(np.fft.rfft(h, nfft), fr, frac=3) - target
            dev -= np.median(dev[(fr > 200) & (fr < 4000)])
            a = a * 10 ** (-np.clip(dev[mi], -30, 30) / 20)
        # 長さ n で打ち切らずに漸化式を最後まで回す(モードの尾は _sum_modes が −140 dB で止める)
        h = _sum_modes(nout, float(fs), fm, tau, a, ph)
        h = np.diff(h, prepend=0.0) * fs     # 響板の速度 → 音圧(×jω)
        h /= np.sqrt(np.sum(h**2))
        h[: len(smooth)] += sp["smooth_mix"] * smooth / np.sqrt(np.sum(smooth**2))
        h = _shape_fine_structure_v2(h, fs, brightness, warmth_db, out_len, board)
        h[-nf:] *= fade
        res.append(h)
    out = np.stack(res, axis=1)
    out *= 10 ** (sp["gain_db"] / 20) / np.sqrt(np.sum(out**2) / 2)
    if sp.get("makeup"):
        mk = _makeup_fir(fs, sp["makeup"])
        out = np.stack([fftconvolve(out[:, c], mk)[: len(out)] for c in range(2)], axis=1)
    _CACHE[key] = out
    return out


def soundboard_ir(fs=FS, length=1.5, seed=7):
    """響板だけのインパルス応答(モノラル。L チャンネル)。互換のため残している。"""
    return _soundboard_pair(fs, seed, length)[:, 0].copy()


# ----------------------------------------------------------------------------
# 筐体・蓋の初期反射
# ----------------------------------------------------------------------------
def _cabinet_pair(fs=FS, lid=1.0):
    key = ("cab", fs, lid)
    if key in _CACHE:
        return _CACHE[key]
    # (遅延 ms, 利得) 蓋の反射は強め、側板・床は弱め
    taps = [
        [(2.3, 0.32), (4.9, 0.22), (7.6, 0.14), (10.8, 0.09)],
        [(2.9, 0.30), (5.6, 0.20), (8.4, 0.13), (11.5, 0.08)],
    ]
    n = int(0.015 * fs)
    cutoff = 4000 + 10000 * lid  # 蓋を閉じると反射が暗くなる
    sos = butter(1, min(cutoff, fs * 0.45), "lowpass", fs=fs, output="sos")
    res = np.zeros((n, 2))
    for ch in range(2):
        h = np.zeros(n)
        h[0] = 1.0
        refl = np.zeros(n)
        for d, g in taps[ch]:
            refl[int(d * 1e-3 * fs)] += g * (0.35 + 0.65 * lid)
        h += sosfilt(sos, refl)
        res[:, ch] = h
    _CACHE[key] = res
    return res


# ----------------------------------------------------------------------------
# 部屋
# ----------------------------------------------------------------------------
def _room_pair(fs=FS, room_size=1.0, seed=3):
    """ステレオの部屋のインパルス応答(直接音なし)。単位エネルギーに正規化。"""
    key = ("room", fs, room_size, seed)
    if key in _CACHE:
        return _CACHE[key]
    rng = np.random.default_rng(seed)
    rt_mid = 1.3 * room_size
    length = min(2.2 * rt_mid + 0.1, 6.0)
    n = int(length * fs)
    t = np.arange(n) / fs
    predelay = 0.012 * room_size
    # オクターブ帯域ごとの残響時間(低域は少し長く、高域は短く)
    centers = [63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
    rt_ratio = [1.25, 1.2, 1.1, 1.0, 0.95, 0.85, 0.7, 0.5, 0.35]
    out = np.zeros((n, 2))
    onset = np.clip((t - predelay) / (0.04 * room_size), 0, 1) ** 2  # 立ち上がり
    for ch in range(2):
        noise = rng.standard_normal(n)
        late = np.zeros(n)
        for fc, rr in zip(centers, rt_ratio):
            lo, hi = fc / np.sqrt(2), min(fc * np.sqrt(2), fs * 0.45)
            if lo >= hi:
                continue
            sos = butter(2, [lo, hi], "bandpass", fs=fs, output="sos")
            band = sosfilt(sos, noise)
            late += band * np.exp(-3 * np.log(10) * t / (rt_mid * rr))
        late *= onset
        # 初期反射(まばらなタップ)
        er = np.zeros(n)
        for _ in range(14):
            d = predelay + rng.uniform(0.0, 0.06 * room_size)
            i = int(d * fs)
            if i < n:
                er[i] += rng.uniform(0.3, 1.0) * rng.choice([-1, 1]) * np.exp(-d / (0.05 * room_size))
        er = sosfilt(butter(1, 7000, "lowpass", fs=fs, output="sos"), er)
        er_e = np.sqrt(np.sum(er**2)) + 1e-12
        late_e = np.sqrt(np.sum(late**2)) + 1e-12
        out[:, ch] = 0.6 * er / er_e + late / late_e
    out /= np.sqrt(np.sum(out**2) / 2)
    _CACHE[key] = out
    return out


def _total_ir(fs, wet, room_size, lid, width, brightness, seed, warmth_db=None, board=None):
    warmth_db = WARMTH_DB if warmth_db is None else float(warmth_db)
    board = _board(board)
    key = ("total", fs, wet, room_size, lid, width, brightness, seed, warmth_db, board)
    if key in _CACHE:
        return _CACHE[key]
    sb = _soundboard_pair(fs, seed, brightness=brightness, warmth_db=warmth_db, board=board)
    cab = _cabinet_pair(fs, lid)
    body = np.stack([fftconvolve(sb[:, c], cab[:, c]) for c in range(2)], axis=1)
    # ステレオ幅: M/S で調整
    m = 0.5 * (body[:, 0] + body[:, 1])
    s = 0.5 * (body[:, 0] - body[:, 1]) * width
    body = np.stack([m + s, m - s], axis=1)
    if wet > 0:
        room = _room_pair(fs, room_size)
        mono = body.mean(axis=1)
        e_body = np.sqrt(np.sum(body**2) / 2)
        rv = np.stack([fftconvolve(mono, room[:, c]) for c in range(2)], axis=1)
        rv *= wet * e_body / (np.sqrt(np.sum(rv**2) / 2) + 1e-12)
        n = max(len(body), len(rv))
        tot = np.zeros((n, 2))
        tot[: len(body)] += body
        tot[: len(rv)] += rv
    else:
        tot = body
    _CACHE[key] = tot
    return tot


# ----------------------------------------------------------------------------
# 公開関数
# ----------------------------------------------------------------------------
def knock_gain(f0, knock=None, board=None):
    """ノック(f0 の半分より下の準静的な力)にかける倍率。
    v1: f0 > 150 Hz で knock(既定 0.25)、それ以下は 1(150 Hz で段になる)
    v2: f0 が V2_KNOCK_F の間で V2_KNOCK_BASS(1.4)→ knock(既定 0.25)に対数でなめらかに下げる。
        C3〜A4 の駒はまだ響板の中ほどにあり、低いモードとよく結合する(低音の「ドン」の芯が C3 で急に消えない)。
        低音で 1 より大きいのは、弦のモデルに入っていないアクション・フレーム経由の打撃の分(V2_KNOCK_BASS)"""
    k = 0.25 if knock is None else float(knock)
    if f0 is None:
        return 1.0
    b_ = _board(board)
    if b_ != "v1" and _spec(b_)["knock"] is not None:
        bass, (a, b) = _spec(b_)["knock"]
        return float(np.interp(np.log(f0), np.log([a, b]), [bass, k]))
    return 1.0 if f0 <= 150 else k


def bridge_coupling(x, f0, knock=None, fs=FS, board=None):
    """1音ぶんの駒の力に、駒の位置による「低いモードとの結合の弱さ」をかける。

    高音の駒は響板の端に近く、低いモードの腹から外れている。f0 の半分より下
    (ハンマーが押している間の準静的な力 = ノック音)を knock_gain(f0, knock, board) 倍にする
    (knock の既定は 0.25)。和音を混ぜる前に1音ずつかけ、混ぜたものを to_audio に渡す使い方を想定。
    v1(既定): f0 が 150 Hz 以下なら何もしない。v2・v3: 倍率は knock_gain(v2 は低音で 1 より大きい)。
    """
    x = np.asarray(x, dtype=np.float64)
    if f0 is None:
        return x
    b_ = _board(board)
    if b_ == "v1" or _spec(b_)["knock"] is None:
        if f0 <= 150:
            return x
        knock = 0.25 if knock is None else knock
    else:
        knock = knock_gain(f0, knock, b_)
        if knock == 1.0:
            return x
    fc = min(0.5 * f0, fs * 0.2)
    hp = sosfilt(butter(2, fc, "highpass", fs=fs, output="sos"), x)
    return hp + knock * (x - hp)


def to_audio(x, fs=FS, wet=0.3, room_size=1.0, lid=1.0, width=1.0, brightness=0.0,
             normalize=True, tail=False, seed=7, f0=None, knock=0.25, warmth_db=None, board=None):
    """駒に加わる力 → 聞ける音(ステレオ (n, 2))。

    wet        : 部屋の残響の量(響板の音とのエネルギー比、振幅で)。0 で残響なし
    room_size  : 部屋の大きさ(残響時間と初期反射の遅れに比例)。1 = RT60 約 1.3 s
    lid        : 蓋の開き(1 = 全開、0 = 閉じる)
    width      : ステレオ幅(0 = モノラル、1 = そのまま、>1 で広げる)
    brightness : 1 kHz より上の傾きを足す [dB/oct](+ で明るく)
    normalize  : 最大振幅を 0.9 にそろえる(入力のレベルに依存しないように)
    tail       : True なら残響の尾まで含めて返す(False なら入力と同じ長さ)
    f0, knock  : 1音ずつ通すときに f0 を渡すと、駒の位置による低いモードとの結合の弱さを入れる。
                 高音の駒は響板の端に近く、低いモードの腹から外れるので、f0 の半分より下
                 (ハンマーが押している間の準静的な力 = ノック音)を knock 倍に弱める。
                 和音をまとめて通すとき(f0=None)はかけない
    warmth_db  : 100〜300 Hz のふくらみ [dB](None なら WARMTH_DB = 3)。IR のキャッシュの鍵にも入る
    board      : 響板の版 "v1" / "v2" / "v3"(None なら BOARD。既定 "v3")。IR のキャッシュの鍵にも入る
    """
    board = _board(board)
    x = np.asarray(x, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if not np.all(np.isfinite(x)):
        raise ValueError("to_audio: 入力に NaN/inf がある(弦のシミュレーションが発散している)")
    x = sosfilt(butter(2, 20, "highpass", fs=fs, output="sos"), x)  # 直流を取る
    if f0 is not None:
        x = bridge_coupling(x, f0, knock, fs, board)
    ir = _total_ir(fs, wet, room_size, lid, width, brightness, seed, warmth_db, board)
    n = len(x) + (len(ir) - 1 if tail else 0)
    y = np.stack([fftconvolve(x, ir[:, c])[:n] for c in range(2)], axis=1)
    if normalize:
        y *= 0.9 / (np.max(np.abs(y)) + 1e-12)
    return y


def save_wav(path, x, fs=FS, peak=0.9):
    """モノラル (n,) でもステレオ (n, 2) でも書ける。"""
    from scipy.io import wavfile
    x = np.asarray(x, dtype=np.float64)
    x = x / (np.max(np.abs(x)) + 1e-12) * peak
    wavfile.write(path, fs, (x * 32767).astype(np.int16))
