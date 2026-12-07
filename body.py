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

from collections import OrderedDict

import numpy as np
from numba import njit
from scipy.signal import butter, fftconvolve, sosfilt

from params import FS

# 響板・筐体・部屋の IR の表。取り出すたびに後ろへ回す(_cached)ので、前のほうほど長く使っていない。
# engine/render.py の _trim_ir_cache が前から捨てる(以前は 1 音ずつの補正の FIR も同じ表に入っていて、先に入れたものから
# 捨てたので、24 平均律などで FIR が増えると、いちばん重い響板の IR が毎回捨てられて作り直しになった)
_CACHE: OrderedDict = OrderedDict()


def _cached(key):
    """_CACHE から取り出す(なければ None)。取り出したものは最近使ったものとして後ろへ回す。"""
    try:
        _CACHE.move_to_end(key)
    except KeyError:
        return None
    return _CACHE.get(key)


# ----------------------------------------------------------------------------
# 響板
# ----------------------------------------------------------------------------
WARMTH_DB = 3.0  # 100〜300 Hz のふくらみ [dB](0 で平ら)の既定値。to_audio(warmth_db=) で音ごとに変えられる

# 響板の版。to_audio(board=) で音ごとに、ここを書き換えれば全体で選べる(bridge_coupling も従う)。
#   "v1": 以前の響板(2026-11-27 までの既定。音はビット単位で以前と同じ)
#   "v2": 低中音域を実物に寄せた響板(モードの山谷を深く・非対称に、モードの減衰を Ege ら 2013 の
#         η ≈ 2.3 % に、低い周波数ほど放射しにくい放射効率、ノックの結合を f0 になめらかに)
#   "v3": v2 のモードの響きと山谷を残し、高域の持ち上げ・中低音のドン・基音を下げる放射効率を外したもの
#         (2026-11-27 の聴き比べで決めた。BOARDS は下の BOARD_SPECS から作る)
#   "v4": v3 の高域の持ち上げを弱め(V4_LIFT)、鍵の底の音・アクションのノイズ・離鍵の音を足したもの(2026-12-01〜12-04 の既定。ruler.py で
#         Salamander Grand と比べて決めた。docs/ruler.md)
#   "v5"〜"v7": v4 + 録音から決めた伝わり方の補正(fix。下の V5_FIX など)
#   "v8": v4 + 補正を音域で切り替え(A4 までは v7 = Ravel、E5 から v6m = Iowa の中高域。音の大きさは変えない)+ 鍵ごとの
#         大きさの整音(EVEN_DB × EVEN_AMOUNT)。既定。2026-12-04
BOARD = "v8"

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
# --- v4 の定数(2026-12-01。ruler.py で Salamander Grand と比べた。docs/ruler.md) -------------------------
# 高域の持ち上げを弱める: T(f) の 400 Hz〜1.2 kHz と 1.2〜6 kHz の傾き [dB/oct](v1〜v3 は 3 と 6)。
#   v3 は 1 kHz に対して 5〜9 kHz が約 +10 dB 高く、中音域の明るさ(重心 / f0)が録音の 1.2 倍、
#   超高音の第 2・3 倍音と打鍵の雑音がキンキンした。1.5・2 で中音域の重心が録音とほぼ同じ(1.02 倍)
V4_LIFT = (1.5, 2.0)
# 打鍵の衝撃のパルス(以前の V4_THUMP。bridge_coupling(speed=) で駒の力に足していた)は、鍵の底の音(V4_KEY。跳ね返りつき)
# に置き換えて外した(2026-12-01 に入れ、すぐ置き換えた。中身は git の履歴)。
# アクションのノイズ(打鍵の「コトッ」「カタッ」。鍵・アクションの根元・キーベッドの木が鳴る音。action_noise)。
#   録音(Salamander・UAD Ravel)の打鍵音から弦の倍音を除いた残りを調べると(docs/ruler.md):
#   - 弦の打鍵とほぼ同時(最大は 5〜18 ms 後)。先触れ(鍵が下がる音)は打鍵の音より 30〜40 dB 小さい
#   - 左右の相関が小さい(高音で 0.05〜0.13、中音で 0.2〜0.5。弦の倍音は 0.5〜0.98)。弦とは別の場所から、広がって鳴る
#   - 帯域の重心は音の高さとともに上がる(角の周波数 C4 で約 400 Hz、C7 で約 2 kHz。そこから上は −12 dB/oct くらい)
#   - 決まった音の高さの山はなく、0.1〜0.15 s で 20 dB 落ちる。強く弾いても弦の音ほどは大きくならない
#   そこで、左右で別々の雑音の短い破裂を、木の空間のような密な響きに通したステレオの音を作り、響板を通さず(弦とは別の
#   経路で)部屋の響きだけをかけて足す(perform.body_part の N)。弦の力と同じ響板に通すと、弦と同じ場所から鳴って
#   「弦とノイズが離れていない」と聴いた。
#   途中の版(2026-12-01〜02)では、ハンマーが弦を叩く力そのもの(Bank 2000 の F_S + g·F_H)や、決まった周波数の共振の
#   束を響板に足していたが、「硬い板を叩いたよう・金属っぽい・音程感がある」と聴いたのでやめた。
#   ただし、響板を通さない分だけにすると「ノイズがノイズすぎて、弦の成分が足りない(まとまりがない)」と聴いた。
#   そこで土台は響板を通す分(V4_ACTION_BOARD。弦と一緒に響板で鳴る、まとまりのある「コトッ」)にして、
#   響板を通さず左右に広がる分(V4_ACTION)を少し足す。
V4_ACTION_BOARD = dict(
    # 音域ごとの量(f0, 倍率)。間は log f0 で直線、範囲の外は端の値(A3 より下はなし)
    level=((220.0, 0.0), (440.0, 0.6), (1046.5, 1.0), (2093.0, 0.8), (4186.0, 0.8)),
    gain=2.4,             # 全体の倍率(速さ 2.26 m/s のとき。駒の力の単位。2026-12-02 に聴いて選んだ版)
    speed_exp=1.3,        # 速さの指数
    pre_s=0.025, pre_exp=0.5, pre_gain=0.3,   # 先触れ(打鍵の 8〜35 ms 前、打鍵の瞬間に対して 0.3 倍)
    burst_s=0.006,        # 破裂の長さ(指数減衰の時定数)[s]
    # 木の空間の響き: (下 [Hz], 上 [Hz], 高さ [dB], T60 [s])。2026-12-02 に聴いて選んだ「低め・中くらい」の版
    bands=((70.0, 900.0, 0.0, 0.15), (900.0, 2000.0, -15.0, 0.08)),
    # 響きの全体にかけるローパス (遮断 [Hz], 次数)。帯域を区切る 2 次のフィルタのすそが高い帯域に漏れ、響板の高域の傾きで
    # 持ち上がって、速いスタッカートが「カサカサ」と聞こえた(弦の音は高音のローパスで 8 kHz より上がほとんどないので、
    # ノイズの 4〜16 kHz がむき出しになる)。録音のノイズは 2〜4 kHz で低い帯域より 25〜30 dB 下
    lp=(1200.0, 4),
)
V4_ACTION = dict(
    # 音域ごとの量(f0, 倍率)。間は log f0 で直線、範囲の外は端の値(A3 より下はなし)
    #   形は録音 2 つ(Salamander・Ravel)の打鍵まわりのノイズの量に合わせたもの。量は gain で全体に下げる
    level=((220.0, 0.0), (440.0, 0.49), (1046.5, 0.58), (2093.0, 0.15), (4186.0, 0.22)),
    gain=30.0 * 0.125,    # 全体の倍率(速さ 2.26 m/s のとき。音の単位: CAL_GAIN をかける前の to_audio の出力と同じ。
                          # 録音に合わせた量(30)の 0.125 倍 = −18 dB。2026-12-02 に −18・−12・−6 dB を聴いて選んだ。
                          # 多いと破裂の「バリッ」が歪みのように聞こえる)
    speed_exp=1.3,        # 速さの指数
    corner=((261.6, 400.0), (440.0, 800.0), (1046.5, 1000.0), (2093.0, 2500.0), (4186.0, 3000.0)),  # 帯域の角 [Hz]
    pre_s=0.025,          # 先触れが打鍵より前に出る時間 [s](速さ 2.26 m/s のとき。遅いほど早く出る)
    pre_exp=0.5,          # 先触れの時間の速さの指数(pre = pre_s·(2.26 / 速さ)^pre_exp、8〜35 ms)
    pre_gain=0.03,        # 先触れの大きさ(打鍵の瞬間に対して。録音では 30〜40 dB 小さい)
    burst_s=0.006,        # 破裂の長さ(指数減衰の時定数)[s]
    t60=(0.25, 0.10),     # 木の空間の響きの T60 [s](角の半分より下, 上)
    lp_order=4,           # 角のローパスの次数(2 次だと高い帯域が残って「カサカサ」と聞こえた)
)
# 鍵の底の音と離鍵の音(アクションの低い「ゴトッ」「コトコトッ」。key_force・release_force)。
#   ピアノのアクションの音のサンプル(鍵を押した音・離した音。弦を止めてアクションの近くで録ったもの。数値の目安だけに使う)
#   を調べると(docs/ruler.md):
#   - 押した音: 主な「ゴトッ」(鍵が底に当たる)の 46〜52 ms 前に小さな「カチッ」(−19〜−23 dB)。跳ね返りがはっきりあるのは
#     3 つのうち 1 つ(50 ms 後に −2 dB)で、ほかは 0.26〜0.49 s 後の小さな音(−17〜−28 dB)だけ。「ゴトッ」1 つは低く
#     (63〜250 Hz がほとんど、重心 110〜270 Hz)、0.11〜0.2 s で 20 dB 落ちる
#   - 離した音: 「コトッ」1 回(0.2〜0.3 s 後にもう 1 回小さいのがあるものも)。帯域は押した音と同じくらい低い
#   (最初は 2 ms ごとの音量で山を数えて「跳ね返りが何回も続く」と読んだが、低い音の波そのものの揺れを数えていた。
#   2026-12-02 に包絡をなめらかにして数え直した。跳ね返りを何回も入れた版は「中音でゴツゴツ」「離鍵がぎゅむぎゅむ」と聴いた)
#   どちらも駒の力として響板に足す(V4_THUMP の 1 回のパルスはこれに置き換えた)。事象 1 つは、低い「ゴトッ」(Hann、thud_s)と
#   小さな「コツ」(短い Hann、tick)の和(響きは響板が作る)。時刻と大きさには、音ごとに決まった小さなゆらぎを入れる。
#   量は聴き比べで決めた(押す音は以前の V4_THUMP の −10 dB、離す音はさらに小さく)。
V4_KEY = dict(
    amp=1.9,              # 主な「ゴトッ」の振幅 [N](速さ 2.26 m/s のとき。以前の V4_THUMP(6 N)の −10 dB)
    speed_exp=1.2,        # 速さの指数
    # 主な「ゴトッ」の時刻の、弦の打鍵に対するずれ [s](速さ [m/s] ごと。間は直線)。弱く弾くと鍵が底に当たるのは
    # ハンマーが弦に当たったあと、強く弾くと前(Askenfelt & Jansson の講義、mf でほぼ同時、p で最大 約 20 ms 遅れ)
    offset=((0.6, 0.015), (1.0, 0.010), (2.26, 0.0), (5.5, -0.005)),
    click=(-0.048, 0.09),  # 先触れの「カチッ」(主な音に対する時刻 [s], 大きさ)。指と鍵・鍵が動き出す音
    thud_s=0.008,         # 「ゴトッ」の長さ [s]
    tick=(0.0012, 0.25),  # 「コツ」の長さ [s] と大きさ(「ゴトッ」に対して)
    # 跳ね返り: (主な音からの間隔 [s], 大きさ [dB])
    bounces=((0.050, -8.0),),
    jitter=(0.004, 1.0),  # 跳ね返りの時刻 [s] と大きさ [dB] のゆらぎ(標準偏差)
)
V4_RELEASE = dict(
    amp=0.5,              # 「コトッ」の振幅 [N](押す音の主な「ゴトッ」の約 −12 dB。強さによらない)
    thud_s=0.008,
    tick=(0.0012, 0.15),
    # 事象: (前の事象からの間隔 [s], 大きさ [dB])。最初の事象は鍵を離した瞬間
    events=((0.0, 0.0),),
    jitter=(0.004, 1.0),
)
# 高音の弦の力の高い倍音を落とす 4 次のローパス(bridge_coupling)。遮断 = k·f0、k は C6 で 5.0、C7 で 1.35、C8 で 1.3(log f0 で直線)、
#   C6 より下は 5.0·(1046.5/f0)³、700 Hz より下はなし。録音の C7・C8 の第 2 倍音(4〜16 kHz)は基音より 30〜50 dB 下だが、
#   版 5 は 15〜20 dB 下までしか下がらなかった(強くかけすぎるとこもるので、C6 はほとんどかけない)。
#   (C6 の k, C8 の k, 次数, かけ始める f0)
#   2026-12-02: C7 の第 2 倍音が録音 2 つより 15 dB ほど強く(基音の −21 dB、録音は −35〜−41 dB)、「最高音がきつい」と
#   聴いたので、C7 で 1.35·f0、C8 で 1.3·f0 まで下げた(4 次で第 2 倍音が約 −15 dB、基音は −0.5 dB くらい)
#   ((f0, k) の点(C6 から上。間は log f0 で直線), 次数, かけ始める f0)
V4_TREBLE_LP = (((1046.5, 5.0), (2093.0, 1.35), (4186.0, 1.3)), 4, 700.0)

