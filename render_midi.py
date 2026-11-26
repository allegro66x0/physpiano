"""MIDI ファイルの一部を書き出す。

    python render_midi.py song.mid out.wav --start 1.3 --end 16 [--voicing 0] [--resonance 1] [--no-pedal] [--soft 1]
"""
from __future__ import annotations

import argparse
import time

from body import save_wav
from midi_io import read_midi, velocity_to_speed
from perform import Note, render_performance


def midi_hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def load_notes(path, start, end, with_soft=False):
    raw, pedal, soft = read_midi(path, start, end, with_soft=True)
    notes = [Note(t=s, f0=midi_hz(n), vel=velocity_to_speed(v), dur=d) for s, n, v, d in raw]
    return (notes, pedal, soft) if with_soft else (notes, pedal)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("midi")
    ap.add_argument("out")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=None)
    ap.add_argument("--voicing", type=float, default=0.0)
    ap.add_argument("--resonance", type=float, default=1.0)
    ap.add_argument("--no-pedal", action="store_true")
    ap.add_argument("--soft", type=float, default=None, help="ソフトペダルを曲全体でこの値に固定(0〜1)。省くと MIDI の CC67")
    ap.add_argument("--tail", type=float, default=3.0)
    a = ap.parse_args()
    notes, pedal, soft = load_notes(a.midi, a.start, a.end, with_soft=True)
    if a.soft is not None:
        soft = [(0.0, a.soft)]
    if a.no_pedal:
        pedal = []
    t = time.time()
    y = render_performance(notes, pedal, voicing=a.voicing, resonance=a.resonance, tail=a.tail, soft=soft)
    save_wav(a.out, y)
    print(f"wrote {a.out}  ({len(notes)} notes, {time.time() - t:.1f} s)")
