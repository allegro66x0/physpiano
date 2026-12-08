"""今の既定(2026-12-08 から)の確認。  python tests_defaults.py

1. 既定の値: 音色の版 7・響板 v10・弦の非線形 "physical3"(縦の重み 1。音域の弱め方は LONG_FADE_PHYS3、A4 から上はなし)・
   ストレッチ 1。値を書くのは defaults.py だけで、各モジュールの名前・スキーマの default(画面の既定と同じ)がそれと同じ
2. 既定の呼び出しが、版などを明示した呼び出しとビット単位で同じ(render_note・bridge_coupling・to_audio・
   build_bank・render_performance・エンジンの音律)
3. legacy_defaults.pin() で以前の既定(版 1・v1・なし・なし)の明示と同じに戻る
"""
from __future__ import annotations

import sys

import numpy as np

import body
import defaults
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


def test_one_place():
    """既定の値は defaults.py の 1 か所に書き、各モジュールの名前(実行中に書き換える名前)とスキーマの default が同じ。
    スキーマの default は画面の既定(editor/src/model/instrument.ts の CHOICES の def)とも同じ(instrument.test.ts が確かめる)"""
    import json
    from pathlib import Path
    now = {"version": params.TONE_VERSION, "board": body.BOARD, "nonlinear": strings.NONLINEAR}
    want = {"version": defaults.TONE_VERSION, "board": defaults.BOARD, "nonlinear": defaults.NONLINEAR}
    check(now == want and tuning.DEFAULT_STRETCH == defaults.STRETCH,
          f"モジュールの既定 = defaults.py({now}、ストレッチ {tuning.DEFAULT_STRETCH})")
    sch = json.loads((Path(__file__).resolve().parent / "docs" / "schema" / "project.schema.json").read_text(encoding="utf-8"))
    tone = sch["properties"]["instrument"]["properties"]["tone"]["properties"]
    got = {k: tone[k].get("default") for k in want}
    check(got == want, f"スキーマの tone の default = defaults.py({got})")
    check(all(want[k] in tone[k]["enum"] for k in want), "既定の版は画面で選べる版(スキーマの enum)の中")


def test_values():
    check(params.TONE_VERSION == 7, "params.TONE_VERSION = 7")
    check(body.BOARD == "v10", 'body.BOARD = "v10"')
    check(strings.NONLINEAR == "physical3" and strings.LONG_GAIN_PHYSICAL == 1.0 and strings.LONG_GAIN_SOFT == 0.1,
          'strings.NONLINEAR = "physical3"(縦の重み 1。"soft" は 0.1 のまま)')
    cfg = strings.nonlinear_config("default")
    check(cfg is not None and cfg.tension and cfg.longitudinal and cfg.long_gain == 1.0,
          '"default" → 張力の揺れ + 縦振動 1(物理どおり)')
    check(cfg is not None and cfg.long_fade == strings.LONG_FADE_PHYS3 and strings.LONG_FADE_PHYS3[-1] == (440.0, 0.0),
          '"default" の縦の弱め方は LONG_FADE_PHYS3(A4 から上はなし)')
    check(tuning.DEFAULT_STRETCH == 1.0, "tuning.DEFAULT_STRETCH = 1")
    p = NoteParams(98.0)
    check(p.tone == 7 and p.remeasure7 and p.loss2 and p.hammer_pos2 and p.strike_spread == 0.15e-3 and p.sym_tune2 and not p.hammer2
          and p.hammer_treble5 and p.two_stage5 and p.two_stage6 and p.b_spread == 0.015 and p.mid_felt == 0.6 and p.inharm_iowa == 1.0,
          "NoteParams の既定は版 7 の中身")


