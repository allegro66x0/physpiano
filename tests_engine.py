"""エディタ用のエンジン(engine/)の確認。  python tests_engine.py [名前の一部 ...] [--bench]

- プロジェクトの検査(JSON Pointer の path)、拍 → 秒(docs/schema/examples/tempo_cases.json の全ケース)、
  ペダルの規則、同じ鍵の重なり、整音の折れ線、拍子
- perform.py の直し: 44.1 kHz では直す前(49693a5)とビット単位で同じ、48 kHz で C4 の基音が 261.6 Hz ± 1 セント
- 音ごとの弦のキャッシュ(音を動かしただけ・つまみを変えただけでは弦を計算し直さない)、音量の較正
- サーバー: WebSocket で hello → hello.ok、project.set → tuning.keys と status(最後に全音符が strings_done、
  coverage が final)、token・Origin、エラー、wav の書き出し
- TAKE(§6.2): 拍 → 小節、BWF の wav(bext の TimeReference を自分で読む・soundfile で読み戻す)、名前と置き場所、
  .partial が残らない・上書きしない、export の kind: "take"(範囲・余韻・本番と同じ中身)
--bench: project_full.json 程度と、100 音ほどの曲で、project.set から全部 final になるまでの時間
"""
from __future__ import annotations

import asyncio
import copy
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from engine import threads  # noqa: E402

threads.configure(lower_priority=False)

import numpy as np  # noqa: E402

from engine import ENGINE_VERSION, render  # noqa: E402
from engine.draft import DraftBank, bracket  # noqa: E402
from engine.project import (ProjectError, TempoMap, bar_start_beats, compile_project, cut_overlaps,  # noqa: E402
                            pedal_value, sample_of, validate, voicing_at)
import legacy_defaults  # noqa: E402  以前の既定(版 1・響板 v1・非線形なし・ストレッチなし)で比べる
legacy_defaults.pin()

EX = HERE / "docs" / "schema" / "examples"


def load(name):
    return json.loads((EX / name).read_text(encoding="utf-8"))


def expect_error(doc, code, path):
    try:
        compile_project(doc)
    except ProjectError as e:
        assert e.code == code, (e.code, e.message, e.path)
        assert e.path == path, (e.path, e.message)
        return e
    raise AssertionError(f"エラーにならなかった({code} {path})")


# ----------------------------------------------------------------------------
# プロジェクト
# ----------------------------------------------------------------------------
def test_validate_examples():
    validate(load("project_min.json"))
    validate(load("project_full.json"))   # 知らない項目(x_future_field)があってもよい


def test_validate_errors():
    full = load("project_full.json")
    d = copy.deepcopy(full); d["notes"][3]["key"] = 5
    expect_error(d, "invalid_project", "/notes/3/key")
    d = copy.deepcopy(full); del d["tempo"]
    expect_error(d, "invalid_project", "/tempo")
    d = copy.deepcopy(full); d["format"] = "physpiano/2"
    expect_error(d, "unsupported_format", "/format")
    d = copy.deepcopy(full); d["tempo"][0]["beat"] = 2
    expect_error(d, "invalid_project", "/tempo/0/beat")
    d = copy.deepcopy(full); d["notes"][1]["id"] = "n1"
    expect_error(d, "invalid_project", "/notes/1/id")
    d = copy.deepcopy(full); d["notes"][0]["vel"] = 80.5
    expect_error(d, "invalid_project", "/notes/0/vel")
    d = copy.deepcopy(full); d["notes"][0]["len"] = 0
    expect_error(d, "invalid_project", "/notes/0/len")
    d = copy.deepcopy(full); d["pedals"]["sustain"][1] = [3.9, 1.5]
    expect_error(d, "invalid_project", "/pedals/sustain/1/1")
    d = copy.deepcopy(full); d["instrument"]["room"]["lid"] = "open"
    expect_error(d, "invalid_project", "/instrument/room/lid")
    d = copy.deepcopy(full); d["instrument"]["voicing"][0] = [21]
    expect_error(d, "invalid_project", "/instrument/voicing/0")
    d = copy.deepcopy(full); d["tuning"] = {"scl": "x"}
    expect_error(d, "invalid_project", "/tuning/kbm")
    d = copy.deepcopy(full); d["tuning"] = 3
    expect_error(d, "invalid_project", "/tuning")
    d = copy.deepcopy(full); d["tuning"]["scl"] = "説明だけ\n"
    expect_error(d, "tuning_error", "/tuning/scl")
    d = copy.deepcopy(full); d["preparations"]["toml"] = "prep = [ { keys = \"D3\", object = \"nail\" } ]"
    expect_error(d, "prep_error", "/preparations/toml")
    d = copy.deepcopy(full); d["notes"][0]["beat"] = True
    expect_error(d, "invalid_project", "/notes/0/beat")


def test_tempo_cases():
    tc = load("tempo_cases.json")
    for case in tc["cases"]:
        tm = TempoMap(case["tempo"])
        for b, s in case["points"]:
            assert abs(tm.sec(b) - s) < 1e-9, (case, b, tm.sec(b), s)
            assert abs(tm.beat(s) - b) < 1e-9, (case, s, tm.beat(s), b)
    for c in tc["samples"]:
        assert sample_of(c["seconds"], c["fs"]) == c["sample"], c


def test_pedal_cases():
    import perform
    tc = load("tempo_cases.json")
    for case in tc["pedal_cases"]:
        for b, v in case["values"]:
            assert pedal_value(case["pedal"], b) == v, (b, pedal_value(case["pedal"], b), v)
        # perform._pedal_array も同じ規則(安定ソート: 同じ時刻は並びの後が勝つ)。拍 = 秒、fs = 100 として比べる
        P = perform._pedal_array([tuple(p) for p in case["pedal"]], 10001, 100)
        for b, v in case["values"]:
            assert P[min(int(b * 100), 10000)] == v, (b, v)
    # 並びが逆でも、同じ時刻なら後の点
    P = perform._pedal_array([(1.0, 0.0), (1.0, 1.0)], 300, 100)
    assert P[150] == 1.0
    P = perform._pedal_array([(1.0, 1.0), (1.0, 0.0)], 300, 100)
    assert P[150] == 0.0


def test_meter_cases():
    for case in load("tempo_cases.json")["meter_cases"]:
        bars = [b for b, _ in case["bar_start_beats"]]
        got = bar_start_beats(case["meter"], bars)
        assert got == [x for _, x in case["bar_start_beats"]], got
    # 同じ bar が2つ → 後の点が勝つ(§8.5)
    m = [{"bar": 1, "num": 4, "den": 4}, {"bar": 2, "num": 3, "den": 4}, {"bar": 2, "num": 6, "den": 8}]
    validate({**load("project_min.json"), "meter": m})
    assert bar_start_beats(m, [3]) == [7.0]


def test_take_bar_of_beat():
    """拍 → その拍のある小節(TAKE のファイル名・take の bar。§6.2)。bar_start_beats の逆で、小節の頭ちょうどはその小節"""
    from engine.project import bar_of_beat
    for case in load("tempo_cases.json")["meter_cases"]:
        for bar, beat in case["bar_start_beats"]:
            assert bar_of_beat(case["meter"], beat) == bar, (bar, beat)
            assert bar_of_beat(case["meter"], beat + 0.25) == bar, (bar, beat)
            if bar > 1:
                assert bar_of_beat(case["meter"], beat - 0.001) == bar - 1, (bar, beat)
    m = [{"bar": 1, "num": 4, "den": 4}, {"bar": 2, "num": 3, "den": 4}, {"bar": 2, "num": 6, "den": 8}]
    assert [bar_of_beat(m, b) for b in (0.0, 3.99, 4.0, 6.9, 7.0, 100.0)] == [1, 1, 2, 2, 3, 34]
    # 浮動小数で小節の頭よりわずかに手前になっても、その小節に数える
    assert bar_of_beat([{"bar": 1, "num": 3, "den": 8}], 1.5 - 1e-12) == 2


def test_overlap_cut():
    notes = [{"key": 60, "beat": 0.0, "len": 4.0}, {"key": 60, "beat": 1.5, "len": 1.0},
             {"key": 62, "beat": 0.0, "len": 4.0}, {"key": 60, "beat": 1.5, "len": 2.0},
             {"key": 64, "beat": 2.0, "len": 1.0}, {"key": 64, "beat": 0.0, "len": 1.0}]
    assert cut_overlaps(notes) == [1.5, 0.0, 4.0, 2.0, 1.0, 1.0]
    d = load("project_min.json")
    d["notes"] = [{"id": f"n{i}", "beat": n["beat"], "len": n["len"], "key": n["key"], "cents": 0.0, "vel": 64}
                  for i, n in enumerate(notes)]
    cp = compile_project(d)
    assert cp.dropped == ["n1"] and not cp.silent   # 同じ鍵・同じ beat は後の n3 が勝つ(§8.5)
    assert abs(next(n for n in cp.notes if n.id == "n0").dur - 0.75) < 1e-12   # 120 bpm で 1.5 拍


def test_voicing_and_compile():
    assert voicing_at([[21, -0.3], [60, 0.0], [108, 0.2]], 40.5) == -0.15
    assert voicing_at([[21, -0.3], [60, 0.0], [108, 0.2]], 10) == -0.3
    assert voicing_at([[40, 1.0]], 100) == 1.0
    cp = compile_project(load("project_full.json"))
    assert [n.id for n in cp.notes] == ["n1", "n2", "n3", "n4"] and not cp.silent
    assert len(cp.keys) == 88 and len(cp.string_f0s) == 88
    n4 = next(n for n in cp.notes if n.id == "n4")
    f71 = 261.6256 * 2 ** (11 / 19)   # 19 平均律で鍵 71 は 60 から 11 段
    assert abs(1200 * math.log2(n4.f0 / f71) + 12.5) < 1e-3
    assert abs(n4.t - 2 * 60 / 96) < 1e-12 and abs(n4.voicing - 0.2 * 11 / 48) < 1e-12
    n1 = next(n for n in cp.notes if n.id == "n1")    # 鍵 41 = F2。D3 = 50、F3 = 53 に仕込み
    assert n1.preps == ()
    from prep_table import parse_prep_table
    tab = parse_prep_table(load("project_full.json")["preparations"]["toml"])
    assert cp.prep_table.preps(50) == tab.preps(50) and len(tab.preps(53)) == 1
    # 12 平均律(tuning: null)は A4 = 440 Hz
    c0 = compile_project(load("project_min.json"))
    assert abs(c0.key_f0[69] - 440.0) < 1e-9 and abs(c0.key_f0[60] - 261.6256) < 1e-4
    # 鳴らない鍵は silent(.kbm で 'x')
    d = load("project_min.json")
    d["tuning"] = {"scl": (HERE / "scales" / "12edo.scl").read_text(encoding="utf-8"),
                   "kbm": "! x\n12\n0\n127\n60\n69\n440.0\n12\n0\n1\n2\n3\n4\n5\n6\n7\n8\n9\n10\nx\n"}
    d["notes"] = [{"id": "a", "beat": 0, "len": 1, "key": 71, "cents": 0, "vel": 64},
                  {"id": "b", "beat": 0, "len": 1, "key": 70, "cents": 0, "vel": 64}]
    c1 = compile_project(d)
    assert set(c1.silent) == {"a"} and c1.silent["a"].code == "tuning_error" and 71 not in c1.key_f0


