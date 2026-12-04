"""音色のつまみの候補を聴き比べる素材とページを書き出す。

    python tone_lab.py            # out/tone_lab/ に wav と index.html を書く(数分)
    python tone_lab.py --only sustain,detune   # 一部の候補だけ(既定の音はいつも書く)

- 固定の短い試し弾き 4 種(低音・中音・高音・強弱)を、候補のつまみごとに値を変えて書き出す。
  ほかのつまみは全部いまの既定値。既定の音(全部いまの値)も書き出す。
- 音量は値ごとに正規化しない(つまみで音量が変わるのも聴いて判断するため)。全部の wav に
  共通の固定ゲインをかける(全体のピークが −1 dBFS になる値。ページに書く)。
- 各候補の節には、数値の目安(analyze.py の帯域エネルギー・スペクトル重心・倍音の T60・二段減衰など)を添える。
- 試し弾きは順に回す(1つの演奏の中で、音ごとの弦の計算はもうスレッドで並列になっている)。
"""
from __future__ import annotations

import argparse
import html
import json
import math
import shutil
import time
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfiltfilt

import analyze
import body
import perform
import strings
from midi_io import velocity_to_speed
from params import FS, NoteParams
from perform import Note, render_performance

ROOT = Path(__file__).parent
OUT = ROOT / "out" / "tone_lab"
PEAK_DBFS = -1.0


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


# ----------------------------------------------------------------------------
# 試し弾き: 音は (時刻 [s], MIDI ノート, MIDI ベロシティ, 押さえる長さ [s])。強さはタッチの幅で速さにする
# ----------------------------------------------------------------------------
def _chords():
    prog = [[48, 60, 64, 67], [53, 60, 65, 69], [43, 59, 62, 65, 67], [48, 60, 64, 67, 72]]
    notes = []
    for i, ch in enumerate(prog):
        for j, m in enumerate(ch):
            notes.append((1.5 * i, m, 74 if j == len(ch) - 1 else 62, 1.4))
    return notes


def _melody():
    up = [72, 76, 79, 84, 88, 91, 96]
    down = [96, 95, 91, 88, 86, 84, 79, 76, 72]
    return ([(0.25 * i, m, 82, 0.1) for i, m in enumerate(up)]
            + [(2.0 + 0.35 * i, m, 70, 0.4) for i, m in enumerate(down)])


PIECES = [
    dict(key="bass", title="低音", desc="C1・C2・G2・C3 の分散和音(ペダルあり)— 深み・腰高さ", length=6.5,
         notes=[(0.0, 24, 84, 0.6), (0.6, 36, 80, 0.6), (1.2, 43, 76, 0.6), (1.8, 48, 76, 0.6)],
         pedal=[(0.0, 0.0), (0.05, 1.0), (5.0, 0.0)]),
    dict(key="mid", title="中音", desc="C4 まわりの和音進行 C–F–G7–C(ペダルを踏み替え)— 伸び・うなり・共鳴",
         length=7.5, notes=_chords(),
         pedal=[(0.0, 0.0), (0.1, 1.0), (1.5, 0.0), (1.6, 1.0), (3.0, 0.0), (3.1, 1.0), (4.5, 0.0), (4.6, 1.0),
                (6.2, 0.0)]),
    dict(key="high", title="高音", desc="C5〜C7 の旋律(上りはスタッカート、下りはレガート。ペダルなし)— キラッと感・ダンパー",
         length=6.5, notes=_melody(), pedal=[]),
    dict(key="dyn", title="強弱", desc="C4 を pp → ff で 5 回(ベロシティ 16・40・64・96・127)— タッチの幅",
         length=7.0, notes=[(1.3 * i, 60, v, 1.0) for i, v in enumerate([16, 40, 64, 96, 127])], pedal=[]),
]
DYN_VELS = [16, 40, 64, 96, 127]