def test_explicit():
    # 233.08(A#3 の二段減衰)・523.25(C5 の弦の硬さ)は版 6 と版 7 で違う音、2093(C7 のローパス)は v8 と v10 で違う音
    for f0 in (49.0, 97.99886, 233.08, 261.63, 523.25, 1046.5, 2093.0):
        a = render_note(f0, 2.5, 0.6)
        b = render_note(f0, 2.5, 0.6, params=NoteParams(f0, tone=7), nonlinear="physical3")
        check(same(a, b), f"render_note @ {f0:.1f} Hz: 既定 = 版 7 + physical3")
        check(same(body.bridge_coupling(a, f0), body.bridge_coupling(a, f0, board="v10")),
              f"bridge_coupling @ {f0:.1f} Hz: 既定 = v10")
    x = render_note(97.99886, 2.5, 0.8)
    check(same(body.to_audio(x, f0=97.99886, normalize=False), body.to_audio(x, f0=97.99886, board="v10", normalize=False)),
          "to_audio: 既定 = v10")
    _, f0s = piano_keys()
    b0, b4 = build_bank(f0s), build_bank(f0s, loss2=True, tune2=True)
    check(same(b0.r_free, b4.r_free) and same(b0.cos_th, b4.cos_th) and same(b0.gain, b4.gain),
          "build_bank: 既定 = loss2・tune2")
    # 共鳴弦は弾いた弦と同じ版で作る(版 5 は F2〜A#2 の弦の硬さ B が版 6・7 と違う。版 7 は C5 が版 6 と違う)
    sf = [87.31, 110.0, 220.0, 523.25, 1046.5]
    bd, b7, b6, b5 = build_bank(sf), build_bank(sf, tone=7), build_bank(sf, tone=6), build_bank(sf, tone=5)
    check(same(bd.cos_th, b7.cos_th) and same(bd.r_free, b7.r_free) and same(bd.gain, b7.gain)
          and not same(bd.cos_th, b6.cos_th) and not same(bd.cos_th, b5.cos_th), "build_bank: 既定 = 版 7、tone=5・6 ならその版の弦")
    import perform
    perform._BANK_CACHE.clear()
    render_performance([Note(0.0, 110.0, 1.0, 0.2)], [(0.0, 1.0)], length=0.3, normalize=False, tone={"tone": 5},
                       string_f0s=sf)
    (bk,) = perform._BANK_CACHE.values()
    check(same(bk.cos_th, b5.cos_th) and same(bk.r_free, b5.r_free) and same(bk.gain, b5.gain),
          'render_performance(tone={"tone": 5}): 共鳴弦も版 5(以前は B などが既定の版のままだった)')
    notes = [Note(0.0, 65.406, 1.5, 0.8), Note(0.1, 196.0, 1.0, 0.6), Note(0.3, 261.63, 1.0, 0.4)]
    ped = [(0.0, 1.0), (1.0, 0.0)]
    y0 = render_performance(notes, ped, tail=0.4, normalize=False)
    y1 = render_performance(notes, ped, tail=0.4, normalize=False, tone={"tone": 7}, nonlinear="physical3", board="v10")
    check(same(y0, y1), "render_performance: 既定 = 版 7 + physical3 + v10")


def test_n_strings():
    """弦の本数の境目は 1 通り: strings.unison_layout の既定(本数を省いたとき)は params.n_strings_for と同じ
    (40 Hz 未満 = D#1 まで 1 本、90 Hz 未満 = F2 まで 2 本、F#2 から上 3 本。以前の unison_layout は 41 / 100 Hz で、
    F#2・G2 を 2 本にしていた)。エンジン・render_note は NoteParams.n_strings を渡すので、こちらに合わせる。"""
    from strings import string_cents, unison_layout
    fs_ = [27.5, 38.9, 39.99, 40.0, 40.5, 41.2, 87.31, 89.9, 90.0, 92.5, 97.999, 99.9, 100.0, 261.63, 4186.0]
    check(all(len(unison_layout(f)) == params.n_strings_for(f) == NoteParams(f).n_strings
              and len(string_cents(NoteParams(f))) == params.n_strings_for(f) for f in fs_),
          "弦の本数: unison_layout の既定 = params.n_strings_for = NoteParams.n_strings(40 / 90 Hz)")
    check([params.n_strings_for(440.0 * 2 ** ((m - 69) / 12)) for m in (27, 28, 41, 42)] == [1, 2, 2, 3],
          "12 平均律で D#1 は 1 本、E1〜F2 は 2 本、F#2 から 3 本")


