"""params.py 担当の数値チェック: 接触時間・弦出力(駒の力)の重心/f0・倍音の T60。"""
import sys
import numpy as np
import piano
from piano import FS, Prep
from analyze import band_db, partial_t60

NOTES = [21, 33, 45, 57, 60, 69, 76, 84, 96, 108]


def hz(m):
    return 440 * 2 ** ((m - 69) / 12)


RIGID = None
try:
    from strings import Bridge
    # 単弦 + ほぼ動かない駒: params.py の効果だけを見るための条件
    RIGID = dict(detune_cents=[0.0], bridge=Bridge(M=100.0, K=0.0, R=1e8))
except ImportError:
    RIGID = {}
import os
if os.environ.get("COUPLED"):
    RIGID = {}


def run(dur=3.0):
    for m in NOTES:
        f0 = hz(m)
        line = f"midi{m:3d} f0={f0:7.1f}"
        for vel in (0.8, 2.5, 5.0):
            x, p, sc, hf = piano.render_note(f0, vel, dur if vel == 2.5 else 0.6, return_info=True, **RIGID)[:4]
            assert np.all(np.isfinite(x)), (m, vel)
            on = np.nonzero(hf > 0)[0]
            ct = on.max() / FS * 1e3 if len(on) else float("nan")
            _, cen = band_db(np.asarray(x), 0.005, 0.3 if vel != 2.5 else 0.5)
            line += f" | v{vel}: ct={ct:4.2f}ms cen/f0={cen / f0:5.2f} F={hf.max():5.1f}N"
            if vel == 2.5:
                t = partial_t60(np.asarray(x), f0, p.B)
                t1 = t[0] if t else None
                t5 = t[4] if len(t) > 4 else None
                line += f" T60 p1={t1} p5={t5}"
        print(line, f"| B={p.B:.1e} MH={p.M_H*1e3:.1f}g ms={p.m_s*1e3:.2f}g K={p.K_H:.2e} a={p.alpha_H:.2f} xh={p.x_hammer:.3f}")
    # Prep での発散チェック
    for pr in [(Prep(pos=0.31, K=3e4, R=0.8),), (Prep(pos=0.23, mass=4e-3, Kc=3e5, Rc=0.05),),
               (Prep(pos=0.17, mass=2e-3, Kc=2e5, Rc=0.02, gap=3e-5),)]:
        for m in (36, 60, 84):
            x = piano.render_note(hz(m), 5.0, 1.0, preps=pr)
            assert np.all(np.isfinite(x)), ("prep", m)
    print("prep OK")


if __name__ == "__main__":
    run()