# ----------------------------------------------------------------------------
# perform.py の直し
# ----------------------------------------------------------------------------
def _old_modules():
    """直す前(49693a5)の perform.py・body.py を perform_old・body_old として読み込む。"""
    d = Path(tempfile.mkdtemp(prefix="physpiano_old_"))
    for name in ("perform", "body"):
        src = subprocess.run(["git", "show", f"49693a5:{name}.py"], cwd=HERE, capture_output=True,
                             text=True, encoding="utf-8", check=True).stdout
        src = src.replace("from body import", "from body_old import")
        (d / f"{name}_old.py").write_text(src, encoding="utf-8")
    sys.path.insert(0, str(d))
    import body_old
    import perform_old
    return perform_old, body_old


def _scene():
    from perform import Note
    from params import Prep
    notes = [Note(0.0, 130.81, 2.0, 0.6), Note(0.05, 261.63, 3.0, 0.4, una_corda=0.5),
             Note(0.4, 392.0, 1.5, 0.3, preps=(Prep(pos=0.2, K=2e4, R=1.0),)), Note(0.7, 523.25, 2.5, 0.5)]
    pedal = [(0.0, 0.0), (0.3, 1.0), (1.0, 0.0), (1.0, 1.0), (1.4, 0.0)]
    return notes, pedal


def test_fs_default_unchanged():
    import perform
    try:
        po, bo = _old_modules()
    except Exception as e:  # noqa: BLE001
        print(f"  (git が使えないのでとばす: {e})")
        return
    notes, pedal = _scene()
    kw = dict(length=2.0, soft=[(0.0, 0.3)], sostenuto=[(0.2, 1.0), (1.2, 0.0)], wet=0.3)
    y_old = po.render_performance(notes, pedal, **kw)
    y_new = perform.render_performance(notes, pedal, **kw)
    assert np.array_equal(y_old, y_new), float(np.max(np.abs(y_old - y_new)))
    import body
    x = np.random.default_rng(1).standard_normal(20000)
    assert np.array_equal(bo.to_audio(x, wet=0.5, brightness=1.0), body.to_audio(x, wet=0.5, brightness=1.0))
    assert np.array_equal(bo.to_audio(x), body.to_audio(x, warmth_db=3.0))
    assert not np.allclose(body.to_audio(x, warmth_db=3.0), body.to_audio(x, warmth_db=8.0))


def _f0_of(x, fs, f_guess):
    seg = x[int(0.2 * fs):int(1.2 * fs)] * np.hanning(int(1.0 * fs))
    nfft = 1 << 22
    X = np.abs(np.fft.rfft(seg, nfft))
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    m = (fr > f_guess * 0.9) & (fr < f_guess * 1.1)
    i = np.nonzero(m)[0][np.argmax(X[m])]
    a, b, c = np.log(X[i - 1:i + 2])
    return fr[i] + 0.5 * (a - c) / (a - 2 * b + c) * (fr[1] - fr[0])


def test_48k_pitch():
    from perform import Note, render_performance
    f0 = 261.6256
    for fs in (44100, 48000):
        _, F_audio, _ = render_performance([Note(0.0, f0, 2.0, 1.5)], length=1.6, fs=fs, resonance=0.0,
                                           return_parts=True)
        f = _f0_of(F_audio, fs, f0)
        c = 1200 * math.log2(f / f0)
        assert abs(c) < 1.0, (fs, f, c)


# ----------------------------------------------------------------------------
# 書き出し(音ごとのキャッシュ・較正・下書き)
# ----------------------------------------------------------------------------
def _song(n_notes=24, seed=3, pedal=True, bpm=120):
    rng = np.random.default_rng(seed)
    d = load("project_min.json")
    d["tempo"] = [{"beat": 0, "bpm": bpm}]
    notes, beat = [], 0.0
    for i in range(n_notes):
        key = int(rng.integers(36, 90))
        notes.append({"id": f"n{i}", "beat": beat, "len": float(rng.choice([0.5, 1.0, 2.0])), "key": key,
                      "cents": 0.0, "vel": int(rng.integers(40, 110))})
        if rng.random() < 0.6:
            beat += 0.5
    d["notes"] = notes
    end = beat + 2
    if pedal:
        d["pedals"]["sustain"] = [[b, 1.0 if i % 2 == 0 else 0.0] for i, b in enumerate(np.arange(0, end, 2.0))]
        d["pedals"]["sustain"].append([end, 0.0])
    return d


def test_cache_hits():
    d = _song(16, pedal=False)
    cache = render.StringCache()
    fs = 44100
    y1, p1 = render.render_offline(compile_project(d, fs), fs, cache)
    assert cache.renders == len({j.key for j in p1.jobs})
    r0 = cache.renders
    # 1) 音を前後に動かしただけ(ペダルなし): 弦は計算し直さない
    #    (同じ鍵の音と重なると長さが切られて別の音になるので、曲の中で1つしかない鍵の音を動かす)
    keys = [n["key"] for n in d["notes"]]
    lone = [i for i, k in enumerate(keys) if keys.count(k) == 1]
    d2 = copy.deepcopy(d)
    d2["notes"][lone[0]]["beat"] += 1.0
    d2["notes"][lone[-1]]["beat"] += 0.25
    y2, _ = render.render_offline(compile_project(d2, fs), fs, cache)
    assert cache.renders == r0, (cache.renders, r0)
    # 2) つまみ(部屋・蓋・明るさ・warmth・gain)だけ
    d3 = copy.deepcopy(d2)
    d3["instrument"]["room"].update(wet=0.6, lid=0.5, brightness=1.0)
    d3["instrument"]["warmth_db"] = 6.0
    d3["instrument"]["gain_db"] = -6.0
    y3, _ = render.render_offline(compile_project(d3, fs), fs, cache)
    assert cache.renders == r0
    # 3) 強さを変えた音だけ計算し直す
    d4 = copy.deepcopy(d3)
    d4["notes"][5]["vel"] = 1 + d4["notes"][5]["vel"] % 120
    render.render_offline(compile_project(d4, fs), fs, cache)
    assert cache.renders == r0 + 1, (cache.renders, r0)
    # 動かした音でも、キャッシュから作った音は計算し直したものと同じ
    y2b, _ = render.render_offline(compile_project(d2, fs), fs, render.StringCache())
    assert np.array_equal(y2, y2b)
    assert len(y2) == len(y2b) and not np.array_equal(y1, y2)


def test_cache_keys_follow_settings():
    """計算のキャッシュの鍵に、音を決める既定の値(モジュールに置いた大文字の名前)が入っている。聴き比べのスクリプトが
    既定を書き換えて鳴らしたとき、前の設定の結果ではなく、変えた設定の結果が返る。"""
    import body
    import params
    import perform
    import strings
    import tuning
    # 1) エンジンの鍵(tone_sig。弦・共鳴弦の並び・共鳴弦と響板の段・下書きの鍵に入る)
    base = render.tone_sig()
    for mod, name, val in ((strings, "DETUNE_FLOOR_HZ", 0.03), (strings, "LONG_FADE_PHYS3", ((55.0, 1.0), (440.0, 0.0))),
                           (body, "EVEN_AMOUNT", 0.0), (body, "EVEN_DB", ((21, 0.0), (108, 0.0))),
                           (params, "TONE_VERSION", 5), (body, "BOARD_SPECS", dict(body.BOARD_SPECS, v8=body.BOARD_SPECS["v4"]))):
        saved = getattr(mod, name)
        setattr(mod, name, val)
        try:
            assert render.tone_sig() != base, name
        finally:
            setattr(mod, name, saved)
        assert render.tone_sig() == base, name
    saved = body.BOARD_SPECS["v8"]
    body.BOARD_SPECS["v8"] = dict(saved, even=False)   # dict の 1 段目を入れ替えても
    try:
        assert render.tone_sig() != base
    finally:
        body.BOARD_SPECS["v8"] = saved
    # 弦のキャッシュを使い回しても、変えた設定の音になる(A1 は DETUNE_FLOOR_HZ で複弦のずれが決まる)
    fs = 44100
    d = load("project_min.json")
    d["notes"] = [{"id": "a", "beat": 0, "len": 0.5, "key": 33, "cents": 0.0, "vel": 80}]
    cache = render.StringCache()
    y0, _ = render.render_offline(compile_project(d, fs), fs, cache)
    saved = strings.DETUNE_FLOOR_HZ
    strings.DETUNE_FLOOR_HZ = 0.03
    try:
        y1, _ = render.render_offline(compile_project(d, fs), fs, cache)
        y1b, _ = render.render_offline(compile_project(d, fs), fs, render.StringCache())
    finally:
        strings.DETUNE_FLOOR_HZ = saved
    assert np.array_equal(y1, y1b) and not np.array_equal(y0, y1)
    # 2) perform の共鳴弦のキャッシュ: 版を書き換えたら作り直す(版 5・6 は loss2・sym_tune2 が同じ)
    notes = [perform.Note(0.0, 110.0, 2.0, 0.3)]
    kw = dict(length=0.5, normalize=False, return_parts=True, string_f0s=[110.0, 165.0, 220.0])
    saved = params.TONE_VERSION
    try:
        params.TONE_VERSION = 5
        F5 = perform.render_performance(notes, [(0.0, 1.0)], **kw)[2]
        params.TONE_VERSION = 6
        F6 = perform.render_performance(notes, [(0.0, 1.0)], **kw)[2]
        perform._BANK_CACHE.clear()
        F6b = perform.render_performance(notes, [(0.0, 1.0)], **kw)[2]
    finally:
        params.TONE_VERSION = saved
    assert np.array_equal(F6, F6b) and not np.array_equal(F5, F6)
    # 3) ストレッチの格子(tuning._delta_grid): 版を書き換えたら計算し直す
    st = tuning.Stretch(1.0)
    saved = params.TONE_VERSION
    try:
        params.TONE_VERSION = 6
        a = st.octave_cents(98.0)
        params.TONE_VERSION = 5
        b = st.octave_cents(98.0)
        tuning._delta_grid.cache_clear()
        b2 = st.octave_cents(98.0)
    finally:
        params.TONE_VERSION = saved
    assert b == b2 and a != b, (a, b, b2)
    # 4) アクションの音のキャッシュ(body._ACTION_CACHE): 版の中身の dict をその場で書き換えても前の音を返さない
    _, y = body.action_noise(2093.0, 2.26, board="v8")
    ac = body.BOARD_SPECS["v8"]["action"]
    saved = ac["gain"]
    ac["gain"] = 2 * saved
    try:
        _, y2 = body.action_noise(2093.0, 2.26, board="v8")
    finally:
        ac["gain"] = saved
    assert np.allclose(y2, 2 * y)
    assert np.array_equal(body.action_noise(2093.0, 2.26, board="v8")[1], y)


