"""ストレッチ調律(tuning.Stretch / stretched、render_midi.py --stretch)の確認。  python tests_stretch.py

- 既定(ストレッチなし・強さ 0)は周波数も書き出した wav も以前とビット単位で同じ
- 形: A4 = 440 Hz、鍵盤の上へ単調に増える、両端が Railsback の範囲、オクターブがちょうど Δ だけ広い、強さに比例
- Scala の音律にもかかる(基準の鍵は動かない)、共鳴弦の並びも同じストレッチ
- 和音のうなり(オクターブ・5度・4度)が減る。書き出した音で測っても減る

形・うなり・書き出した音で測る倍音のテストは、ストレッチの計算のテストとして、このテストを書いたときの既定の音色の版 4
(弦の硬さ B は版 1 と同じ)で回す(TEST_TONE_VERSION)。版 5・6 は弦の硬さ B を変えたので Δ が変わり、今の既定(版 6)では
C4 の手前で曲線が 0.01〜0.02 セント下がる(単調でない)・C2–C3 の 6:3 が −0.29 セントずれる・書き出した C6–C7 の 4:2 が
計算と 0.39 セント違う。版を上げたときにすべてのプロジェクトの調律が変わってよいかは決めていないので、期待値は変えない。
"""
from __future__ import annotations

import hashlib
import math
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from render_midi import midi_hz, string_f0s_for
from stretch_lab import CHORDS, chord_rows, keyboard_octave_score, measured_rows, perfect_beat, tuning_for
from tests_tuning import _write_midi
from tuning import KeyMap, Stretch, Tuning, equal_temperament, load_tuning, stretched

HERE = Path(__file__).resolve().parent
SC = HERE / "scales"
TEST_TONE_VERSION = 4   # 上の docstring


@contextmanager
def tone_version(v=TEST_TONE_VERSION):
    """音色の版を一時的に v にする(弦の硬さ B が変わるので、ストレッチの Δ も変わる)。"""
    import params
    saved = params.TONE_VERSION
    params.TONE_VERSION = v
    try:
        yield
    finally:
        params.TONE_VERSION = saved


def cents_from_et(tu, m):
    return 1200 * math.log2(tu.hz(m) / midi_hz(m))


def test_default_unchanged():
    base = equal_temperament(12, kbm=KeyMap(ref_key=69, ref_hz=440.0))
    for tu in (Tuning(base.scale, base.kbm, stretch=0), Tuning(base.scale, base.kbm, stretch=0.0),
               stretched(base, 0), Tuning(base.scale, base.kbm, stretch=Stretch(0.0))):
        assert tu.stretch is None
        assert all(tu.hz(m) == base.hz(m) for m in range(128))   # ビット単位で同じ
    # 以前の式そのまま
    tu = load_tuning(SC / "ji_5limit.scl", SC / "a440.kbm")
    d = tu.kbm.degree(60, tu.scale.size)
    assert tu.hz(60) == tu.kbm.ref_hz * 2 ** ((tu.scale.degree_cents(d) - tu._ref_cents) / 1200)


def test_shape():
    with tone_version():
        _shape()


def _shape():
    tu = tuning_for(1.0)
    assert tu.hz(69) == 440.0
    c = [cents_from_et(tu, m) for m in range(21, 109)]
    assert all(b >= a - 1e-9 for a, b in zip(c, c[1:])), "単調でない"
    a0, c8 = c[0], c[-1]
    # Railsback(実物): A0 で −20〜−30、C8 で +20〜+40。この弦は低音の B が小さい(A2 で 1.0e-4)ので、
    # 低音のずれは実物より浅い(A0 で約 −11)
    assert -35 <= a0 <= -5, a0
    assert 15 <= c8 <= 45, c8
    assert -3 < cents_from_et(tu, 60) < 0 < cents_from_et(tu, 72) < 3      # 中音域はわずか
    # オクターブはちょうど Δ(下の音)だけ広い
    st = tu.stretch
    for m in range(21, 97):
        w = 1200 * math.log2(tu.hz(m + 12) / tu.hz(m)) - 1200
        assert abs(w - st.octave_cents(midi_hz(m))) < 1e-6, (m, w)
        assert w > 0
    # 強さに比例
    half = tuning_for(0.5)
    for m in (21, 36, 60, 84, 108):
        assert abs(cents_from_et(half, m) - 0.5 * cents_from_et(tu, m)) < 1e-6


