"""ソステヌートペダル(perform.render_performance(sostenuto=)、MIDI の CC66)の確認。

    python tests_sostenuto.py          # テストだけ
    python tests_sostenuto.py --wav    # テストのあと、例の wav を out/sostenuto/ に書き出す

既定(ソステヌートなし)で出力が変わらないことは、変更前のコミットの perform.py を git から取り出して
import し、同じ演奏を書き出して比べる。
"""
from __future__ import annotations

import importlib.util
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

import perform
from midi_io import read_midi
from params import FS
from perform import Note, _damper_time, _key_of, _sostenuto_holds, render_performance
from sympathetic import BLOCK, piano_keys

HERE = Path(__file__).resolve().parent
BASE_COMMIT = "9be5294"  # ソステヌートを入れる前のコミット


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def rms_db(y, t0, t1):
    s = y[int(t0 * FS):int(t1 * FS)]
    return 10 * np.log10(np.mean(s**2) + 1e-30)


# 低い C を押さえて踏み、離したあとで上の和音をスタッカートで弾く
LOW = [Note(0.0, hz(36), 3.0, 1.0)]                              # C2 を 0〜1.0 s 押さえる
CHORD = [Note(1.5, hz(m), 2.5, 0.15) for m in (60, 64, 67)]      # 踏んだあとのスタッカート
CHORD_EARLY = [Note(0.2, hz(m), 2.5, 0.6) for m in (60, 64, 67)]  # 踏む前から押さえている和音
SOS = [(0.5, 1.0), (4.0, 0.0)]                                   # 0.5 s で踏み、4.0 s で離す
KW = dict(length=5.5, normalize=False)


# ---- ダンパーの時刻(速い単体テスト) ----

def test_damper_time_holds():
    n = 10 * FS
    P = np.zeros(n)
    assert _damper_time(1.0, P, FS, n) == 1.0
    assert _damper_time(1.0, P, FS, n, [(int(0.5 * FS), int(3.0 * FS))]) == 3.0   # 離すまで降りない
    assert _damper_time(4.0, P, FS, n, [(int(0.5 * FS), int(3.0 * FS))]) == 4.0   # 保持が終わったあとはふつう
    assert _damper_time(1.0, P, FS, n, [(int(0.5 * FS), n)]) is None               # 最後まで離さない
    P[int(2.0 * FS):int(5.0 * FS)] = 1.0                                           # サスティンが 2〜5 s
    assert _damper_time(1.0, P, FS, n, [(int(0.5 * FS), int(3.0 * FS))]) == 5.0   # 両方上がってから降りる
    assert _damper_time(1.0, P, FS, n, [(0, int(1.5 * FS)), (int(1.5 * FS), int(6.0 * FS))]) == 6.0


def test_holds_catch_only_held_keys():
    _, f0s = piano_keys()
    n = 6 * FS
    S = np.zeros(n)
    S[int(0.5 * FS):int(4.0 * FS)] = 1.0
    notes = LOW + CHORD + [Note(0.1, hz(48), 2.0, 0.2)]   # C3 は踏む前に離している
    h = _sostenuto_holds(notes, S, FS, n, f0s)
    assert set(h) == {_key_of(hz(36), f0s)}, h
    assert h[_key_of(hz(36), f0s)] == [(int(0.5 * FS), int(4.0 * FS))]
    # 2回踏む: 2回目に押さえている鍵だけ2回目につかむ
    S[int(1.6 * FS):int(2.0 * FS)] = 1.0
    S[int(1.55 * FS):int(1.6 * FS)] = 0.0                 # 1.55 s で一度離して 1.6 s で踏み直す
    h = _sostenuto_holds(notes, S, FS, n, f0s)
    assert h[_key_of(hz(36), f0s)] == [(int(0.5 * FS), int(1.55 * FS))]
    for m in (60, 64, 67):
        assert h[_key_of(hz(m), f0s)] == [(int(1.6 * FS), int(4.0 * FS))]
    # 弦の並びにない微分音も、f0 を鍵としてつかめる
    q = Note(0.0, hz(60.5), 2.0, 1.0)
    h = _sostenuto_holds([q], S, FS, n, f0s)
    assert list(h) == [("f", round(hz(60.5), 6))]


# ---- 既定で出力が変わらない ----