BOARD_SPECS["v4"] = dict(BOARD_SPECS["v3"], lift=V4_LIFT,
                         action=V4_ACTION, action_board=V4_ACTION_BOARD, treble_lp=V4_TREBLE_LP,
                         key=V4_KEY, release=V4_RELEASE)
# v4 の低音の弦の力にかけていたローパス(以前の V4_BASS_LP。遮断を速さに比例)は外した(2026-12-02。中身は git の履歴)。Salamander の低音の明るさに合わせて入れたが、低音の縦振動
# (基音の 15〜17 倍、A1 で 800 Hz〜)まで消して「アップライトのミュートペダルのよう」にこもっていた。縦振動を物理どおりに
# した(strings.NONLINEAR = "physical")うえで、ローパスなしを UAD Ravel と聴き比べて選んだ

# --- v5 の候補(2026-12-03): v4 + 録音から決めた伝わり方の補正 -------------------------------------------------
# 単音を倍音ごとの大きさに分けて(hybrid_lab.py)、「録音 − physpiano」を全音域 12 音 × pp・mf・ff × 録音 2 つ(Salamander・
# UAD Ravel)で集めると、倍音の番号ではなく周波数の関数としてそろった(強さでも変わらない = ハンマーではない)。
# 低音の単音で倍音の大きさだけを録音のものに入れ替えると(hybrid_lab の P+S)録音らしくなり、逆にすると安っぽくなった。
#   - 25〜70 Hz は −6〜−7 dB(80 Hz より下は板の表と裏で打ち消し合って放射されない。Suzuki 1986)
#   - 70〜130 Hz は +4〜+9 dB(C2 の基音が強すぎ、A2 の基音が弱すぎた。Salamander は +13、Ravel は +3〜5 dB)
#   - 260〜400 Hz は −4 dB(低音の第 3〜6 倍音)、400 Hz〜4.5 kHz はほぼ 0
#   - 4.5 kHz より上は +8(5 kHz)・+12(7 kHz)・+27〜31 dB(8〜13 kHz)。8 kHz より上は弦の力の時点で 20〜50 dB 弱く
#     (ハンマーと弦の励振)、ここで全部は戻さない(+18 dB で止める)。物理としての直し先は別に決める
#   (周波数 [Hz], dB)。対数の周波数で折れ線
V5_FIX = ((30.0, -6.0), (60.0, -6.5), (80.0, 4.0), (110.0, 8.0), (150.0, 2.0), (220.0, -1.0), (330.0, -4.0),
          (500.0, 0.0), (4000.0, 0.0), (5200.0, 8.0), (7000.0, 12.0), (10000.0, 18.0), (16000.0, 18.0))
