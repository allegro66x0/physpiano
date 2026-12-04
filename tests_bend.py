"""ピッチベンド(project.bend。docs/app_design.md §8.10)の確認。  python tests_bend.py [名前の一部 ...] [--bench]

- ベンドなし・空・全部 0 は、ベンドを入れる前とビット単位で同じ
- +100 ¢ 一定で単音の基音が +100 ¢(±5 ¢)、0 → +200 ¢ の直線で後半ほど高い
- 検査(範囲外・形違い・昇順でない)、ベンドだけ変えたときは弦を計算し直さない、変わりはじめる時刻
--bench: 37 音の曲で、ベンドあり・なしの mix(共鳴弦・響板まで)の時間
"""
from __future__ import annotations

import copy
import json
import math
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from engine import threads  # noqa: E402

threads.configure(lower_priority=False)

import numpy as np  # noqa: E402

from engine import render  # noqa: E402
from engine.project import ProjectError, compile_project  # noqa: E402

EX = HERE / "docs" / "schema" / "examples"
FS = 44100


def load(name):
    return json.loads((EX / name).read_text(encoding="utf-8"))


def _single(bend=None, key=60, len_beats=2.5):
    """C4 を 1 音(60 bpm なので 1 拍 = 1 秒)。共鳴弦なし"""
    d = load("project_min.json")
    d["tempo"] = [{"beat": 0, "bpm": 60}]
    d["instrument"]["resonance"] = 0.0
    d["notes"] = [{"id": "n1", "beat": 0.0, "len": len_beats, "key": key, "cents": 0.0, "vel": 90}]
    d["pedals"] = {"sustain": [], "soft": [], "sostenuto": []}
    if bend is not None:
        d["bend"] = bend
    return d


def _parts(d, cache):
    cp = compile_project(d, FS)
    plan = render.make_plan(cp, FS)
    for jb in plan.jobs:
        if jb.key not in cache:
            cache.put(jb.key, render.render_string(jb, FS))
            cache.renders += 1
    m = render.mix_and_finish(cp, plan, cache)
    return cp, plan, m.y, m.F_audio


def _f0(x, t0, t1, f_guess):
    n = int((t1 - t0) * FS)
    seg = x[int(t0 * FS):int(t0 * FS) + n] * np.hanning(n)
    nfft = 1 << 22
    X = np.abs(np.fft.rfft(seg, nfft))
    fr = np.fft.rfftfreq(nfft, 1 / FS)
    m = (fr > f_guess * 0.85) & (fr < f_guess * 1.25)
    i = np.nonzero(m)[0][np.argmax(X[m])]
    a, b, c = np.log(X[i - 1:i + 2])
    return fr[i] + 0.5 * (a - c) / (a - 2 * b + c) * (fr[1] - fr[0])


def test_no_bend_identical():
    cache = render.StringCache()
    _, _, y0, _ = _parts(_single(None), cache)
    for b in ([], [[0, 0]], [[0, 0.0], [3, 0.0]]):
        _, _, y, _ = _parts(_single(b), cache)
        assert np.array_equal(y, y0), b
    # 曲でも(ペダル・共鳴弦あり)
    d = load("project_full.json")
    cache2 = render.StringCache()
    _, _, ya, _ = _parts(d, cache2)
    d2 = copy.deepcopy(d)
    d2["bend"] = [[0, 0], [8, 0]]
    _, _, yb, _ = _parts(d2, cache2)
    assert np.array_equal(ya, yb)


def test_constant_bend_pitch():
    cache = render.StringCache()
    _, _, _, Fa = _parts(_single(None), cache)
    _, _, _, Fb = _parts(_single([[0, 100]]), cache)
    f0 = 261.6256
    fa = _f0(Fa, 0.2, 1.2, f0)
    fb = _f0(Fb, 0.2, 1.2, f0 * 2 ** (100 / 1200))
    c = 1200 * math.log2(fb / fa)
    assert abs(c - 100) < 5, c


def test_ramp_bend_rises():
    cache = render.StringCache()
    # 0 秒 0 ¢ → 2 秒 +200 ¢(1 拍 = 1 秒)
    _, _, _, F = _parts(_single([[0, 0], [2, 200]], len_beats=3.0), cache)
    f0 = 261.6256
    early = _f0(F, 0.05, 0.45, f0)          # 平均 +25 ¢ くらい
    late = _f0(F, 2.1, 2.6, f0 * 2 ** (200 / 1200))   # 2 秒より後は +200 ¢ 一定
    _, _, _, Fn = _parts(_single(None, len_beats=3.0), cache)
    base = _f0(Fn, 2.1, 2.6, f0)
    c_late = 1200 * math.log2(late / base)
    c_early = 1200 * math.log2(early / _f0(Fn, 0.05, 0.45, f0))
    assert abs(c_late - 200) < 6, c_late
    assert 5 < c_early < 60, c_early


def _expect(d, path=None):
    try:
        compile_project(d)
    except ProjectError as e:
        assert e.code == "invalid_project", (e.code, e.message)
        if path is not None:
            assert e.path == path, (e.path, e.message)
        return
    raise AssertionError("エラーにならなかった")