def test_bad_values():
    for kw in ({"strength": -0.1}, {"strength": 3.0}, {"rule": "9:7"}, {"partials": "x"}):
        try:
            Stretch(**kw)
        except ValueError:
            continue
        raise AssertionError(f"エラーにならない: {kw}")


def test_scala_and_strings():
    tu = stretched(load_tuning(SC / "19edo.scl"), 1.0)          # 基準は MIDI 60 = C4
    base = load_tuning(SC / "19edo.scl")
    assert tu.hz(60) == base.hz(60)
    w = 1200 * math.log2(tu.hz(79) / tu.hz(60)) - 1200          # 19 鍵で1オクターブ
    assert abs(w - tu.stretch.octave_cents(base.hz(60))) < 1e-6 and w > 0
    # 共鳴弦の並びもストレッチ。弾いた音はどれも自分の鍵の弦に当たる(perform の 5 セント以内)
    from perform import string_index
    st = tuning_for(1.0)
    sf = np.asarray(string_f0s_for(st))
    assert len(sf) == 88 and abs(sf[48] - 440.0) < 1e-12
    assert all(string_index(st.hz(m), sf) == m - 21 for m in range(21, 109))


def test_chords_beat_less():
    with tone_version():
        _chords_beat_less()


def _chords_beat_less():
    t0, t1 = tuning_for(0), tuning_for(1.0)
    for nm, ch in CHORDS:
        b0, b1 = perfect_beat(chord_rows(ch, t0)), perfect_beat(chord_rows(ch, t1))
        assert b1 < b0, (nm, b0, b1)
    assert keyboard_octave_score(t1) < 0.5 * keyboard_octave_score(t0)
    # 合わせた倍音はほぼ一致する(Δ をならした分だけずれる): C2–C3 の 6:3、C6–C7 の 2:1
    r = {(lo, hi, p, q): c for lo, hi, p, q, c, b in chord_rows([36, 48], t1) + chord_rows([84, 96], t1)}
    assert abs(r[(36, 48, 6, 3)]) < 0.2 and abs(r[(84, 96, 2, 1)]) < 0.5, r


def test_measured():
    """書き出した音(響板・部屋まで)の倍音で測っても、C6–C7 と C4–C5 のうなりが減る。"""
    with tone_version():
        _measured()


def _measured():
    cache = {}
    for ch in ([84, 96], [60, 72]):
        m0 = measured_rows(ch, tuning_for(0), cache)
        m1 = measured_rows(ch, tuning_for(1.0), cache)
        c1 = chord_rows(ch, tuning_for(1.0))
        assert perfect_beat(m1) < perfect_beat(m0), (ch, perfect_beat(m0), perfect_beat(m1))
        for a, b in zip(m1, c1):                               # 計算とも 0.3 セント以内で合う
            assert abs(a[4] - b[4]) < 0.3, (a, b)


def _cli(mid, wav, *extra):
    r = subprocess.run([sys.executable, str(HERE / "render_midi.py"), str(mid), str(wav), "--tail", "0.5", *extra],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=HERE,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stderr
    return r.stdout, hashlib.sha256(Path(wav).read_bytes()).hexdigest()


def test_render_midi_cli():
    with tempfile.TemporaryDirectory() as d:
        mid = Path(d) / "t.mid"
        _write_midi(mid, [(0, 1, 36, 80), (0, 1, 48, 80), (0, 1, 60, 70), (0, 1, 84, 70)])
        _, h_def = _cli(mid, Path(d) / "a.wav")
        _, h_0 = _cli(mid, Path(d) / "b.wav", "--stretch", "0")
        out, h_1 = _cli(mid, Path(d) / "c.wav", "--stretch", "1")
        assert h_def == h_1 and h_0 != h_def                     # 既定は --stretch 1(tuning.DEFAULT_STRETCH)
        assert "ストレッチ 1" in out and "共鳴弦 88 本" in out, out
        out, _ = _cli(mid, Path(d) / "e.wav", "--stretch", "0.5", "--scl", str(SC / "19edo.scl"))
        assert "ストレッチ 0.5" in out, out


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