TOUCH = {"narrow": (1.0, 4.0), "now": (0.6, 5.5), "wide": (0.4, 7.0)}


# ----------------------------------------------------------------------------
# 候補のつまみ。kind: tone(NoteParams に渡す)/ voicing / resonance / touch / audio(body.to_audio に渡す)
# ----------------------------------------------------------------------------
KNOBS = [
    dict(key="voicing", name="整音", ident="NoteParams(voicing=)", kind="voicing", values=[-1.5, -0.75, 0.0, 0.3],
         default=0.0,
         meaning="フェルトの硬さ(+1 で中高音 ×10、−1 で ×1/10)と高い倍音の伸び。調律師が針で刺したり硬化剤を塗ったりする操作。低音ほど控えめに効く。",
         expect="− で丸く柔らかく(打鍵の「コツ」が減る)、+ で明るく硬い。−1.5 はかなりこもるはず。"),
    dict(key="sustain", name="余韻の長さ", ident="NoteParams(sustain=)", kind="tone", param="sustain",
         values=[0.6, 1.0, 1.6], default=1.0,
         meaning="弦の内部損失を決める T60(基音 T60_low と高い倍音 T60_high)にかける倍率。",
         expect="大きいと音が長く伸び、和音やペダルの響きが厚くなる。小さいとアップライト寄りの乾いた音。",
         note="弾いた弦だけにかけ、ペダルで鳴る共鳴弦の余韻は既定のまま。低音の T60 は 4 秒の単音から測った目安(長いほど誤差が大きい)。"),
    dict(key="detune", name="ユニゾンのずれ", ident="NoteParams(detune=)", kind="tone", param="detune",
         values=[0.0, 1.0, 3.0], default=1.0,
         meaning="複弦(2〜3 本)のデチューン幅 d(中音で約 1 セント)にかける倍率。0 で全弦が完全にそろう。",
         expect="0 だとうなりが消え、二段減衰の「あと残り」も弱まって電子的に。3 だとうなりが速く、ホンキートンク寄り。"),
    dict(key="prompt", name="二段減衰", ident="NoteParams(prompt=)/ strings.PROMPT", kind="tone", param="prompt",
         values=[0.4, 0.6, 0.8], default=0.6,
         meaning="複弦が同位相で駒を押している初期の T60 = prompt × T60_low(駒の抵抗 R で決まる)。余韻(AFTER = 1.5 × T60_low)はそのまま。",
         expect="小さいと打鍵直後がすっと引いて、そのあと小さく長く残る(グランドらしい二段)。大きいと一様に長く鳴る。"),
    dict(key="strike", name="打弦位置", ident="NoteParams(strike=)", kind="tone", param="strike",
         values=[0.7, 1.0, 1.4], default=1.0,
         meaning="ハンマーが弦を打つ位置 x_hammer(弦長比、中低音で約 1/8)にかける倍率。",
         expect="0.7(端寄り)で高い倍音が増えて硬く鋭く。1.4(中央寄り)は抜ける倍音が入れ替わる(C4 なら第8倍音付近の谷が第6倍音付近へ)ので、明るさは単調には動かない。",
         note="C4 の単音の重心は 0.7 でも 1.4 でも既定より上がる(数値の目安を参照)。音程は打弦位置によらず合っている(下の表)。"),
    dict(key="inharm", name="弦の硬さ", ident="NoteParams(inharm=)", kind="tone", param="inharm",
         values=[0.5, 1.0, 3.0], default=1.0,
         meaning="インハーモニシティ B にかける倍率。f_n ≈ n f0 √(1 + B n²) で高い倍音ほど上にずれる。基音の音程は合わせ直す。",
         expect="3 で金属的・ベル的、和音が少し濁る。0.5 で倍音がそろって素直(少し電子的)。"),
    dict(key="hammer_mass", name="ハンマーの重さ", ident="NoteParams(hammer_mass=)", kind="tone", param="hammer_mass",
         values=[0.7, 1.0, 1.4], default=1.0,
         meaning="ハンマーの質量 M_H(弦1本あたり)にかける倍率。同じ速さで打つ。",
         expect="重いと接触が長く、音量が上がって芯が太い(高い倍音は相対的に丸く)。軽いと細く軽い音。"),
    dict(key="release", name="ダンパーの速さ", ident="NoteParams(T60_release=)", kind="tone", param="T60_release",
         values=[0.12, 0.25, 0.6], default=0.25,
         meaning="鍵を離して(ペダルも上がって)ダンパーが降りたあとの T60 [s]。",
         expect="短いとスタッカートがぴたっと止まる。長いと離したあとに余韻が尾を引く(ダンパーが甘いピアノ)。"),
    dict(key="touch", name="タッチの幅", ident="midi_io.velocity_to_speed(lo=, hi=)", kind="touch",
         values=["narrow", "now", "wide"], default="now",
         labels={"narrow": "狭い 1.0〜4.0", "now": "今 0.6〜5.5", "wide": "広い 0.4〜7.0"},
         meaning="MIDI ベロシティ 0 と 127 のときのハンマーの速さ [m/s](あいだは対数でつなぐ)。",
         expect="広いと pp がより小さく柔らかく、ff がより大きく硬い。狭いと強弱の差が小さく、どれも mf 寄り。"),
    dict(key="warmth_db", name="低音のふくらみ", ident="to_audio(warmth_db=)", kind="audio", param="warmth_db",
         values=[0.0, 3.0, 6.0], default=3.0,
         meaning="響板の特性で 100〜300 Hz(中心 160 Hz)を持ち上げる量 [dB]。",
         expect="大きいと低音・中低音に厚み(大きいと少しもこもこ)。0 で締まった、腰高寄りの音。"),
    dict(key="brightness", name="響板の明るさ", ident="to_audio(brightness=)", kind="audio", param="brightness",
         values=[-3.0, 0.0, 3.0], default=0.0,
         meaning="響板の特性に 1 kHz より上の傾き [dB/oct] を足す(−3〜+4 オクターブの範囲)。",
         expect="+ で高域がキラッと、− で暗く落ち着いた音。整音と違い、打鍵の硬さ(時間の形)は変わらない。",
         note="響板の応答はエネルギーで正規化しているので、− にすると駒の力が集まっている低い帯域の利得が上がり、音量がかなり上がる(セルのピークを参照。いまの to_audio の作りのまま)。"),
    dict(key="wet", name="残響の量", ident="to_audio(wet=)", kind="audio", param="wet",
         values=[0.1, 0.3, 0.6], default=0.3,
         meaning="部屋の残響と響板の直接音のエネルギー比(振幅)。",
         expect="大きいとホール寄り、小さいと近くで聴く音(ペダルの濁りも直接聞こえる)。"),
    dict(key="room_size", name="部屋の大きさ", ident="to_audio(room_size=)", kind="audio", param="room_size",
         values=[0.6, 1.0, 1.6], default=1.0,
         meaning="部屋の残響時間(1 = RT60 約 1.3 s)と初期反射の遅れにかける倍率。",
         expect="大きいと響きが長く遠く、小さいと狭い部屋の短い響き。"),
    dict(key="resonance", name="共鳴弦", ident="render_performance(resonance=)", kind="resonance",
         values=[0.0, 1.0, 2.0], default=1.0,
         meaning="ペダルを踏んだときに弾いていない弦が駒を通じて鳴る強さ(物理どおり = 1、0 で共鳴なし)。",
         expect="ペダルを踏んだ低音・中音で、余韻のふわっとした広がりが変わる。高音(ペダルなし)ではほぼ変わらない。"),
]