def test_version5():
    """版 5 の直しは版 5 だけに効く(版 4 は二段減衰 0.6 / 1.5・フェルト・ユニゾンが以前のまま)。"""
    from strings import string_cents, two_stage_ratios, unison_layout
    for f0 in (220.0, 523.25, 2093.0):
        p4, p5 = NoteParams(f0, tone=4), NoteParams(f0, tone=5)
        check(two_stage_ratios(p4) == (0.6, 1.5) and p4.alpha_H == params._ALPHA(f0)
              and string_cents(p4, 3) == unison_layout(f0, 3), f"{f0:.0f} Hz: 版 4 は以前のまま")
        pr, af = two_stage_ratios(p5)
        check(abs(pr - params._PROMPT5(f0)) < 1e-12 and abs(af - params._AFTER5(f0)) < 1e-12,
              f"{f0:.0f} Hz: 版 5 の二段減衰は音域の値({pr:.2f} / {af:.2f})")
        # prompt のつまみは音域の値への倍率(0.6 = そのまま、0.3 = 半分)
        check(abs(two_stage_ratios(NoteParams(f0, tone=5, prompt=0.3))[0] - 0.5 * min(pr, 0.95 * af)) < 1e-9
              or two_stage_ratios(NoteParams(f0, tone=5, prompt=0.3))[0] == 0.95 * af,
              f"{f0:.0f} Hz: 版 5 の prompt は倍率")
    # 低音(A2 まで)は二段減衰・ユニゾンが版 4 と同じ、高音のハンマーは軽く・硬く(フェルトの指数は同じ)
    check(two_stage_ratios(NoteParams(98.0, tone=5)) == (0.6, 1.5) or abs(two_stage_ratios(NoteParams(98.0, tone=5))[0] - 0.6) < 1e-9,
          "G2 の二段減衰は版 4 と同じ")
    check(NoteParams(2093.0, tone=5).M_H < NoteParams(2093.0, tone=4).M_H and NoteParams(2093.0, tone=5).K_H > NoteParams(2093.0, tone=4).K_H
          and NoteParams(2093.0, tone=5).alpha_H == NoteParams(2093.0, tone=4).alpha_H, "C7 のハンマーは版 5 で軽く・硬い(指数は同じ)")
    check(NoteParams(523.25, tone=5).M_H == NoteParams(523.25, tone=4).M_H, "C5 のハンマーは版 4 と同じ")


def test_version6():
    """版 6 = 版 5 + 弦ごとの B のばらつき 1.5 % + C6 より上の二段減衰をゆるやかに(A4 から下の二段減衰は版 5 と同じ)。"""
    from strings import two_stage_ratios
    for f0 in (98.0, 220.0, 440.0):
        check(two_stage_ratios(NoteParams(f0, tone=6)) == two_stage_ratios(NoteParams(f0, tone=5)),
              f"{f0:.0f} Hz: 版 6 の二段減衰は版 5 と同じ")
    for f0 in (1046.5, 2093.0, 4186.0):
        p5, p6 = two_stage_ratios(NoteParams(f0, tone=5)), two_stage_ratios(NoteParams(f0, tone=6))
        check(p6[0] > 2 * p5[0] and p6[1] < p5[1], f"{f0:.0f} Hz: 版 6 は初期が長く({p5[0]:.2f} → {p6[0]:.2f})、"
              f"余韻が短い({p5[1]:.2f} → {p6[1]:.2f})")
    check(NoteParams(440.0, tone=5).b_spread == 0.06 and NoteParams(440.0, tone=6).b_spread == 0.015,
          "弦ごとの B のばらつき: 版 5 は 6 %、版 6 は 1.5 %")
    # 中音のフェルト 0.6: A3〜D#5 で K_H が 0.6 倍、G2 より下・C6 より上は版 5 と同じ、K_H を渡したときはかけない
    k = lambda f, **kw: NoteParams(f, **{"tone": 6, **kw}).K_H  # noqa: E731
    check(abs(k(440.0) / k(440.0, tone=5) - 0.6) < 1e-12 and k(98.0) == k(98.0, tone=5) and k(1046.5) == k(1046.5, tone=5)
          and k(440.0, K_H=1e10) == 1e10 and abs(k(440.0, mid_felt=1.0) / k(440.0, tone=5) - 1.0) < 1e-12,
          "中音のフェルト: A4 で 0.6 倍、G2・C6 は版 5 と同じ、K_H を渡せばそのまま、1 でかけない")
    # 弦の硬さを Iowa に: A1 と A3 から上は版 5 と同じ、F2〜A#2 で 1.65 倍、E2 → F2 で段
    b = lambda f, **kw: NoteParams(f, **{"tone": 6, **kw}).B  # noqa: E731
    check(b(55.0) == b(55.0, tone=5) and b(261.63) == b(261.63, tone=5) and abs(b(110.0) / b(110.0, tone=5) - 1.65) < 1e-9
          and b(87.31) / b(87.31, tone=5) > b(82.41) / b(82.41, tone=5) + 0.3 and b(110.0, inharm_iowa=0.0) == b(110.0, tone=5),
          "弦の硬さ: A1・C4 は版 5 と同じ、A2 で 1.65 倍、E2 → F2 で段、inharm_iowa 0 でかけない")


