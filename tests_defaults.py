"""今の既定(2026-11-27 から)の確認。  python tests_defaults.py

1. 既定の値: 音色の版 4・響板 v3・弦の非線形 "soft"(縦の重み 0.1。A3〜A4 で弱めて A4 から上はなし)・ストレッチ 1
2. 既定の呼び出しが、版などを明示した呼び出しとビット単位で同じ(render_note・bridge_coupling・to_audio・
   build_bank・render_performance・エンジンの音律)
3. legacy_defaults.pin() で以前の既定(版 1・v1・なし・なし)の明示と同じに戻る
"""
from __future__ import annotations

import sys

import numpy as np

import body
import params
import strings
import tuning
from params import NoteParams
from perform import Note, render_performance
from strings import render_note
from sympathetic import build_bank, piano_keys

FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def same(a, b):
    return a.shape == b.shape and np.array_equal(a, b)


def test_values():
    check(params.TONE_VERSION == 4, "params.TONE_VERSION = 4")
    check(body.BOARD == "v3", 'body.BOARD = "v3"')
    check(strings.NONLINEAR == "soft" and strings.LONG_GAIN_SOFT == 0.1, 'strings.NONLINEAR = "soft"(縦の重み 0.1)')
    cfg = strings.nonlinear_config("default")
    check(cfg is not None and cfg.tension and cfg.longitudinal and cfg.long_gain == 0.1,
          '"default" → 張力の揺れ + 縦振動 0.1')
    check(cfg is not None and cfg.long_fade == strings.LONG_FADE_SOFT == (220.0, 440.0),
          '"default" の縦は A3 まで全量、A4 から上はなし')
    check(tuning.DEFAULT_STRETCH == 1.0, "tuning.DEFAULT_STRETCH = 1")
    p = NoteParams(98.0)
    check(p.tone == 4 and p.loss2 and p.hammer_pos2 and p.strike_spread == 0.15e-3 and p.sym_tune2 and not p.hammer2,
          "NoteParams の既定は版 4 の中身")


def test_explicit():
    for f0 in (49.0, 97.99886, 261.63, 1046.5):
        a = render_note(f0, 2.5, 0.6)
        b = render_note(f0, 2.5, 0.6, params=NoteParams(f0, tone=4), nonlinear="soft")
        check(same(a, b), f"render_note @ {f0:.1f} Hz: 既定 = 版 4 + soft")
        check(same(body.bridge_coupling(a, f0), body.bridge_coupling(a, f0, board="v3")),
              f"bridge_coupling @ {f0:.1f} Hz: 既定 = v3")
    x = render_note(97.99886, 2.5, 0.8)
    check(same(body.to_audio(x, f0=97.99886, normalize=False), body.to_audio(x, f0=97.99886, board="v3", normalize=False)),
          "to_audio: 既定 = v3")
    _, f0s = piano_keys()
    b0, b4 = build_bank(f0s), build_bank(f0s, loss2=True, tune2=True)
    check(same(b0.r_free, b4.r_free) and same(b0.cos_th, b4.cos_th) and same(b0.gain, b4.gain),
          "build_bank: 既定 = loss2・tune2")
    notes = [Note(0.0, 65.406, 1.5, 0.8), Note(0.1, 196.0, 1.0, 0.6), Note(0.3, 261.63, 1.0, 0.4)]
    ped = [(0.0, 1.0), (1.0, 0.0)]
    y0 = render_performance(notes, ped, tail=0.4, normalize=False)
    y1 = render_performance(notes, ped, tail=0.4, normalize=False, tone={"tone": 4}, nonlinear="soft", board="v3")
    check(same(y0, y1), "render_performance: 既定 = 版 4 + soft + v3")


def test_long_fade():
    """縦振動の音域の重み: A3 以下は以前の soft(縦 0.1)と同じ、A4 から上は張力の揺れだけと同じ、間はその間。"""
    w = strings.long_fade_weight
    check(w(110.0, (220.0, 440.0)) == 1.0 and w(440.0, (220.0, 440.0)) == 0.0
          and abs(w(220.0 * 2 ** 0.5, (220.0, 440.0)) - 0.5) < 1e-12 and w(1000.0, None) == 1.0,
          "long_fade_weight: 端は 1 と 0、対数で真ん中は 0.5")
    old_soft = strings.Nonlinear(long_gain=0.1)   # 音域で弱める前の soft
    for f0 in (110.0, 196.0):
        check(same(render_note(f0, 3.0, 0.5), render_note(f0, 3.0, 0.5, nonlinear=old_soft)),
              f"{f0:.0f} Hz: 既定 = 以前の soft(縦 0.1 のまま)")
    for f0 in (440.0, 523.25, 659.26):
        check(same(render_note(f0, 3.0, 0.5), render_note(f0, 3.0, 0.5, nonlinear="tension")),
              f"{f0:.0f} Hz: 既定 = 張力の揺れだけ(縦なし)")
    f0 = 311.13   # 間: 縦は弱まるが残る
    a, b, c = (render_note(f0, 3.0, 0.5, nonlinear=x) for x in ("default", "tension", old_soft))
    da, dc = np.sqrt(np.mean((a - b) ** 2)), np.sqrt(np.mean((c - b) ** 2))
    check(0.05 * dc < da < 0.95 * dc, f"{f0:.0f} Hz: 縦の分は以前の soft より小さく、0 ではない({da / dc:.2f} 倍)")


def test_engine_tuning():
    from engine.project import make_tuning
    from tuning import KeyMap, equal_temperament, stretched
    et = equal_temperament(12, kbm=KeyMap(ref_key=69, ref_hz=440.0))
    a, b = make_tuning(None), stretched(et, 1.0, fs=44100)
    check(all(a.hz(m) == b.hz(m) for m in range(21, 109)), "エンジンの音律: 既定 = ストレッチ 1")
    check(make_tuning(None, 0).hz(21) == et.hz(21) and abs(a.hz(21) / et.hz(21) - 1) > 1e-3,
          "エンジンの音律: stretch 0 で平均律そのまま、既定では A0 が低い")
    check(abs(a.hz(69) - 440.0) < 1e-9, "A4 = 440 Hz は動かない")


def test_legacy():
    import legacy_defaults
    legacy_defaults.pin()
    try:
        check(NoteParams(98.0).tone == 1 and strings.nonlinear_config("default") is None, "pin(): 版 1・非線形なし")
        f0 = 97.99886
        a = render_note(f0, 2.5, 0.6)
        b = render_note(f0, 2.5, 0.6, params=NoteParams(f0, tone=1), nonlinear=False)
        check(same(a, b), "pin(): render_note = 版 1 + 非線形なし")
        check(same(body.to_audio(a, f0=f0, normalize=False), body.to_audio(a, f0=f0, board="v1", normalize=False)),
              "pin(): to_audio = v1")
        from engine.project import make_tuning
        check(make_tuning(None).hz(21) == make_tuning(None, 0).hz(21), "pin(): ストレッチなし")
    finally:
        params.TONE_VERSION, body.BOARD, strings.NONLINEAR, tuning.DEFAULT_STRETCH = 4, "v3", "soft", 1.0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    test_values()
    test_explicit()
    test_long_fade()
    test_engine_tuning()
    test_legacy()
    print(f"{len(FAILS)} 件 FAIL" if FAILS else "すべて ok")
    sys.exit(1 if FAILS else 0)