def vkey(knob, v):
    """フォルダ名にする値の文字列。"""
    return v if isinstance(v, str) else f"{v:g}"


def label(knob, v):
    if "labels" in knob:
        return knob["labels"][v]
    return f"{v:g}"


def setting_for(knob, v):
    """候補 knob を値 v にした設定(ほかは既定)。"""
    s = dict(tone={}, voicing=0.0, resonance=1.0, audio={}, touch=TOUCH["now"])
    k = knob["kind"]
    if k == "tone":
        s["tone"] = {knob["param"]: v}
    elif k == "voicing":
        s["voicing"] = v
    elif k == "resonance":
        s["resonance"] = v
    elif k == "touch":
        s["touch"] = TOUCH[v]
    elif k == "audio":
        s["audio"] = {knob["param"]: v}
    return s


# ----------------------------------------------------------------------------
# 書き出し
# ----------------------------------------------------------------------------
_PARTS: dict = {}


def render_piece(piece, s):
    """試し弾き piece を設定 s で書き出す(正規化しない)。響板・部屋だけのつまみは弦・共鳴弦の段を使い回す。"""
    lo, hi = s["touch"]
    key = (piece["key"], json.dumps(s["tone"], sort_keys=True), s["voicing"], s["resonance"], lo, hi)
    if key not in _PARTS:
        notes = [Note(t, hz(m), velocity_to_speed(v, lo, hi), d) for t, m, v, d in piece["notes"]]
        _, Fa, Fs = render_performance(notes, piece["pedal"], length=piece["length"], voicing=s["voicing"],
                                       resonance=s["resonance"], tone=s["tone"] or None, normalize=False,
                                       return_parts=True)
        _PARTS[key] = (Fa, Fs)
    Fa, Fs = _PARTS[key]
    y = perform.body_part(Fa, Fs, FS, **s["audio"])
    if not np.all(np.isfinite(y)):
        raise FloatingPointError(f"{piece['key']} {s}: 発散した")
    return y.astype(np.float32), Fa, Fs


