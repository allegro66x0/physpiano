"""弦担当テスト2: 低音の T60(連成あり/なし)、打弦位置の連続性、ヒステリシス。"""
import numpy as np
from dataclasses import replace
from strings import render_note, default_bridge, Bridge
from params import NoteParams, FS
from tests_strings_1 import env_db

def t60(x, f0, a, b):
    e = env_db(x, f0, 0.05); t = np.arange(len(e)) * 0.05; m = (t > a) & (t < b)
    return -60 / np.polyfit(t[m], e[m], 1)[0]

if __name__ == "__main__":
    for f0 in [27.5, 55.0, 110.0, 261.63]:
        p = NoteParams(f0)
        x1 = render_note(f0, 2.5, 6.0, detune_cents=[0.0], bridge=Bridge(0.2, 0, 1e12))
        xc = render_note(f0, 2.5, 6.0)
        print(f"f0={f0:6.1f} T60_low={p.T60_low:4.1f}  rigid-bridge single={t60(x1, f0, 0.3, 5.5):5.1f}  "
              f"coupled early(0.3-1.5s)={t60(xc, f0, 0.3, 1.5):5.1f} late(3-5.8s)={t60(xc, f0, 3, 5.8):5.1f}  R={default_bridge(f0, p, p.n_strings).R:.0f}")
    # 打弦位置を少しずつ動かしたときの接触時間・最大の力(高音、格子が粗い)
    for f0 in [2093.0, 4186.0]:
        p = NoteParams(f0)
        res = []
        for xh in np.linspace(p.x_hammer - 0.02, p.x_hammer + 0.02, 9):
            x, pp, sc, hf = render_note(f0, 2.5, 0.05, params=replace(p, x_hammer=float(xh)), return_info=True)[:4]
            on = np.nonzero(hf > 0)[0]
            res.append((round(float(xh), 3), round(on.max() / FS * 1e3, 2), round(float(hf.max()), 1)))
        print(f"f0={f0} N={sc.N}  (x_hammer, contact ms, Fmax):", res)
    # ヒステリシス
    for beta in [0.0, 2e-5, 1e-4]:
        x, pp, sc, hf = render_note(261.63, 2.5, 1.0, hammer_beta=beta, return_info=True)[:4]
        on = np.nonzero(hf > 0)[0]
        print(f"beta={beta:g} contact={on.max()/FS*1e3:.2f}ms Fmax={hf.max():.1f} finite={np.isfinite(x).all()}")