BOARD_SPECS["v5"] = dict(BOARD_SPECS["v4"], fix=V5_FIX)

# --- v6 の候補(2026-12-03): Steinway B(University of Iowa MIS、弦の 20 cm 上のマイク)に合わせた補正 -----------------
# 半音ずつの mf(A1〜C5)と 12 音の pp・ff で「Iowa − physpiano(v4 の響板)」を 1/6 オクターブごとにまとめた中央値を
# なめらかにしたもの。Salamander・Ravel(v5)と違うのは、2.2〜4.4 kHz が −4〜−8 dB(まろやかさ)、0.9〜2 kHz が +2〜+5 dB、
# 低域が少ない(70 Hz より下 −10〜−18、110〜170 Hz −3〜−8 dB。マイクが弦に近いことの影響もありうる)。
# 8 kHz より上は録音の雑音が倍音より大きく測れないので、v5 と同じ +18 dB で止める。
#   v6  : 全帯域を Iowa に
#   v6m : 中高域(250 Hz より上)を Iowa に、低域は v5(Salamander・Ravel)のまま
V6_FIX = ((40.0, -15.0), (60.0, -12.0), (90.0, -6.0), (130.0, -5.0), (170.0, -2.0), (250.0, 0.0), (330.0, -1.0),
          (430.0, -4.0), (600.0, 0.0), (900.0, 2.0), (1300.0, 3.0), (1900.0, 3.0), (2400.0, -3.0), (3000.0, -6.0),
          (3800.0, -6.0), (4600.0, -2.0), (5500.0, 4.0), (7000.0, 10.0), (8700.0, 15.0), (10000.0, 18.0), (16000.0, 18.0))
V6M_FIX = tuple(p for p in V5_FIX if p[0] < 250.0) + tuple(p for p in V6_FIX if p[0] >= 250.0)
BOARD_SPECS["v6"] = dict(BOARD_SPECS["v4"], fix=V6_FIX)
BOARD_SPECS["v6m"] = dict(BOARD_SPECS["v4"], fix=V6M_FIX)

# --- v7 の候補(2026-12-03): UAD Ravel(雑音のない Steinway B の音源)に合わせた補正 ----------------------------------
# Iowa は弦の 20 cm 上の 2 本のマイク・16 bit の DAT で、雑音の床が −71 dBFS(mf の音の約 50 dB 下)、左右でうなりの位相が
# 違う(モノに混ぜると A1 で揺れが 2 → 3.6 dB に増える)。そこで、聴いて「クリーン」と言われた Ravel だけで同じ曲線を作った
# (11 音 × 強さ 5 段。1 音の 1 倍音だけから来る深い谷 — 163・288 Hz・2.5 kHz — は打弦位置などその音に固有なので、ならして外した)。
# Iowa と共通: 2.5〜3.5 kHz のへこみ(まろやかさ)、1.4〜1.8 kHz の山、300〜400 Hz を少し下げる。Iowa と違う: 110〜130 Hz は +8 dB。
V7_FIX = ((40.0, -6.0), (60.0, -2.0), (80.0, 4.0), (115.0, 8.0), (150.0, 3.0), (210.0, -3.0), (300.0, -6.0), (400.0, -5.0),
          (520.0, 3.0), (700.0, -2.0), (1000.0, -1.0), (1500.0, 4.0), (1800.0, 3.0), (2200.0, -2.0), (2800.0, -4.0),
          (3400.0, -5.0), (4000.0, 0.0), (4700.0, 4.0), (5500.0, 5.0), (6500.0, 8.0), (8000.0, 12.0), (10000.0, 18.0),
          (16000.0, 18.0))