def test_validate():
    _expect(_single([[0, 1300]]))
    _expect(_single([[0, -1201]]))
    _expect(_single([[-1, 0]]))
    _expect(_single([[0]]))
    _expect(_single([[0, 1, 2]]))
    _expect(_single([[2, 0], [1, 50]]), "/bend/1/0")
    compile_project(_single([[0, -1200], [1, 1200], [1, 0]]))   # 同じ拍の 2 点はその拍で飛ぶ(形としてはよい)


def test_step_pairs():
    """同じ拍に 2 点 = その拍で垂直に飛ぶ。3 点以上は最初と最後。§8.10"""
    from engine.project import TempoMap, _step_pairs, bend_seconds
    assert _step_pairs([[1, 0], [0, 5], [1, 100], [1, 200]]) == [(0.0, 5.0), (1.0, 0.0), (1.0, 200.0)]
    tm = TempoMap([{"beat": 0, "bpm": 60}])
    pts = bend_seconds([[0, 0], [2, 0], [2, 1200], [4, 1200]], tm)
    secs = np.array([t for t, _ in pts])
    assert np.all(np.diff(secs) > 0), secs
    c = np.interp([1.9, 1.99999, 2.0, 2.1, 3], secs, [v for _, v in pts])
    assert abs(c[0]) < 1e-6 and abs(c[1]) < 1e-3, c
    assert abs(c[2] - 1200) < 1e-6 and abs(c[3] - 1200) < 1e-6 and abs(c[4] - 1200) < 1e-6, c


def test_cache_hit_on_bend_change():
    d = load("project_full.json")
    cache = render.StringCache()
    _parts(d, cache)
    r0 = cache.renders
    d2 = copy.deepcopy(d)
    d2["bend"] = [[0, 0], [2, -150], [4, 80]]
    cp, plan, _, _ = _parts(d2, cache)
    assert cache.renders == r0, (cache.renders, r0)
    # 共鳴弦の鍵にベンドが入っている(変えたら共鳴弦を計算し直す)
    cp0 = compile_project(d, FS)
    assert render.make_plan(cp0, FS).sym_sig != plan.sym_sig


def test_change_time():
    d = _single([[0, 0], [2, 0], [3, 100]])
    a = compile_project(d, FS)
    d2 = copy.deepcopy(d)
    d2["bend"] = [[0, 0], [2, 0], [3, 50]]
    t, knobs = render.change_time(a, compile_project(d2, FS))
    assert abs(t - 2.0) < 1e-9 and not knobs, t
    d3 = copy.deepcopy(d)
    d3["bend"] = [[0, 30], [2, 0], [3, 100]]
    t, _ = render.change_time(a, compile_project(d3, FS))
    assert t == 0.0, t
    assert render.change_time(a, compile_project(copy.deepcopy(d), FS))[0] is None


def test_bend_down_longer():
    """下げると音が伸びる(その分だけ力の段を長く取り、切れない)"""
    cache = render.StringCache()
    _, p0, _, _ = _parts(_single(None, len_beats=1.0), cache)
    _, p1, _, F = _parts(_single([[0, -1200]], len_beats=1.0), cache)
    assert p1.n > p0.n
    x = render.bend_warp(cache.get(p1.jobs[0].key).astype(np.float64), 0, compile_project(_single([[0, -1200]]), FS).bend, FS)
    assert abs(len(x) - 2 * len(cache.get(p1.jobs[0].key))) < 4, len(x)


def test_bend_down_free_note_plan():
    """ダンパーが降りない(ペダルを踏んだまま)低音を 1 オクターブ下げても、計画が作れる。以前は伸びた長さ(最大 30 秒 × 2)が
    ペダルの列の長さ(曲の終わり + MAX_FREE_S + 2 秒)を超えて、make_plan が ValueError で落ちた(書き出し全体が render_error)。"""
    d = _single([[0, -1200]], key=24, len_beats=1.0)
    d["pedals"]["sustain"] = [[0, 1.0]]
    cp = compile_project(d, FS)
    plan = render.make_plan(cp, FS)
    assert plan.jobs[0].hold_n is None and plan.n > (cp.end_sec() + render.MAX_FREE_S + 2.0) * FS
    nb = (plan.n + 63) // 64
    assert plan.engage.shape == (len(cp.string_f0s), nb) and np.all(plan.engage[:, -1] == 0.0)   # 最後まで踏んだまま


def bench():
    sys.path.insert(0, str(HERE))
    import tests_engine
    d = tests_engine._song(37, pedal=True)
    cache = render.StringCache()
    _parts(d, cache)
    t = time.perf_counter()
    _parts(d, cache)
    t_no = time.perf_counter() - t
    d2 = copy.deepcopy(d)
    end = max(n["beat"] + n["len"] for n in d["notes"])
    d2["bend"] = [[b, 100 * math.sin(b)] for b in np.arange(0, end + 2, 0.25)]
    t = time.perf_counter()
    cp, plan, _, _ = _parts(d2, cache)
    t_bend = time.perf_counter() - t
    t = time.perf_counter()
    for jb in plan.jobs:
        render.bend_warp(cache.get(jb.key).astype(np.float64), jb.i0, cp.bend, FS)
    t_warp = time.perf_counter() - t
    print(f"37 音・{plan.n / FS:.1f} s: mix(共鳴弦・響板まで)ベンドなし {t_no:.2f} s / あり {t_bend:.2f} s"
          f"(うち曲げる処理だけ {t_warp:.2f} s)")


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
