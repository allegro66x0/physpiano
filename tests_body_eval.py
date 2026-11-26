"""body.py の評価。tests_body_data/ の固定した弦の出力を使って、v1 と比べる。

    python tests_body_eval.py
"""
import json
import time
from pathlib import Path

import numpy as np

import body
from analyze import band_db, EDGES
from params import FS

D = Path(__file__).parent / "tests_body_data"
v1 = {(r["midi"], r["vel"]): r for r in json.loads((Path(__file__).parent / "analysis/v1.json").read_text(encoding="utf-8"))}

print("bands:", [f"{a}-{b}" for a, b in zip(EDGES[:-1], EDGES[1:])])
for m in [33, 45, 57, 60, 69, 76, 84, 96]:
    for v in (2.5, 5.0):
        x = np.load(D / f"m{m}_v{v}.npy")
        f0 = 440 * 2 ** ((m - 69) / 12)
        ref = np.diff(x, prepend=0.0) * FS  # 弦の出力(速度相当)
        t = time.time()
        y = body.to_audio(x)
        yk = body.to_audio(x, f0=f0)
        bk, ck = band_db(yk)
        el = time.time() - t
        bs, cs = band_db(ref)
        by, cy = band_db(y)
        r1 = v1[(m, v)]
        print(f"m{m} v{v}  t={el:.2f}s  centroid v1={r1['centroid_hz']:5d} new={cy:6.0f} string={cs:6.0f}")
        print(f"   string {bs}")
        print(f"   v1     {r1['bands_db']}")
        print(f"   new    {by}")
        print(f"   new+f0 {bk}  centroid={ck:.0f}")