def test_version7():
    """版 7 = 版 6 のうち、Ravel を測って決めた値を Iowa・Salamander で測り直した値に: 中高音の弦の硬さの C5 の点(1.45 → 1.6)と
    二段減衰の初期の A#3 の点(0.45 → 0.54)だけが違う(点の間は PCHIP なので、隣の点までの間も少し動く)。"""
    from strings import two_stage_ratios
    b = lambda f, t: NoteParams(f, tone=t).B  # noqa: E731
    check(all(b(f, 7) == b(f, 6) for f in (55.0, 82.41, 110.0, 261.63, 1046.5, 2093.0, 3000.0, 4186.0))
          and abs(b(523.25, 7) / b(523.25, 6) - 1.6 / 1.45) < 1e-9 and 1.0 < b(440.0, 7) / b(440.0, 6) < 1.6 / 1.45,
          "版 7 の弦の硬さ: 点は C5 だけ 1.6 / 1.45 倍(A2 より下・C7 より上と、ほかの点は版 6 と同じ)")
    tr = lambda f, t: two_stage_ratios(NoteParams(f, tone=t))  # noqa: E731
    check(all(tr(f, 7) == tr(f, 6) for f in (98.0, 110.0, 220.0, 261.63, 300.0, 440.0, 523.25, 600.0, 1046.5, 4186.0))
          and abs(tr(233.08, 7)[0] - 0.54) < 1e-9 and abs(tr(233.08, 6)[0] - 0.45) < 1e-9 and tr(233.08, 7)[1] == tr(233.08, 6)[1],
          "版 7 の二段減衰: 初期の点は A#3 だけ 0.54(版 6 は 0.45)。A3 より下・C4 から上と余韻は同じ")
    check(abs(tr(233.08, 5)[0] - 0.45) < 1e-9
          and abs(two_stage_ratios(NoteParams(233.08, tone=5, remeasure7=True))[0] - 0.54) < 1e-9
          and abs(two_stage_ratios(NoteParams(233.08, tone=7, two_stage6=False))[0] - 0.54) < 1e-9
          and all(two_stage_ratios(NoteParams(f, tone=5, remeasure7=True)) == tr(f, 5) for f in (220.0, 261.63, 1046.5, 2093.0)),
          "remeasure7 は版 5 の二段減衰(two_stage6 なし)にも同じように効く(A#3 だけ 0.54)")
    p6, p7 = NoteParams(440.0, tone=6), NoteParams(440.0, tone=7)
    check(p7.t60_high5 == p6.t60_high5 == 2.0 and p7.T60_high == p6.T60_high and p7.K_H == p6.K_H,
          "版 7: 高い倍音の T60(2.0)・ハンマーは版 6 と同じ")