def test_tone():
    """instrument.tone: 省くのと既定を書くのは同じ音。変えた項目は弦を計算し直し、音が変わる。
    下書きはダンパー(damper_t60)だけなら作り直さない。"""
    fs = 44100
    d = _song(6, pedal=False)
    cache = render.StringCache()
    y0, p0 = render.render_offline(compile_project(d, fs), fs, cache)
    d1 = copy.deepcopy(d)
    d1["instrument"]["tone"] = {"hammer_mass": 1.0, "damper_t60": 0.25, "sustain": 1.0, "strike": 1.0, "inharm": 1.0,
                                "x_future": "soft"}   # 既定の値と、知らない項目
    y1, p1 = render.render_offline(compile_project(d1, fs), fs, render.StringCache())
    assert np.array_equal(y0, y1)
    for name, v in (("hammer_mass", 1.6), ("damper_t60", 0.8), ("sustain", 0.7), ("prompt", 0.3), ("strike", 1.2),
                    ("inharm", 2.0)):
        d2 = copy.deepcopy(d)
        d2["instrument"]["tone"] = {name: v}
        cp2 = compile_project(d2, fs)
        t, knobs = render.change_time(compile_project(d, fs), cp2)
        assert t == 0.0 and not knobs, (name, t, knobs)
        r0 = cache.renders
        y2, p2 = render.render_offline(cp2, fs, cache)
        assert cache.renders > r0, name
        assert not np.array_equal(y0[: len(y2)], y2[: len(y0)]), name
    expect_error({**d, "instrument": {**d["instrument"], "tone": {"hammer_mass": 9}}}, "invalid_project",
                 "/instrument/tone/hammer_mass")
    # 下書き: ダンパーだけ変えても同じ鍵(作り直さない)、離したあとの減衰は変わる
    db = DraftBank(fs)
    f = 261.6256
    db.render(f, 70, 0.0)
    db.tone = compile_project(d1, fs).tone[:1] + (1.0,) + compile_project(d1, fs).tone[2:]   # damper_t60 = 1 s
    assert db.has(f, 70, 0.0)
    a = DraftBank(fs)
    a._d = db._d
    slow = db.note_force(f, 70, 0.0, hold_n=11025)
    a.tone = compile_project(d1, fs).tone
    fast = a.note_force(f, 70, 0.0, hold_n=11025)
    tail = slice(11025 + 8820, 11025 + 13230)
    assert np.max(np.abs(slow[tail])) > 10 * np.max(np.abs(fast[tail]))
    db.tone = compile_project({**d, "instrument": {**d["instrument"], "tone": {"hammer_mass": 1.5}}}, fs).tone
    assert not db.has(f, 70, 0.0)
    with legacy_defaults.current():   # 縦振動は今の既定(soft)にしかない
        _tone_long(d, fs)


def _tone_long(d, fs):
    """縦振動の倍率(instrument.tone.long): 1 は省くのと同じ、3・0 は音が変わる。下書きも作り直す。
    A4 から上は縦がないので、倍率を変えても音は同じ。"""
    y0, _ = render.render_offline(compile_project(d, fs), fs, render.StringCache())
    y1, _ = render.render_offline(compile_project({**d, "instrument": {**d["instrument"], "tone": {"long": 1.0}}}, fs),
                                  fs, render.StringCache())
    assert np.array_equal(y0, y1)
    for g in (3.0, 0.0):
        cp = compile_project({**d, "instrument": {**d["instrument"], "tone": {"long": g}}}, fs)
        assert render.change_time(compile_project(d, fs), cp) == (0.0, False)
        y2, _ = render.render_offline(cp, fs, render.StringCache())
        assert not np.array_equal(y0[: len(y2)], y2[: len(y0)]), g
    db2 = DraftBank(fs)
    db2.render(110.0, 70, 0.0)
    db2.render(523.25, 70, 0.0)
    x110, x523 = db2.note_force(110.0, 70, 0.0), db2.note_force(523.25, 70, 0.0)
    db2.tone = compile_project({**d, "instrument": {**d["instrument"], "tone": {"long": 3.0}}}, fs).tone
    assert not db2.has(110.0, 70, 0.0)
    db2.render(110.0, 70, 0.0)
    db2.render(523.25, 70, 0.0)
    assert not np.array_equal(x110, db2.note_force(110.0, 70, 0.0))
    assert np.array_equal(x523, db2.note_force(523.25, 70, 0.0))


def test_tone_versions_read():
    """instrument.tone の音色の版(version)・弦の非線形(nonlinear)・響板の版(board)を読む。省けば None(鳴らすときの
    エンジンの既定)。知らない値・型が違えば、ほかの項目と同じ invalid_project(path 付き)。"""
    import strings
    from engine.project import tone_kwargs, tone_nonlinear, tone_value, tone_version
    d = load("project_min.json")
    cp = compile_project(d)
    assert tone_version(cp.tone) is None and tone_value(cp.tone, "nonlinear") is None and cp.board is None
    assert tone_kwargs(cp.tone) == {} and tone_nonlinear(cp.tone) == "default"
    d2 = copy.deepcopy(d)
    d2["instrument"]["tone"] = {"version": 5, "nonlinear": "soft", "board": "v4"}
    cp2 = compile_project(d2)
    assert tone_version(cp2.tone) == 5 and tone_value(cp2.tone, "nonlinear") == "soft" and cp2.board == "v4"
    assert tone_kwargs(cp2.tone) == {"tone": 5} and tone_nonlinear(cp2.tone) == "soft"
    d2["instrument"]["tone"]["version"] = 4.0   # JSON の 4.0 も整数(スキーマの integer と同じ)
    assert tone_version(compile_project(d2).tone) == 4
    # 縦振動の倍率(long)は、選んだ非線形の縦の重みにかける。縦振動を解かない非線形(off・tension)ならそのまま
    for nl, g, want in (("soft", 2.0, strings.LONG_GAIN_SOFT * 2.0), ("both", 0.5, 0.5)):
        cfg = tone_nonlinear(compile_project(dict(d, instrument={**d["instrument"], "tone": {"nonlinear": nl, "long": g}})).tone)
        assert cfg.longitudinal and cfg.long_gain == want, (nl, cfg)
        assert cfg.long_fade == strings.nonlinear_config(nl).long_fade
    for nl in ("off", "tension"):
        t = compile_project(dict(d, instrument={**d["instrument"], "tone": {"nonlinear": nl, "long": 3.0}})).tone
        assert tone_nonlinear(t) == nl
    # 知らない値・型が違う
    for name, v in (("version", 8), ("version", 0), ("version", "6"), ("version", 5.5), ("version", None), ("version", True),
                    ("nonlinear", "default"), ("nonlinear", "physical2"), ("nonlinear", False), ("nonlinear", None),
                    ("board", "v9"), ("board", "v10b"), ("board", "V8"), ("board", 8)):
        dd = copy.deepcopy(d)
        dd["instrument"]["tone"] = {name: v}
        expect_error(dd, "invalid_project", f"/instrument/tone/{name}")
    # スキーマの選択肢はエンジンが鳴らせるもの(画面の選択肢 editor/src/model/instrument.ts の CHOICES と同じ。
    # 同じことは editor の instrument.test.ts が確かめる)
    import body
    import params
    from engine.project import schema
    props = schema()["properties"]["instrument"]["properties"]["tone"]["properties"]
    assert set(props["version"]["enum"]) <= set(params.TONE_PRESETS)
    assert set(props["board"]["enum"]) <= set(body.BOARDS)
    for nl in props["nonlinear"]["enum"]:
        strings.nonlinear_config(nl)   # 知らない名前なら ValueError
    # ストレッチ調律は選んだ版で計算する(版で弦の硬さ B が変わる)
    d3 = copy.deepcopy(d)
    d3["instrument"]["stretch"] = 1.0
    a = compile_project(d3).tuning
    d3["instrument"]["tone"] = {"version": 5}
    b = compile_project(d3).tuning
    assert a.stretch.tone is None and b.stretch.tone == 5
    assert a.hz(21) != b.hz(21) and b.hz(69) == 440.0


@contextmanager
def _engine_defaults(values):
    """エンジンの既定(モジュールの値。{"params.TONE_VERSION": 5} の形)を一時的に変える。"""
    import importlib
    saved = {}
    try:
        for name, v in values.items():
            mod, attr = name.split(".")
            m = importlib.import_module(mod)
            saved[name] = getattr(m, attr)
            setattr(m, attr, v)
        yield
    finally:
        for name, v in saved.items():
            mod, attr = name.split(".")
            setattr(importlib.import_module(mod), attr, v)


# プロジェクトの項目 → それを省いたときに使うエンジンの既定(モジュールの値)
_VERSION_GLOBALS = {"version": "params.TONE_VERSION", "nonlinear": "strings.NONLINEAR", "board": "body.BOARD"}


def _versions_song():
    """低音(縦振動・ストレッチが大きい)〜高音、ペダルあり(共鳴弦)の短い曲。"""
    d = load("project_min.json")
    d["notes"] = [{"id": f"n{i}", "beat": 0.5 * i, "len": 1.0, "key": k, "cents": 0.0, "vel": v}
                  for i, (k, v) in enumerate([(33, 90), (45, 70), (60, 80), (76, 60), (93, 100)])]
    d["pedals"]["sustain"] = [[0.0, 1.0], [3.0, 0.0]]
    return d


def _with_tone(d, **tone):
    return {**d, "instrument": {**d["instrument"], "tone": {**(d["instrument"].get("tone") or {}), **tone}}}


