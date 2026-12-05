"""音色の数値チェック(全員が使う共通ツール)。

    python analyze.py --tag v1            # analysis/v1.json と v1.png を書く
    python analyze.py --tag v2 --ref v1   # v1 と重ねて比べる

測るもの(音域 MIDI 33〜96 を数音、mf = 2.5 m/s と ff = 5 m/s):
  contact_ms  … ハンマーの接触時間
  bands_db    … 最終の音(to_audio 後)の 0.02〜0.5 s の帯域エネルギー(最大の帯域を 0 dB)
  centroid_hz … スペクトル重心(明るさの目安)
  centroid_ratio … 重心 / f0(音域をまたいだ明るさの比較用)
  t60_partials … 第1〜12倍音の T60 [s](弦の出力で測る)
  two_stage   … 基音の包絡の「早い減衰 → 遅い減衰」の度合い(後半の傾き / 前半の傾き。1 未満なら二段階)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfiltfilt

import piano
from piano import FS

OUT = Path(__file__).parent / "analysis"
EDGES = [30, 100, 250, 500, 1000, 2000, 4000, 8000, 16000]
NOTES = [33, 45, 57, 60, 69, 76, 84, 96]


def midi_hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def band_db(x, t0=0.02, t1=0.5):
    seg = x[int(t0 * FS):int(t1 * FS)]
    if seg.ndim > 1:
        seg = seg.mean(axis=1)
    X = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) ** 2
    fr = np.fft.rfftfreq(len(seg), 1 / FS)
    e = np.array([X[(fr >= a) & (fr < b)].sum() for a, b in zip(EDGES[:-1], EDGES[1:])]) + 1e-30
    cen = float((X * fr).sum() / X.sum())
    return list(np.round(10 * np.log10(e / e.max()), 1)), cen


def partial_t60(x, f0, B, n_partials=12, dur=None):
    res = []
    for n in range(1, n_partials + 1):
        fn = n * f0 * np.sqrt(1 + B * n * n)
        if fn * 1.06 > FS / 2:
            break
        sos = butter(2, [fn * 0.97, fn * 1.03], "bandpass", fs=FS, output="sos")
        y = sosfiltfilt(sos, x)
        hop = int(0.02 * FS)
        env = np.array([np.sqrt(np.mean(y[i:i + hop] ** 2)) for i in range(0, len(y) - hop, hop)]) + 1e-30
        db = 20 * np.log10(env)
        t = np.arange(len(db)) * 0.02
        m = (t > 0.1) & (db > db.max() - 50)
        if m.sum() < 5:
            res.append(None)
            continue
        slope = np.polyfit(t[m], db[m], 1)[0]
        res.append(round(float(-60 / slope), 2) if slope < 0 else None)
    return res


def two_stage(x, f0, B):
    sos = butter(2, [f0 * 0.97, f0 * 1.03], "bandpass", fs=FS, output="sos")
    y = sosfiltfilt(sos, x)
    hop = int(0.02 * FS)
    env = 20 * np.log10(np.array([np.sqrt(np.mean(y[i:i + hop] ** 2)) for i in range(0, len(y) - hop, hop)]) + 1e-30)
    t = np.arange(len(env)) * 0.02
    T = t[-1]
    a = np.polyfit(t[(t > 0.1) & (t < T * 0.35)], env[(t > 0.1) & (t < T * 0.35)], 1)[0]
    b = np.polyfit(t[t > T * 0.6], env[t > T * 0.6], 1)[0]
    return round(float(b / a), 2) if a < 0 else None


def analyze(dur=4.0):
    rows = []
    for m in NOTES:
        f0 = midi_hz(m)
        for vel in (2.5, 5.0):
            x, p, sc, hf = piano.render_note(f0, vel, dur, return_info=True)[:4]
            on = np.nonzero(hf > 0)[0]
            y = piano.to_audio(x, f0=f0)
            bands, cen = band_db(np.asarray(y))
            row = dict(midi=m, f0=round(f0, 2), vel=vel,
                       contact_ms=round(float(on.max() / FS * 1e3), 2) if len(on) else None,
                       bands_db=bands, centroid_hz=round(cen), centroid_ratio=round(cen / f0, 2))
            if vel == 2.5:
                row["t60_partials"] = partial_t60(x, f0, p.B)
                row["two_stage"] = two_stage(x, f0, p.B)
            rows.append(row)
            print(row)
    return rows


def plot(rows, path, ref=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(1, 3, figsize=(16, 4.5))
    centers = np.sqrt(np.array(EDGES[:-1]) * np.array(EDGES[1:]))
    for data, ls, lab in [(rows, "-", "now"), (ref, ":", "ref")]:
        if not data:
            continue
        mf = [r for r in data if r["vel"] == 2.5]
        for r in mf:
            ax[0].semilogx(centers, r["bands_db"], ls, label=f"{lab} {r['midi']}" if ls == "-" else None)
        ax[1].plot([r["midi"] for r in mf], [r["centroid_ratio"] for r in mf], ls + "o", label=f"{lab} mf")
        ax[1].plot([r["midi"] for r in data if r["vel"] == 5], [r["centroid_ratio"] for r in data if r["vel"] == 5], ls + "s", label=f"{lab} ff")
        for r in mf:
            t = [v if v else np.nan for v in r["t60_partials"]]
            ax[2].semilogy(range(1, len(t) + 1), t, ls, label=f"{lab} {r['midi']}" if ls == "-" else None)
    ax[0].set(title="bands (mf, audio)", xlabel="Hz", ylabel="dB")
    ax[1].set(title="centroid / f0", xlabel="MIDI")
    ax[2].set(title="T60 per partial (mf, string)", xlabel="partial", ylabel="s")
    for a in ax:
        a.grid(alpha=0.3)
        a.legend(fontsize=6)
    fig.tight_layout()
    fig.savefig(path, dpi=110)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="now")
    ap.add_argument("--ref", default=None)
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    rows = analyze()
    (OUT / f"{a.tag}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    ref = json.loads((OUT / f"{a.ref}.json").read_text(encoding="utf-8")) if a.ref else None
    plot(rows, OUT / f"{a.tag}.png", ref)
    print("wrote", OUT / f"{a.tag}.json", OUT / f"{a.tag}.png")