def test_board_v10():
    """響板 v10: 全体の補正は V10_FIX、1 音ずつの補正の上側は V6_FIX、高音のローパスの C7 は 1.44、整音は自分の表 EVEN_DB_V10。
    UAD Ravel を測った補正(V7_FIX・V5_FIX・V6M_FIX)を使わない。"""
    sp = body._spec("v10")
    check(sp["fix"] is body.V10_FIX and sp["note_fix"][0] is body.V6_FIX and sp["note_fix"][1] is body.V10_FIX,
          "v10: 補正は V10_FIX と V6_FIX だけ(V7_FIX・V6M_FIX を使わない)")
    from scipy.signal import freqz
    check(body.note_fix_fir(440.0, board="v10") is None and body.note_fix_fir(659.26, board="v10") is not None,
          "v10: 1 音ずつの補正は A4 より上だけ")
    f = np.array([300.0, 900.0, 3800.0])
    _, H = freqz(body.note_fix_fir(1046.5, board="v10"), worN=f, fs=body.FS)
    got = 20 * np.log10(np.abs(H))
    want = body._fix_db(body.V6_FIX, f) - body._fix_db(body.V10_FIX, f)
    check(np.all(np.abs((got - got[0]) - (want - want[0])) < 0.5),
          "v10: C6 の 1 音ずつの補正の形は V6_FIX − V10_FIX(0.5 dB 以内)")
    check(abs(body.treble_lp(2093.0, board="v10")[0] / 2093.0 - 1.44) < 1e-9 and abs(body.treble_lp(2093.0, board="v8")[0] / 2093.0 - 1.35) < 1e-9
          and body.treble_lp(4186.0, board="v10") == body.treble_lp(4186.0, board="v8")
          and body.treble_lp(1046.5, board="v10") == body.treble_lp(1046.5, board="v8"),
          "v10: 高音のローパスは C7 だけ 1.44(v4・v8 は 1.35)")
    check(body.even_table("v10") is body.EVEN_DB_V10 and body.even_table("v8") is body.EVEN_DB and body.even_table("v4") is None
          and len(body.EVEN_DB_V10) == 88 and body.EVEN_DB_V10 != body.EVEN_DB,
          "整音: v10 は EVEN_DB_V10(88 鍵。v8 の表と違う)、v8 は EVEN_DB、v4 はなし")
    x = render_note(622.25, 1.0, 0.5)
    saved = body.EVEN_DB_V10
    try:
        body.EVEN_DB_V10 = tuple((m, 0.0) for m, _ in saved)
        flat = body.bridge_coupling(x, 622.25, board="v10")
    finally:
        body.EVEN_DB_V10 = saved
    r = np.max(np.abs(body.bridge_coupling(x, 622.25, board="v10"))) / np.max(np.abs(flat))
    want_db = -body.EVEN_AMOUNT * dict(body.EVEN_DB_V10)[75]
    check(abs(20 * np.log10(r) - want_db) < 0.01, f"整音: D#5 は v10 で {20 * np.log10(r):+.2f} dB(表から {want_db:+.2f} dB。実行中に書き換えた表を読む)")