def _sounds(d, fs=44100):
    """書き出し(render_offline)・本番の試聴(audition_final)・下書きの試聴(audition_audio)の音と、鍵の周波数。"""
    cp = compile_project(d, fs)
    y, _ = render.render_offline(cp, fs, render.StringCache())
    r = render.Renderer(fs)
    try:
        a = r.audition_final(cp, 40, 0.0, 90, 0.4)
        a2 = r.audition_final(cp, 81, 0.0, 70, 0.4)   # アクションの音は A3 より上だけ
        b = r.audition_audio(cp, 64, 0.0, 70, 0.4)
    finally:
        r.close()
    return {"offline": y, "final": a, "final_hi": a2, "draft": b, "keys": np.array([k["f0"] for k in cp.keys])}


def _same_sounds(a, b):
    return {k for k in a if not (a[k].shape == b[k].shape and np.array_equal(a[k], b[k]))}


def test_tone_versions_sound():
    """音色の版・弦の非線形・響板の版を選んで鳴らす(今の既定で)。
    (1) 省くのと今の既定を明示するのは、書き出し・試聴・下書き・音律がビット単位で同じ
    (2) 選ぶと音が変わり、エンジンの既定(params.TONE_VERSION・strings.NONLINEAR・body.BOARD)をその値にして省いたときと
        ビット単位で同じ(弾いた弦・ダンパーが降りないときの長さ・共鳴弦・ストレッチ調律・下書き・駒の結合・アクションの音・
        鍵の底と離鍵の音・1 音ずつの補正・響板の IR のどれもが選んだ値を使う)
    (3) 音色の版・非線形を変えると弦を全部計算し直す(change_time が 0、つまみだけではない)。響板の版だけならつまみと同じ"""
    with legacy_defaults.current():
        _tone_versions_sound(["version", "nonlinear", "board"], {"version": 5, "nonlinear": "soft", "board": "v3"})


def _tone_versions_sound(names, picks, fs=44100):
    import importlib
    d = _versions_song()
    base = _sounds(d, fs)
    now = {n: getattr(importlib.import_module(_VERSION_GLOBALS[n].split(".")[0]), _VERSION_GLOBALS[n].split(".")[1])
           for n in names}
    assert not _same_sounds(base, _sounds(_with_tone(d, **now), fs)), now          # (1)
    cases = [{n: picks[n]} for n in names] + ([dict(picks)] if len(names) > 1 else [])
    cp0 = compile_project(d, fs)
    got = {}
    for pick in cases:
        mine = got[tuple(sorted(pick))] = _sounds(_with_tone(d, **pick), fs)
        diff = _same_sounds(base, mine)
        assert "offline" in diff, pick
        with _engine_defaults({_VERSION_GLOBALS[n]: v for n, v in pick.items()}):
            glob = _sounds(d, fs)
        assert not _same_sounds(mine, glob), (pick, _same_sounds(mine, glob))   # (2)
        t, knobs = render.change_time(cp0, compile_project(_with_tone(d, **pick), fs))
        assert t == 0.0 and knobs == (set(pick) == {"board"}), (pick, t, knobs)   # (3)
    if "version" in names:
        # 版で弦の硬さ B が変わるので、ストレッチ調律(鍵の周波数)も変わる
        assert not np.array_equal(base["keys"], got[("version",)]["keys"])
    if "nonlinear" in names:
        # 縦振動の倍率(long)は選んだ非線形にかかる: soft × 2 = 縦の重み 0.2 を既定にしたのと同じ
        import strings
        mine = _sounds(_with_tone(d, nonlinear="soft", long=2.0), fs)
        with _engine_defaults({"strings.NONLINEAR": strings.Nonlinear(long_gain=2 * strings.LONG_GAIN_SOFT,
                                                                      long_fade=strings.LONG_FADE_SOFT)}):
            glob = _sounds(d, fs)
        assert not _same_sounds(mine, glob)


def test_tone_versions_pinned():
    """以前の既定(版 1・非線形なし・響板 v1)のまま、それを明示しても同じ音(省いたときの既定は鳴らすときのエンジンの既定)。"""
    d = _versions_song()
    assert not _same_sounds(_sounds(d), _sounds(_with_tone(d, version=1, nonlinear="off", board="v1")))


def test_board_change_room_only():
    """響板の版を変えたら、響板・部屋の段だけ計算し直す(弦も共鳴弦も計算し直さない。画面の ROOM_ONLY と同じ)。
    本番は、いちから計算した音とビット単位で同じ。音符やほかのつまみと一緒に変えたら全部(つまみだけの扱いにしない)。
    変わった音符の先触れの長さは、選んだ響板の版で決める。"""
    with legacy_defaults.current():
        _board_change()


def _board_change(fs=44100):
    import body
    d = _versions_song()
    cp1 = compile_project(d, fs)
    cp2 = compile_project(_with_tone(d, board="v4"), fs)
    assert render.change_time(cp1, cp2) == (0.0, True)
    d3 = _with_tone(d, board="v4")
    d3["notes"] = copy.deepcopy(d3["notes"])
    d3["notes"][4]["vel"] = 30
    assert render.change_time(cp1, compile_project(d3, fs)) == (0.0, False)
    # 部屋のつまみと音符を一緒に変えても全部(以前は音符の時刻を返し、それより前を古い部屋の本番のまま final にしていた)
    d4 = copy.deepcopy(d)
    d4["instrument"]["room"]["wet"] = 0.6
    d4["notes"][4]["vel"] = 30
    assert render.change_time(cp1, compile_project(d4, fs)) == (0.0, False)
    # 先触れ: 今の既定(v10)は鍵の底の音・アクションの音が打鍵より前から鳴るので前にずらす。v3 にはないので音符の時刻のまま
    d5 = copy.deepcopy(d)
    d5["notes"][4]["vel"] = 30
    t_note = compile_project(d5, fs).notes[4].t
    t8, _ = render.change_time(cp1, compile_project(d5, fs))
    assert abs(t8 - (t_note - body.max_pre_s())) < 1e-12 and body.max_pre_s() > 0, (t8, t_note)
    t3, knobs = render.change_time(compile_project(_with_tone(d, board="v3"), fs), compile_project(_with_tone(d5, board="v3"), fs))
    assert body.max_pre_s("v3") == 0.0 and t3 == t_note and not knobs, (t3, t_note)
    # Renderer: 響板の版だけ変える → 弦は計算し直さず、共鳴弦の段も使い回す。本番はいちから計算したものと同じ
    r = render.Renderer(fs)
    try:
        for rev, cp in ((1, cp1), (2, cp2)):
            r.submit(rev, cp)
            t0 = time.time()
            while (r.final is None or r.final[0] != rev) and time.time() - t0 < 120:
                time.sleep(0.05)
            assert r.final[0] == rev
            if rev == 1:
                renders = r.cache.renders
        assert r.cache.renders == renders, (r.cache.renders, renders)
        assert any(rv == 2 and k == "body" for rv, k, _ in r.timings), r.timings   # 共鳴弦の段を使い回した
        y_inc = np.asarray(r.final[1])
    finally:
        r.close()
    y_fresh, _ = render.render_offline(cp2, fs)
    assert np.array_equal(y_inc, y_fresh), float(np.max(np.abs(y_inc - y_fresh)))


def test_calibration():
    with legacy_defaults.current():   # 較正は今の既定の音で
        _calibration()


def _calibration():
    """CAL_GAIN は CAL_REF_TONE(0.4.0 の既定: 版 6・響板 v8)の C4 のピークで決めた。今の既定(版 7・響板 v10)はピークが
    2 dB 低いが、大きさ(0〜0.6 s の RMS)は 0.3 dB 以内で同じ(だから測り直していない。engine/render.py の CAL_GAIN)"""
    d = load("project_min.json")
    d["notes"] = [{"id": "c4", "beat": 0, "len": 2.0, "key": 60, "cents": 0.0, "vel": 100}]   # 120 bpm で 1 秒
    ref = copy.deepcopy(d)
    ref["instrument"].setdefault("tone", {}).update(render.CAL_REF_TONE)
    yr, _ = render.render_offline(compile_project(ref, 44100), 44100)
    assert abs(20 * math.log10(np.max(np.abs(yr))) - render.CAL_PEAK_DBFS) < 0.1
    y, _ = render.render_offline(compile_project(d, 44100), 44100)
    pk = 20 * math.log10(np.max(np.abs(y)))
    n = int(0.6 * 44100)
    rms = lambda a: 10 * math.log10(np.mean(np.asarray(a, float)[:n] ** 2))  # noqa: E731
    assert abs(rms(y) - rms(yr)) < 0.3, (rms(y), rms(yr))
    d["instrument"]["gain_db"] = -6.0
    y2, _ = render.render_offline(compile_project(d, 44100), 44100)
    assert abs(20 * math.log10(np.max(np.abs(y2))) - (pk - 6.0)) < 1e-3


def test_ir_cache_keeps_board():
    """微分音の曲で 1 音ずつの補正の FIR(響板 v8・v10)が増えても、響板・部屋の IR を捨てて作り直さない。
    以前は FIR も IR と同じ表に入れて、先に入れたものから 48 件に減らしていたので、24 平均律の曲を書き出すたびに
    いちばん重い響板の IR を作り直した。"""
    with legacy_defaults.current():   # 1 音ずつの補正は今の既定の響板(v10。v8 にもある)にだけある
        _ir_cache_keeps_board()


def _ir_cache_keeps_board():
    import body
    fs = 44100
    d = load("project_min.json")
    d["notes"] = [{"id": "a", "beat": 0, "len": 0.5, "key": 60, "cents": 0.0, "vel": 80}]
    cp = compile_project(d, fs)
    render.render_offline(cp, fs)
    kw = render.body_kw(cp)

    def total_ir():
        return body._total_ir(fs, kw["wet"], kw["room_size"], kw["lid"], kw["width"], kw["brightness"], 7, kw["warmth_db"])
    ir = total_ir()
    # 24 平均律で A4 より上の 30 鍵 × cents 2 通り = 60 の高さ(1 音ずつの補正の FIR が 60 個)
    d24 = load("project_min.json")
    d24["tuning"] = {"scl": "24edo\n24\n" + "\n".join(f"{50.0 * (i + 1):.1f}" for i in range(24)) + "\n", "kbm": None}
    pts = [(k, c) for k in range(79, 109) for c in (0.0, 30.0)]
    d24["notes"] = [{"id": f"n{i}", "beat": 0.05 * i, "len": 0.1, "key": k, "cents": c, "vel": 70}
                    for i, (k, c) in enumerate(pts)]
    render.render_offline(compile_project(d24, fs), fs)
    assert len(body._NOTE_FIX_CACHE) >= 60
    assert total_ir() is ir   # 捨てて作り直していない
    assert len(body._CACHE) <= render.IR_CACHE_MAX and not any(k[0] == "note_fix" for k in body._CACHE)


