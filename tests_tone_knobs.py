"""音色の候補のつまみ(params.NoteParams の sustain・detune・prompt・strike・inharm・hammer_mass、
perform.render_performance(tone=)、midi_io.velocity_to_speed の lo/hi)の確認。  python tests_tone_knobs.py

1. 既定値なら、つまみを足す前(コミット REF_COMMIT)の params / strings / perform / midi_io / body と
   ビット単位で同じ出力になる。前の版は git show で一時フォルダに取り出し、別のプロセスでその版を
   先に import して計算する(numba のコンパイルがあるので数十秒かかる)。git がなければ飛ばす。
2. 既定と同じ値を明示しても(sustain=1.0 など)ビット単位で同じ。
3. 既定でない値では出力が変わり、発散せず、基音の音程が ±1 セント以内に保たれる(strike・inharm・detune)。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

import midi_io
import perform
import strings
from params import FS, NoteParams
import legacy_defaults  # noqa: E402  以前の既定(版 1・響板 v1・非線形なし・ストレッチなし)で比べる
legacy_defaults.pin()

ROOT = Path(__file__).resolve().parent
REF_COMMIT = "3fe7ce3"
REF_FILES = ["params.py", "strings.py", "perform.py", "midi_io.py", "body.py", "sympathetic.py"]

# (f0, 速さ, 長さ, 離す時刻)。単弦(A0)・2本(A1)・3本(C4)・高音(C7)
NOTE_CASES = [(27.5, 2.0, 0.8, None), (55.0, 3.0, 0.8, 0.5), (261.63, 2.5, 0.8, None), (2093.0, 4.0, 0.5, 0.25)]


def _perf_notes():
    from perform import Note
    return [Note(0.0, 65.41, 2.0, 0.6), Note(0.2, 261.63, 3.0, 0.5), Note(0.4, 392.0, 1.5, 0.2)]


def compute():
    """いま import されている版で、比べる出力をまとめて計算する(前の版でも動く書き方だけを使う)。"""
    out = {}
    for i, (f0, v, d, h) in enumerate(NOTE_CASES):
        out[f"note{i}"] = strings.render_note(f0, v, d, hold=h)
        p = NoteParams(f0)
        out[f"par{i}"] = np.array([p.B, p.T60_low, p.T60_high, p.M_H, p.x_hammer, p.K_H, p.T60_release])
        br = strings.default_bridge(f0, p, len(strings.unison_layout(f0)))
        out[f"br{i}"] = np.array([br.M, br.K, br.R])
        out[f"uni{i}"] = np.array(strings.unison_layout(f0))
    out["perf"] = perform.render_performance(_perf_notes(), [(0.0, 0.0), (0.3, 1.0), (1.2, 0.0)],
                                             length=1.6, normalize=False)
    out["vel"] = np.array([midi_io.velocity_to_speed(v) for v in (1, 20, 64, 100, 127)])
    return out


def reference():
    """前の版(REF_COMMIT)で compute() した結果。git がなければ None。"""
    try:
        subprocess.run(["git", "rev-parse", REF_COMMIT], cwd=ROOT, check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        for f in REF_FILES:
            src = subprocess.run(["git", "show", f"{REF_COMMIT}:{f}"], cwd=ROOT, check=True,
                                 capture_output=True).stdout
            (Path(tmp) / f).write_bytes(src)
        npz = Path(tmp) / "ref.npz"
        code = ("import sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]; import numpy as np; "
                "import tests_tone_knobs as T; np.savez(sys.argv[3], **T.compute())")
        subprocess.run([sys.executable, "-c", code, tmp, str(ROOT), str(npz)], cwd=tmp, check=True,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        with np.load(npz) as z:
            return {k: z[k].copy() for k in z.files}


def test_bit_identical_to_before():
    ref = reference()
    if ref is None:
        print("skip test_bit_identical_to_before(git がない)")
        return
    now = compute()
    assert set(ref) == set(now)
    # 演奏(perf)だけは相対 1e-12 まで許す。共鳴弦の _run_coupled は fastmath なので、前の版の写しで新しく
    # コンパイルしたものと、今のキャッシュのものとで丸めが 1e-14 ほど変わることがある(CPU が混んだときにも出る)
    for k in ref:
        assert ref[k].shape == now[k].shape, f"{k} の長さが前の版と違う"
        if k == "perf":
            d = float(np.max(np.abs(ref[k] - now[k])) / (np.max(np.abs(ref[k])) + 1e-30))
            assert d < 1e-12, f"perf が前の版と違う(相対 {d:.1e})"
        else:
            assert np.array_equal(ref[k], now[k]), f"{k} が前の版と違う"
    print(f"ok test_bit_identical_to_before({len(ref)} 項目、{REF_COMMIT} と同じ。perf は丸めの差まで)")


NEUTRAL = dict(sustain=1.0, detune=1.0, prompt=strings.PROMPT, strike=1.0, inharm=1.0, hammer_mass=1.0,
               T60_release=0.25)


def test_explicit_defaults():
    for f0, v, d, h in NOTE_CASES:
        a = strings.render_note(f0, v, d, hold=h)
        b = strings.render_note(f0, v, d, hold=h, params=NoteParams(f0, **NEUTRAL))
        assert np.array_equal(a, b), f0
    a = perform.render_performance(_perf_notes(), [(0.3, 1.0)], length=1.6, normalize=False)
    b = perform.render_performance(_perf_notes(), [(0.3, 1.0)], length=1.6, normalize=False, tone=dict(NEUTRAL))
    c = perform.render_performance(_perf_notes(), [(0.3, 1.0)], length=1.6, normalize=False, tone={})
    assert np.array_equal(a, b) and np.array_equal(a, c)
    assert midi_io.velocity_to_speed(90) == midi_io.velocity_to_speed(90, lo=0.6, hi=5.5)
    print("ok test_explicit_defaults")


def _f1_measured(x, f0, B):
    """0.1〜1.1 s の FFT で、基音付近(±3 %)のピークの周波数(check.py と同じ測り方)。"""
    seg = x[int(0.1 * FS):int(1.1 * FS)]
    seg = seg * np.hanning(len(seg))
    X = np.abs(np.fft.rfft(seg, 16 * FS))
    fr = np.fft.rfftfreq(16 * FS, 1 / FS)
    fe = f0 * np.sqrt(1 + B)
    m = (fr > fe * 0.97) & (fr < fe * 1.03)
    return fr[m][np.argmax(X[m])]


def test_knobs_change_and_stay_in_tune():
    f0 = 261.63
    base = strings.render_note(f0, 2.5, 1.2)
    for kw in (dict(sustain=0.6), dict(sustain=1.6), dict(detune=0.0), dict(detune=3.0), dict(prompt=0.4),
               dict(prompt=0.8), dict(strike=0.7), dict(strike=1.4), dict(inharm=0.5), dict(inharm=3.0),
               dict(hammer_mass=0.7), dict(hammer_mass=1.4)):
        p = NoteParams(f0, **kw)
        x, p2, sc, _ = strings.render_note(f0, 2.5, 1.2, params=p, return_info=True)
        assert np.all(np.isfinite(x)) and not np.array_equal(x, base), kw
        c0 = strings.unison_layout(f0, p.n_strings, detune=p.detune)[0]  # sc は1本目の弦
        assert abs(1200 * np.log2(sc.f1_discrete / f0) - c0) < 1e-6, kw  # 離散系の基音はぴったり
        if "detune" not in kw:  # 複弦のずれがあると、ピークはずれの平均(ほぼ 0 セント)のまわりで揺れる
            c = 1200 * np.log2(_f1_measured(x, f0, 0.0) / f0)
            assert abs(c) < 1.0, (kw, c)
    # 弦の硬さ・打弦位置は音域の端でも音程を合わせ直す(高音は B が大きい)
    for f in (55.0, 1046.5, 3520.0):
        for kw in (dict(inharm=3.0), dict(inharm=0.5), dict(strike=0.7), dict(strike=1.4)):
            x, p2, sc, _ = strings.render_note(f, 2.5, 1.2, params=NoteParams(f, detune=0.0, **kw), return_info=True)
            assert np.all(np.isfinite(x)), (f, kw)
            c = 1200 * np.log2(_f1_measured(x, f, 0.0) / f)
            assert abs(c) < 1.0, (f, kw, c)
    # 余韻の長さ: 倍率がそのまま T60 にかかる
    assert abs(NoteParams(f0, sustain=1.6).T60_low / NoteParams(f0).T60_low - 1.6) < 1e-12
    # 二段減衰: prompt の範囲外は止める
    try:
        strings.default_bridge(f0, NoteParams(f0, prompt=1.6))
    except ValueError:
        pass
    else:
        raise AssertionError("prompt >= AFTER を通してしまった")
    # dataclasses.replace で作り直しても倍率は二重にかからない
    from dataclasses import replace
    p = NoteParams(f0, sustain=1.6, inharm=3.0, strike=0.7, hammer_mass=1.4)
    q = replace(p, f0=f0 * 1.001)
    assert (q.T60_low, q.B, q.x_hammer, q.M_H) == (p.T60_low, p.B, p.x_hammer, p.M_H)
    # タッチの幅
    assert abs(midi_io.velocity_to_speed(127, lo=0.4, hi=7.0) - 7.0) < 1e-12
    print("ok test_knobs_change_and_stay_in_tune")


if __name__ == "__main__":
    test_explicit_defaults()
    test_knobs_change_and_stay_in_tune()
    test_bit_identical_to_before()
    print("all ok")