def piece_stats(y):
    """試し弾き全体の数値: ピーク [dBFS](共通ゲインのあと)、スペクトル重心 [Hz]、analyze.EDGES の帯域 [dB、全体比]。"""
    x = y.mean(axis=1).astype(np.float64)
    P = np.abs(np.fft.rfft(x)) ** 2
    fr = np.fft.rfftfreq(len(x), 1 / FS)
    cen = float((P * fr).sum() / P.sum())
    e = np.array([P[(fr >= a) & (fr < b)].sum() for a, b in zip(analyze.EDGES[:-1], analyze.EDGES[1:])])
    bands = 10 * np.log10(e / P.sum() + 1e-30)
    return dict(peak=float(np.max(np.abs(y))), centroid=cen, bands=[round(float(b), 1) for b in bands])


def env_db(x, hop=0.01):
    n = int(hop * FS)
    m = len(x) // n
    return 20 * np.log10(np.sqrt(np.mean(x[: m * n].reshape(m, n) ** 2, axis=1)) + 1e-30)


def cents_err(x, f0):
    c = 1200 * math.log2(_peak_hz(x, f0) / f0)
    return 0.0 if abs(c) < 0.005 else c  # 表示で -0.00 にならないように


def _peak_hz(x, f0):
    seg = x[int(0.1 * FS):int(1.1 * FS)]
    seg = seg * np.hanning(len(seg))
    X = np.abs(np.fft.rfft(seg, 16 * FS))
    fr = np.fft.rfftfreq(16 * FS, 1 / FS)
    m = (fr > f0 * 0.97) & (fr < f0 * 1.03)
    return float(fr[m][np.argmax(X[m])])


# ----------------------------------------------------------------------------
# 候補ごとの数値の目安(単音で測る)
# ----------------------------------------------------------------------------
C2, C4, C7 = hz(36), hz(60), hz(96)


def _note(f0, vel=2.5, dur=4.0, hold=None, voicing=0.0, **tone):
    p = NoteParams(f0, voicing=voicing, **tone)
    return strings.render_note(f0, vel, dur, hold=hold, params=p, return_info=True)


