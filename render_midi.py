"""MIDI ファイルの一部を書き出す。

    python render_midi.py song.mid out.wav --start 1.3 --end 16 [--voicing 0] [--resonance 1] [--no-pedal] [--soft 1]
    python render_midi.py song.mid out.wav --scl 19edo.scl [--kbm a440.kbm]

ソステヌートペダルは MIDI の CC66 を使う(--no-sostenuto で無効)。

--scl / --kbm で Scala の音律を使う(tuning.py)。鍵の周波数も、共鳴弦の並び(88 鍵ぶん)も音律に合わせる。
割り当てのない鍵('x')と、周波数が F_MIN〜F_MAX の外になる鍵は鳴らさない。
"""
from __future__ import annotations

import argparse
import time

from body import save_wav
from midi_io import read_midi, velocity_to_speed
from perform import Note, render_performance
from tuning import load_tuning

# 弦のパラメータは 27.5〜4186 Hz の文献値を端で止めて使う。これより外は物理的にも計算上も怪しいので鳴らさない
F_MIN = 16.0
F_MAX = 5000.0


def midi_hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def load_notes(path, start, end, with_soft=False, tuning=None):
    """tuning(tuning.Tuning)を渡すと、その音律で周波数を決める。鳴らせない鍵の音は落とす。"""
    raw, pedal, soft = read_midi(path, start, end, with_soft=True)
    hz = tuning.hz if tuning is not None else midi_hz
    notes, dropped = [], 0
    for s, n, v, d in raw:
        f = hz(n)
        if f is None or not (F_MIN <= f <= F_MAX):
            dropped += 1
            continue
        notes.append(Note(t=s, f0=f, vel=velocity_to_speed(v), dur=d))
    if dropped:
        print(f"注意: 音律で鳴らせない鍵(割り当てなし、または {F_MIN:g}〜{F_MAX:g} Hz の外)の音を {dropped} 個とばした")
    return (notes, pedal, soft) if with_soft else (notes, pedal)


def string_f0s_for(tuning):
    """共鳴弦の並び: 88 鍵(21〜108)のうち、音律で鳴る鍵の周波数。"""
    _, f0s = tuning.keys(21, 108, fmin=F_MIN, fmax=F_MAX)
    return f0s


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
    ap.add_argument("--scl", default=None, help="Scala の音律ファイル(.scl)。省くと 12 平均律(A4 = 440 Hz)")
    ap.add_argument("--kbm", default=None, help="Scala の鍵盤割り当て(.kbm)。省くと MIDI 60 = 261.6256 Hz、1鍵1段")
    ap.add_argument("--no-sostenuto", action="store_true", help="MIDI の CC66(ソステヌートペダル)を使わない")
    ap.add_argument("--tail", type=float, default=3.0)
    a = ap.parse_args()
    if a.kbm and not a.scl:
        ap.error("--kbm は --scl と一緒に使う")
    tu = load_tuning(a.scl, a.kbm) if a.scl else None
    notes, pedal, soft = load_notes(a.midi, a.start, a.end, with_soft=True, tuning=tu)
    if a.soft is not None:
        soft = [(0.0, a.soft)]
    if a.no_pedal:
        pedal = []
    sostenuto = [] if a.no_sostenuto else read_midi(a.midi, a.start, a.end, with_sostenuto=True)[2]
    kw = {}
    if tu is not None:
        kw["string_f0s"] = string_f0s_for(tu)
        print(f"音律: {tu.name}(共鳴弦 {len(kw['string_f0s'])} 本)")
    t = time.time()
    y = render_performance(notes, pedal, voicing=a.voicing, resonance=a.resonance, tail=a.tail, soft=soft,
                          sostenuto=sostenuto, **kw)
    save_wav(a.out, y)
    print(f"wrote {a.out}  ({len(notes)} notes, {time.time() - t:.1f} s)")
