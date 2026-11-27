"""MIDI ファイルの一部を書き出す。

    python render_midi.py song.mid out.wav --start 1.3 --end 16 [--voicing 0] [--resonance 1] [--no-pedal] [--soft 1]
    python render_midi.py song.mid out.wav --scl 19edo.scl [--kbm a440.kbm]
    python render_midi.py song.mid out.wav --prep preps/cage_mid.toml

ソステヌートペダルは MIDI の CC66 を使う(--no-sostenuto で無効)。

--scl / --kbm で Scala の音律を使う(tuning.py)。鍵の周波数も、共鳴弦の並び(88 鍵ぶん)も音律に合わせる。
割り当てのない鍵('x')と、周波数が F_MIN〜F_MAX の外になる鍵は鳴らさない。

--stretch 0〜1 でストレッチ調律(tuning.Stretch。弦のインハーモニシティに合わせてオクターブを広げる。
1 で計算どおり(既定、tuning.DEFAULT_STRETCH)、0 = なしは以前とビット単位で同じ)。--scl の音律にもかかり、共鳴弦の並びも同じストレッチになる。
--scl なしなら 12 平均律 A4 = 440 Hz を基準にする。

--prep でプリペアドピアノの仕込み表(prep_table.py、TOML)を使う。物体は鍵(MIDI 番号)に付くので、
--scl / --kbm と組み合わせても同じ鍵に同じものが挟まる。
"""
from __future__ import annotations

import argparse
import time

from body import save_wav
from midi_io import read_midi, velocity_to_speed
from perform import Note, render_performance
from prep_table import PrepTableError, load_prep_table
from tuning import DEFAULT_STRETCH, KeyMap, equal_temperament, load_tuning, stretched

# 弦のパラメータは 27.5〜4186 Hz の文献値を端で止めて使う。これより外は物理的にも計算上も怪しいので鳴らさない
F_MIN = 16.0
F_MAX = 5000.0


def midi_hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def load_notes(path, start, end, with_soft=False, tuning=None, preps=None):
    """tuning(tuning.Tuning)を渡すと、その音律で周波数を決める。鳴らせない鍵の音は落とす。
    preps(prep_table.PrepTable)を渡すと、各音にその鍵の仕込み(Prep の tuple)を付ける。"""
    raw, pedal, soft = read_midi(path, start, end, with_soft=True)
    hz = tuning.hz if tuning is not None else midi_hz
    notes, dropped = [], 0
    for s, n, v, d in raw:
        f = hz(n)
        if f is None or not (F_MIN <= f <= F_MAX):
            dropped += 1
            continue
        pr = preps.preps(n) if preps is not None else ()
        notes.append(Note(t=s, f0=f, vel=velocity_to_speed(v), dur=d, preps=pr))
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
    ap.add_argument("--prep", default=None, help="プリペアドピアノの仕込み表(.toml、prep_table.py)。物体は鍵に付く")
    ap.add_argument("--stretch", type=float, default=DEFAULT_STRETCH,
                    help=f"ストレッチ調律の強さ(0 = なし、1 = 弦のインハーモニシティから計算したとおり。既定 {DEFAULT_STRETCH:g})。"
                         "--scl にもかかる")
    ap.add_argument("--mistune", type=float, default=1.0,
                    help="調律の狂い(0 = 調律したて、1 = ふつう(既定)、2 = しばらく調律していない、3〜4 = ホンキートンク)")
    ap.add_argument("--mistune-seed", type=int, default=0, help="調律の狂いの乱数の種(ピアノの個体)")
    ap.add_argument("--tail", type=float, default=3.0)
    a = ap.parse_args()
    if a.kbm and not a.scl:
        ap.error("--kbm は --scl と一緒に使う")
    tu = load_tuning(a.scl, a.kbm) if a.scl else None
    if a.stretch:
        if tu is None:  # 12 平均律 A4 = 440 Hz(engine の tuning: null と同じ)
            tu = equal_temperament(12, kbm=KeyMap(ref_key=69, ref_hz=440.0))
        try:
            tu = stretched(tu, a.stretch)
        except ValueError as e:
            ap.error(str(e))
    try:
        pt = load_prep_table(a.prep) if a.prep else None
    except PrepTableError as e:
        ap.error(f"仕込み表の書き間違い: {e}")
    notes, pedal, soft = load_notes(a.midi, a.start, a.end, with_soft=True, tuning=tu, preps=pt)
    if pt is not None:
        for msg in pt.notices:
            print("注意:", msg)
        print(f"仕込み表: {pt.summary()}。仕込んだ鍵の音 {sum(1 for nt in notes if nt.preps)} / {len(notes)} 個")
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
    if a.mistune != 1.0 or a.mistune_seed:
        if not 0.0 <= a.mistune <= 4.0:
            ap.error("--mistune は 0〜4")
        kw["tone"] = {"mistune": a.mistune, "mistune_seed": a.mistune_seed}
    y = render_performance(notes, pedal, voicing=a.voicing, resonance=a.resonance, tail=a.tail, soft=soft,
                          sostenuto=sostenuto, **kw)
    save_wav(a.out, y)
    print(f"wrote {a.out}  ({len(notes)} notes, {time.time() - t:.1f} s)")
