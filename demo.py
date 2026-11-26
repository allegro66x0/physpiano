"""デモ音を out/ に書き出す。  python demo.py"""
from pathlib import Path

import numpy as np

from piano import FS, Prep, bridge_coupling, render_note, save_wav, to_audio

OUT = Path(__file__).parent / "out"
OUT.mkdir(exist_ok=True)


def midi(m, cents=0.0):
    return 440.0 * 2 ** ((m - 69 + cents / 100) / 12)


def edo(step, n, base=261.63):
    """n平均律の step 番目の音(base から)。"""
    return base * 2 ** (step / n)


def mix(events, length):
    """events: (開始[s], f0, velocity, 押さえる長さ[s] or None, preps)"""
    buf = np.zeros(int(length * FS))
    for t0, f0, vel, hold, preps in events:
        x = bridge_coupling(render_note(f0, vel, length - t0, hold=hold, preps=preps), f0)
        i = int(t0 * FS)
        buf[i:i + len(x)] += x
    return to_audio(buf)


def write(name, y):
    save_wav(OUT / f"{name}.wav", y)
    print("wrote", OUT / f"{name}.wav")


# 1. 強弱: 同じ C4 を pp / mf / ff で(音量はそろえて、音色の違いだけ聞く)
for label, v in [("pp", 0.5), ("mf", 2.0), ("ff", 5.0)]:
    write(f"01_C4_{label}", to_audio(render_note(midi(60), v, 4.0), f0=midi(60)))

# 2. 普通のフレーズ(12平均律)
notes = [60, 64, 67, 72, 76, 72, 67, 64]
ev = [(i * 0.35, midi(m), 2.0, 0.3, ()) for i, m in enumerate(notes)]
ev += [(3.0, midi(m), 1.8, None, ()) for m in (48, 60, 64, 67)]
write("02_phrase_12edo", mix(ev, 7.0))

# 3. 微分音
# 3a. 19平均律で C4 から1オクターブ上がる
ev = [(s * 0.3, edo(s, 19), 2.0, 0.28, ()) for s in range(20)]
write("03a_scale_19edo", mix(ev, 8.0))
# 3b. 24平均律(四分音)のクラスター和音
ev = [(0.0, edo(s, 24), 1.5, None, ()) for s in (0, 7, 14, 19, 25)]
write("03b_chord_24edo", mix(ev, 6.0))
# 3c. 純正律の 4:5:6:7 (第7倍音を含む和音)
ev = [(0.0, 130.81 * r, 1.8, None, ()) for r in (4, 5, 6, 7)]
write("03c_chord_4567", mix(ev, 6.0))

# 4. プリペアド(C3 で比較)
f = midi(48)
preps = {
    "normal": (),
    # ゴムをはさむ: 1点を地面へ押さえる → こもった短い音、倍音の一部が消える
    "rubber": (Prep(pos=0.31, K=3e4, R=0.8),),
    # 重り(ネジを固定): 質量がつく → 倍音が整数倍からずれて、ガムランのような金属音
    "weight": (Prep(pos=0.23, mass=4e-3, Kc=3e5, Rc=0.05),),
    # ボルトのビビり: 遊びがあって当たったり離れたりする → ジャリッとした雑音
    "rattle": (Prep(pos=0.17, mass=2e-3, Kc=2e5, Rc=0.02, gap=3e-5),),
}
for name, pr in preps.items():
    write(f"04_prepared_C3_{name}", to_audio(render_note(f, 3.0, 4.0, preps=pr), f0=f))
