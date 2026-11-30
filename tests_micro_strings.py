"""微分音の弦(docs/app_design.md §8.13)の確認。

    python tests_micro_strings.py

pitch_grid(24・19 平均律など)があるとき、格子の高さ 1 つ = 弦 1 本。音符の弦は名目の高さに一番近い格子の高さ、
同じ弦の音符は重ねない、仕込み表の行(C4+50 などセント付きも)は一番近い弦に付く。pitch_grid がなければ今までどおり鍵 = 弦。
"""
from __future__ import annotations

import copy
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from engine.project import compile_project, make_pitch_grid, prep_keys  # noqa: E402
from engine.render import hold_keys  # noqa: E402
from prep_table import nearest_index, nearest_key, parse_key_pitches, parse_prep_table  # noqa: E402

BASE = json.loads((ROOT / "docs/schema/examples/project_min.json").read_text(encoding="utf-8"))
SCL = {n: (ROOT / "scales" / f"{n}.scl").read_text(encoding="utf-8") for n in ("12edo", "19edo", "24edo", "ji_5limit")}
A440 = (ROOT / "scales/a440.kbm").read_text(encoding="utf-8")


def project(notes, grid=None, prep=None, tuning=None):
    d = copy.deepcopy(BASE)
    d["notes"] = [{"id": f"n{i}", "beat": b, "len": ln, "key": k, "cents": c, "vel": 80} for i, (b, ln, k, c) in enumerate(notes)]
    if grid:
        d["pitch_grid"] = {"scl": SCL[grid], "file": f"{grid}.scl"}
    if prep:
        d["preparations"] = {"toml": prep}
    d["tuning"] = tuning
    return d


def notes_by_id(cp):
    return {n.id: n for n in cp.notes}


def test_no_grid_is_unchanged():
    """(a) pitch_grid なし: 弦 = 鍵。同じ鍵は(セントが違っても)切る。仕込みは鍵の行"""
    prep = 'prep = [ { keys = "C4", object = "bolt" } ]'
    cp = compile_project(project([(0, 2, 60, 0), (1, 2, 60, 50)], prep=prep))
    assert cp.grid == ()
    n = notes_by_id(cp)
    assert abs(n["n0"].len_beats - 1.0) < 1e-12          # 同じ鍵なので切られる(今までどおり)
    assert len(n["n0"].preps) == 1 and len(n["n1"].preps) == 1
    assert cp.preps_for(60, 50) == cp.prep_table.preps(60)
    assert all(r["cents"] == 0.0 for r in prep_keys(cp.prep_table)["keys"])


def test_24edo_quarter_tone_is_its_own_string():
    """(b) 24 平均律: C4 と C4+50 は別の弦なので、同時に置いても両方鳴る(切られない)"""
    cp = compile_project(project([(0, 2, 60, 0), (0, 2, 60, 50)], grid="24edo"))
    n = notes_by_id(cp)
    assert set(n) == {"n0", "n1"}
    assert abs(n["n0"].len_beats - 2) < 1e-12 and abs(n["n1"].len_beats - 2) < 1e-12
    # (61, −50) も同じ C4+50 の弦
    assert cp.string_of(61, -50) == cp.string_of(60, 50) != cp.string_of(60, 0)


def test_same_string_is_cut():
    """(c) 同じ弦(C4+50 と C#4−50)は重ねない: あとの音の beat で前の音を切る。同じ beat なら後の音が勝つ"""
    cp = compile_project(project([(0, 2, 60, 50), (1, 2, 61, -50)], grid="24edo"))
    n = notes_by_id(cp)
    assert abs(n["n0"].len_beats - 1.0) < 1e-12
    cp2 = compile_project(project([(0, 2, 60, 50), (0, 2, 61, -50)], grid="24edo"))
    assert [x.id for x in cp2.notes] == ["n1"] and cp2.dropped == ["n0"]


def test_cents_row_goes_to_its_string():
    """(d) "C4+50" の行は 24 平均律で C4+50 の弦だけに付き、C4 には付かない。セントなしの行は C4 だけ"""
    prep = 'prep = [ { keys = "C4+50", object = "bolt" }, { keys = "C4", object = "rubber" } ]'
    cp = compile_project(project([(0, 2, 60, 0), (0, 2, 60, 50)], grid="24edo", prep=prep))
    n = notes_by_id(cp)
    assert [q.mass for q in n["n1"].preps] == [cp.prep_table.preps(60)[0].mass] or len(n["n1"].preps) == 1
    assert len(n["n1"].preps) == 1 and n["n1"].preps[0].mass > 0      # ボルト
    assert len(n["n0"].preps) == 1 and n["n0"].preps[0].K > 0          # ゴム
    # 試聴(audition の final)も同じ弦の仕込み
    assert cp.preps_for(60, 50)[0].mass > 0 and cp.preps_for(60, 0)[0].K > 0