def test_board_v8():
    """響板 v8: 全体の補正は v7、1 音ずつの補正は A4 まではなし(整音を外すと v7 とビット単位で同じ)、E5 から上は v6m − v7
    (音の大きさは変えない)、鍵ごとの整音(−0.7 × EVEN_DB)。"""
    x = render_note(261.63, 1.5, 0.5)
    saved, body.EVEN_AMOUNT = body.EVEN_AMOUNT, 0.0
    try:
        check(same(body.bridge_coupling(x, 261.63, board="v8"), body.bridge_coupling(x, 261.63, board="v7")),
              "v8: C4 の 1 音ずつの補正はなし(整音を外すと v7 と同じ)")
    finally:
        body.EVEN_AMOUNT = saved
    check(body.note_fix_fir(440.0, board="v8") is None and body.note_fix_fir(659.26, board="v8") is not None
          and body.note_fix_fir(659.26, board="v7") is None, "v8: 1 音ずつの補正は A4 より上だけ")
    from scipy.signal import freqz
    f = np.array([300.0, 900.0, 3800.0])
    _, H = freqz(body.note_fix_fir(1046.5, board="v8"), worN=f, fs=body.FS)
    got = 20 * np.log10(np.abs(H))
    want = body._fix_db(body.V6M_FIX, f) - body._fix_db(body.V7_FIX, f)
    check(body.NOTE_FIX_NEUTRAL and np.all(np.abs((got - got[0]) - (want - want[0])) < 0.5),
          "v8: C6 の 1 音ずつの補正の形は v6m − v7(0.5 dB 以内。大きさは変えない分だけ全体をずらす)")
    n = np.arange(1, 9)
    _, H = freqz(body.note_fix_fir(698.46, board="v8"), worN=n * 698.46, fs=body.FS)
    g = 10 * np.log10(np.sum(np.abs(H) ** 2 / n ** 2) / np.sum(1.0 / n ** 2))
    check(abs(g) < 1.5, f"v8: F5 の 1 音ずつの補正で倍音(1/n² の重み)の大きさがほぼ変わらない({g:+.1f} dB)")
    # 整音: v8 では鍵ごとに −0.7 × EVEN_DB、v4 にはかけない
    x = render_note(622.25, 1.0, 0.5)
    r8 = np.max(np.abs(body.bridge_coupling(x, 622.25, board="v8"))) / np.max(np.abs(body.bridge_coupling(x, 622.25, board="v7")))
    want_db = -body.EVEN_AMOUNT * dict(body.EVEN_DB)[75]
    check(body.EVEN_AMOUNT == 0.7 and abs(20 * np.log10(r8) - want_db) < 0.6 and not body._spec("v4").get("even"),
          f"整音: D#5 は v8 で {20 * np.log10(r8):+.1f} dB(表から {want_db:+.1f} dB)、v4 にはかけない")


def test_board_v4():
    """響板 v4: 打鍵の音は鍵の底・アクション・離鍵の音で足す・高域の持ち上げは v3 より小さい。"""
    x = render_note(523.25, 2.5, 0.3)
    check(same(body.bridge_coupling(x, 523.25, board="v4"), body.bridge_coupling(x, 523.25, board="v3")),
          "v4: C5 の bridge_coupling は v3 と同じ(高音のローパスは C6 から。打鍵の音は鍵の底の音 key_force で別に足す)")
    # 鍵の底の音: 先触れの「カチッ」が主な音の約 50 ms 前、mf では主な音が弦の打鍵と同時。弱いと主な音が遅れる。同じ音は同じ
    pre, k = body.key_force(523.25, 2.26, board="v4")
    pre_pp, _ = body.key_force(523.25, 1.0, board="v4")
    check(abs(pre / body.FS + body.V4_KEY["click"][0]) < 1e-3 and pre_pp < pre and np.array_equal(body.key_force(523.25, 2.26, board="v4")[1], k)
          and abs(np.max(k[pre:pre + int(0.01 * body.FS)]) - body.V4_KEY["amp"]) < 0.4 * body.V4_KEY["amp"]
          and body.key_force(523.25, 2.26, board="v3") is None and body.key_force(41.2, 2.26, board="v4") is not None,
          f"v4: 鍵の底の音(打鍵の {pre / body.FS * 1e3:.0f} ms 前から、pp では主な音が遅れる。全音域、v3 はなし)")
    r = body.release_force(523.25, board="v4")
    check(r is not None and len(r) / body.FS < 0.02 and body.release_force(523.25, board="v3") is None,
          f"v4: 離鍵の音({len(r) / body.FS * 1e3:.0f} ms)")
    # アクションのノイズ: ステレオ(左右で別々の雑音)、打鍵の少し前(先触れ)から始まり、同じ音・同じ速さならいつも同じ。
    # 低音(A3 より下)にはない
    pre, y = body.action_noise(2093.0, 2.26, board="v4")
    coh = abs(np.sum(y[:, 0] * y[:, 1])) / np.sqrt(np.sum(y[:, 0] ** 2) * np.sum(y[:, 1] ** 2))
    check(y.ndim == 2 and y.shape[1] == 2 and coh < 0.3 and 0.008 * body.FS <= pre <= 0.035 * body.FS
          and np.max(np.abs(y[:pre])) > 0 and np.array_equal(body.action_noise(2093.0, 2.26, board="v4")[1], y)
          and body.action_noise(98.0, 2.26, board="v4") is None and body.action_noise(2093.0, 2.26, board="v3") is None,
          f"v4: アクションのノイズはステレオ(左右の相関 {coh:.2f})、打鍵の {pre / body.FS * 1e3:.0f} ms 前から(同じ音は同じ。G2・v3 はなし)")
    N = np.zeros((body.FS, 2))
    body.add_action_noise(N, 100, 2093.0, 2.26, board="v4")
    check(np.array_equal(N[:100 + len(y) - pre], y[pre - 100:]) and np.all(N[100 + len(y) - pre:] == 0),
          "v4: add_action_noise は打鍵のサンプルの前から足し、配列の外は切る")
    t3, t4 = body._target_db(np.array([1000.0, 5000.0]), board="v3"), body._target_db(np.array([1000.0, 5000.0]), board="v4")
    check((t4[1] - t4[0]) < (t3[1] - t3[0]) - 3, "v4: 1 kHz → 5 kHz の持ち上げが v3 より 3 dB 以上小さい")


