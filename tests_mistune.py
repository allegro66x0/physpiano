"""調律の狂い(NoteParams.mistune)の確認。  python tests_mistune.py

1. mistune = 1(既定)は付ける前とビット単位で同じ(弦・共鳴弦・演奏)
2. 0 でユニゾンが狭く、2・3 で広く、鍵全体のずれが乗る。同じ鍵・同じ種はいつも同じ、種で変わる
3. 弦の音程が string_cents どおりに動く(書き出した音の基音)
4. 共鳴弦も同じずれ(build_bank の周波数)、エンジンの instrument.mistune が弦・共鳴弦・キャッシュの鍵に効く
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

import strings
import params
from params import FS, NoteParams
from perform import Note, render_performance
from strings import mistune_offsets, mistune_spread, render_note, string_cents, unison_layout
from sympathetic import build_bank

FAILS = []
HERE = Path(__file__).resolve().parent


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def same(a, b):
    return a.shape == b.shape and np.array_equal(a, b)


def test_identity():
    for f0 in (32.7, 65.41, 261.63, 1046.5):
        p = NoteParams(f0)
        # 版 5 は C4 より上のユニゾンを params._DETUNE5 の倍率で狭める(版 4 までは 1)
        dt = params._DETUNE5(f0) if p.two_stage5 else 1.0
        check(string_cents(p) == unison_layout(f0, p.n_strings, detune=dt), f"mistune 1 @ {f0:.1f} Hz: unison_layout と同じ")
    f0 = 97.99886
    a = render_note(f0, 2.5, 0.5)
    b = render_note(f0, 2.5, 0.5, params=NoteParams(f0, mistune=1.0, mistune_seed=0))
    check(same(a, b), "render_note: mistune 1 = 既定")
    f0s = np.array([65.41, 130.81, 261.63])
    b0, b1 = build_bank(f0s), build_bank(f0s, mistune=1.0)
    check(same(b0.cos_th, b1.cos_th), "build_bank: mistune 1 = 既定")
    notes = [Note(0.0, 130.81, 0.8, 0.8), Note(0.1, 261.63, 0.6, 0.5)]
    y0 = render_performance(notes, [(0.0, 1.0)], tail=0.3, normalize=False)
    y1 = render_performance(notes, [(0.0, 1.0)], tail=0.3, normalize=False, tone={"mistune": 1.0})
    check(same(y0, y1), "render_performance: tone mistune 1 = 既定")


def test_shape():
    check(mistune_spread(0) == 0.3 and mistune_spread(1) == 1.0 and mistune_spread(2) == 4.5 and mistune_spread(3) == 11.0,
          "ユニゾンの倍率 0 → 0.3、1 → 1、2 → 4.5、3 → 11")
    f0 = 261.63
    w = {m: (lambda c: max(c) - min(c))(string_cents(NoteParams(f0, mistune=m))) for m in (0, 1, 2, 3)}
    check(w[0] < w[1] < w[2] < w[3], "C4 のユニゾンの幅 " + " / ".join(f"{m}: {v:.2f}" for m, v in w.items()) + " セント")
    check(mistune_offsets(f0, 3, 1.0) == [0.0, 0.0, 0.0] and mistune_offsets(f0, 3, 0.5) == [0.0, 0.0, 0.0],
          "m ≤ 1 では乱数のずれなし")
    a, b = mistune_offsets(f0, 3, 2.5, 0), mistune_offsets(f0, 3, 2.5, 0)
    c = mistune_offsets(f0, 3, 2.5, 7)
    check(a == b and a != c, "同じ鍵・同じ種は同じずれ、種で変わる")
    # 鍵全体のずれ(弦の平均)の広がり: 88 鍵で標準偏差 ≈ MISTUNE_KEY_CENTS·(m − 1)
    ks = [np.mean(mistune_offsets(440 * 2 ** ((k - 69) / 12), 3, 3.0)) for k in range(21, 109)]
    sd = float(np.std(ks))
    check(2.5 < sd < 7.5, f"m = 3 の鍵全体のずれの標準偏差 {sd:.2f} セント(目安 5)")
    one = mistune_offsets(30.0, 1, 3.0)
    check(len(one) == 1 and one[0] != 0.0, "単弦の鍵も鍵全体のずれは乗る")


def _f0_of(x, fs, guess):
    """基音の周波数(guess の ±3 % で、窓をかけたスペクトルのピークを放物線で)。"""
    n = len(x)
    nfft = 1 << 22
    X = np.abs(np.fft.rfft(x * np.hanning(n), nfft))
    f = np.fft.rfftfreq(nfft, 1 / fs)
    sel = (f > guess * 0.97) & (f < guess * 1.03)
    i = np.flatnonzero(sel)[np.argmax(X[sel])]
    a, b, c = np.log(X[i - 1:i + 2] + 1e-30)
    return f[i] + 0.5 * (a - c) / (a - 2 * b + c) * (f[1] - f[0])


def test_pitch():
    f0 = 523.25
    for m, seed in ((3.0, 0), (3.0, 5)):
        p = NoteParams(f0, mistune=m, mistune_seed=seed)
        cs = string_cents(p)
        x = render_note(f0, 2.0, 2.0, params=p, nonlinear=False)
        got = 1200 * math.log2(_f0_of(x[int(0.3 * FS):], FS, f0) / f0)
        # ユニゾンが広いとスペクトルで弦が分かれるので、いちばん強い山はどれかの弦の基音の近く。
        # 駒の結合が強い(版 5 の速い二段減衰)と、山は弦と弦のあいだに寄ることがある
        check(min(cs) - 0.6 < got < max(cs) + 0.6 and abs(got) > 1.0,
              f"C5 mistune {m} 種 {seed}: 弦のずれ {', '.join(f'{c:+.1f}' for c in cs)} → 書き出した音の山 {got:+.2f} セント")


def test_bank():
    f0 = 261.63
    bk = build_bank([f0], mistune=3.0, tune2=False)
    fn = np.arccos(bk.cos_th) * FS / (2 * np.pi)
    p = NoteParams(f0, mistune=3.0)
    want = sorted(f0 * 2 ** (c / 1200) * math.sqrt(1 + p.B) for c in string_cents(p))
    got = sorted(fn[np.abs(fn - f0) < 0.05 * f0])
    check(len(got) == 3 and max(abs(1200 * math.log2(g / w)) for g, w in zip(got, want)) < 0.05,
          "共鳴弦の基音が弾いた弦と同じずれ(3 本)")


def test_engine():
    from engine import render
    from engine.project import compile_project
    d = json.loads((HERE / "docs" / "schema" / "examples" / "project_min.json").read_text(encoding="utf-8"))
    d["notes"] = [{"id": "a", "beat": 0, "len": 1.0, "key": 60, "cents": 0.0, "vel": 90},
                  {"id": "b", "beat": 0, "len": 1.0, "key": 64, "cents": 0.0, "vel": 80}]
    c1 = compile_project(d)
    d["instrument"]["mistune"] = 3.0
    c3 = compile_project(d)
    check(c1.mistune == (1.0, 0) and c3.mistune == (3.0, 0) and c3.notes[0].mistune == (3.0, 0),
          "compile_project: instrument.mistune を読む(省くと 1)")
    p1, p3 = render.make_plan(c1, 44100), render.make_plan(c3, 44100)
    check(p1.jobs[0].key != p3.jobs[0].key and p1.sym_sig != p3.sym_sig, "弦と共鳴弦のキャッシュの鍵が変わる")
    check(render.change_time(c1, c3) == (0.0, False), "mistune を変えると全体を計算し直す")
    y1, _ = render.render_offline(c1, 44100)
    y3, _ = render.render_offline(c3, 44100)
    check(y1.shape == y3.shape and not np.array_equal(y1, y3) and np.all(np.isfinite(y3)), "エンジンの音が変わる(有限)")
    x = render.render_string(p3.jobs[0], 44100)
    ref = render_note(p3.jobs[0].f0r, c3.notes[0].speed, (p3.jobs[0].dur_n + 0.5) / 44100,
                      hold=None if p3.jobs[0].hold_n is None else (p3.jobs[0].hold_n + 0.5) / 44100,
                      params=NoteParams(p3.jobs[0].f0r, voicing=c3.notes[0].voicing, mistune=3.0))
    check(np.allclose(x[: len(ref) // 2], ref[: len(ref) // 2].astype(np.float32)), "エンジンの弦 = render_note(mistune 3)")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    test_identity()
    test_shape()
    test_pitch()
    test_bank()
    test_engine()
    print(f"{len(FAILS)} 件 FAIL" if FAILS else "すべて ok")
    sys.exit(1 if FAILS else 0)
