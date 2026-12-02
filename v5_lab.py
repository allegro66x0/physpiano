"""音色の版 4 + 響板 v3(2026-11-27〜12-01 の既定)と、版 5 + 響板 v4(今の既定)を聴き比べる wav を書く(docs/ruler.md)。

    python v5_lab.py          # out/tone_lab/v5/ に v4_*.wav(以前)と v5_*.wav(今)を書く

- treble_dyn : C6〜C8 の音を pp → ff の 4 段で(高音の強弱の幅)
- sustain    : C4・A4・C6 を 1 つずつ 6 秒押さえる(二段減衰と余韻)
- melody     : 高音のメロディ(tone_lab.py と同じ)
- chords     : 中音の和音(tone_lab.py と同じ)
- bass       : 低音(A1・C2・A2 を pp〜ff で)
響板 v4 は単位エネルギーに正規化するので v3 より約 9 dB 大きく出る(エンジンは CAL_GAIN で戻している)。
ここでは「和音」の RMS が同じになるように以前の音にゲインをかけ、そのうえで両方に同じ固定ゲイン(全体のピーク −1 dBFS)をかける。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy.io import wavfile

import tone_lab
from midi_io import velocity_to_speed
from params import FS
from perform import Note, render_performance

OUT = Path(__file__).parent / "out" / "tone_lab" / "v5"


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def pieces():
    dyn = []
    t = 0.0
    for m in (84, 91, 96, 103, 108):
        for v in (30, 60, 90, 124):
            dyn.append((t, m, v, 0.5))
            t += 0.7
        t += 0.4
    sus = [(0.0, 60, 76, 6.0), (7.0, 69, 76, 6.0), (14.0, 84, 76, 6.0)]
    return {"treble_dyn": (dyn, []), "sustain": (sus, []),
            "melody": (tone_lab._melody(), []), "bass": ([(0.0, 33, 40, 1.5), (1.8, 36, 76, 1.5), (3.6, 33, 115, 1.5),
                                                 (5.4, 45, 76, 1.5), (7.2, 36, 60, 2.5)], []), "chords": (tone_lab._chords(), [(0.0, 1.0), (1.45, 0.0), (1.5, 1.0),
                                                                                 (2.95, 0.0), (3.0, 1.0), (4.45, 0.0),
                                                                                 (4.5, 1.0), (6.5, 0.0)])}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    ys = {}
    for name, (notes, ped) in pieces().items():
        for ver in (4, 5):
            ns = [Note(t, hz(m), velocity_to_speed(v), d) for t, m, v, d in notes]
            ys[(name, ver)] = render_performance(ns, ped, tail=2.5, normalize=False, tone={"tone": ver},
                                                 board="v3" if ver == 4 else "v4")
            print(name, ver, flush=True)
    rms = lambda y: float(np.sqrt(np.mean(y ** 2)))  # noqa: E731
    match = rms(ys[("chords", 5)]) / rms(ys[("chords", 4)])
    for k in [k for k in ys if k[1] == 4]:
        ys[k] = ys[k] * match
    g = 10 ** (-1 / 20) / max(float(np.max(np.abs(y))) for y in ys.values())
    for (name, ver), y in ys.items():
        wavfile.write(OUT / f"v{ver}_{name}.wav", FS, (y * g).astype(np.float32))
    print("wrote", OUT, f"(ゲイン {20 * np.log10(g):+.1f} dB、以前の音 {20 * np.log10(match):+.1f} dB)")


if __name__ == "__main__":
    main()