def test_change_time_before_is_same():
    """change_time が返す時刻より前は、前の版の本番と同じ音(再生用のバッファはそこを前の本番のまま使う)。
    (a) 鍵の底の音・アクションの音の先触れは打鍵より前(最大 53 ms)から鳴るので、変わった音符の時刻からその分だけ前にずらす。
    (c) 置ける高さの格子(pitch_grid)が変わったら全部(音符の弦・ソステヌートのつかみ方が変わりうる)。"""
    with legacy_defaults.current():   # 先触れは今の既定の響板(v4 から)にある
        _change_time_before_is_same()


def _change_time_before_is_same():
    import body
    fs = 44100
    d = load("project_min.json")
    # A3 より下の 2 音(アクションのノイズはなく、先触れは鍵の底の音の「カチッ」だけ)。120 bpm で 2 拍 = 1 s
    d["notes"] = [{"id": "a", "beat": 0, "len": 1.0, "key": 48, "cents": 0.0, "vel": 80},
                  {"id": "b", "beat": 2, "len": 1.0, "key": 43, "cents": 0.0, "vel": 60}]
    d2 = copy.deepcopy(d)
    d2["notes"][1]["vel"] = 127   # 強く弾くほど先触れが前から
    a, b = compile_project(d, fs), compile_project(d2, fs)
    t, knobs = render.change_time(a, b)
    pre = body.max_pre_s()
    assert 0.05 < pre < 0.06 and not knobs and abs(t - (1.0 - pre)) < 1e-9, (t, pre)
    ya, _ = render.render_offline(a, fs)
    yb, _ = render.render_offline(b, fs)
    pk = float(np.max(np.abs(ya)))

    def diff_before(tc):
        n = max(0, (sample_of(tc, fs) // 64) * 64 - 64)   # Renderer._render_rev と同じ境目
        return float(np.max(np.abs(ya[:n] - yb[:n])))
    assert diff_before(t) < 1e-9 * pk, diff_before(t)     # 境目より前は同じ(FFT の畳み込みの丸めまで)
    assert diff_before(1.0) > 1e-5 * pk, diff_before(1.0)  # 音符の時刻のままだと、先触れの分が違う(直す前)
    # (c) 格子を足す・変える
    dg = copy.deepcopy(d)
    dg["pitch_grid"] = {"scl": "24edo\n24\n" + "\n".join(f"{50.0 * (i + 1):.1f}" for i in range(24)) + "\n"}
    g = compile_project(dg, fs)
    assert g.grid and render.change_time(a, g) == (0.0, False) and render.change_time(g, a) == (0.0, False)
    assert render.change_time(g, compile_project(copy.deepcopy(dg), fs))[0] is None


def test_release_length():
    """ダンパーが降りたあとに計算する長さ: 1 秒か、ダンパーの T60(instrument.tone.damper_t60)の 1.5 倍(−90 dB)の長いほう。
    以前は 1 秒に固定で、damper_t60 を 5 秒にすると −12 dB のところで切れてプツッと鳴った。下書きも同じ。
    ダンパーが降りないときの長さは tone の sustain も入れる。既定の tone の長さは以前と同じ。"""
    fs = 44100
    d = load("project_min.json")
    d["notes"] = [{"id": "a", "beat": 0, "len": 1.0, "key": 72, "cents": 0.0, "vel": 90}]   # 0.5 s 押さえる
    jb = render.make_plan(compile_project(d, fs), fs).jobs[0]
    assert jb.dur_n - jb.hold_n == int(1.0 * fs)   # 既定は 1 秒のまま
    d5 = copy.deepcopy(d)
    d5["instrument"]["tone"] = {"damper_t60": 5.0}
    cache = render.StringCache()
    _, p5 = render.render_offline(compile_project(d5, fs), fs, cache)
    jb = p5.jobs[0]
    assert jb.hold_n is not None and jb.dur_n - jb.hold_n == int(7.5 * fs), (jb.hold_n, jb.dur_n)
    x = cache.get(jb.key).astype(np.float64)
    at_damp = np.max(np.abs(x[jb.hold_n:jb.hold_n + int(0.05 * fs)]))
    tail = np.max(np.abs(x[-int(0.01 * fs):]))
    assert tail < 1e-3 * at_damp, 20 * np.log10(tail / at_damp)   # 切れるところで −60 dB より小さい
    # 下書きも同じ長さまで減衰をかける
    db = DraftBank(fs)
    db.tone = compile_project(d5, fs).tone
    f = 523.2511
    db.render(f, 70, 0.0)
    y = db.note_force(f, 70, 0.0, hold_n=11025)
    assert len(y) == 4 * fs or len(y) == 11025 + int(7.5 * fs)   # 下書きの長さ(4 秒)か、減りきるまで
    # 余韻の長さ(sustain)を伸ばすと、ダンパーが降りないときの長さも伸びる(既定の tone なら以前と同じ)
    ds = copy.deepcopy(d)
    ds["instrument"]["tone"] = {"sustain": 1.6}
    cps = compile_project(ds, fs)
    f0 = cps.notes[0].f0
    assert render.free_len_s(f0, compile_project(d, fs).tone) == render.free_len_s(f0)
    assert abs(render.free_len_s(f0, cps.tone) / render.free_len_s(f0) - 1.6) < 1e-9


def test_draft():
    assert bracket(20) == (20, 20, 0.0) and bracket(57.5) == (45, 70, 0.5) and bracket(127)[0] == 120
    db = DraftBank(44100)
    f = 261.6256
    db.render(f, 70, 0.0)
    db.render(f, 95, 0.0)
    assert db.exact(f, 80, 0.0) and db.can_play(f * 1.05, 80, 0.0) and not db.can_play(f * 3, 80, 0.0)
    x = db.note_force(f, 80, 0.0, hold_n=22050)
    assert len(x) == 22050 + 44100 and np.max(np.abs(x[-100:])) < 1e-4 * np.max(np.abs(x))
    y = db.note_force(f * 2 ** (30 / 1200), 80, 0.0)   # 30 セント上は再生速度で
    assert y is not None and len(y) < 4 * 44100
    assert abs(1200 * math.log2(_f0_of(y, 44100, f * 1.018) / f) - 30) < 1.0


def test_renderer_latest_wins():
    r = render.Renderer(44100)
    try:
        d = _song(12, seed=5)
        r.submit(1, compile_project(d, 44100))
        d2 = copy.deepcopy(d)
        d2["notes"][0]["vel"] = 30
        r.submit(2, compile_project(d2, 44100))
        assert r.wait_final(120)
        t0 = time.time()
        while r.final is None and time.time() - t0 < 60:
            time.sleep(0.05)
        assert r.final[0] == 2
        st = r.snapshot()
        assert st.rev == 2 and set(st.notes.values()) == {"strings_done"} and st.coverage[0][2] == "final"
        assert st.pending == 0
    finally:
        r.close()


def test_len_change_under_pedal_matches_fresh():
    """ペダルを踏んだまま音符の長さを変える → Renderer の本番が、いちから計算した音と同じになる。
    以前は共鳴弦・響板の段のキャッシュ(sym_sig)に離鍵の時刻が入っておらず、離鍵の音が古い位置のまま残った
    (ダンパーの時刻はペダルで決まるので、弦の鍵も変わらない)。離鍵の音がある今の既定の響板で確かめる"""
    with legacy_defaults.current():
        _len_change_under_pedal()


def _len_change_under_pedal():
    d = load("project_min.json")
    d["notes"] = [{"id": "a", "beat": 0.0, "len": 1.0, "key": 60, "cents": 0.0, "vel": 90},
                  {"id": "b", "beat": 0.5, "len": 1.0, "key": 67, "cents": 0.0, "vel": 70}]
    d["pedals"]["sustain"] = [[0.0, 1.0], [6.0, 0.0]]
    r = render.Renderer(44100)
    try:
        r.submit(1, compile_project(d, 44100))
        assert r.wait_final(120) and r.final[0] == 1
        d2 = copy.deepcopy(d)
        d2["notes"][0]["len"] = 2.0
        cp2 = compile_project(d2, 44100)
        r.submit(2, cp2)
        t0 = time.time()
        while (r.final is None or r.final[0] != 2) and time.time() - t0 < 120:
            time.sleep(0.05)
        assert r.final[0] == 2
        y_inc = np.asarray(r.final[1], np.float64)
    finally:
        r.close()
    y_fresh, _ = render.render_offline(cp2, 44100)
    y_fresh = np.asarray(y_fresh, np.float64)
    n = min(len(y_inc), len(y_fresh))
    err = float(np.max(np.abs(y_inc[:n] - y_fresh[:n])))
    assert err <= 1e-6 * float(np.max(np.abs(y_fresh))), err


# ----------------------------------------------------------------------------
# サーバー
# ----------------------------------------------------------------------------
class _Client:
    def __init__(self, ws):
        self.ws = ws
        self.got = []

    async def send(self, **m):
        await self.ws.send_str(json.dumps(m, ensure_ascii=False))

    async def recv_until(self, pred, timeout=120):
        t0 = time.time()
        while time.time() - t0 < timeout:
            m = await asyncio.wait_for(self.ws.receive_json(), timeout=timeout)
            self.got.append(m)
            if pred(m):
                return m
        raise TimeoutError


def test_server():
    asyncio.run(_test_server())


async def _test_server():
    import aiohttp
    from engine.server import Engine
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_srv_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    try:
        state = json.loads((tmp / "physpiano" / "engine.json").read_text(encoding="utf-8"))
        assert state == {"port": eng.port, "pid": os.getpid(), "token": eng.token}
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            # token・Origin・Host
            async with s.get(f"{base}/ws?token=wrong") as r:
                assert r.status == 403
            async with s.get(f"{base}/ws?token={eng.token}", headers={"Origin": "http://evil.example"}) as r:
                assert r.status == 403
            async with s.get(f"{base}/", headers={"Host": "evil.example"}) as r:
                assert r.status == 403
            # token なしの画面は使い方のページで、token を渡さない(以前は token 付きの URL へリダイレクトしたので、
            # 同じ PC のほかのプロセスが / を開くだけで token を取れた)
            for path in ("/", "/mockups/instrument.html", f"/?port={eng.port}&token=wrong", "/?token=%E3%81%82"):
                async with s.get(f"{base}{path}", allow_redirects=False) as r:
                    body = await r.text()
                    assert r.status == (403 if "token=" in path else 200), (path, r.status)
                    assert "Location" not in r.headers and eng.token not in body, path
                    # 違う token(エンジンが起動し直したあとに前の画面を読み込み直した)は、開き直す場所を案内する
                    assert ("起動し直す" in body) == ("token=" in path) and "BROWSER" in body, (path, body)
            # token が正しければ、port がない・違うときは直した URL へ(ほかの項目は残す)。そろっていれば画面
            async with s.get(f"{base}/?token={eng.token}&host=link", allow_redirects=False) as r:
                assert r.status == 302 and r.headers["Location"] == f"/?token={eng.token}&host=link&port={eng.port}"
            async with s.get(f"{base}/?port={eng.port}&token={eng.token}&host=link", allow_redirects=False) as r:
                assert r.status == 200 and "physpiano engine" in await r.text()   # editor/dist がないときの文
            async with s.get(f"{base}/mockups/instrument.html?port={eng.port}&token={eng.token}",
                             allow_redirects=False) as r:
                assert r.status == 200
            # 仕込み表の例(preps/)。token が要る
            async with s.get(f"{base}/preps/index.json") as r:
                assert r.status == 403
            async with s.get(f"{base}/preps/index.json?token={eng.token}") as r:
                idx = await r.json()
                assert {"cage_mid.toml", "bass_weights.toml", "muted_treble.toml"} <= {x["file"] for x in idx}
                assert all(x["category"] in ("basic", "piece", "sample") for x in idx)
            async with s.get(f"{base}/preps/objects.json?token={eng.token}") as r:
                objs = await r.json()
                assert {"rubber", "bolt", "harmonic"} <= {o["name"] for o in objs["objects"]}
            async with s.get(f"{base}/preps/cage_mid.toml?token={eng.token}") as r:
                assert r.status == 200 and "prep" in await r.text()
            async with s.get(f"{base}/preps/..%2Fstrings.py?token={eng.token}") as r:
                assert r.status == 404
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="view", start_beat=0, end_beat=8)
            m = await c.recv_until(lambda m: True)
            assert m["type"] == "error" and m["code"] == "bad_request"
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            m = await c.recv_until(lambda m: m["type"] == "hello.ok")
            assert m == {"type": "hello.ok", "engine_version": ENGINE_VERSION, "protocol": 1, "project_id": None,
                         "sample_rate": eng.fs}
            m = await c.recv_until(lambda m: m["type"] == "tuning.keys")
            assert len(m["keys"]) == 88 and m["keys"][48]["key"] == 69 and m["keys"][48]["f0"] == 440.0

            # 形の違うプロジェクト
            bad = load("project_full.json")
            bad["notes"][2]["key"] = 200
            await c.send(type="project.set", rev=1, project=bad)
            m = await c.recv_until(lambda m: m["type"] == "error")
            assert m["code"] == "invalid_project" and m["path"] == "/notes/2/key" and m["rev"] == 1

            # 正しいプロジェクト → tuning.keys(19 平均律)と status。最後に全部 strings_done・final
            full = load("project_full.json")
            await c.send(type="project.set", rev=2, project=full)
            m = await c.recv_until(lambda m: m["type"] == "tuning.keys")
            k61 = m["keys"][40]   # 19 平均律で鍵 61 は 12 平均律より 36.84 セント低い(messages.json の例)
            assert m["rev"] == 2 and k61["key"] == 61 and abs(k61["cents_from_12tet"] + 36.8421) < 1e-3
            # 鍵ごとの仕込み(D3 にボルト、F3 にゴム)
            m = await c.recv_until(lambda m: m["type"] == "preps.keys")
            assert m["rev"] == 2 and m["name"] == "例"
            pk = {k["key"]: k["items"] for k in m["keys"]}
            assert set(pk) == {50, 53} and pk[50][0]["kind"] == "bolt" and pk[50][0]["pos"] == 0.15
            assert pk[53][0]["object"] == "rubber" and "K" in pk[53][0] and pk[53][0]["strings"] == "all"
            assert {"mass", "Kc", "Rc", "alpha", "gap"} <= set(pk[50][0])
            first = await c.recv_until(lambda m: m["type"] == "status")
            assert first["rev"] == 2 and first["full"] is True and set(first["notes"]) == {"n1", "n2", "n3", "n4"}
            notes = dict(first["notes"])

            def done(m):
                if m["type"] != "status":
                    return False
                notes.update(m["notes"])
                return m["coverage"] and all(cv[2] == "final" for cv in m["coverage"])
            last = await c.recv_until(done)
            assert set(notes.values()) == {"strings_done"}, notes
            assert last["pending"] == 0 and last["coverage"][0][0] == 0.0
            states = [st for m in c.got if m["type"] == "status" for st in m["notes"].values()]
            assert "strings_done" in states

            # Link 向けはまだ → bad_request
            await c.send(type="link.host", playing=True, ppq=0, bpm=120, sample_rate=44100, offline=False)
            m = await c.recv_until(lambda m: m["type"] == "error")
            assert m["code"] == "bad_request"
            # 再生・試聴(--no-audio なので error。落ちない)
            await c.send(type="transport.play", beat=0)
            m = await c.recv_until(lambda m: m["type"] == "error")
            assert m["code"] == "internal"

            # 音符を1つ動かす → その音だけ計算し直す(サスティンを踏んでいる区間なので hold が変わる。§3.2 の注意)
            r0 = eng.renderer.cache.renders
            full2 = copy.deepcopy(full)
            full2["notes"][2]["beat"] = 1.5
            await c.send(type="project.set", rev=3, project=full2)
            first = await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 3)
            assert first["full"] is True
            await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 3
                               and all(cv[2] == "final" for cv in m["coverage"]))
            assert eng.renderer.cache.renders == r0 + 1
            # つまみだけ → 弦は計算し直さない
            full2["instrument"]["room"]["wet"] = 0.6
            await c.send(type="project.set", rev=4, project=full2)
            await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 4
                               and all(cv[2] == "final" for cv in m["coverage"]))
            assert eng.renderer.cache.renders == r0 + 1

            # wav の書き出し(32 bit float、正規化なし)
            await c.send(type="export", req="e1", start_beat=0.0, end_beat=8.0)
            m = await c.recv_until(lambda m: m["type"] in ("export.done", "export.error"))
            assert m["type"] == "export.done" and m["req"] == "e1", m
            from scipy.io import wavfile
            fs, y = wavfile.read(m["path"])
            assert fs == eng.fs and y.dtype == np.float32 and y.shape[1] == 2
            tail = render.ir_len(eng.cp, fs)   # 範囲に残響の尾を足す(§8.5)
            assert abs(len(y) - (round(eng.cp.tempo.sec(8.0) * fs) + tail)) <= 1, (len(y), tail)
            fin = eng.renderer.final[1]
            m = min(len(y), len(fin)) - int(0.011 * fs)
            assert np.array_equal(y[:m], fin[:m])

            # 2つ目の画面 → 前の接続に replaced
            ws2 = await s.ws_connect(f"{base}/ws?token={eng.token}")
            c2 = _Client(ws2)
            await c2.send(type="hello", client="editor", protocol=1, project_id=full["id"])
            m = await c.recv_until(lambda m: m["type"] == "error")
            assert m["code"] == "replaced"
            m = await c2.recv_until(lambda m: m["type"] == "hello.ok")
            assert m["project_id"] == full["id"]
            await ws2.close()
            await ws.close()
    finally:
        await eng.stop()
    assert not (tmp / "physpiano" / "engine.json").exists()


