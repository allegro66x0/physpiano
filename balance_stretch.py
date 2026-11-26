"""新しいバランス(版 4・響板 v3)に、ストレッチ調律を組み合わせて書き出す。
balance.py の試し弾き(12 平均律の f0)を、鍵の番号に戻してストレッチした音律で鳴らし直す。共鳴弦も同じ音律。
    python balance_stretch.py   → out/tone_lab/balance/all_<組み合わせ>_st<強さ>_<試し弾き>.wav
"""
from __future__ import annotations

import dataclasses
import math
from pathlib import Path

import numpy as np
from scipy.io import wavfile

import balance
from engine.render import CAL_GAIN
from perform import render_performance
from render_midi import string_f0s_for
from tuning import equal_temperament, stretched

OUT = Path(__file__).resolve().parent / "out" / "tone_lab" / "balance"
COMBOS = [("v4_b3_t", 4, "v3", "tension"), ("v4_b3_tl020", 4, "v3", "soft")]
KEYS = ["prog", "mid_chord", "arp", "C4_mf"]


def retune(notes, tu):
    out = []
    for nt in notes:
        m = round(69 + 12 * math.log2(nt.f0 / 440.0))
        out.append(dataclasses.replace(nt, f0=tu.hz(m)))
    return out


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    tu = stretched(equal_temperament(12), 1.0, fs=44100)
    sf = string_f0s_for(tu)
    pcs = balance.pieces()
    for name, tone, board, nl in COMBOS:
        for key in KEYS:
            notes, pedal, length = pcs[key]
            y = render_performance(retune(notes, tu), pedal, length=length, tone={"tone": tone}, nonlinear=nl,
                                   board=board, normalize=False, tail=2.5, string_f0s=sf) * CAL_GAIN
            wavfile.write(OUT / f"all_{name}_st1_{key}.wav", 44100, y.astype(np.float32))
            print(name, key, f"{20 * np.log10(np.abs(y).max()):.1f} dBFS")
