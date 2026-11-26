"""tuning.py(Scala の .scl / .kbm)の確認。  python tests_tuning.py

最後に、小さな MIDI を作って render_midi.py を 19 平均律で通し、wav が書き出せることも確かめる。
"""
from __future__ import annotations

import math
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from render_midi import midi_hz, string_f0s_for
from tuning import C4_HZ, Tuning, equal_temperament, load_tuning, parse_kbm, parse_pitch, parse_scl

HERE = Path(__file__).resolve().parent
SC = HERE / "scales"


def cents(a, b):
    return 1200 * math.log2(a / b)


def test_pitch_tokens():
    assert abs(parse_pitch("3/2") - 701.955) < 1e-3
    assert parse_pitch("2") == 1200.0
    assert parse_pitch("701.955") == 701.955
    assert parse_pitch("-5.0") == -5.0
    sc = parse_scl("!c\n\n 2\n 3/2 純正の5度\n 1200.0 octave\n")  # 説明が空、行末にコメント
    assert sc.description == "" and sc.size == 2 and abs(sc.cents[0] - 701.955) < 1e-3


def test_12edo_matches_midi():
    for tu in (load_tuning(SC / "12edo.scl"), load_tuning(SC / "12edo.scl", SC / "a440.kbm"), equal_temperament(12)):
        err = max(abs(cents(tu.hz(m), midi_hz(m))) for m in range(128))
        assert err < 1e-9, err


def test_19edo():
    tu = load_tuning(SC / "19edo.scl")
    assert abs(tu.hz(60) - C4_HZ) < 1e-9
    assert abs(tu.hz(79) - 2 * C4_HZ) < 1e-9          # 19 鍵上で1オクターブ
    assert abs(cents(tu.hz(61), tu.hz(60)) - 1200 / 19) < 1e-6
    assert abs(tu.hz(41) - C4_HZ / 2) < 1e-9           # 下にも続く


def test_kbm_reference_and_ratios():
    tu = load_tuning(SC / "ji_5limit.scl", SC / "a440.kbm")
    assert abs(tu.hz(69) - 440.0) < 1e-9
    assert abs(tu.hz(64) / tu.hz(60) - 5 / 4) < 1e-12  # 純正の長3度
    assert abs(tu.hz(67) / tu.hz(60) - 3 / 2) < 1e-12
    assert abs(tu.hz(72) / tu.hz(60) - 2) < 1e-12
    mt = load_tuning(SC / "meantone_quarter.scl", SC / "a440.kbm")
    assert abs(mt.hz(69) - 440.0) < 1e-9
    assert abs(mt.hz(64) / mt.hz(60) - 5 / 4) < 1e-5   # ミーントーンの長3度はほぼ純正


def test_kbm_unmapped_and_range():
    # 白鍵だけに 7 音の音律を割り当てる(黒鍵は 'x')。C4 = 261.6256 Hz、1オクターブで 7 段進む
    kbm = parse_kbm("! test\n12\n48\n84\n60\n60\n261.6255653\n7\n0\nx\n1\nx\n2\n3\nx\n4\nx\n5\nx\n6\n")
    assert kbm.mapping[1] is None and kbm.mapping[2] == 1 and kbm.octave_degree == 7
    sc = parse_scl("7edo\n7\n" + "\n".join(f"{1200 * i / 7:.6f}" for i in range(1, 7)) + "\n2/1\n")
    tu = Tuning(sc, kbm)
    assert tu.hz(61) is None                           # 黒鍵は鳴らない
    assert abs(cents(tu.hz(62), tu.hz(60)) - 1200 / 7) < 1e-6
    assert abs(tu.hz(72) / tu.hz(60) - 2) < 1e-9       # 12 鍵上で7段 = 1オクターブ
    assert abs(tu.hz(59) / tu.hz(60) - 2 ** (-1 / 7)) < 1e-9
    assert tu.hz(47) is None and tu.hz(85) is None     # 範囲外
    ms, _ = tu.keys(21, 108)
    assert ms[0] == 48 and ms[-1] == 84 and 61 not in ms


def test_bad_files():
    for bad in ("x\n", "x\n3\n100.0\n", "x\n1\n0.0\n"):
        try:
            parse_scl(bad)
        except ValueError:
            continue
        raise AssertionError(f"エラーにならない: {bad!r}")


def test_string_bank_follows_tuning():
    f12 = string_f0s_for(equal_temperament(12))
    assert len(f12) == 88 and abs(f12[0] - 27.5) < 1e-9
    f19 = string_f0s_for(load_tuning(SC / "19edo.scl"))
    assert len(f19) == 88                              # 88 鍵ぶん(約 4.6 オクターブ)
    steps = np.diff(1200 * np.log2(f19))
    assert np.allclose(steps, 1200 / 19)


def _write_midi(path, notes, div=480):
    """notes = [(開始 [拍], 長さ [拍], ノート番号, ベロシティ)]。テンポは既定の 120 BPM。"""
    ev = []
    for s, d, n, v in notes:
        ev.append((int(s * div), 0x90, n, v))
        ev.append((int((s + d) * div), 0x80, n, 0))
    ev.sort(key=lambda e: (e[0], e[1] == 0x90))
    trk, last = b"", 0
    for t, st, n, v in ev:
        dt, buf = t - last, [(t - last) & 0x7F]
        dt >>= 7
        while dt:
            buf.insert(0, 0x80 | (dt & 0x7F))
            dt >>= 7
        trk += bytes(buf) + bytes([st, n, v])
        last = t
    trk += b"\x00\xff\x2f\x00"
    Path(path).write_bytes(b"MThd" + struct.pack(">IHHH", 6, 0, 1, div) + b"MTrk" + struct.pack(">I", len(trk)) + trk)


def test_render_midi_cli():
    with tempfile.TemporaryDirectory() as d:
        mid, wav = Path(d) / "t.mid", Path(d) / "t.wav"
        _write_midi(mid, [(0, 1, 60, 80), (0.5, 1, 66, 70), (1, 1, 71, 70)])  # 19 平均律で C・(短3度+α)・5度
        r = subprocess.run([sys.executable, str(HERE / "render_midi.py"), str(mid), str(wav),
                            "--scl", str(SC / "19edo.scl"), "--tail", "0.5"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=HERE,
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        assert r.returncode == 0, r.stderr
        assert "共鳴弦 88 本" in r.stdout and "3 notes" in r.stdout, r.stdout
        assert wav.stat().st_size > 44_100


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