class _FakePlayer:
    """音声の出力装置の代わり(試聴で鳴らしたものを覚える)。"""

    def __init__(self):
        self.voices = []
        self.audition_stops = 0
        self.playing = False
        self.latency_s = 0.0

    def audition(self, key, y):
        self.voices.append(key)

    def audition_stop(self):
        self.audition_stops += 1

    def play(self, pos):
        self.playing = True

    def stop(self):
        self.playing = False

    def position(self):
        return 0, time.monotonic()

    def set_buffer(self, buf):
        pass

    def close(self):
        pass


def test_audition_does_not_block():
    """試聴の計算(final は低音で数秒)の間も WebSocket の受信を止めない。stop はすぐ効き、stop・新しい試聴のあとに
    できた古い試聴の音は鳴らさない。以前は計算を await していたので、その間 audition.stop も transport.stop も届かず、
    止めたあとに前の音が鳴った"""
    asyncio.run(_test_audition_nonblocking())


async def _test_audition_nonblocking():
    import aiohttp
    from engine.server import Engine
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_srv_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    fp = eng.player = _FakePlayer()

    def slow_final(cp, key, cents, vel, len_s):
        time.sleep(2.0)            # 低音の仕込んだ音を、その場で計算しているつもり
        return np.zeros((100, 2), np.float32)

    eng.renderer.audition_final = slow_final
    eng.renderer.audition_audio = lambda cp, key, cents, vel, len_s: np.zeros((100, 2), np.float32)
    try:
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            await c.recv_until(lambda m: m["type"] == "hello.ok")
            # final の計算中に stop → 返事はすぐ来る。できた音は鳴らさない
            t0 = time.perf_counter()
            await c.send(type="audition", key=30, vel=80, len_s=1.0, final=True)
            await c.send(type="audition.stop")
            await c.send(type="transport.stop")
            await c.recv_until(lambda m: m["type"] == "transport")
            dt = time.perf_counter() - t0
            assert dt < 1.0, dt
            assert fp.audition_stops == 1
            await asyncio.sleep(2.5)
            assert fp.voices == [], fp.voices
            # final の計算中に別の鍵の試聴(下書き)→ 新しいほうはすぐ鳴り、あとでできた final は鳴らさない
            await c.send(type="audition", key=30, vel=80, len_s=1.0, final=True)
            await asyncio.sleep(0.2)
            await c.send(type="audition", key=40, vel=80, len_s=1.0)
            await asyncio.sleep(0.5)
            assert fp.voices == [40], fp.voices
            await asyncio.sleep(2.0)
            assert fp.voices == [40], fp.voices
            # 下書きの試聴は続けて送っても全部鳴る(別の鍵は混ぜて鳴らす)
            for k in (60, 64, 67):
                await c.send(type="audition", key=k, vel=80, len_s=1.0)
            await asyncio.sleep(0.5)
            assert sorted(fp.voices[1:]) == [60, 64, 67], fp.voices
            await ws.close()
    finally:
        await eng.stop()


def test_audition_final_one_at_a_time():
    """仕込んだ音の試聴(final)を連打しても、計算は 1 つずつで、順番を待つ間に要らなくなったもの(間の試聴)は計算しない。
    final の計算中も下書きの試聴はすぐ鳴る。以前は既定の executor に全部並んで同時に計算し、compile なども待たされた"""
    asyncio.run(_test_audition_final_one_at_a_time())


