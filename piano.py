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
# 実装は担当ごとに分けてある:
#   params.py  … 音ごとのパラメータ(ハンマー・音域)
#   strings.py … 弦の FDTD・接触・出力
#   body.py    … 響板・筐体・部屋
from params import FS, NoteParams, Prep  # noqa: F401
from strings import render_note, tune_scheme, Scheme  # noqa: F401
from body import bridge_coupling, soundboard_ir, to_audio, save_wav  # noqa: F401
