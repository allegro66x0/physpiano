"""音律の聴き比べ(out/tuning/ に wav を書き出す)。  python demo_tuning.py

- 同じ和音の進行(C – F – G – C、ペダルあり)を 12 平均律・5 限界の純正律・1/4 コンマ・ミーントーンで
  (どれも A4 = 440 Hz。共鳴弦もその音律)
- 19 平均律の音階(1オクターブ = 19 鍵)
"""
from __future__ import annotations

from pathlib import Path

from body import save_wav
from perform import Note, render_performance
from render_midi import string_f0s_for
from tuning import load_tuning

HERE = Path(__file__).resolve().parent
SC = HERE / "scales"
OUT = HERE / "out" / "tuning"

# (開始 [s], MIDI ノート番号の和音)。C 基準の 12 音の音律なので、ふつうの鍵盤どおりに並べる
PROGRESSION = [(0.0, [48, 60, 64, 67]), (1.6, [41, 60, 65, 69]), (3.2, [43, 59, 62, 67]), (4.8, [48, 60, 64, 67, 72])]


def chords(tu, prog, dur=1.5, vel=2.2):
    return [Note(t=t, f0=tu.hz(m), vel=vel * (1.1 if m < 55 else 1.0), dur=dur) for t, ch in prog for m in ch]


def pedal_for(prog, gap=0.05):
    """和音ごとに踏み替える。"""
    ev = []
    for t, _ in prog:
        ev += [(max(0.0, t - gap), 0.0), (t + 0.05, 1.0)]
    return ev


def render(tu, notes, pedal, name):
    y = render_performance(notes, pedal, string_f0s=string_f0s_for(tu), tail=3.0)
    OUT.mkdir(parents=True, exist_ok=True)
    save_wav(OUT / name, y)
    print(f"wrote {OUT / name}")


if __name__ == "__main__":
    kbm = SC / "a440.kbm"
    for scl, name in (("12edo.scl", "chords_12edo.wav"), ("ji_5limit.scl", "chords_ji_5limit.wav"),
                      ("meantone_quarter.scl", "chords_meantone.wav")):
        tu = load_tuning(SC / scl, kbm)
        render(tu, chords(tu, PROGRESSION), pedal_for(PROGRESSION), name)

    tu = load_tuning(SC / "19edo.scl")
    scale = [Note(t=0.28 * i, f0=tu.hz(60 + i), vel=2.0, dur=0.3) for i in range(20)]
    render(tu, scale, [], "scale_19edo.wav")