async def _test_audition_final_one_at_a_time():
    import threading
    import aiohttp
    from engine.server import Engine
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_srv_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    fp = eng.player = _FakePlayer()
    lock = threading.Lock()
    seen = {"now": 0, "max": 0, "keys": []}

    def slow_final(cp, key, cents, vel, len_s):
        with lock:
            seen["now"] += 1
            seen["max"] = max(seen["max"], seen["now"])
            seen["keys"].append(key)
        time.sleep(0.5)            # 仕込んだ音をその場で計算しているつもり
        with lock:
            seen["now"] -= 1
        return np.zeros((100, 2), np.float32)

    eng.renderer.audition_final = slow_final
    eng.renderer.audition_audio = lambda cp, key, cents, vel, len_s: np.zeros((100, 2), np.float32)
    try:
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            await c.recv_until(lambda m: m["type"] == "hello.ok")
            for k in range(40, 48):                                   # 8 回連打
                await c.send(type="audition", key=k, vel=80, len_s=1.0, final=True)
            await asyncio.sleep(1.6)
            assert seen["max"] == 1, seen
            assert seen["keys"][-1] == 47 and len(seen["keys"]) <= 2, seen   # 始まっていたものと最後のものだけ計算する
            assert fp.voices == [47], fp.voices                        # 鳴るのは最後のもの
            # final の計算中でも、下書きの試聴はすぐ鳴る
            await c.send(type="audition", key=50, vel=80, len_s=1.0, final=True)
            await asyncio.sleep(0.1)
            await c.send(type="audition", key=60, vel=80, len_s=1.0)
            await asyncio.sleep(0.2)
            assert fp.voices == [47, 60], fp.voices
            await asyncio.sleep(0.6)
            assert fp.voices == [47, 60], fp.voices                    # 前の final はもう鳴らさない
            await ws.close()
    finally:
        await eng.stop()


def test_song_limits():
    """曲の長さの上限(engine.linkapi.MAX_SONG_S)を越えたプロジェクトは invalid_project(いちばん遅い音符・ペダルの点の
    path)で受けず、前の版のまま。テンポの点が共有バッファのテンポ表(256 点)に入りきらなければ、計算はして画面に
    知らせる(越えたときに 1 回)。以前は長さに上限がなく(10 分で数 GB)、テンポの点は黙って切り捨てた"""
    asyncio.run(_test_song_limits())


async def _test_song_limits():
    import aiohttp
    from engine.buffer import TEMPO_MAX
    from engine.linkapi import MAX_SONG_S
    from engine.server import Engine
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_srv_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    try:
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            await c.recv_until(lambda m: m["type"] == "hello.ok")
            ok = load("project_min.json")
            ok["notes"] = [{"id": "a", "beat": 0.0, "len": 1.0, "key": 60, "cents": 0.0, "vel": 80}]
            await c.send(type="project.set", rev=1, project=ok)
            await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 1)
            far_beat = MAX_SONG_S / 0.5 + 10                      # 120 bpm で上限の 5 秒あと
            cases = []
            d = copy.deepcopy(ok)
            d["notes"].append({"id": "z", "beat": far_beat, "len": 1.0, "key": 62, "cents": 0.0, "vel": 80})
            cases.append((d, "/notes/1/beat"))                    # 遠くへ動かした音符
            d = copy.deepcopy(ok)
            d["notes"][0]["len"] = far_beat
            cases.append((d, "/notes/0/len"))                     # 長すぎる音符
            d = copy.deepcopy(ok)
            d["pedals"]["sustain"] = [[0.0, 1.0], [far_beat, 0.0]]
            cases.append((d, "/pedals/sustain/1/0"))              # 遠くのペダルの点
            for rev, (d, path) in enumerate(cases, start=2):
                await c.send(type="project.set", rev=rev, project=d)
                m = await c.recv_until(lambda m: m["type"] == "error")
                assert m["code"] == "invalid_project" and m["path"] == path and m["rev"] == rev, m
                assert eng.rev == 1 and len(eng.project["notes"]) == 1
            # テンポの点が 300 個 → 計算はして、画面に 1 回知らせる
            many = copy.deepcopy(ok)
            many["tempo"] = [{"beat": i, "bpm": 120 + (i % 2)} for i in range(300)]
            n0 = len(c.got)
            await c.send(type="project.set", rev=10, project=many)
            m = await c.recv_until(lambda m: m["type"] == "error")
            assert m["code"] == "invalid_project" and m["path"] == f"/tempo/{TEMPO_MAX}" and m["rev"] == 10, m
            await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 10)
            many["notes"][0]["vel"] = 90
            await c.send(type="project.set", rev=11, project=many)
            await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 11 and m["pending"] == 0)
            warns = [x for x in c.got[n0:] if x["type"] == "error"]
            assert len(warns) == 1, warns
            assert eng.rev == 11 and len(eng.cp.tempo.beats) == 300
            await ws.close()
    finally:
        await eng.stop()


def test_export_error_and_pumps_recover():
    """書き出しの途中で例外が出たら export.error(internal)が返る。定期の仕事(status を送る)が例外で止まっても、
    記録して作り直し、そのあとも status が届く。以前はどちらも task が黙って終わり、画面は待ったまま止まった"""
    asyncio.run(_test_export_error_and_pumps())


async def _test_export_error_and_pumps():
    import aiohttp
    from engine.server import Engine
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_srv_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    real_ir_len = render.ir_len
    try:
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            await c.recv_until(lambda m: m["type"] == "hello.ok")
            d = load("project_min.json")
            d["notes"] = [{"id": "a", "beat": 0.0, "len": 1.0, "key": 60, "cents": 0.0, "vel": 80}]
            await c.send(type="project.set", rev=1, project=d)
            await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 1 and m["pending"] == 0
                               and all(cv[2] == "final" for cv in m["coverage"]))

            def boom(*a, **k):
                raise RuntimeError("書き出しの途中で失敗したつもり")

            render.ir_len = boom
            await c.send(type="export", req="x1", start_beat=0.0, end_beat=4.0)
            m = await c.recv_until(lambda m: m["type"] in ("export.done", "export.error"), timeout=20)
            assert m["type"] == "export.error" and m["req"] == "x1" and m["code"] == "internal", m
            render.ir_len = real_ir_len
            # status を送る定期の仕事: 1 回だけ例外 → 作り直して、次の版の status が届く
            real_snap = eng.renderer.snapshot
            fail = {"n": 1}

            def snap_once():
                if fail["n"]:
                    fail["n"] -= 1
                    raise RuntimeError("status の途中で失敗したつもり")
                return real_snap()

            eng.renderer.snapshot = snap_once
            d["notes"][0]["vel"] = 70
            await c.send(type="project.set", rev=2, project=d)
            m = await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 2, timeout=20)
            assert fail["n"] == 0
            await ws.close()
    finally:
        render.ir_len = real_ir_len
        await eng.stop()


# ----------------------------------------------------------------------------
# TAKE(DAW のトラックへ書き出す。§6.2)
# ----------------------------------------------------------------------------
def _riff_chunks(path):
    """wav の RIFF を自分で読む → ({チャンクの名前: 中身}, 名前の並び)。大きさと並びが正しいかも確かめる"""
    import struct
    b = Path(path).read_bytes()
    assert b[:4] == b"RIFF" and b[8:12] == b"WAVE", b[:12]
    assert struct.unpack("<I", b[4:8])[0] == len(b) - 8
    out, order, i = {}, [], 12
    while i + 8 <= len(b):
        cid = b[i:i + 4].decode("ascii")
        size = struct.unpack("<I", b[i + 4:i + 8])[0]
        out[cid] = b[i + 8:i + 8 + size]
        order.append(cid)
        i += 8 + size + (size & 1)
    assert i == len(b), (i, len(b))
    return out, order


def _time_reference(bext: bytes) -> int:
    """bext(EBU Tech 3285)の TimeReference(338 バイト目からの u32 2 つ。下位・上位)"""
    import struct
    lo, hi = struct.unpack("<II", bext[338:346])
    return lo | (hi << 32)