def test_long_fade():
    """縦振動の音域の重み(LONG_FADE_PHYS3): A1 は縦の重み 1 と同じ、A4 から上は張力の揺れだけと同じ、間は点の列の値。"""
    w = strings.long_fade_weight
    check(w(110.0, (220.0, 440.0)) == 1.0 and w(440.0, (220.0, 440.0)) == 0.0
          and abs(w(220.0 * 2 ** 0.5, (220.0, 440.0)) - 0.5) < 1e-12 and w(1000.0, None) == 1.0,
          "long_fade_weight: 端は 1 と 0、対数で真ん中は 0.5")
    p3 = strings.LONG_FADE_PHYS3
    check(w(55.0, p3) == 1.0 and abs(w(110.0, p3) - 0.4) < 1e-12 and w(440.0, p3) == 0.0 and 0 < w(311.13, p3) < 0.025,
          "LONG_FADE_PHYS3: A1 で 1、A2 で 0.4、A4 で 0")
    old_soft = strings.Nonlinear(long_gain=1.0)   # 音域で弱める前の physical
    check(same(render_note(55.0, 2.0, 0.5), render_note(55.0, 2.0, 0.5, nonlinear=old_soft)), "55 Hz: 既定 = 縦の重み 1 のまま")
    for f0 in (440.0, 523.25, 659.26):
        check(same(render_note(f0, 3.0, 0.5), render_note(f0, 3.0, 0.5, nonlinear="tension")),
              f"{f0:.0f} Hz: 既定 = 張力の揺れだけ(縦なし)")
    f0 = 311.13   # 間: 縦は弱まるが残る
    a, b, c = (render_note(f0, 3.0, 0.5, nonlinear=x) for x in ("default", "tension", old_soft))
    da, dc = np.sqrt(np.mean((a - b) ** 2)), np.sqrt(np.mean((c - b) ** 2))
    check(0.0 < da < 0.5 * dc, f"{f0:.0f} Hz: 縦の分は重み 1 よりずっと小さく、0 ではない({da / dc:.3f} 倍)")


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
        params.TONE_VERSION, body.BOARD, strings.NONLINEAR, tuning.DEFAULT_STRETCH = (
            defaults.TONE_VERSION, defaults.BOARD, defaults.NONLINEAR, defaults.STRETCH)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    test_one_place()
    test_values()
    test_explicit()
    test_n_strings()
    test_version5()
    test_version6()
    test_version7()
    test_board_v8()
    test_board_v10()
    test_board_v4()
    test_long_fade()
    test_engine_tuning()
    test_legacy()
    print(f"{len(FAILS)} 件 FAIL" if FAILS else "すべて ok")
    sys.exit(1 if FAILS else 0)