def _load_base_perform():
    src = subprocess.run(["git", "show", f"{BASE_COMMIT}:perform.py"], cwd=HERE, capture_output=True)
    if src.returncode != 0:
        raise RuntimeError("git から変更前の perform.py を取り出せない: " + src.stderr.decode(errors="replace"))
    d = tempfile.mkdtemp()
    path = Path(d) / "perform_base.py"
    path.write_bytes(src.stdout)
    spec = importlib.util.spec_from_file_location("perform_base", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["perform_base"] = mod  # dataclass がモジュールを引くので先に登録する
    spec.loader.exec_module(mod)
    return mod


def test_default_unchanged():
    base = _load_base_perform()
    notes = [Note(0.0, hz(48), 2.5, 0.6), Note(0.3, hz(60), 2.0, 0.4), Note(0.8, hz(64), 3.0, 0.3),
             Note(1.2, hz(67), 1.5, 0.8), Note(1.2, hz(60.3), 2.0, 0.5)]
    pedal = [(0.0, 0.0), (0.5, 1.0), (1.4, 0.0), (1.5, 0.7)]
    soft = [(0.0, 0.0), (1.0, 1.0)]
    kw = dict(length=3.0, return_parts=True)
    # 響板 v4 は音ごとの速さで打鍵の衝撃・低音のローパスを変える(変更前の perform.py は速さを渡さない)ので、v3 で比べる
    import body
    old_board, body.BOARD = body.BOARD, "v3"
    try:
        y0, Fa0, Fs0 = base.render_performance([Note(**vars(x)) for x in notes], pedal, soft=soft, **kw)
        y1, Fa1, Fs1 = render_performance(notes, pedal, soft=soft, **kw)
        # 何も押さえていないときに踏む(ずっと上げたまま、を含む)なら、ソステヌートがあっても変わらない
        for sos in ([(0.0, 0.0)], [(2.5, 1.0)], [(0.1, 0.0), (0.25, 1.0), (0.28, 0.0)]):
            y2, Fa2, Fs2 = render_performance(notes, pedal, soft=soft, sostenuto=sos, **kw)
            assert np.array_equal(y0, y2) and np.array_equal(Fs0, Fs2), sos
    finally:
        body.BOARD = old_board
    assert np.array_equal(y0, y1) and np.array_equal(Fa0, Fa1) and np.array_equal(Fs0, Fs1)


# ---- 音の減り方 ----

def test_held_key_sustains():
    with_sos = render_performance(LOW, sostenuto=SOS, **KW)
    without = render_performance(LOW, **KW)
    # 鍵を離した(1.0 s)あとも鳴り続ける
    assert rms_db(with_sos, 2.0, 3.0) - rms_db(without, 2.0, 3.0) > 30
    assert rms_db(with_sos, 2.0, 3.0) - rms_db(with_sos, 0.2, 0.5) > -15
    # ペダルを離す(4.0 s)と止まる
    assert rms_db(with_sos, 4.6, 5.2) - rms_db(with_sos, 3.5, 4.0) < -25


def test_later_keys_damp():
    low = render_performance(LOW, sostenuto=SOS, **KW)
    # 踏んだあとに弾いたスタッカートの和音: 離せばすぐ止まる(ソステヌートなしと同じ減り方)
    late = render_performance(LOW + CHORD, sostenuto=SOS, **KW) - low
    late_ref = render_performance(LOW + CHORD, **KW) - render_performance(LOW, **KW)
    drop = rms_db(late, 2.8, 3.5) - rms_db(late, 1.5, 1.65)
    drop_ref = rms_db(late_ref, 2.8, 3.5) - rms_db(late_ref, 1.5, 1.65)
    assert drop < -50, drop
    assert abs(drop - drop_ref) < 3, (drop, drop_ref)
    # 対照: 踏む前から押さえていた和音はつかまれて伸びる
    early = render_performance(LOW + CHORD_EARLY, sostenuto=SOS, **KW) - low
    assert rms_db(early, 2.8, 3.5) - rms_db(late, 2.8, 3.5) > 30


def test_sympathetic_engage():
    """共鳴弦の側も、つかんだ鍵の弦はダンパーが上がったまま(engage = 0)。"""
    got = {}
    orig = perform.render_sympathetic

    def spy(F, bank, engage, gate, *a, **k):
        got["engage"] = engage.copy()
        return orig(F, bank, engage, gate, *a, **k)

    perform.render_sympathetic = spy
    try:
        render_performance(LOW + CHORD, sostenuto=SOS, length=5.0)
        e_sos = got["engage"]
        render_performance(LOW + CHORD, length=5.0)
        e_ref = got["engage"]
    finally:
        perform.render_sympathetic = orig
    _, f0s = piano_keys()
    g = _key_of(hz(36), f0s)[1]
    b = slice(int(1.2 * FS) // BLOCK, int(3.9 * FS) // BLOCK)
    assert np.all(e_sos[g, b] == 0.0) and np.all(e_ref[g, b] == 1.0)
    assert np.all(e_sos[g, int(4.1 * FS) // BLOCK:] == 1.0)             # 離したら降りる
    for m in (60, 64, 67):                                              # あとから弾いた鍵は保持しない
        gm = _key_of(hz(m), f0s)[1]
        assert np.array_equal(e_sos[gm], e_ref[gm])
    others = [i for i in range(len(f0s)) if i != g]
    assert np.array_equal(e_sos[others], e_ref[others])


# ---- MIDI の CC66 ----

def _vlq(x):
    buf = [x & 0x7F]
    x >>= 7
    while x:
        buf.insert(0, 0x80 | (x & 0x7F))
        x >>= 7
    return bytes(buf)


def _write_midi(path, events, div=480):
    """events = [(時刻 [拍], ステータス, データ1, データ2)]。テンポは既定の 120 BPM(1拍 = 0.5 s)。"""
    ev = sorted(((int(t * div), st, a, b) for t, st, a, b in events), key=lambda e: (e[0], e[1] == 0x90))
    trk, last = b"", 0
    for t, st, a, b in ev:
        trk += _vlq(t - last) + bytes([st, a, b])
        last = t
    trk += b"\x00\xff\x2f\x00"
    Path(path).write_bytes(b"MThd" + struct.pack(">IHHH", 6, 0, 1, div) + b"MTrk" + struct.pack(">I", len(trk)) + trk)


# C2 を 0〜2 拍、0.5 拍目で CC66 を踏み、6 拍目で離す。4 拍目にスタッカートの C4。CC67 も少し
MIDI_EVENTS = [(0, 0x90, 36, 90), (2, 0x80, 36, 0), (0.5, 0xB0, 66, 127), (6, 0xB0, 66, 0),
               (4, 0x90, 60, 80), (4.3, 0x80, 60, 0), (1, 0xB0, 67, 64), (3, 0xB0, 64, 127), (3.5, 0xB0, 64, 0)]


def test_read_cc66():
    with tempfile.TemporaryDirectory() as d:
        mid = Path(d) / "s.mid"
        _write_midi(mid, MIDI_EVENTS)
        r = read_midi(mid)
        assert len(r) == 2                                   # 既存の戻り値の形はそのまま
        notes, pedal = r
        assert [x[1] for x in notes] == [36, 60]
        assert pedal == [(0.0, 0.0), (1.5, 1.0), (1.75, 0.0)]
        notes2, pedal2, soft = read_midi(mid, with_soft=True)
        assert notes2 == notes and pedal2 == pedal and soft == [(0.0, 0.0), (0.5, 64 / 127)]
        notes3, pedal3, sos = read_midi(mid, with_sostenuto=True)
        # end を省くと最後のノートの終わり(2.15 s)まで。3.0 s で離すのはその外
        assert notes3 == notes and pedal3 == pedal and sos == [(0.0, 0.0), (0.25, 1.0)]
        assert read_midi(mid, end=4.0, with_sostenuto=True)[2] == [(0.0, 0.0), (0.25, 1.0), (3.0, 0.0)]
        _, _, soft4, sos4 = read_midi(mid, with_soft=True, with_sostenuto=True)
        assert soft4 == soft and sos4 == sos
        # 区間の頭の状態を引き継ぐ
        _, _, sos5 = read_midi(mid, start=1.0, end=3.5, with_sostenuto=True)
        assert sos5 == [(0.0, 1.0), (2.0, 0.0)]


def test_read_truncated_midi():
    """途中で切れた MIDI ファイル: 止まらなくならず、読めたところまで返す(トラックが 1 つも読めなければ ValueError)。
    以前はトラックの見出し(MTrk)をファイルの終わりより先まで探し続けて、無限ループになった。"""
    with tempfile.TemporaryDirectory() as d:
        mid = Path(d) / "s.mid"
        _write_midi(mid, MIDI_EVENTS)
        full = mid.read_bytes()
        ref = read_midi(mid, end=10.0, with_soft=True, with_sostenuto=True)
        cut = Path(d) / "cut.mid"
        # ヘッダーは 2 トラックと言っているのに 1 つしかない(後ろが切れた)→ 1 つ目のトラックは全部読める
        cut.write_bytes(full[:10] + struct.pack(">H", 2) + full[12:])
        assert read_midi(cut, end=10.0, with_soft=True, with_sostenuto=True) == ref
        # どこで切れても止まらない。音符は切れる前に鍵を離したものだけ(切れた後ろは捨てる)、ペダルも前から順に
        for n in range(len(full) - 1, 0, -1):
            cut.write_bytes(full[:n])
            try:
                notes, pedal, soft, sos = read_midi(cut, end=10.0, with_soft=True, with_sostenuto=True)
            except ValueError:
                assert n < 14 + 8, n   # ヘッダーと 1 つ目のトラックの見出しまで読めないときだけ
                continue
            assert set(notes) <= set(ref[0]), n
            for got, want in zip((pedal, soft, sos), ref[1:]):
                assert got == want[:len(got)], (n, got, want)
        # 見出しのあとにトラックがない
        cut.write_bytes(full[:14])
        try:
            read_midi(cut)
        except ValueError:
            pass
        else:
            raise AssertionError("トラックのないファイルが ValueError にならない")


def test_render_midi_cli():
    def run(mid, wav, *extra):
        r = subprocess.run([sys.executable, str(HERE / "render_midi.py"), str(mid), str(wav), "--tail", "1.5", *extra],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=HERE,
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        assert r.returncode == 0, r.stderr
        from scipy.io import wavfile
        return wavfile.read(wav)[1].astype(float)

    with tempfile.TemporaryDirectory() as d:
        mid = Path(d) / "s.mid"
        _write_midi(mid, MIDI_EVENTS)
        y = run(mid, Path(d) / "a.wav")
        y0 = run(mid, Path(d) / "b.wav", "--no-sostenuto")
        # C2 を離した 1.0 s のあと、C4 を弾く前の 1.2〜1.4 s(サスティンも上がっている)で比べる
        assert rms_db(y, 1.2, 1.4) - rms_db(y0, 1.2, 1.4) > 10  # 部屋の残響の尾があるので差は 18 dB ほど


# ---- 例の wav ----

def write_examples():
    from body import save_wav
    out = HERE / "out" / "sostenuto"
    out.mkdir(parents=True, exist_ok=True)

    # 1. 低音(C1 + C2 のオクターブ)を押さえて踏み、上でスタッカートの和音を弾く。最後にペダルを離す
    bass = [Note(0.0, hz(24), 3.5, 1.2), Note(0.0, hz(36), 3.0, 1.2)]
    stac = []
    for i, ch in enumerate([(60, 64, 67), (62, 65, 69), (64, 67, 71), (65, 69, 72),
                            (67, 71, 74), (65, 69, 72), (64, 67, 72), (60, 64, 67)]):
        t = 1.6 + 0.4 * i
        stac += [Note(t, hz(m), 2.2, 0.12) for m in ch]
    sos = [(0.6, 1.0), (6.0, 0.0)]
    for name, s in [("01_bass_hold_staccato", sos), ("01b_same_without_sostenuto", [])]:
        save_wav(out / f"{name}.wav", render_performance(bass + stac, sostenuto=s, length=8.0))
        print("wrote", out / f"{name}.wav")

    # 2. サスティンとの組み合わせ: 低い G を保持したまま、上の旋律はサスティンで踏みかえる
    #    (サスティンを上げるたびに旋律は切れるが、ソステヌートの G は鳴り続ける)
    bass = [Note(0.0, hz(31), 3.0, 1.0), Note(0.0, hz(43), 2.6, 1.0)]
    mel, pedal = [], [(0.0, 0.0)]
    for i, m in enumerate([71, 74, 79, 78, 76, 74, 72, 71, 69, 67]):
        t = 1.4 + 0.45 * i
        mel.append(Note(t, hz(m), 2.0, 0.3))
        if i % 2 == 0:
            pedal += [(t - 0.02, 0.0), (t + 0.08, 1.0)]
    pedal.append((6.2, 0.0))
    save_wav(out / "02_bass_hold_with_sustain.wav",
             render_performance(bass + mel, pedal, sostenuto=[(0.5, 1.0), (7.0, 0.0)], length=9.0))
    print("wrote", out / "02_bass_hold_with_sustain.wav")

    # 3. 和音を押さえて踏み、その倍音の上でスタッカートを弾く(押さえた和音の弦が共鳴して残る)
    held = [Note(0.0, hz(m), 2.6, 0.9) for m in (48, 55, 64)]
    stac = [Note(1.2 + 0.18 * i, hz(m), 2.4, 0.08) for i, m in enumerate([72, 79, 76, 84, 79, 88, 84, 91])]
    save_wav(out / "03_chord_hold_staccato.wav",
             render_performance(held + stac, sostenuto=[(0.4, 1.0), (5.0, 0.0)], length=7.0))
    print("wrote", out / "03_chord_hold_staccato.wav")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
    if "--wav" in sys.argv:
        write_examples()