def _cen(x, f0):
    return analyze.band_db(np.asarray(body.to_audio(x, f0=f0)))[1]


def _contact_ms(hf):
    on = np.nonzero(hf > 0)[0]
    return float(on.max() / FS * 1e3) if len(on) else float("nan")


def metric(knob, v, cells):
    """[(項目, 値の文字列), ...]。cells = {試し弾き: (y, stats, Fa, Fs)}。"""
    k, s = knob["key"], setting_for(knob, v)
    tone = s["tone"]
    if k == "sustain":
        r = []
        for name, f0 in (("C2", C2), ("C4", C4)):
            x, p, *_ = _note(f0, **tone)
            t = analyze.partial_t60(x, f0, p.B, n_partials=8)
            r.append((f"{name} 基音 / 第8倍音の T60", f"{_f(t[0])} / {_f(t[-1])} s"))
        return r
    if k in ("detune", "prompt"):
        x, p, *_ = _note(C4, **tone)
        sos = butter(2, [C4 * 0.97, C4 * 1.03], "bandpass", fs=FS, output="sos")
        e = env_db(sosfiltfilt(sos, x))
        drop = e[100] - e[10]
        r = [("C4 基音: 最初の 1 秒で", f"{drop:+.1f} dB"),
             ("C4 二段減衰(後半の傾き / 前半の傾き。1 未満で二段)", _f(analyze.two_stage(x, C4, p.B)))]
        if k == "detune":
            r.insert(0, ("C4 の弦のずれ", ", ".join(f"{c:+.2f}" for c in strings.unison_layout(C4, 3, v)) + " セント"))
        return r
    if k == "strike":
        r = []
        for name, f0 in (("C2", C2), ("C4", C4), ("C7", C7)):
            x, p, *_ = _note(f0, dur=1.5, **tone)
            r.append((f"{name} 重心(0.02〜0.5 s)", f"{_cen(x, f0):.0f} Hz"))
        x, *_ = _note(C4, dur=1.5, detune=0.0, **tone)
        r.append(("C4 音程(ユニゾンをそろえて測る)", f"{cents_err(x, C4):+.2f} セント"))
        return r
    if k == "inharm":
        r = []
        for name, f0 in (("C2", C2), ("C4", C4)):
            B = NoteParams(f0, **tone).B
            r.append((f"{name} B / 第10倍音のずれ", f"{B:.2e} / {1200 * math.log2(math.sqrt(1 + 100 * B)):+.0f} セント"))
        for name, f0 in (("C4", C4), ("C7", C7)):
            x, *_ = _note(f0, dur=1.5, detune=0.0, **tone)
            r.append((f"{name} 基音の音程(ユニゾンをそろえて測る)", f"{cents_err(x, f0):+.2f} セント"))
        x, *_ = _note(C4, dur=1.5, **tone)
        r.append(("C4 重心", f"{_cen(x, C4):.0f} Hz"))
        return r
    if k in ("hammer_mass", "voicing"):
        r = []
        for name, f0 in (("C2", C2), ("C4", C4), ("C7", C7)):
            x, p, sc, hf = _note(f0, dur=1.5, voicing=s["voicing"], **tone)[:4]
            r.append((f"{name} 接触 / 重心", f"{_contact_ms(hf):.2f} ms / {_cen(x, f0):.0f} Hz"))
        return r
    if k == "release":
        x, *_ = _note(C4, dur=1.6, hold=0.5, **tone)
        e = env_db(x)
        t = np.arange(len(e)) * 0.01
        m = (t > 0.55) & (t < 1.5) & (e > e[(t > 0.4) & (t < 0.5)].max() - 60)
        sl = np.polyfit(t[m], e[m], 1)[0]
        return [("C4 離したあとの T60(測定)", f"{-60 / sl:.2f} s")]
    if k == "touch":
        lo, hi = s["touch"]
        y = cells["dyn"][0].mean(axis=1)
        pk = [20 * np.log10(np.max(np.abs(y[int(1.3 * i * FS):int((1.3 * i + 1.2) * FS)])) + 1e-30) for i in range(5)]
        cs = []
        for vel in (16, 127):
            x, *_ = _note(C4, velocity_to_speed(vel, lo, hi), dur=1.0)
            cs.append(_cen(x, C4))
        return [("速さ(ベロシティ 16 / 127)", f"{velocity_to_speed(16, lo, hi):.2f} / {velocity_to_speed(127, lo, hi):.2f} m/s"),
                ("強弱の試し弾きのピーク差(ff − pp)", f"{pk[-1] - pk[0]:.1f} dB"),
                ("C4 重心(pp / ff)", f"{cs[0]:.0f} / {cs[1]:.0f} Hz")]
    if k == "warmth_db":
        b = cells["bass"][1]["bands"]
        return [("低音の試し弾き 100〜250 Hz / 30〜100 Hz の割合", f"{b[1]:.1f} / {b[0]:.1f} dB"),
                ("低音の試し弾きの重心", f"{cells['bass'][1]['centroid']:.0f} Hz")]
    if k == "brightness":
        b = cells["mid"][1]["bands"]
        return [("中音の試し弾きの重心", f"{cells['mid'][1]['centroid']:.0f} Hz"),
                ("中音の試し弾き 4〜8 kHz の割合", f"{b[6]:.1f} dB")]
    if k in ("wet", "room_size"):
        y = cells["mid"][0].mean(axis=1)
        e = env_db(y, 0.05)
        last = e[-int(1.0 / 0.05):].mean()
        return [("中音の試し弾き: 最後の 1 秒の平均(ピーク比)", f"{last - e.max():.1f} dB")]
    if k == "resonance":
        Fa, Fs = cells["mid"][2], cells["mid"][3]
        Fb, Fsb = cells["bass"][2], cells["bass"][3]
        def rat(a, b):
            if not np.any(b):
                return "なし"
            return f"{20 * np.log10(np.sqrt(np.mean(b**2)) / np.sqrt(np.mean(a**2))):.1f} dB"
        return [("共鳴弦の力 / 弾いた弦の力(中音)", rat(Fa, Fs)), ("同(低音)", rat(Fb, Fsb))]
    return []