BOARD_SPECS["v7"] = dict(BOARD_SPECS["v4"], fix=V7_FIX)

# --- v8 の候補(2026-12-04): 音域で補正を切り替える ------------------------------------------------------------------
# 聴き比べで「低音・中音は v7(Ravel)、中高音は v6m(Iowa)、高音はどちらも同じくらい」と言われた。響板全体には v7 をかけ、
# 1 音ずつ(bridge_coupling)に「v6m − v7」(250 Hz より上だけ)を w(鍵)倍してかける。w は NOTE_FIX_KEYS の 2 つの鍵の間で
# 0 → 1(鍵の番号で直線)。駒の位置で伝わり方が違う(低音駒と高音駒、響板の端からの距離)ことの、いちばん簡単な形。
NOTE_FIX_KEYS = (69.0, 76.0)    # A4 まで v7、E5 から v6m
# 1 音ずつの補正で音の大きさを変えない(既定。2026-12-04)。False だと E5〜B5 が v7 より 1.4〜3 dB 大きくなり、
#   旋律(雨だれの F5・D♭5 など)が「前に張り付き気味で浮く」と言われた
NOTE_FIX_NEUTRAL = True
# 鍵ごとの大きさの整音(既定 0.7。2026-12-04。響板の版に even があるもの = v8・v9 だけに効く): EVEN_DB = ((MIDI, dB), ...) は「鍵ごとの大きさ(mf、K 特性の 0〜0.4 s)の、
#   ±4 半音でならした線からのずれ」(evenness_lab.py で測る)。1 音ずつ −EVEN_AMOUNT × ずれ をかける(間の高さは log f で直線)。
#   ずれは響板のモードの山谷に基音が乗るかどうかで決まり、隣の鍵と 3〜9 dB 違うことがある(D♯5 −6.8、F5 +2.2 など)
# 2026-12-04 に版 6(中音のフェルト 0.6・弦の硬さ Iowa)・響板 v8(NOTE_FIX_NEUTRAL = True)で測った値
EVEN_DB = ((21, -0.1), (22, 1.7), (23, -1.9), (24, 0.1), (25, -1.7), (26, 0.2), (27, -1.9), (28, 3.1), (29, 1.5),
           (30, 2.5), (31, 4.1), (32, -0.5), (33, -0.7), (34, 0.5), (35, -1.4), (36, 0.4), (37, -0.0), (38, 1.7),
           (39, -0.3), (40, -0.4), (41, -2.8), (42, 2.4), (43, 1.8), (44, -1.7), (45, -1.0), (46, 0.9), (47, -0.1),
           (48, 0.1), (49, 0.5), (50, 2.2), (51, 0.1), (52, -0.2), (53, -1.7), (54, -0.3), (55, 0.4), (56, 0.0),
           (57, -1.6), (58, 2.5), (59, 0.5), (60, -1.1), (61, 1.9), (62, -2.1), (63, -4.2), (64, -0.5), (65, 1.0),
           (66, -0.8), (67, -0.9), (68, 1.3), (69, 0.1), (70, 3.8), (71, 1.0), (72, -0.9), (73, 4.4), (74, -2.8),
           (75, -6.0), (76, -0.3), (77, 1.7), (78, 1.0), (79, -1.6), (80, -0.3), (81, 0.5), (82, 0.0), (83, -1.6),
           (84, 4.4), (85, -4.1), (86, -3.9), (87, -0.1), (88, 5.4), (89, 2.4), (90, 1.7), (91, -1.6), (92, 1.4),
           (93, 7.0), (94, -3.1), (95, 2.0), (96, -1.2), (97, 0.5), (98, 0.8), (99, -3.1), (100, 1.9), (101, -4.5),
           (102, -0.6), (103, 0.1), (104, -4.9), (105, -2.4), (106, 4.5), (107, 0.4), (108, 3.4))