def test_take_file():
    """TAKE の wav: 32 bit float + bext(TimeReference = 始まりのサンプル)で、soundfile で読み戻せる。名前は使えない文字を _ に、
    .partial に書いてから名前を変え、.partial は残さない。同じ名前があれば -2 などを付け、ほかのファイルは上書きも消しもしない"""
    import struct
    import soundfile as sf
    from engine import take
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_take_"))
    fs = 48000
    rng = np.random.default_rng(1)
    y = (rng.standard_normal((fs, 2)) * 0.1).astype(np.float32)
    nf = int(0.010 * fs)

    # 名前
    assert take.safe_name(None) == "physpiano" and take.safe_name("  ") == "physpiano" and take.safe_name("") == "physpiano"
    assert take.safe_name('Piano 1/L:R*?"<>|\\') == "Piano 1_L_R_______"
    assert take.safe_name("ピアノ 右手") == "ピアノ 右手"
    assert take.safe_name("a\tb\x00c") == "a_b_c"
    assert len(take.safe_name("x" * 500)) <= 64
    when = time.struct_time((2026, 12, 7, 9, 5, 3, 0, 341, -1))
    stem = take.take_stem("Grand", 3, 12, when)
    assert stem == "Grand_bar3_r12_20261207-090503"

    # 途中で切る: 中身はそのまま、最後の 10 ms だけフェード(export と同じ)。bext の TimeReference = a
    folder = tmp / "abcd1234"
    a, b = 1000, fs // 2
    p = take.write_take(folder, stem, y, a, b, fs, description="physpiano take", when=when)
    assert p == folder / f"{stem}.wav"
    assert sorted(x.name for x in folder.iterdir()) == [p.name]          # .partial が残らない
    x, sr = sf.read(str(p), dtype="float32", always_2d=True)
    assert sf.info(str(p)).subtype == "FLOAT"
    assert sr == fs and x.shape == (b - a, 2)
    assert np.array_equal(x[:-nf], y[a:b - nf])
    assert np.array_equal(x[-nf:], y[b - nf:b] * np.linspace(1.0, 0.0, nf, dtype=np.float32)[:, None])
    ch, order = _riff_chunks(p)
    assert order[0] == "fmt " and order[-1] == "data" and {"bext", "fact"} <= set(order), order
    assert struct.unpack("<HHIIHH", ch["fmt "][:16]) == (3, 2, fs, fs * 8, 8, 32)     # WAVE_FORMAT_IEEE_FLOAT
    assert struct.unpack("<I", ch["fact"])[0] == b - a
    bx = ch["bext"]
    assert len(bx) > 602 and _time_reference(bx) == a
    assert bx[:14] == b"physpiano take" and bx[256:265] == b"physpiano"
    assert bx[320:338] == b"2026-12-0709:05:03"                         # OriginationDate・Time
    assert struct.unpack("<H", bx[346:348])[0] == 1                      # Version
    assert bx[602:].rstrip(b"\0").endswith(b"\r\n") and b"F=48000" in bx[602:]   # CodingHistory

    # 曲の終わりより先まで: 足りないところは無音で埋め、フェードしない
    p2 = take.write_take(folder, stem, y, fs // 2, fs + 2000, fs, when=when)
    x2, _ = sf.read(str(p2), dtype="float32", always_2d=True)
    assert x2.shape == (fs // 2 + 2000, 2)
    assert np.array_equal(x2[:fs // 2], y[fs // 2:]) and not np.any(x2[fs // 2:])
    # 同じ名前: -2 を付ける(前のファイルはそのまま)。ほかのファイル(-3・落ちた前の .partial)も上書きしない・消さない
    assert p2 == folder / f"{stem}-2.wav"
    assert np.array_equal(sf.read(str(p), dtype="float32", always_2d=True)[0], x)
    (folder / f"{stem}-3.wav").write_bytes(b"keep")
    (folder / f"{stem}.wav.partial").write_bytes(b"old")
    p4 = take.write_take(folder, stem, y, 0, 100, fs, when=when)
    assert p4 == folder / f"{stem}-4.wav"
    assert (folder / f"{stem}-3.wav").read_bytes() == b"keep" and (folder / f"{stem}.wav.partial").read_bytes() == b"old"
    assert sorted(x.name for x in folder.iterdir()) == sorted(
        [p.name, p2.name, f"{stem}-3.wav", p4.name, f"{stem}.wav.partial"])

    # TimeReference の上位 32 bit
    bx = take.bext_chunk(2 ** 32 + 5, when, fs)
    assert len(bx) >= 602 and len(bx) % 2 == 0 and _time_reference(bx) == 2 ** 32 + 5

    # 書いている途中で失敗: 自分の .partial は消し、wav は作らない
    class Boom:
        shape = (fs, 2)

        def __len__(self):
            return fs

        def __getitem__(self, k):
            raise RuntimeError("途中で失敗したつもり")

    f2 = tmp / "boom"
    try:
        take.write_take(f2, "boom", Boom(), 0, 1000, fs, when=when)
        raise AssertionError("失敗しなかった")
    except RuntimeError:
        pass
    assert list(f2.iterdir()) == []
    # 4 GB を越える wav(RIFF の大きさに入らない)は書き始める前に断る
    try:
        take.write_take(f2, "big", y, 0, 600_000_000, fs, when=when)
        raise AssertionError("断らなかった")
    except ValueError:
        pass
    assert list(f2.iterdir()) == []


def test_take_export():
    """画面の export(kind: "take"): 本番がそろってから、本番と同じ音を BWF の wav に書く。範囲を渡せばその範囲
    (最後の 10 ms をフェード)、end_beat を省けばいちばん遅い音符・ペダルの終わり + 余韻(離鍵のあとの弦 + 響板・部屋の IR)まで。
    export.done に take(state・path・rev・bar・frames など)が付き、置き場所は <takes>/<id の頭 8 文字>/<name>_bar<小節>_r<rev>_<時刻>.wav"""
    asyncio.run(_test_take_export())


async def _test_take_export():
    import re
    import aiohttp
    import soundfile as sf
    from engine.server import Engine
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_take_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", take_dir=tmp / "takes", static_dir=tmp / "nodist")
    await eng.start()
    try:
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            await c.recv_until(lambda m: m["type"] == "hello.ok")
            assert eng.take["state"] == "idle"
            d = load("project_min.json")
            d["id"] = "abcdef12-0000-4000-8000-000000000001"
            d["meter"] = [{"bar": 1, "num": 3, "den": 4}]          # 3/4: 拍 3 は 2 小節目の頭
            d["notes"] = [{"id": "a", "beat": 0.0, "len": 1.0, "key": 60, "cents": 0.0, "vel": 90},
                          {"id": "b", "beat": 3.0, "len": 2.0, "key": 67, "cents": 0.0, "vel": 80}]
            d["pedals"]["sustain"] = [[0.0, 1.0], [6.0, 0.0]]     # 音より後まで踏む → 終わりはペダル + 余韻
            await c.send(type="project.set", rev=1, project=d)
            await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 1 and m["pending"] == 0
                               and all(cv[2] == "final" for cv in m["coverage"]))
            fs = eng.fs
            nf = int(0.010 * fs)

            async def take_done(req):
                m = await c.recv_until(lambda m: m["type"] in ("export.done", "export.error") and m.get("req") == req)
                assert m["type"] == "export.done", m
                return m

            # 形の違う要求(TAKE の状態は変えない)
            for bad in ({"kind": "zip", "start_beat": 0.0}, {"kind": "take", "start_beat": 2.0, "end_beat": 2.0},
                        {"kind": "take", "start_beat": -1.0}):
                await c.send(type="export", req="bad", **bad)
                m = await c.recv_until(lambda m: m["type"] in ("export.done", "export.error") and m.get("req") == "bad")
                assert m["type"] == "export.error" and m["code"] == "bad_request", (bad, m)
            assert eng.take["state"] == "idle"

            # 範囲を渡す: 拍 3〜5(2 小節目から)
            await c.send(type="export", req="t1", kind="take", start_beat=3.0, end_beat=5.0)
            m = await take_done("t1")
            tk = m["take"]
            a, b = sample_of(eng.cp.tempo.sec(3.0), fs), sample_of(eng.cp.tempo.sec(5.0), fs)
            assert tk["state"] == "done" and tk["fraction"] == 1.0 and tk["error"] is None, tk
            assert tk["rev"] == 1 and tk["bar"] == 2 and tk["start_beat"] == 3.0 and abs(tk["start_s"] - a / fs) < 1e-12
            assert tk["frames"] == b - a and tk["sample_rate"] == fs and tk["path"] == m["path"]
            assert any(x["type"] == "export.progress" and x["req"] == "t1" and x["fraction"] == 1.0 for x in c.got)
            assert eng.take == tk
            p = Path(m["path"])
            assert p.parent == tmp / "takes" / "abcdef12", p
            assert re.fullmatch(r"physpiano_bar2_r1_\d{8}-\d{6}\.wav", p.name), p.name
            x, sr = sf.read(str(p), dtype="float32", always_2d=True)
            fin = eng.renderer.final[1]
            assert sr == fs and x.shape == (b - a, 2)
            assert np.array_equal(x[:-nf], fin[a:b - nf])
            assert _time_reference(_riff_chunks(p)[0]["bext"]) == a

            # end_beat を省く → 最後の音符・ペダルの終わり + 余韻まで。そこから先の本番はほとんど無音
            await c.send(type="export", req="t2", kind="take", start_beat=0.0)
            m = await take_done("t2")
            tk = m["take"]
            x, sr = sf.read(m["path"], dtype="float32", always_2d=True)
            pedal_end = sample_of(eng.cp.tempo.sec(6.0), fs)
            want = pedal_end + int(render.release_len_s(eng.cp.tone) * fs) + render.ir_len(eng.cp, fs)
            assert tk["frames"] == len(x) >= want, (tk["frames"], want)
            assert len(x) < len(fin)
            assert tk["bar"] == 1 and tk["start_s"] == 0.0 and _time_reference(_riff_chunks(m["path"])[0]["bext"]) == 0
            assert np.array_equal(x[:-nf], fin[:len(x) - nf])
            peak = float(np.max(np.abs(fin)))
            assert float(np.max(np.abs(fin[len(x):]))) < peak * 1e-4, float(np.max(np.abs(fin[len(x):]))) / peak
            assert Path(m["path"]) != p and p.is_file()

            # 曲の終わり + 余韻より後から: 書けない(export.error。take は error)。次の TAKE は書ける
            await c.send(type="export", req="t3", kind="take", start_beat=1000.0)
            m = await c.recv_until(lambda m: m["type"] in ("export.done", "export.error") and m.get("req") == "t3")
            assert m["type"] == "export.error" and m["code"] == "bad_request", m
            assert eng.take["state"] == "error" and eng.take["error"] and eng.take["path"] is None
            await c.send(type="export", req="t4", kind="take", start_beat=0.0, end_beat=1.0)
            m = await take_done("t4")
            assert m["take"]["frames"] == sample_of(eng.cp.tempo.sec(1.0), fs)
            assert not list((tmp / "takes").rglob("*.partial"))
            # ふつうの export(kind なし)は今までどおり exports に書く(take は付かない)
            await c.send(type="export", req="e1", start_beat=0.0, end_beat=4.0)
            m = await c.recv_until(lambda m: m["type"] in ("export.done", "export.error") and m.get("req") == "e1")
            assert m["type"] == "export.done" and "take" not in m and Path(m["path"]).parent == tmp / "exports", m
            await ws.close()
    finally:
        await eng.stop()


# ----------------------------------------------------------------------------
# 速さ
# ----------------------------------------------------------------------------
def bench():
    """project.set を受けてから全部 final になるまで(Renderer に直接。numba のコンパイルは先に済ませる)。"""
    fs = 44100
    warm = render.Renderer(fs)
    warm.submit(0, compile_project(_song(4, seed=9), fs))
    warm.wait_final(300)
    warm.close()
    cases = [("project_full.json(4 音)", load("project_full.json")),
             ("100 音・ペダルあり", _song(100, seed=1))]
    for name, d in cases:
        r = render.Renderer(fs)
        cp = compile_project(d, fs)
        t0 = time.perf_counter()
        r.submit(1, cp)
        r.wait_final(600)
        t_cold = time.perf_counter() - t0
        dur = len(r.final[1]) / fs
        d2 = copy.deepcopy(d)
        d2["notes"][len(d2["notes"]) // 2]["beat"] += 0.5     # 音を1つ動かす
        t0 = time.perf_counter()
        r.submit(2, compile_project(d2, fs))
        r.wait_final(600)
        t_move = time.perf_counter() - t0
        d3 = copy.deepcopy(d2)
        d3["instrument"]["room"]["wet"] = 0.5                   # つまみだけ
        t0 = time.perf_counter()
        r.submit(3, compile_project(d3, fs))
        r.wait_final(600)
        t_knob = time.perf_counter() - t0
        print(f"{name}: 音 {len(cp.notes)} 個・{cp.end_sec():.1f} s(書き出し {dur:.1f} s)  "
              f"最初 {t_cold:.2f} s / 1 音動かす {t_move:.2f} s / つまみ {t_knob:.2f} s(待ち {render.KNOB_SETTLE_S} s を含む)")
        print("   内訳:", ", ".join(f"rev{rv} {k} {v:.2f}s" for rv, k, v in r.timings))
        r.close()


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--bench" in sys.argv:
        bench()
        sys.exit(0)
    for name, fn in list(globals().items()):
        if name.startswith("test_") and (not args or any(a in name for a in args)):
            t = time.time()
            fn()
            print(f"ok  {name}  ({time.time() - t:.1f} s)")
