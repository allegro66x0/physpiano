"""prep_table.py(プリペアドピアノの仕込み表)の確認。  python tests_prep_table.py

読み込み・音名と範囲の解釈・書き間違いのエラー・音律と組み合わせたとき鍵に付くこと、
最後に小さな MIDI を作って render_midi.py --prep を通し、wav が書き出せることも確かめる。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from params import Prep
from prep_table import PRESETS, PrepTableError, load_prep_table, note_name, note_number, parse_keys, parse_prep_table
from render_midi import load_notes
from tests_tuning import _write_midi
from tuning import load_tuning

HERE = Path(__file__).resolve().parent
PR = HERE / "preps"


def _raises(text, *words):
    """text(TOML)を読むと PrepTableError になり、メッセージに words が全部入っていること。"""
    try:
        parse_prep_table(text, "t.toml")
    except PrepTableError as e:
        msg = str(e)
        assert msg.startswith("t.toml"), msg
        for w in words:
            assert w in msg, (w, msg)
        return msg
    raise AssertionError(f"エラーにならない: {text!r}")


def test_note_names():
    assert note_number("C4") == 60 and note_number("A0") == 21 and note_number("C8") == 108
    assert note_number("F#3") == 54 and note_number("Bb2") == 46 and note_number("a4") == 69
    assert note_number("C-1") == 0 and note_number("G9") == 127
    assert note_number("Cb4") == 59 and note_number("B#3") == 60 and note_number("Ebb4") == 62
    assert note_number("F♯3") == 54 and note_number("B♭2") == 46
    assert all(note_number(note_name(m)) == m for m in range(128))
    for bad in ("H4", "C", "4C", "G#9", "Cb-1", ""):
        try:
            note_number(bad)
        except PrepTableError:
            continue
        raise AssertionError(f"エラーにならない: {bad!r}")


def test_key_specs():
    assert parse_keys(60) == [60] and parse_keys("60") == [60] and parse_keys("C4") == [60]
    assert parse_keys("C2-B2") == list(range(36, 48))
    assert parse_keys("36-47") == list(range(36, 48))
    assert parse_keys("C2 - E2") == [36, 37, 38, 39, 40]
    assert parse_keys("C-1-B-1") == list(range(12))           # 負のオクターブの範囲
    assert parse_keys("A0-C8") == list(range(21, 109))
    assert parse_keys(["C4", 64, "G4-A4", "C4"]) == [60, 64, 67, 68, 69]  # 重なりは1つに
    for bad in ("C3-B2", 128, -1, True, [], "C4-", 1.5, ["C4", None]):
        try:
            parse_keys(bad)
        except PrepTableError:
            continue
        raise AssertionError(f"エラーにならない: {bad!r}")


def test_presets_valid():
    for name, pr in PRESETS.items():
        q = pr.to_prep()
        assert 0 < q.pos < 1, name
        if pr.kind == "rubber":
            assert q.mass == 0 and q.K > 0, name
        else:
            assert q.mass > 0 and q.Kc > 0, name
            assert (q.gap > 0) == (pr.kind == "bolt"), name
    for k in ("rubber", "weight", "bolt", "screw_heavy"):
        assert k in PRESETS


def test_defaults_and_overrides():
    tab = parse_prep_table("""
        [[prep]]
        keys = "C4"
        object = "bolt"

        [[prep]]
        keys = ["C4", "D4"]
        object = "rubber"
        pos = 0.4
        K = 1e4
    """)
    b, r = tab.preps(60)
    assert b == PRESETS["bolt"].to_prep()                   # 全部省くとプリセットどおり
    assert r == Prep(pos=0.4, K=1e4, R=PRESETS["rubber"].params["R"])  # 書いたものだけ上書き
    assert tab.preps(62) == (r,) and tab.preps(61) == ()
    assert tab.mapping == {60: (b, r), 62: (r,)} and tab.n_objects == 3
    assert tab.notices == [] and tab.entries[60][0].strings is None


def test_user_presets():
    tab = parse_prep_table("""
        presets.loose = { base = "bolt", gap = 9e-5 }
        presets.looser = { base = "loose", pos = 0.3, mass = 4e-3 }   # 自分のプリセットを元にしてもよい
        prep = [ { keys = 50, object = "looser" } ]
    """)
    q, = tab.preps(50)
    assert q.gap == 9e-5 and q.mass == 4e-3 and q.pos == 0.3 and q.Kc == PRESETS["bolt"].params["Kc"]


def test_strings_field():
    tab = parse_prep_table('[[prep]]\nkeys = "C4"\nobject = "bolt"\nstrings = [3, 1]\n')
    assert tab.entries[60][0].strings == (1, 3) and tab.entries[60][0].prep.strings == (1, 3)
    assert tab.notices == []          # C4 は 3 本なので注意なし(弦ごとの指定は render_note が効かせる)
    # 弦の本数より大きい番号は注意(E2 は 2 本)。無視して読める
    t2 = parse_prep_table('[[prep]]\nkeys = "E2"\nobject = "bolt"\nstrings = [3]\n')
    assert len(t2.notices) == 1 and "E2" in t2.notices[0]
    from dataclasses import replace
    assert tab.preps(60) == (replace(PRESETS["bolt"].to_prep(), strings=(1, 3)),)
    assert parse_prep_table('[[prep]]\nkeys = "C4"\nobject = "bolt"\nstrings = "all"\n').notices == []


def test_errors():
    row = '[[prep]]\nkeys = "C4"\n'
    _raises(row + 'object = "blot"\n', "prep[1]", "'blot'", "'bolt' のことか")
    _raises(row + 'object = "rubber"\nmass = 1e-3\n', "ゴム", "mass", "weight, bolt")
    _raises(row + 'object = "weight"\ngap = 1e-5\n', "gap", "bolt")
    _raises(row + 'object = "bolt"\npos = 0\n', "pos = 0", "x/L")
    _raises(row + 'object = "bolt"\npos = 1.2\n', "pos = 1.2")
    _raises(row + 'object = "rubber"\nK = -5\n', "K = -5", "範囲外")
    _raises(row + 'object = "bolt"\nmass = 5\n', "mass = 5", "kg")
    _raises(row + 'object = "bolt"\ngap = "big"\n', "gap は数")
    _raises(row + 'object = "bolt"\nstrings = [4]\n', "strings")
    _raises(row + 'object = "bolt"\nposition = 0.2\n', "'position'", "'pos' のことか")
    _raises('[[prep]]\nkey = "C4"\nobject = "bolt"\n', "'key'", "'keys' のことか")
    _raises('[[prep]]\nobject = "bolt"\n', "keys")
    _raises(row, "object")
    _raises('[[prep]]\nkeys = "C3-B2"\nobject = "bolt"\n', "prep[1]", "下端")
    _raises('[[prep]]\nkeys = "H2"\nobject = "bolt"\n', "音名")
    _raises('[[prep]]\nkeys = "C4"\nobject = "bolt"\n[[prep]]\nkeys = 200\nobject = "bolt"\n', "prep[2]", "200")
    _raises('nmae = "x"\n', "'nmae'", "'name' のことか")
    _raises('prep = [ { keys = "C4", object = "bolt" ', "TOML として読めない")
    _raises('[presets.bolt]\nbase = "rubber"\n', "組み込み")
    _raises('[presets.x]\ngap = 1e-5\n', "base")
    _raises('[presets.x]\nbase = "rubber"\ngap = 1e-5\n', "gap")
    # TOML の落とし穴: 見出しのあとの prep = [...] はプリセットの中に入る → 直し方を書く
    _raises('[presets.x]\nbase = "bolt"\nprep = [ { keys = "C4", object = "x" } ]\n', "見出しより前")
    try:
        load_prep_table(HERE / "preps" / "no_such_table.toml")
    except PrepTableError as e:
        assert "見つからない" in str(e)
    else:
        raise AssertionError


def test_example_tables():
    cage = load_prep_table(PR / "cage_mid.toml")
    assert cage.name == "ケージ風(中音域)"
    assert min(cage.entries) == 48 and max(cage.entries) == 72
    assert len(cage.preps(53)) == 2                          # F3: ボルト + ゴム
    assert cage.preps(67)[0].mass == 6e-3                    # G4: 重さを上書き
    assert cage.preps(53)[0].gap == 6e-5                     # 表の中で作ったプリセット
    assert cage.preps(21) == () and cage.preps(100) == ()
    bass = load_prep_table(PR / "bass_weights.toml")
    assert sorted(bass.entries) == list(range(21, 48))
    assert all(q.mass > 0 and q.gap == 0 for qs in bass.mapping.values() for q in qs)  # 重りだけ
    assert len(bass.preps(36)) == 2 and len(bass.preps(37)) == 1
    tre = load_prep_table(PR / "muted_treble.toml")
    assert sorted(tre.entries) == list(range(72, 97)) and tre.notices == []
    for p in PR.glob("*.toml"):
        load_prep_table(p)


def test_preps_follow_keys_not_pitch():
    """音律を変えても、物体は鍵に付く(周波数ではない)。"""
    tab = load_prep_table(PR / "cage_mid.toml")
    with tempfile.TemporaryDirectory() as d:
        mid = Path(d) / "t.mid"
        _write_midi(mid, [(0, 1, 60, 80), (1, 1, 62, 80), (2, 1, 30, 80)])
        n12, _ = load_notes(mid, 0, None, preps=tab)
        n19, _ = load_notes(mid, 0, None, tuning=load_tuning(HERE / "scales" / "19edo.scl"), preps=tab)
        plain, _ = load_notes(mid, 0, None)
    for a, b, key in zip(n12, n19, (60, 62, 30)):
        assert a.preps == b.preps == tab.preps(key)
    assert abs(n12[1].f0 - n19[1].f0) > 1.0                  # D4 の周波数は違うが、同じ物体
    assert n12[2].preps == () and all(n.preps == () for n in plain)


def _run(*args):
    return subprocess.run([sys.executable, str(HERE / "render_midi.py"), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=HERE,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def test_render_midi_cli():
    with tempfile.TemporaryDirectory() as d:
        mid, wav, bad = Path(d) / "t.mid", Path(d) / "t.wav", Path(d) / "bad.toml"
        _write_midi(mid, [(0, 1, 53, 90), (0.5, 1, 60, 80), (1, 1, 64, 70)])  # F3(ボルト+ゴム)・C4・E4
        r = _run(mid, wav, "--prep", PR / "cage_mid.toml", "--scl", HERE / "scales" / "19edo.scl", "--tail", "0.5")
        assert r.returncode == 0, r.stderr
        assert "仕込み表: ケージ風" in r.stdout and "仕込んだ鍵の音 3 / 3 個" in r.stdout, r.stdout
        assert "3 notes" in r.stdout and wav.stat().st_size > 44_100
        bad.write_text('[[prep]]\nkeys = "C4"\nobject = "blot"\n', encoding="utf-8")
        r = _run(mid, wav, "--prep", bad)
        assert r.returncode == 2 and "'bolt' のことか" in r.stderr and "Traceback" not in r.stderr, r.stderr


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