EVEN_AMOUNT = 0.7
# 響板の左右の相関(モードごとの左右の重みの相関 ρ。300 Hz と 3 kHz の値、間は log f で直線、外は端の値)。
#   録音(Iowa・Salamander)の中音域の左右の相関は 100 Hz〜2 kHz で −0.3〜−0.4、physpiano は 0.6(2026-12-04)
STEREO_RHO = (0.9, 0.3)
# ノック(f0 の半分より下の準静的な力)の、中高音での倍率(knock_gain の knock の既定)
KNOCK_HI = 0.25
# 響板の応答の位相(2026-12-04 の候補): False = 山谷を整えたあと最小位相で作り直す(以前どおり。左右の位相がそろい、
#   STEREO_RHO によらず中音域の左右の相関が 0.7〜0.8 になる)。True = モードを足した応答の位相(左右で別々)を残し、
#   大きさだけを補正(最小位相のフィルタ)で同じ目標に合わせる
MODAL_PHASE = False
BOARD_SPECS["v8"] = dict(BOARD_SPECS["v4"], fix=V7_FIX, note_fix=(V6M_FIX, V7_FIX), even=True)
# --- v9 の候補(2026-12-04): v8 の 110〜130 Hz の山(Ravel に合わせた +8 dB)を +3 dB に。Iowa の A1〜B2 では physpiano が
# 90〜143 Hz で +6〜+11 dB 多かった(「低音が垢抜けない」)。250 Hz より上と 1 音ずつの補正は v8 と同じ
V9_FIX = tuple((f, {80.0: 2.0, 115.0: 3.0, 150.0: 1.0}.get(f, g)) for f, g in V7_FIX)
BOARD_SPECS["v9"] = dict(BOARD_SPECS["v4"], fix=V9_FIX, note_fix=(V6M_FIX, V7_FIX), even=True)
# --- v10 の候補(2026-12-08): UAD Ravel を使わずに作り直した補正(Iowa・Salamander・物理だけ) ----------------------------
# 公開の前に、v8 の補正から市販の音源(UAD Ravel)を測った値をなくすための候補。どれを既定にするかは未定(聴き比べ待ち)。
# 作り方は board_fix_lab.py(v5・v6 の作り方を書き起こしたもの): 「録音 − physpiano(v4 の響板、今の既定の弦)」を倍音ごとに
# 集め(Iowa の全部 66 音と Salamander の 12 音 × pp・mf・ff)、1/6 オクターブごとの中央値を 1/2 オクターブでならした。
# 下の点は python board_fix_lab.py curve の出力をそのまま写したもの(手で直した点はない)。v6 のときと違うのは:
#   - 左右を別々に測ってパワーで平均した(モノに混ぜない)。Iowa は左右でうなりの位相が違い、モノに混ぜると 110〜125 Hz が
#     6〜10 dB 低く測れていた(v6 の「110〜170 Hz が −3〜−8 dB」の多くはこれ)
#   - 雑音の床(同じ窓で測った、打鍵の前と最後の 1 秒)より 15 dB 上の倍音だけを使った。Iowa は 6 kHz より上で残る倍音が少ない
#   - 測れない帯域(2 台とも 9 kHz より上。Iowa だけなら 56 Hz より下も)は、測れた端の値で平らにのばした(ほかの版の値は写さない)
# 2 台は 250 Hz より下でよく合う(56〜62 Hz が −10〜−14、110 Hz が +4〜+9、140〜250 Hz が −2〜−5 dB。110 Hz の山は
# 2 台のほとんどの音でそろうので、physpiano の響板の側の谷)。中高域は違う(Salamander = Yamaha C5 は 300 Hz〜1 kHz が −5〜−11、
# 3〜4.5 kHz が +3〜+4。Iowa = Steinway B は 1.1〜1.8 kHz が +2〜+3、2.5〜4 kHz が −2〜−4)。
#   V10_FIX  : 中高域(300 Hz〜4.5 kHz)は Iowa、低域(150 Hz より下)と高域(6.3 kHz より上)は 2 台を合わせて当てはめたもの
#              (Iowa は高域で雑音の床より上の倍音が少なく、低域は 2 台がそろうので 2 台で数を増やす)
#   V10B_FIX : Iowa だけ(高域は v10 より 3〜5 dB 低い)
#   V10C_FIX : 2 台を合わせて当てはめたもの(全帯域。中音域が v10 より少し低く、2.5〜4 kHz のへこみがない)
# 1 音ずつの補正(A4 → E5 で 0 → 1)の上側は V6_FIX(Iowa)。250 Hz より上は V6M_FIX と同じなので、E5 から上の色は v8 と同じ。
# 整音の表 EVEN_DB は v8 で測ったものをそのまま使う(測り直すかは、聴いて決めてから)
V10_FIX = ((31.0, -14.5), (56.0, -12.0), (62.0, -10.0), (70.0, -5.0), (79.0, -2.0), (110.0, 4.0), (120.0, 2.0), (140.0, -3.0),
           (200.0, -1.5), (220.0, -4.0), (250.0, -2.0), (280.0, -1.5), (400.0, -3.0), (560.0, 1.5), (630.0, 0.0), (790.0, 0.0),
           (1400.0, 2.5), (3600.0, -3.5), (4000.0, -2.5), (4500.0, 0.0), (7100.0, 6.0), (8000.0, 8.5), (9000.0, 10.0),
           (16000.0, 10.0))
V10B_FIX = ((31.0, -10.0), (56.0, -10.0), (62.0, -8.5), (99.0, 2.0), (110.0, 2.5), (120.0, 1.0), (140.0, -4.5), (200.0, -2.0),
            (220.0, -4.0), (250.0, -2.0), (280.0, -1.5), (400.0, -3.0), (560.0, 1.5), (630.0, 0.0), (790.0, 0.0), (1400.0, 2.5),
            (3600.0, -3.5), (4000.0, -2.5), (5000.0, 1.5), (5700.0, 0.5), (7100.0, 1.0), (8000.0, 5.5), (9000.0, 6.0),
            (16000.0, 6.0))
V10C_FIX = ((31.0, -14.5), (56.0, -12.0), (62.0, -10.0), (70.0, -5.0), (79.0, -2.0), (110.0, 4.0), (120.0, 2.0), (140.0, -3.0),
            (200.0, -1.5), (220.0, -4.5), (250.0, -2.5), (400.0, -5.0), (560.0, 1.0), (710.0, -2.0), (890.0, -1.0), (1000.0, 1.0),
            (1300.0, 2.5), (2500.0, 0.0), (4000.0, 0.0), (7100.0, 6.0), (8000.0, 8.5), (9000.0, 10.0), (16000.0, 10.0))
BOARD_SPECS["v10"] = dict(BOARD_SPECS["v4"], fix=V10_FIX, note_fix=(V6_FIX, V10_FIX), even=True)
BOARD_SPECS["v10b"] = dict(BOARD_SPECS["v4"], fix=V10B_FIX, note_fix=(V6_FIX, V10B_FIX), even=True)
BOARD_SPECS["v10c"] = dict(BOARD_SPECS["v4"], fix=V10C_FIX, note_fix=(V6_FIX, V10C_FIX), even=True)
BOARDS = ("v1",) + tuple(BOARD_SPECS)


def _fix_db(points, f):
    """[(Hz, dB), ...] を対数の周波数で折れ線にした値(外側は端の値。_makeup_fir と同じ)"""
    return np.interp(np.log(np.maximum(f, 1.0)), np.log([p[0] for p in points]), [p[1] for p in points])


# 1 音ずつの補正の FIR の表(IR の表 _CACHE とは分ける。鍵は音の高さを 0.1 Hz に丸めたものなので、微分音の曲では数が増える)。
# 1 つ 32 KB。使っていない順に捨てる
_NOTE_FIX_CACHE: OrderedDict = OrderedDict()
_NOTE_FIX_MAX = 512