def _f(v):
    return "—" if v is None else f"{v:.2f}"


# ----------------------------------------------------------------------------
# ページ
# ----------------------------------------------------------------------------
CSS = """
:root{--bg:#121417;--panel:#1b1f24;--line:#2c323a;--fg:#e6e8eb;--dim:#9aa3ad;--acc:#e8b04a;--acc2:#6cb6ff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font-family:system-ui,"Hiragino Sans","Yu Gothic UI","Meiryo",sans-serif;line-height:1.6}
main{max-width:1180px;margin:0 auto;padding:24px 16px 80px}
h1{font-size:1.5rem;margin:.2rem 0 .4rem}
h2{font-size:1.15rem;margin:0 0 .2rem}
h2 code{font-size:.85rem;color:var(--dim);font-weight:normal;margin-left:.5rem}
p{margin:.3rem 0}
.dim{color:var(--dim)}
section{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px;margin:18px 0}
nav{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0}
nav a{color:var(--acc2);text-decoration:none;border:1px solid var(--line);border-radius:999px;padding:2px 10px;font-size:.85rem}
.wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%}
th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
thead th{color:var(--dim);font-weight:600;font-size:.9rem}
th.def,td.def{background:rgba(232,176,74,.08)}
.star{color:var(--acc);font-size:.8rem;margin-left:4px}
audio{width:100%;max-width:260px;height:34px;display:block}
.num{font-size:.75rem;color:var(--dim);font-variant-numeric:tabular-nums}
.metric td,.metric th{font-size:.85rem;font-variant-numeric:tabular-nums}
table.knob{table-layout:fixed;min-width:640px}
table.knob th:first-child{width:200px}
tr.sub th{color:var(--acc2);font-size:.8rem;font-weight:600;padding-top:12px;background:none}
.expect{border-left:3px solid var(--acc);padding-left:8px}
"""


