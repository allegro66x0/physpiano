"""鍵ごとの音の大きさのばらつき(整音の表 body.EVEN_DB を作る。2026-12-04)。

    python evenness_lab.py              # A0〜C8 を mf で鳴らして、大きさとなめらかな線からのずれを表にし、EVEN_DB の行を書く

大きさ = BS.1770 の K 特性をかけた RMS [dB](打鍵から 0〜0.4 s。和音の中での「聴こえやすさ」に近い区間)。
なめらかな線 = ±4 半音の中央値を ±3 半音で平均したもの。ずれ = 大きさ − なめらかな線(body.EVEN_AMOUNT = 0 で測る)。
響板・弦・ハンマーの既定を変えたら測り直す(ずれは響板のモードの山谷に基音が乗るかどうかで決まる)。
"""
from __future__ import annotations

import numpy as np
from scipy.signal import lfilter

import ruler

FS = 48000
VEL = 76
KEYS = range(21, 109)
_KW = [([1.53512485958697, -2.69169618940638, 1.19839281085285], [1.0, -1.69065929318241, 0.73248077421585]),
       ([1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621])]   # BS.1770 の K 特性(48 kHz)


def loudness(x, t=0.4):
    x = x.mean(axis=1) if x.ndim == 2 else x
    i0 = ruler.onset(x, FS)
    y = x[max(0, i0 - int(0.005 * FS)):]
    for b, a in _KW:
        y = lfilter(b, a, y)
    return float(10 * np.log10(np.mean(y[: int(t * FS)] ** 2) + 1e-30))


def render(m):
    from engine import render as R
    from engine.project import compile_project
    doc = ruler.base_project(None, [])
    doc["notes"] = [{"id": "n", "beat": 0, "len": 2.0, "key": m, "cents": 0.0, "vel": VEL}]
    y, _ = R.render_offline(compile_project(doc, FS), FS)
    return np.asarray(y, dtype=np.float64)


def deviation(levels):
    """[大きさ] → なめらかな線からのずれ(同じ長さ)"""
    L = np.asarray(levels, float)
    med = np.array([np.median(L[max(0, i - 4): i + 5]) for i in range(len(L))])
    smooth = np.array([np.mean(med[max(0, i - 3): i + 4]) for i in range(len(med))])
    return L - smooth


def main():
    import body
    saved, body.EVEN_AMOUNT = body.EVEN_AMOUNT, 0.0
    try:
        L = [loudness(render(m)) for m in KEYS]
    finally:
        body.EVEN_AMOUNT = saved
    dev = deviation(L)
    names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    ref = float(np.median(L[57 - 21: 73 - 21]))
    for m, v, d in zip(KEYS, L, dev):
        print(f"{names[m % 12]}{m // 12 - 1:<3} {v - ref:+6.1f} dB  ずれ {d:+5.1f}")
    print(f"ずれの標準偏差 {np.std(dev):.2f} dB、隣の鍵との差の中央値 {np.median(np.abs(np.diff(L))):.2f} dB")
    print("EVEN_DB = (" + ", ".join(f"({m}, {d:.1f})" for m, d in zip(KEYS, dev)) + ")")


if __name__ == "__main__":
    main()