def note_fix_fir(f0, fs=FS, board=None):
    """1 音ぶんの補正(v8 の note_fix)の最小位相 FIR。かけないなら None"""
    b_ = _board(board)
    nf = None if (b_ == "v1" or f0 is None) else _spec(b_).get("note_fix")
    if not nf:
        return None
    m = 69.0 + 12.0 * np.log2(float(f0) / 440.0)
    k0, k1 = NOTE_FIX_KEYS
    w = round(float(np.clip((m - k0) / (k1 - k0), 0.0, 1.0)), 2)
    if w <= 0.0:
        return None
    f0r = round(float(f0), 1) if NOTE_FIX_NEUTRAL else None
    key = ("note_fix", b_, fs, w, NOTE_FIX_KEYS, f0r)
    h = _NOTE_FIX_CACHE.get(key)
    if h is not None:
        try:
            _NOTE_FIX_CACHE.move_to_end(key)
        except KeyError:
            pass
        return h
    hi, lo = nf
    fr = np.geomspace(20.0, fs / 2, 200)
    d = w * (_fix_db(hi, fr) - _fix_db(lo, fr)) * (fr >= 250.0)
    if NOTE_FIX_NEUTRAL:
        # 音の大きさは変えない: 第 1〜8 倍音(重み 1/n²)でならした補正の dB を引く
        n = np.arange(1, 9)
        fn = n * float(f0)
        fn, wn = fn[fn < 0.45 * fs], (1.0 / n ** 2)[fn < 0.45 * fs]
        dn = w * (_fix_db(hi, fn) - _fix_db(lo, fn)) * (fn >= 250.0)
        d = d - 10 * np.log10(np.sum(wn * 10 ** (dn / 10)) / np.sum(wn))
    h = _makeup_fir(fs, list(zip(fr, d)), ntaps=4095, grid=4097)
    _NOTE_FIX_CACHE[key] = h
    while len(_NOTE_FIX_CACHE) > _NOTE_FIX_MAX:
        try:
            _NOTE_FIX_CACHE.popitem(last=False)
        except KeyError:
            break
    return h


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
    s_mid, s_hi = (3.0, 6.0) if board == "v1" else _spec(board).get("lift", (3.0, 6.0))
    db += np.clip(np.log2(f / 400.0), 0, np.log2(1200 / 400)) * s_mid   # 400 Hz〜1.2 kHz で +3 dB/oct(v4 は V4_LIFT)
    db += np.clip(np.log2(f / 1200.0), 0, np.log2(6000 / 1200)) * s_hi  # 1.2〜6 kHz で +6 dB/oct(キラッとした帯域)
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
    if MODAL_PHASE:
        hc = _min_phase(np.clip(new_db - mag, -40.0, 40.0), nfft, -60.0)
        return np.fft.irfft(H * np.fft.rfft(hc, nfft), nfft)[: int((out_len or 2.0) * fs)]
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
    hit = _cached(key)
    if hit is not None:
        return hit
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


def _makeup_fir(fs, points, ntaps=2047, grid=512):
    """周波数ごとの音量合わせ [(Hz, dB), ...] の最小位相 FIR(対数の周波数で折れ線、外側は端の値)。
    grid は設計に使う周波数の点の数(0〜fs/2 を等間隔)。512 だと 47 Hz おきで、100 Hz より下の形は潰れる"""
    from scipy.signal import firwin2, minimum_phase
    fr = np.linspace(0, fs / 2, grid)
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
    key = ("sb", board, fs, seed, length, brightness, warmth_db) + (() if STEREO_RHO == (0.9, 0.3) and not MODAL_PHASE
                                                                     else (STEREO_RHO, MODAL_PHASE))
    hit = _cached(key)
    if hit is not None:
        return hit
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
    rho = np.interp(np.log(fm), np.log([300.0, 3000.0]), list(STEREO_RHO))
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
    if sp.get("fix"):
        # v5: 録音から決めた伝わり方の補正(V5_FIX)。全体の大きさは 400 Hz〜4 kHz の 0 dB のところで変わらない
        fx = _makeup_fir(fs, sp["fix"], ntaps=16383, grid=16385)   # 低域(30〜150 Hz)の形を出すため細かく・長く
        out = np.stack([fftconvolve(out[:, c], fx)[: len(out)] for c in range(2)], axis=1)
    _CACHE[key] = out
    return out


# ----------------------------------------------------------------------------
# 筐体・蓋の初期反射
# ----------------------------------------------------------------------------
def _cabinet_pair(fs=FS, lid=1.0):
    key = ("cab", fs, lid)
    hit = _cached(key)
    if hit is not None:
        return hit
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
    hit = _cached(key)
    if hit is not None:
        return hit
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
    key = ("total", fs, wet, room_size, lid, width, brightness, seed, warmth_db, board) + (
        () if STEREO_RHO == (0.9, 0.3) and not MODAL_PHASE else (STEREO_RHO, MODAL_PHASE))
    hit = _cached(key)
    if hit is not None:
        return hit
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
    k = KNOCK_HI if knock is None else float(knock)
    if f0 is None:
        return 1.0
    b_ = _board(board)
    if b_ != "v1" and _spec(b_)["knock"] is not None:
        bass, (a, b) = _spec(b_)["knock"]
        return float(np.interp(np.log(f0), np.log([a, b]), [bass, k]))
    return 1.0 if f0 <= 150 else k


_ACTION_CACHE: dict = {}


# アクションのノイズ(action_noise・action_force)の先触れが打鍵より前に出る時間の範囲 [s](遅く弾くほど長い)
ACTION_PRE_RANGE = (0.008, 0.035)


def max_pre_s(board=None) -> float:
    """打鍵より前から鳴る音(アクションのノイズの先触れ・鍵の底の音の先触れの「カチッ」)の、いちばん長い先触れ [s]。
    どの音・強さでも、打鍵のこれより前からは鳴らない。響板の版にどちらもなければ 0(v1〜v3)。
    engine/render.py の change_time が、「変更より前は前の版の本番と同じ」の境目をこの分だけ前にずらすのに使う。"""
    b_ = _board(board)
    if b_ == "v1":
        return 0.0
    sp = _spec(b_)
    out = ACTION_PRE_RANGE[1] if (sp.get("action") or sp.get("action_board")) else 0.0
    k = sp.get("key")
    if k:
        # key_force: いちばん早い事象(先触れの「カチッ」か主な音)の時刻 + 主な音のずれ(強く弾くほど前。端の値で止まる)
        out = max(out, -(min(k["click"][0], 0.0) + min(o for _, o in k["offset"])))
    return float(out)


def _spec_key(d):
    """版の中身(V4_ACTION などの dict)をキャッシュの鍵にする形: 中身の文字。以前は id(dict) で、dict を作り直して
    同じ id が使い回されたときや、その場で書き換えたときに、前の中身で作った音を返した"""
    return repr(d)


def _pts(pts, f0):
    return float(np.interp(np.log(f0), np.log([f for f, _ in pts]), [a for _, a in pts]))


