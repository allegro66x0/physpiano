"""低音の直し(① 弦の減衰・ハンマー・打つ時刻のずれ、② 響板 v2、③ ファントム倍音)を組み合わせて、
同じ音量の基準で書き出す。  python bass_compare.py   → out/tone_lab/bass/all_<組み合わせ>_<試し弾き>.wav

音量はそろえない(engine の CAL_GAIN を固定でかける)。直しで音量が変わるのもそのまま聴く。
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from engine.render import CAL_GAIN
from perform import Note, render_performance

OUT = Path(__file__).resolve().parent / "out" / "tone_lab" / "bass"
MF, F = 2.0, 3.5  # ハンマーの速さ [m/s]


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


# 組み合わせ: (名前, tone の版, 響板, nonlinear)
CONFIGS = [
    ("now", 1, "v1", False),        # 今の音
    ("s", 3, "v1", False),          # ① だけ
    ("s_b", 3, "v2", False),        # ① + ②
    ("s_l", 3, "v1", "long"),       # ① + ③(縦振動だけ)
    ("s_b_l", 3, "v2", "long"),     # ① + ② + ③(縦振動だけ)
    ("s_b_both", 3, "v2", "both"),  # ① + ② + ③(両方)
]


def pieces():
    arp = [Note(t=0.45 * i, f0=hz(m), vel=MF, dur=3.0) for i, m in enumerate([24, 31, 36, 43, 48])]
    # 中低音の和音の進行(左手のオクターブ + 和音、ペダルを踏み替え)
    prog = []
    for i, (bass, chord) in enumerate([(36, [55, 60, 64]), (41, [57, 60, 65]), (43, [55, 59, 62, 65]), (36, [52, 55, 60])]):
        t = 1.6 * i
        prog += [Note(t=t, f0=hz(bass - 12), vel=F, dur=1.5), Note(t=t, f0=hz(bass), vel=F, dur=1.5)]
        prog += [Note(t=t + 0.02, f0=hz(m), vel=MF, dur=1.5) for m in chord]
    prog_pedal = []
    for i in range(4):
        prog_pedal += [(max(0.0, 1.6 * i - 0.05), 0.0), (1.6 * i + 0.05, 1.0)]
    return {
        "G2_mf": ([Note(t=0, f0=hz(43), vel=MF, dur=3.0)], [], 4.0),
        "G2_f": ([Note(t=0, f0=hz(43), vel=F, dur=3.0)], [], 4.0),
        "C2_mf": ([Note(t=0, f0=hz(36), vel=MF, dur=3.0)], [], 4.0),
        "A1_mf": ([Note(t=0, f0=hz(33), vel=MF, dur=3.0)], [], 4.0),
        "C3_mf": ([Note(t=0, f0=hz(48), vel=MF, dur=3.0)], [], 4.0),
        "arp": (arp, [(0.0, 1.0)], None),
        "prog": (prog, prog_pedal, None),
    }


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    peak = {}
    for name, tone, board, nl in CONFIGS:
        t0 = time.time()
        for key, (notes, pedal, length) in pieces().items():
            y = render_performance(notes, pedal, length=length, tone={"tone": tone}, nonlinear=nl,
                                   board=board, normalize=False, tail=2.5) * CAL_GAIN
            wavfile.write(OUT / f"all_{name}_{key}.wav", 44100, y.astype(np.float32))
            peak[(name, key)] = 20 * np.log10(np.max(np.abs(y)) + 1e-12)
        print(f"{name}: {time.time() - t0:.1f} s")
    print("ピーク [dBFS]:")
    keys = list(pieces())
    print("            " + "".join(f"{k:>9}" for k in keys))
    for name, *_ in CONFIGS:
        print(f"  {name:10}" + "".join(f"{peak[(name, k)]:9.1f}" for k in keys))