def test_19edo_plain_table_goes_to_nearest_string():
    """(e) 19 平均律: セントなしの 12 平均律の表は、それぞれ一番近い弦に付く"""
    prep = (ROOT / "preps/cage_mid.toml").read_text(encoding="utf-8")
    pt = parse_prep_table(prep)
    grid = make_pitch_grid({"scl": SCL["19edo"]})
    notes = []
    for k in sorted(pt.entries):
        s = nearest_index(grid, float(k))
        p = grid[s]
        kk = nearest_key(p)
        notes.append((0, 1, kk, round((p - kk) * 100, 6)))
    cp = compile_project(project(notes, grid="19edo", prep=prep))
    for nt, k in zip(sorted(cp.notes, key=lambda x: x.index), sorted(pt.entries)):
        # その弦に付いた行の数 = その弦に一番近い鍵の行の数の合計(2 つの鍵が同じ弦に寄ることもある)
        same = [m for m in pt.entries if nearest_index(grid, float(m)) == nearest_index(grid, float(k))]
        assert len(nt.preps) == sum(len(pt.entries[m]) for m in same), (k, len(nt.preps))
    # 弦のない場所(鍵 C4 の弦 = 0 段目)以外にも、ちゃんと付いている
    assert sum(1 for nt in cp.notes if nt.preps) == len(cp.notes)


def test_twelve_tone_tuning_cents_row_goes_to_key():
    """(f) 12 音の音律(純正律。pitch_grid なし): "C4+50" の行は C4 に付く(ちょうど真ん中は下の鍵)"""
    prep = 'prep = [ { keys = "C4+50", object = "bolt" } ]'
    cp = compile_project(project([(0, 1, 60, 0), (2, 1, 61, 0)], prep=prep, tuning={"scl": SCL["ji_5limit"], "kbm": A440}))
    n = notes_by_id(cp)
    assert len(n["n0"].preps) == 1 and n["n1"].preps == ()
    assert parse_key_pitches("C4+50") == [(60, 50.0)]


def test_prep_keys_cents():
    """(g) preps.keys: 格子があれば弦ごとの行に cents(C4+50 = key 60, cents 50)。なければ鍵ごと cents 0"""
    prep = 'prep = [ { keys = "C4+50", object = "bolt" }, { keys = "C4", object = "rubber" }, { keys = "61-50¢", object = "felt" } ]'
    pt = parse_prep_table(prep)
    grid = make_pitch_grid({"scl": SCL["24edo"]})
    rows = prep_keys(pt, grid)["keys"]
    got = {(r["key"], r["cents"]): [it["object"] for it in r["items"]] for r in rows}
    assert got == {(60, 0.0): ["rubber"], (60, 50.0): ["bolt", "felt"]}, got
    plain = prep_keys(pt)["keys"]
    assert [(r["key"], r["cents"]) for r in plain] == [(60, 0.0)] and len(plain[0]["items"]) == 3


def test_grid_values_match_editor():
    """(h) 格子の値が画面(editor/src/model/pitchGrid.ts の sclGrid)と同じ"""
    g24 = make_pitch_grid({"scl": SCL["24edo"]})
    assert 60.5 in g24 and 60.0 in g24 and g24[0] >= 20.5 and g24[-1] <= 108.5
    assert len(g24) == 177                       # 20.5〜108.5 を 0.5 刻み(両端を含む)
    g19 = make_pitch_grid({"scl": SCL["19edo"]})
    i = g19.index(60.0)
    assert abs(g19[i + 1] - (60 + 12 / 19)) < 1e-6 and abs(g19[i - 1] - (60 - 12 / 19)) < 1e-6
    assert make_pitch_grid(None) == ()
    try:
        compile_project(dict(project([]), pitch_grid={"scl": "! x\n読めない\n abc\n"}))
    except Exception as e:  # noqa: BLE001
        assert getattr(e, "path", "") == "/pitch_grid/scl", e
    else:
        raise AssertionError("読めない pitch_grid がエラーにならない")


def test_sostenuto_per_string():
    """ソステヌートは弦ごと: C4 の弦は共鳴弦と同じ単位、C4+50 の弦は格子の番号"""
    cp = compile_project(project([(0, 2, 60, 0), (0, 2, 60, 50)], grid="24edo"))
    hk = hold_keys(cp, cp.string_f0s)
    by = {cp.notes[i].id: hk[i] for i in range(len(cp.notes))}
    assert by["n0"][0] == "g" and by["n1"][0] == "s" and by["n0"] != by["n1"]


def test_key_syntax():
    """鍵の書き方: 音名のあとのセントは単位を省いてよい、番号のあとは ¢ か c が要る、"61-50" は範囲のまま"""
    assert parse_key_pitches("C4-50") == [(60, -50.0)]
    assert parse_key_pitches("D#4+31.6¢") == [(63, 31.6)]
    assert parse_key_pitches("61+50c") == [(61, 50.0)]
    assert [k for k, _ in parse_key_pitches("50-61")] == list(range(50, 62))
    for bad in ("61+50", "C4+50-D4"):
        try:
            parse_key_pitches(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            t0 = time.perf_counter()
            try:
                fn()
                print(f"ok  {name}  ({time.perf_counter() - t0:.1f} s)")
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"NG  {name}: {e!r}")
    sys.exit(1 if failed else 0)