def action_noise(f0, speed, fs=FS, board=None):
    """アクションのノイズ(V4_ACTION)→ (pre, ステレオの音 (n, 2))。音は打鍵の pre サンプル前から始まる(響板を通さない)。
    響板の版に action がない(v3 まで)か、その音域で量が 0 なら None。乱数は (f0, 速さ) で決まる(同じ音はいつも同じ)。"""
    b_ = _board(board)
    ac = None if (b_ == "v1" or speed is None or f0 is None) else _spec(b_).get("action")
    if not ac or speed <= 0:
        return None
    lv = _pts(ac["level"], f0)
    if lv <= 0:
        return None
    key = (b_, round(float(f0), 2), round(float(speed), 4), fs, _spec_key(ac))
    if key in _ACTION_CACHE:
        return _ACTION_CACHE[key]
    rng = np.random.default_rng([int(round(f0 * 100)), int(round(speed * 1000))])
    pre = int(np.clip(ac["pre_s"] * (2.26 / speed) ** ac["pre_exp"], *ACTION_PRE_RANGE) * fs)
    nb = int(ac["burst_s"] * 6 * fs)
    tb = np.arange(nb) / fs
    env = (1 - np.exp(-tb / 0.0005)) * np.exp(-tb / ac["burst_s"])
    fc = min(_pts(ac["corner"], f0), 0.4 * fs)
    t_lo, t_hi = ac["t60"]
    n_ir = int(t_lo * 1.2 * fs)
    t = np.arange(n_ir) / fs
    lp = butter(int(ac.get("lp_order", 2)), fc, "lowpass", fs=fs, output="sos")
    hp = butter(2, 60.0, "highpass", fs=fs, output="sos")
    split = butter(2, 0.5 * fc, "lowpass", fs=fs, output="sos")
    chans = []
    for _ in range(2):   # 左右で別々の雑音(左右の相関を小さく)
        e = np.zeros(pre + nb)
        e[:nb] += ac["pre_gain"] * rng.standard_normal(nb) * env
        e[pre:pre + nb] += rng.standard_normal(nb) * env
        w = rng.standard_normal(n_ir)
        low = sosfilt(split, w)
        ir = low * np.exp(-t * 6.91 / t_lo) + (w - low) * np.exp(-t * 6.91 / t_hi)
        ir = sosfilt(hp, sosfilt(lp, ir))
        ir /= np.sqrt(np.sum(ir ** 2))
        chans.append(fftconvolve(e, ir))
    y = np.stack(chans, axis=1) * (ac["gain"] * lv * (speed / 2.26) ** ac["speed_exp"])
    if len(_ACTION_CACHE) > 2048:
        _ACTION_CACHE.clear()
    _ACTION_CACHE[key] = (pre, y)
    return pre, y


def action_force(f0, speed, fs=FS, board=None):
    """アクションのノイズのうち響板を通す分(V4_ACTION_BOARD)→ (pre, 駒の力の列)。力の列は打鍵の pre サンプル前から。
    響板の版に action_board がないか、その音域で量が 0 なら None。乱数は (f0, 速さ) で決まる。"""
    b_ = _board(board)
    ac = None if (b_ == "v1" or speed is None or f0 is None) else _spec(b_).get("action_board")
    if not ac or speed <= 0:
        return None
    lv = _pts(ac["level"], f0)
    if lv <= 0:
        return None
    key = ("board", b_, round(float(f0), 2), round(float(speed), 4), fs, _spec_key(ac))
    if key in _ACTION_CACHE:
        return _ACTION_CACHE[key]
    rng = np.random.default_rng([int(round(f0 * 100)), int(round(speed * 1000)), 1])
    pre = int(np.clip(ac["pre_s"] * (2.26 / speed) ** ac["pre_exp"], *ACTION_PRE_RANGE) * fs)
    nb = int(ac["burst_s"] * 6 * fs)
    tb = np.arange(nb) / fs
    env = (1 - np.exp(-tb / 0.0005)) * np.exp(-tb / ac["burst_s"])
    e = np.zeros(pre + nb)
    e[:nb] += ac["pre_gain"] * rng.standard_normal(nb) * env
    e[pre:pre + nb] += rng.standard_normal(nb) * env
    n = int(max(b[3] for b in ac["bands"]) * 1.2 * fs)
    t = np.arange(n) / fs
    w = rng.standard_normal(n)
    ir = np.zeros(n)
    for lo, hi, db, t60 in ac["bands"]:
        ir += 10 ** (db / 20) * sosfilt(butter(2, [lo, min(hi, 0.45 * fs)], "bandpass", fs=fs, output="sos"), w) \
            * np.exp(-t * 6.91 / t60)
    if ac.get("lp"):
        fc, order = ac["lp"]
        ir = sosfilt(butter(order, min(fc, 0.45 * fs), "lowpass", fs=fs, output="sos"), ir)
    ir /= np.sqrt(np.sum(ir ** 2))
    y = fftconvolve(e, ir) * (ac["gain"] * lv * (speed / 2.26) ** ac["speed_exp"])
    if len(_ACTION_CACHE) > 2048:
        _ACTION_CACHE.clear()
    _ACTION_CACHE[key] = (pre, y)
    return pre, y


def _events_force(events, fs, thud_s, tick, rng, jitter):
    """[(時刻 [s], 振幅)] の事象(「ゴトッ」+「コツ」)を並べた力の列(時刻 0 = 列の先頭)。"""
    L = max(3, int(thud_s * fs))
    Lt = max(3, int(tick[0] * fs))
    thud = np.hanning(L)
    tk = tick[1] * np.hanning(Lt)
    end = max(t for t, _ in events)
    out = np.zeros(int(end * fs) + L + 2)
    for t, a in events:
        i = int(round(t * fs))
        out[i:i + L] += a * thud
        out[i:i + Lt] += a * tk
    return out


def key_force(f0, speed, fs=FS, board=None):
    """鍵の底の音(V4_KEY。先触れの「カチッ」・主な「ゴトッ」・跳ね返り)→ (pre, 駒の力の列)。列は弦の打鍵の pre サンプル前から。
    響板の版に key がないか speed が None なら None。ゆらぎは (f0, 速さ) で決まる。"""
    b_ = _board(board)
    k = None if (b_ == "v1" or speed is None or f0 is None) else _spec(b_).get("key")
    if not k or speed <= 0:
        return None
    key = ("key", b_, round(float(f0), 2), round(float(speed), 4), fs, _spec_key(k))
    if key in _ACTION_CACHE:
        return _ACTION_CACHE[key]
    rng = np.random.default_rng([int(round(f0 * 100)), int(round(speed * 1000)), 2])
    sp, of = zip(*k["offset"])
    t_main = float(np.interp(speed, sp, of))
    jt, ja = k["jitter"]
    ev = [(k["click"][0], k["click"][1]), (0.0, 1.0)]
    t = 0.0
    for gap, db in k["bounces"]:
        t += max(0.005, gap + rng.normal(0.0, jt))
        ev.append((t, 10 ** ((db + rng.normal(0.0, ja)) / 20)))
    t0 = min(et for et, _ in ev) + t_main            # いちばん早い事象の、弦の打鍵に対する時刻(負 = 前)
    ev = [(et + t_main - t0, a) for et, a in ev]
    y = _events_force(ev, fs, k["thud_s"], k["tick"], rng, k["jitter"]) * k["amp"] * (speed / 2.26) ** k["speed_exp"]
    pre = int(round(-t0 * fs))
    if len(_ACTION_CACHE) > 2048:
        _ACTION_CACHE.clear()
    _ACTION_CACHE[key] = (pre, y)
    return pre, y


