"""プリペアドの弦ごとの指定・物体の一覧・プリセットの仕込み表・仕込んだ音の試聴の確認。

    python tests_prep_strings.py

- 弦ごとの指定(Prep.strings): 全弦を並べた指定は全弦(None)とビット単位で同じ。一部の弦だけは違う音。
  弦の本数より大きい番号だけの指定は、仕込みなしとビット単位で同じ(無視される)。
- キャッシュの鍵: 弦の指定が違えば違う鍵、全弦なら以前と同じ形。
- 表の頭の項目 category・summary。知らない category はエラー。
- preps/objects.json が prep_table.PRESETS と一致する(違えば python prep_table.py --objects-json)。
- preps/*.toml の全部が読め、各表の数音を書き出して NaN・発散がない。
- 仕込んだ音の試聴(Renderer.audition_final): 音が出て、2 回目は弦を計算し直さない。
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
PR = ROOT / "preps"
FS = 44100


def _note(f0, preps=(), dur=0.35):
    from strings import render_note
    return render_note(f0, 2.0, dur, preps=preps, fs=FS)


def test_strings_bit_identical_all():
    from params import Prep
    bolt = Prep(pos=0.17, mass=2e-3, Kc=2e5, Rc=0.02, gap=3e-5)
    a = _note(261.63, (bolt,))
    b = _note(261.63, (replace(bolt, strings=(1, 2, 3)),))
    assert np.array_equal(a, b), "全弦を並べた指定が全弦と違う"


def test_strings_subset_differs():
    from params import Prep
    rub = Prep(pos=0.31, K=3e4, R=0.8)
    a = _note(261.63, (rub,))
    one = _note(261.63, (replace(rub, strings=(1,)),))
    free = _note(261.63, ())
    assert not np.array_equal(a, one) and not np.array_equal(one, free)
    # 1 本だけ押さえたので、全弦に置いたときより余韻が長い(後半のエネルギーが大きい)
    tail = slice(int(0.2 * FS), None)
    assert np.sum(one[tail] ** 2) > np.sum(a[tail] ** 2)


def test_strings_missing_ignored():
    from params import Prep
    rub = Prep(pos=0.31, K=3e4, R=0.8, strings=(3,))
    f0 = 82.41  # E2: 2 本(params.n_strings_for)
    assert np.array_equal(_note(f0, (rub,)), _note(f0, ())), "ない弦の番号が無視されていない"


def test_cache_key():
    from params import Prep
    from engine.project import prep_numbers
    q = Prep(pos=0.2, K=1e4)
    assert prep_numbers((q,)) == ((0.2, 1e4, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0),)   # 全弦は以前と同じ形
    assert prep_numbers((replace(q, strings=(1,)),)) != prep_numbers((replace(q, strings=(2,)),))


def test_header_fields():
    from prep_table import PrepTableError, parse_prep_table
    t = parse_prep_table('name = "x"\ncategory = "sample"\nsummary = "短い"\n[[prep]]\nkeys = "C4"\nobject = "bolt"\n')
    assert t.category == "sample" and t.summary_text == "短い"
    assert parse_prep_table('[[prep]]\nkeys = "C4"\nobject = "bolt"\n').category == "basic"
    try:
        parse_prep_table('category = "song"\n')
        raise AssertionError("知らない category が通った")
    except PrepTableError:
        pass


def test_objects_json_current():
    from prep_table import objects_json
    on_disk = json.loads((PR / "objects.json").read_text(encoding="utf-8"))
    assert on_disk == json.loads(json.dumps(objects_json())), "preps/objects.json が古い: python prep_table.py --objects-json"
    names = {o["name"] for o in on_disk["objects"]}
    assert {"nut", "paper_clip", "eraser", "weather_strip", "coin", "harmonic"} <= names
    assert all(o.get("label") for o in on_disk["objects"])


def test_prep_keys_message():
    from engine.project import prep_keys
    from prep_table import parse_prep_table
    t = parse_prep_table('prep = [{ keys = "C4", object = "bolt", strings = [2, 3] }, { keys = "D4", object = "rubber" }]')
    k = {x["key"]: x["items"][0] for x in prep_keys(t)["keys"]}
    assert k[60]["strings"] == [2, 3] and k[62]["strings"] == "all"
    assert {"mass", "Kc", "Rc", "alpha", "gap"} <= set(k[60]) and {"K", "R"} <= set(k[62])


def test_all_tables_render():
    """各表から最大 3 鍵(低・中・高)を短く書き出して、有限で、無音でないこと。"""
    from prep_table import load_prep_table
    from strings import render_note
    files = sorted(PR.glob("*.toml"))
    assert len(files) >= 14
    cats = {}
    for p in files:
        t = load_prep_table(p)
        cats.setdefault(t.category, []).append(p.name)
        assert t.name and t.summary_text, f"{p.name}: name・summary がない"
        ks = sorted(t.entries)
        pick = sorted({ks[0], ks[len(ks) // 2], ks[-1]})
        for m in pick:
            f0 = 440.0 * 2 ** ((m - 69) / 12)
            x = render_note(f0, 2.0, 0.3, preps=t.preps(m), fs=FS)
            assert np.all(np.isfinite(x)) and np.max(np.abs(x)) > 0, f"{p.name} 鍵 {m}"
            assert np.max(np.abs(x)) < 1e4, f"{p.name} 鍵 {m}: 発散ぎみ"
    assert {"basic", "piece", "sample"} <= set(cats), cats


def test_audition_final_cache():
    from engine.project import compile_project
    from engine.render import Renderer
    d = json.loads((ROOT / "docs/schema/examples/project_min.json").read_text(encoding="utf-8"))
    d["preparations"] = {"toml": (PR / "cage_mid.toml").read_text(encoding="utf-8")}
    cp = compile_project(d, FS)
    r = Renderer(FS)
    try:
        y = r.audition_final(cp, 50, 0.0, 90, 0.5)
        assert y is not None and y.ndim == 2 and np.all(np.isfinite(y)) and np.max(np.abs(y)) > 0
        n = r.cache.renders
        y2 = r.audition_final(cp, 50, 0.0, 90, 0.5)
        assert r.cache.renders == n and np.array_equal(y, y2), "2 回目に弦を計算し直した"
        # 仕込みのある鍵は下書き(仕込みなし)と違う音
        yd = r.audition_audio(cp, 50, 0.0, 90, 0.5)
        m = min(len(y), len(yd))
        assert not np.allclose(y[:m], yd[:m])
    finally:
        r.close()


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    bad = 0
    for t in TESTS:
        t0 = time.perf_counter()
        try:
            t()
            print(f"ok  {t.__name__}  ({time.perf_counter() - t0:.1f} s)")
        except Exception:  # noqa: BLE001
            bad += 1
            print(f"NG  {t.__name__}")
            traceback.print_exc()
    sys.exit(1 if bad else 0)