def build_html(results, gain_db, elapsed, notes_txt):
    pieces = {p["key"]: p for p in PIECES}
    nav = "".join(f'<a href="#{k["key"]}">{html.escape(k["name"])}</a>' for k in KNOBS if k["key"] in results)

    def cell(path, st):
        return (f'<audio controls preload="none" src="{path}"></audio>'
                f'<div class="num">ピーク {20 * math.log10(st["peak"] + 1e-30):.1f} dBFS ・ 重心 {st["centroid"]:.0f} Hz</div>')

    d = results["_default"]
    rows = "".join(f'<tr><th>{html.escape(p["title"])}<div class="num">{html.escape(p["desc"])}</div></th>'
                   f'<td>{cell(d[p["key"]]["path"], d[p["key"]]["stats"])}</td></tr>' for p in PIECES)
    out = [f"""<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>physpiano 音色の聴き比べ</title><style>{CSS}</style><main>
<h1>physpiano 音色のつまみの聴き比べ</h1>
<p class="dim">候補のつまみを1つずつ動かした音です(ほかは全部いまの既定値)。<span class="star">★</span> が既定の値。
音量は値ごとにそろえていません(つまみで音量が変わるのも含めて聴けるように)。全部の wav に同じ固定ゲイン {gain_db:+.1f} dB
(全体のいちばん大きいピークが {PEAK_DBFS:.0f} dBFS になる値)をかけています。各セルの数値は試し弾き全体のピークとスペクトル重心。</p>
<p class="dim">書き出し {elapsed:.0f} 秒。{html.escape(notes_txt)}</p>
<nav>{nav}</nav>
<section id="default"><h2>既定の音(全部いまの値)</h2><div class="wrap"><table>{rows}</table></div></section>"""]

    for k in KNOBS:
        if k["key"] not in results:
            continue
        r = results[k["key"]]
        heads = "".join(f'<th class="{"def" if v == k["default"] else ""}">{html.escape(label(k, v))}'
                        f'{"<span class=star>★既定</span>" if v == k["default"] else ""}</th>' for v in k["values"])
        mrows = []
        names = [n for n, _ in r["metric"][k["values"][0]]]
        for i, n in enumerate(names):
            tds = "".join(f'<td class="{"def" if v == k["default"] else ""}">{html.escape(r["metric"][v][i][1])}</td>'
                          for v in k["values"])
            mrows.append(f"<tr><th>{html.escape(n)}</th>{tds}</tr>")
        prow = []
        for p in PIECES:
            tds = "".join(f'<td class="{"def" if v == k["default"] else ""}">'
                          f'{cell(r["cells"][v][p["key"]]["path"], r["cells"][v][p["key"]]["stats"])}</td>'
                          for v in k["values"])
            prow.append(f'<tr><th>{html.escape(p["title"])}</th>{tds}</tr>')
        note = f'<p class="dim">注: {html.escape(k["note"])}</p>' if k.get("note") else ""
        out.append(f"""<section id="{k['key']}"><h2>{html.escape(k['name'])}<code>{html.escape(k['ident'])}</code></h2>
<p>{html.escape(k['meaning'])}</p><p class="expect">{html.escape(k['expect'])}</p>{note}
<div class="wrap"><table class="knob"><thead><tr><th></th>{heads}</tr></thead>
<tbody class="metric"><tr class="sub"><th colspan="{len(k['values']) + 1}">数値の目安</th></tr>{''.join(mrows)}</tbody>
<tbody><tr class="sub"><th colspan="{len(k['values']) + 1}">試し弾き</th></tr>{''.join(prow)}</tbody></table></div></section>""")
    out.append("</main></html>")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None, help="候補のキーをカンマ区切り(例: sustain,detune)")
    a = ap.parse_args()
    knobs = [k for k in KNOBS if a.only is None or k["key"] in a.only.split(",")]
    t0 = time.time()
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    base = setting_for(dict(kind="none"), None)
    raw = {}       # path → 音(正規化しない)
    results = {"_default": {}}
    dcells = {}
    for p in PIECES:
        y, Fa, Fs = render_piece(p, base)
        path = f"default/{p['key']}.wav"
        raw[path] = y
        dcells[p["key"]] = (y, None, Fa, Fs)
        results["_default"][p["key"]] = dict(path=path)
    default_keys = set(_PARTS)
    print(f"既定の音 {time.time() - t0:.0f} s")
    for k in knobs:
        r = dict(cells={}, metric={})
        for v in k["values"]:
            r["cells"][v] = {}
            cells = {}
            for p in PIECES:
                if v == k["default"]:
                    path = f"default/{p['key']}.wav"
                    y, _, Fa, Fs = dcells[p["key"]]
                else:
                    y, Fa, Fs = render_piece(p, setting_for(k, v))
                    path = f"{k['key']}/{vkey(k, v)}/{p['key']}.wav"
                    raw[path] = y
                r["cells"][v][p["key"]] = dict(path=path)
                cells[p["key"]] = (y, piece_stats(y), Fa, Fs)
            r["metric"][v] = metric(k, v, cells)
            print(f"  {k['key']} = {label(k, v)}: " + " / ".join(f"{n} {s}" for n, s in r["metric"][v]))
        results[k["key"]] = r
        for key in [q for q in _PARTS if q not in default_keys]:  # 弦の段は既定の分だけ残す(メモリ)
            del _PARTS[key]
        print(f"{k['key']} {time.time() - t0:.0f} s")

    # 共通の固定ゲイン(全体のピークが PEAK_DBFS)
    top = max(float(np.max(np.abs(y))) for y in raw.values())
    gain = 10 ** (PEAK_DBFS / 20) / top
    stats = {}
    for path, y in raw.items():
        z = y * gain
        stats[path] = piece_stats(z)
        n_f = int(0.05 * FS)  # 末尾のぶつ切れを避ける 50 ms のフェード
        z[-n_f:] *= np.linspace(1, 0, n_f)[:, None]
        f = OUT / path
        f.parent.mkdir(parents=True, exist_ok=True)
        wavfile.write(f, FS, np.round(np.clip(z, -1, 1) * 32767).astype(np.int16))
    for key, r in results.items():
        cells = [r] if key == "_default" else list(r["cells"].values())
        for c in cells:
            for pk, e in c.items():
                e["stats"] = stats[e["path"]]
    elapsed = time.time() - t0
    notes_txt = ("音色のつまみ(余韻・ずれ・二段減衰・打弦位置・弦の硬さ・ハンマー・ダンパー)は弾いた弦だけにかけ、"
                 "共鳴弦(ペダルで鳴る弾いていない弦)は既定のまま。響板・部屋のつまみは同じ弦の音を通し直している。")
    (OUT / "index.html").write_text(build_html(results, 20 * math.log10(gain), elapsed, notes_txt), encoding="utf-8")
    summary = {k: {label(next(kk for kk in KNOBS if kk["key"] == k), v): m for v, m in r["metric"].items()}
               for k, r in results.items() if k != "_default"}
    (OUT / "metrics.json").write_text(json.dumps(dict(gain_db=20 * math.log10(gain), metrics=summary,
                                                      stats=stats), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {OUT / 'index.html'}({len(raw)} 個の wav、共通ゲイン {20 * math.log10(gain):+.1f} dB、{elapsed:.0f} s)")


if __name__ == "__main__":
    main()