def release_force(f0, fs=FS, board=None):
    """離鍵の音(V4_RELEASE)→ 駒の力の列(列の先頭 = 鍵を離した瞬間)。響板の版に release がなければ None。"""
    b_ = _board(board)
    r = None if (b_ == "v1" or f0 is None) else _spec(b_).get("release")
    if not r:
        return None
    key = ("release", b_, round(float(f0), 2), fs, _spec_key(r))
    if key in _ACTION_CACHE:
        return _ACTION_CACHE[key]
    rng = np.random.default_rng([int(round(f0 * 100)), 3])
    jt, ja = r["jitter"]
    ev, t = [], 0.0
    for gap, db in r["events"]:
        t += max(0.0, gap + (rng.normal(0.0, jt) if gap > 0 else 0.0))
        ev.append((t, 10 ** ((db + rng.normal(0.0, ja)) / 20)))
    y = _events_force(ev, fs, r["thud_s"], r["tick"], rng, r["jitter"]) * r["amp"]
    _ACTION_CACHE[key] = y
    return y


def add_release_force(F, i_off, f0, fs=FS, board=None):
    """F(駒の力の合計)の、鍵を離したサンプル i_off のところに離鍵の音を足す(範囲の外は切る)。"""
    y = release_force(f0, fs, board)
    if y is None or i_off >= len(F) or i_off < 0:
        return
    m = min(len(y), len(F) - i_off)
    F[i_off:i_off + m] += y[:m]


def add_action_force(F, i0, f0, speed, fs=FS, board=None):
    """F(駒の力の合計)の、打鍵のサンプル i0 のところに、アクションのノイズの響板を通す分と鍵の底の音を足す
    (先触れは i0 より前から)。"""
    for an in (action_force(f0, speed, fs, board), key_force(f0, speed, fs, board)):
        if an is None:
            continue
        pre, y = an
        a = i0 - pre
        lo, hi = max(0, a), min(len(F), a + len(y))
        if hi > lo:
            F[lo:hi] += y[lo - a:hi - a]


def add_action_noise(N, i0, f0, speed, fs=FS, board=None):
    """N(アクションのノイズのステレオの合計 (n, 2))の、打鍵のサンプル i0 のところに足す(先触れは i0 より前から。
    範囲の外は切る)。"""
    an = action_noise(f0, speed, fs, board)
    if an is None:
        return
    pre, y = an
    a = i0 - pre
    lo, hi = max(0, a), min(len(N), a + len(y))
    if hi > lo:
        N[lo:hi] += y[lo - a:hi - a]


def action_audio(N, fs=FS, wet=0.3, room_size=1.0, **_):
    """アクションのノイズ N(ステレオ、響板を通さない)に部屋の響きをかける(弦と同じ部屋。左右は別々に)。"""
    if N is None or not np.any(N):
        return None
    room = _room_pair(fs, room_size)
    out = np.array(N, dtype=np.float64)
    if wet > 0:
        e = np.sqrt(np.sum(out ** 2) / 2)
        rv = np.stack([fftconvolve(out[:, c], room[:, c]) for c in range(2)], axis=1)
        rv *= wet * e / (np.sqrt(np.sum(rv ** 2) / 2) + 1e-12)
        pad = np.zeros((len(rv), 2))
        pad[: len(out)] = out
        out = pad + rv
    return out


def treble_lp(f0, fs=FS, board=None):
    """高音の弦の力にかけるローパス (遮断 [Hz], 次数)(V4_TREBLE_LP)。かけないなら None。"""
    b_ = _board(board)
    tl = None if (b_ == "v1" or f0 is None) else _spec(b_).get("treble_lp")
    if not tl or f0 < tl[2]:
        return None
    pts, order, _ = tl
    if f0 >= pts[0][0]:
        k = float(np.exp(np.interp(np.log(f0), np.log([f for f, _ in pts]), np.log([v for _, v in pts]))))
    else:
        k = pts[0][1] * (pts[0][0] / f0) ** 3
    fc = k * f0
    return (fc, int(order)) if fc < 0.45 * fs else None


def bridge_coupling(x, f0, knock=None, fs=FS, board=None):
    """1音ぶんの駒の力に、駒の位置による「低いモードとの結合の弱さ」をかける。

    高音の駒は響板の端に近く、低いモードの腹から外れている。f0 の半分より下
    (ハンマーが押している間の準静的な力 = ノック音)を knock_gain(f0, knock, board) 倍にする
    (knock の既定は 0.25)。和音を混ぜる前に1音ずつかけ、混ぜたものを to_audio に渡す使い方を想定。
    v1(既定): f0 が 150 Hz 以下なら何もしない。v2・v3: 倍率は knock_gain(v2 は低音で 1 より大きい)。
    v4 から: 高音の弦の力にローパス(treble_lp)をかけてから結合する。打鍵の音(鍵の底・アクション・離鍵)は
    add_action_force などで別に足す。
    """
    x = np.asarray(x, dtype=np.float64)
    if f0 is None:
        return x
    tl = treble_lp(f0, fs, board)
    if tl is not None:
        x = sosfilt(butter(tl[1], tl[0], "lowpass", fs=fs, output="sos"), x)
    nfx = note_fix_fir(f0, fs, board)
    if nfx is not None:
        x = fftconvolve(x, nfx)[: len(x)]
    if EVEN_AMOUNT and EVEN_DB and _board(board) != "v1" and _spec(_board(board)).get("even"):
        m = 69.0 + 12.0 * np.log2(float(f0) / 440.0)
        x = x * 10 ** (-EVEN_AMOUNT * float(np.interp(m, [k for k, _ in EVEN_DB], [d for _, d in EVEN_DB])) / 20)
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
    y = hp + knock * (x - hp)
    return y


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
