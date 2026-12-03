"""短い曲で聴き比べる(2026-12-04)。単音では違いが分かりにくくなってきたので、クラシックの有名曲の冒頭と、ポップスの
バッキングの型を、候補ごとに鳴らして並べる。

    python song_lab.py                                   # out/tone_lab/songs/ に wav と index.html(VARIANTS)
    python song_lab.py --variants 版6= 版5=tone:5,strings.NONLINEAR:physical,body.BOARD:v4   # 書き方は modal_lab.py と同じ
    python song_lab.py --midi                            # out/ref_midi/songs.mid(参考の音源で鳴らしてもらう MIDI)

曲(作曲は著作権の切れたもの、ポップスはよくある進行に自分で付けた型):
- nocturne・rach・pathetique・raindrop: プロの演奏の MIDI(MAESTRO v3。refs/maestro/ に置く。MAESTRO の表を見る)の冒頭
- elise  : ベートーヴェン「エリーゼのために」の冒頭(A の部分を 1 回。3/8、ペダルは小節ごと)。打ち込み。既定のページには出さない
- bach   : バッハ「平均律 第 1 巻 前奏曲 ハ長調 BWV 846」の 1〜4 小節(ペダルなし。低い 2 音は書かれた長さで押さえる)。打ち込み。
           既定のページには出さない(MAESTRO の「BWV 846」は実は第 2 巻の BWV 870 だった)
- ballad : バラードの伴奏(F–G–Em–Am–F–G–C。左手は 8 分の分散、右手は 2 分の和音、ペダルは小節ごと)
- eight  : 8 ビートの伴奏(C–G–Am–F–C。右手は 8 分の刻み、左手はオクターブ、ペダルなし)
refs/<名前>/songs.wav(--midi の songs.mid を参考の音源で書き出したもの)があれば、その列も足す(例 refs/ravel/songs.wav)。
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from scipy.io import wavfile

import modal_lab
import ref_midi
import ruler

ROOT = Path(__file__).parent
OUT = ROOT / "out" / "tone_lab" / "songs"
FS = 48000
TAIL = 2.5           # 最後の音のあとに残す秒数
VARIANTS = ["版6="]
LABEL = {"elise": "エリーゼのために(冒頭)", "bach": "平均律 前奏曲 ハ長調(1〜4 小節)",
         "ballad": "バラードの伴奏(F–G–Em–Am–F–G–C)", "eight": "8 ビートの伴奏(C–G–Am–F–C)"}

N = {f"{n}{o}": 12 * (o + 1) + i for o in range(0, 9)
     for i, n in enumerate(["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"])}


def _k(names):
    return [N[s] for s in names.split()]


def elise():
    """3/8 を 16 分で数える(1 拍 = 8 分音符)。弱起の 2 音のあと 1 小節目"""
    notes, ped = [], []
    s16 = lambda i: 0.5 * i     # 16 分 i 個 → 拍  # noqa: E731
    rh, lh = 62, 46
    bar = lambda b: 2 + 6 * (b - 1)   # b 小節目の頭(16 分の番号)  # noqa: E731

    def run(i0, ks, v=rh):
        for j, k in enumerate(ks):
            notes.append((s16(i0 + j), k, v - (4 if j % 2 else 0), 0.5))

    def arp(b, top, lows, ups, hold=1.0):
        i0 = bar(b)
        notes.append((s16(i0), top, rh + 2, hold))
        for j, k in enumerate(lows):
            notes.append((s16(i0 + j), k, lh, 0.5))
        for j, k in enumerate(ups):
            notes.append((s16(i0 + 3 + j), k, rh - 4, 0.5))
        ped.append((s16(i0) + 0.05, 1.0))
        ped.append((s16(i0 + 6) - 0.05, 0.0))

    run(0, _k("E5 D#5"))
    run(bar(1), _k("E5 D#5 E5 B4 D5 C5"))
    arp(2, N["A4"], _k("A2 E3 A3"), _k("C4 E4 A4"))
    arp(3, N["B4"], _k("E2 E3 G#3"), _k("E4 G#4 B4"))
    arp(4, N["C5"], _k("A2 E3 A3"), _k("E4 E5 D#5"))
    run(bar(5), _k("E5 D#5 E5 B4 D5 C5"))
    arp(6, N["A4"], _k("A2 E3 A3"), _k("C4 E4 A4"))
    arp(7, N["B4"], _k("E2 E3 G#3"), _k("E4 C5 B4"))
    i0 = bar(8)                       # 終わり: A4 と左手を伸ばす
    notes.append((s16(i0), N["A4"], rh, 4.0))
    for j, k in enumerate(_k("A2 E3 A3")):
        notes.append((s16(i0 + j), k, lh, 4.0 - s16(j)))
    ped.append((s16(i0) + 0.05, 1.0))
    ped.append((s16(i0) + 4.5, 0.0))
    return dict(bpm=168, num=3, den=8, notes=notes, pedal=ped)


def bach():
    """4/4、1 拍 = 4 分音符。各小節は前半・後半で同じ形: 低い音(2 分)、次の音(付点 8 分 + 4 分)、上の 3 音 × 2(16 分)"""
    notes = []
    bars = ["C4 E4 G4 C5 E5", "C4 D4 A4 D5 F5", "B3 D4 G4 D5 F5", "C4 E4 G4 C5 E5"]
    for b, chord in enumerate(bars):
        lo, mid, *up = _k(chord)
        last = b == len(bars) - 1
        for h in range(2):
            t0 = 4.0 * b + 2.0 * h
            end = 2.0 if not (last and h == 1) else 4.0
            notes.append((t0, lo, 52, end))
            notes.append((t0 + 0.25, mid, 48, end - 0.25))
            for j, k in enumerate(up * 2):
                v = 56 if j % 3 == 0 else 52
                hold = 0.25 if not (last and h == 1 and j >= 3) else 3.5 - 0.25 * j
                notes.append((t0 + 0.5 + 0.25 * j, k, v, max(0.25, hold)))
    return dict(bpm=72, num=4, den=4, notes=notes, pedal=[])


def _third(root, minor):
    return root + 12 + (3 if minor else 4)


def ballad():
    """4/4、1 拍 = 4 分音符。左手は 8 分で 根音 – 5 度 – 根音(上) – 10 度 – 5 度(上) – 10 度 – 根音(上) – 5 度、
    右手は 2 分の和音。ペダルは小節ごと"""
    notes, ped = [], []
    prog = [("F4 A4 C5", "F2", 0), ("G4 B4 D5", "G2", 0), ("E4 G4 B4", "E2", 1), ("A4 C5 E5", "A2", 1),
            ("F4 A4 C5", "F2", 0), ("G4 B4 D5", "G2", 0)]
    for b, (rh, root, minor) in enumerate(prog):
        r = N[root]
        t = _third(r, minor)
        t0 = 4.0 * b
        ped += [(t0 + 0.08, 1.0), (t0 + 3.95, 0.0)]
        for j, k in enumerate([r, r + 7, r + 12, t, r + 19, t, r + 12, r + 7]):
            notes.append((t0 + 0.5 * j, k, 50 if j == 0 else 42, 0.5))
        for h in range(2):
            notes += [(t0 + 2.0 * h, k, 54 if h == 0 else 48, 2.0) for k in _k(rh)]
    t0 = 4.0 * len(prog)                # 終わり: C を全音符で伸ばす
    notes += [(t0, k, 54, 4.0) for k in _k("E4 G4 C5")] + [(t0, N["C2"], 50, 4.0), (t0, N["C3"], 46, 4.0)]
    ped += [(t0 + 0.08, 1.0), (t0 + 5.0, 0.0)]
    return dict(bpm=78, num=4, den=4, notes=notes, pedal=ped)


def eight():
    """4/4、1 拍 = 4 分音符。右手は 8 分の刻み(表 64・裏 52、短め)、左手はオクターブで 1・2 拍裏・3・4 拍裏。ペダルなし"""
    notes = []
    prog = [("E4 G4 C5", "C2"), ("D4 G4 B4", "G1"), ("E4 A4 C5", "A1"), ("F4 A4 C5", "F1")]
    for b, (rh, root) in enumerate(prog):
        r = N[root]
        t0 = 4.0 * b
        for j in range(8):
            notes += [(t0 + 0.5 * j, k, 64 if j % 2 == 0 else 52, 0.3) for k in _k(rh)]
        for a, d in ((0.0, 1.4), (1.5, 0.45), (2.0, 1.4), (3.5, 0.45)):
            notes += [(t0 + a, r, 60, d), (t0 + a, r + 12, 56, d)]
    t0 = 4.0 * len(prog)                # 終わり: C を伸ばす(ペダルあり)
    notes += [(t0, k, 66, 3.0) for k in _k("E4 G4 C5")] + [(t0, N["C2"], 62, 3.0), (t0, N["C3"], 58, 3.0)]
    return dict(bpm=112, num=4, den=4, notes=notes, pedal=[(t0 + 0.05, 1.0), (t0 + 4.0, 0.0)])


def read_midi(path):
    """SMF(形式 0・1)→ (音 [(開始 [s], 鍵, 強さ, 長さ [s])], ダンパーペダル [(s, 0〜1)], ソフトペダル [(s, 0〜1)])。
    テンポの変化に従う。同じ鍵の note on が重なったら前の音をそこで切る"""
    import struct
    data = Path(path).read_bytes()
    if data[:4] != b"MThd":
        raise ValueError(f"{path}: SMF ではない")
    _, ntrk, div = struct.unpack(">HHH", data[8:14])
    if div & 0x8000:
        raise ValueError("SMPTE の時間単位は読まない")
    pos, events = 14, []        # (tick, 順番, 種類, a, b)
    for _ in range(ntrk):
        if data[pos:pos + 4] != b"MTrk":
            raise ValueError("MTrk がない")
        ln = struct.unpack(">I", data[pos + 4:pos + 8])[0]
        p, end, tick, run = pos + 8, pos + 8 + ln, 0, None
        while p < end:
            d = 0
            while True:
                c = data[p]
                p += 1
                d = (d << 7) | (c & 0x7F)
                if not c & 0x80:
                    break
            tick += d
            st = data[p]
            if st == 0xFF:
                typ, p = data[p + 1], p + 2
                n = 0
                while True:
                    c = data[p]
                    p += 1
                    n = (n << 7) | (c & 0x7F)
                    if not c & 0x80:
                        break
                if typ == 0x51:
                    events.append((tick, len(events), "tempo", int.from_bytes(data[p:p + 3], "big"), 0))
                p += n
                continue
            if st in (0xF0, 0xF7):
                p += 1
                n = 0
                while True:
                    c = data[p]
                    p += 1
                    n = (n << 7) | (c & 0x7F)
                    if not c & 0x80:
                        break
                p += n
                continue
            if st & 0x80:
                run, p = st, p + 1
            kind = run & 0xF0
            nb = 1 if kind in (0xC0, 0xD0) else 2
            a, b = data[p], (data[p + 1] if nb == 2 else 0)
            p += nb
            if kind == 0x90 and b > 0:
                events.append((tick, len(events), "on", a, b))
            elif kind == 0x80 or (kind == 0x90 and b == 0):
                events.append((tick, len(events), "off", a, 0))
            elif kind == 0xB0 and a in (64, 67):
                events.append((tick, len(events), "cc", a, b))
        pos = end
    events.sort()
    us, last_tick, t = 500000, 0, 0.0
    held, notes, ped, soft = {}, [], [], []
    for tick, _, kind, a, b in events:
        t += (tick - last_tick) * us / 1e6 / div
        last_tick = tick
        if kind == "tempo":
            us = a
        elif kind == "on":
            if a in held:
                t0, v0 = held.pop(a)
                notes.append((t0, a, v0, t - t0))
            held[a] = (t, b)
        elif kind == "off" and a in held:
            t0, v0 = held.pop(a)
            notes.append((t0, a, v0, t - t0))
        elif kind == "cc":
            (ped if a == 64 else soft).append((t, b / 127.0))
    notes += [(t0, a, v0, t - t0) for a, (t0, v0) in held.items()]
    return sorted(notes), ped, soft


# MAESTRO v3(Google Magenta。国際ピアノコンクールの本選の演奏を Disklavier で記録したもの。CC BY-NC-SA 4.0)から、
# refs/maestro/ に取り出した曲の冒頭。(ファイル, 切り出す [開始, 終わり] [s](最初の打鍵から), 名前)
MAESTRO = {
    "nocturne": ("nocturne92", (0.0, 20.75), "ショパン 夜想曲 Op.9-2(冒頭 4 小節。2011 年)"),
    "rach": ("rach32", (0.0, 24.35), "ラフマニノフ 前奏曲 嬰ハ短調 Op.3-2(冒頭。2004 年)"),
    "pathetique": ("pathetique", (0.0, 20.9), "ベートーヴェン 悲愴ソナタ 第 1 楽章(序奏の冒頭。2009 年)"),
    "raindrop": ("prelude28_a", (0.0, 29.6), "ショパン 前奏曲 Op.28-15「雨だれ」(冒頭。2011 年)"),
}
RING = 2.0      # 切り出しの終わりから、鳴っている音とペダルをそのまま残す秒数


def maestro(key):
    """refs/maestro/<file>.midi の冒頭を、1 拍 = 1 秒(60 bpm)の曲にする。[a, b) に打鍵した音だけを使い、
    b から RING 秒はペダルをそのときの値のまま残して、そこで鍵とペダルを離す。ソフトペダルは使わない"""
    f, (a, b), _ = MAESTRO[key]
    notes, ped, _ = read_midi(ROOT / "refs" / "maestro" / f"{f}.midi")
    t0 = notes[0][0]
    end = b - a + RING
    out = [(t - t0 - a, k, v, min(d, end - (t - t0 - a))) for t, k, v, d in notes if a <= t - t0 < b]
    p = [(0.0, 0.0)]
    for t, v in ped:
        s = t - t0 - a
        if s <= 0:
            p[0] = (0.0, v)
        elif s < b - a and abs(v - p[-1][1]) >= 0.03:      # 細かい揺れは間引く
            p.append((s, v))
    p.append((end, 0.0))
    return dict(bpm=60, num=4, den=4, notes=out, pedal=p)


SONGS = {k: (lambda k=k: maestro(k)) for k in MAESTRO}
SONGS.update({"elise": elise, "bach": bach, "ballad": ballad, "eight": eight})
LABEL.update({k: v[2] for k, v in MAESTRO.items()})
DEFAULT = list(MAESTRO) + ["ballad", "eight"]   # エリーゼ・バッハ(打ち込み)はプロの演奏の MIDI に置き換えた(--songs で選べる)


def render(song):
    from engine import render as R
    from engine.project import compile_project
    doc = ruler.base_project(None, [])
    doc["tempo"] = [{"beat": 0, "bpm": song["bpm"]}]
    doc["meter"] = [{"bar": 1, "num": song["num"], "den": song["den"]}]
    lead = 0.25                                   # 頭に少しあける(拍)
    doc["notes"] = [{"id": f"n{i}", "beat": lead + t, "len": d, "key": k, "cents": 0.0, "vel": v}
                    for i, (t, k, v, d) in enumerate(song["notes"])]
    doc["pedals"]["sustain"] = [[lead + t, v] for t, v in sorted(song["pedal"])]
    y, _ = R.render_offline(compile_project(doc, FS), FS)
    end = max([t + d for t, _, _, d in song["notes"]] + [t for t, _ in song["pedal"]])
    n = int(((lead + end) * 60 / song["bpm"] + TAIL) * FS)
    return np.asarray(y, dtype=np.float64)[:n]


def schedule():
    """songs.mid: 曲を 4 秒ずつあけて順に。→ (音 [(秒, 鍵, 強さ, 長さ [s])], ペダル [(秒, 値)], {曲: (開始, 終わり)})"""
    notes, ped, spans, t = [], [], {}, ref_midi.LEAD_S
    for name, f in SONGS.items():
        s = f()
        sec = 60.0 / s["bpm"]
        notes += [(t + a * sec, k, v, d * sec) for a, k, v, d in s["notes"]]
        ped += [(t + a * sec, v) for a, v in s["pedal"]]
        end = max([a + d for a, _, _, d in s["notes"]] + [a for a, _ in s["pedal"]]) * sec
        spans[name] = (t, t + end + TAIL)
        t += end + 4.0
    return notes, ped, spans


def write_midi(path):
    """ref_midi.write_midi と同じ形 + サスティンペダル(CC64)"""
    import struct
    tick = lambda s: int(round(s * ref_midi.BPM / 60 * ref_midi.TPQ))  # noqa: E731
    notes, ped, _ = schedule()
    ev = [(tick(t), 2, bytes([0x90, k, max(1, min(127, v))])) for t, k, v, _ in notes]
    ev += [(tick(t + d), 0, bytes([0x80, k, 64])) for t, k, _, d in notes]
    ev += [(tick(t), 1, bytes([0xB0, 64, int(round(127 * min(1.0, max(0.0, v))))])) for t, v in ped]
    ev.sort(key=lambda e: (e[0], e[1]))
    trk = bytearray(b"\x00\xFF\x51\x03" + struct.pack(">I", 60_000_000 // ref_midi.BPM)[1:])
    trk += b"\x00\xB0\x40\x00"
    now = 0
    for t, _, msg in ev:
        trk += ref_midi._varlen(t - now) + msg
        now = t
    trk += b"\x00\xFF\x2F\x00"
    data = b"MThd" + struct.pack(">IHHH", 6, 0, 1, ref_midi.TPQ) + b"MTrk" + struct.pack(">I", len(trk)) + bytes(trk)
    Path(path).write_bytes(data)


def slice_songs(path):
    """refs/<名前>/songs.wav → {曲: ステレオの波形}(48 kHz のものだけ)"""
    import soundfile as sf
    xs, fs = sf.read(path, dtype="float64", always_2d=True)
    if fs != FS:
        raise ValueError(f"{fs} Hz の録音は読まない(48 kHz だけ)")
    _, _, spans = schedule()
    off = ref_midi._offset(ruler._mono(xs), fs, min(a for a, _ in spans.values()))
    return {k: xs[int((a + off) * fs):int((b + off) * fs)] for k, (a, b) in spans.items()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--variants", nargs="*", default=VARIANTS)
    ap.add_argument("--songs", nargs="*", default=DEFAULT)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--title", default="曲で聴き比べ")
    ap.add_argument("--desc", default="版6 = 今の既定(2026-12-04。響板 v8・縦振動 physical3・弦ごとの B のばらつき 1.5 %・高音の二段減衰をゆるやかに)。"
                    "各曲の音量は左端の列にそろえてある。クラシックは MAESTRO v3(国際ピアノコンクールの演奏を Disklavier で記録した MIDI。CC BY-NC-SA 4.0)の冒頭で、ソフトペダルは使っていない。")
    ap.add_argument("--midi", action="store_true", help="out/ref_midi/songs.mid を書いて終わる")
    a = ap.parse_args(argv)
    if a.midi:
        ref_midi.OUT.mkdir(parents=True, exist_ok=True)
        write_midi(ref_midi.OUT / "songs.mid")
        _, _, spans = schedule()
        print(f"wrote {ref_midi.OUT / 'songs.mid'}({max(b for _, b in spans.values()):.0f} 秒)")
        return
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    refs = {p.parent.name: slice_songs(p) for p in sorted((ROOT / "refs").glob("*/songs.wav"))}
    variants = [modal_lab.parse_variant(v) for v in a.variants]
    cols = list(refs) + [vn for vn, _ in variants]
    ys = {}
    for name in a.songs:
        song = SONGS[name]()
        for vn, kw in variants:
            saved = modal_lab.apply_variant(kw)
            try:
                ys[(name, vn)] = render(song)
            finally:
                modal_lab.restore(saved)
            print(name, vn, flush=True)
        for r, sl in refs.items():
            ys[(name, r)] = sl[name]
        n = min(len(ys[(name, c)]) for c in cols)
        rms = lambda y: float(np.sqrt(np.mean(y ** 2))) + 1e-30  # noqa: E731
        target = ys[(name, cols[0])][:n]
        for c in cols:
            y = ys[(name, c)][:n]
            ys[(name, c)] = y * rms(target) / rms(y)
    g = 10 ** (-1 / 20) / max(float(np.max(np.abs(y))) for y in ys.values())
    for (name, c), y in ys.items():
        wavfile.write(out_dir / f"{name}_{c}.wav", FS, (y * g).astype(np.float32))
    desc = dict(variants)
    head = "".join(f"<th>{'録音(' + c + ')' if c in refs else c}<br><small>"
                   f"{', '.join(f'{k}={v}' for k, v in desc.get(c, {}).items())}</small></th>" for c in cols)
    rows = "".join(f"<tr><th>{LABEL[s]}</th>" + "".join(
        f'<td><audio controls preload="none" src="{s}_{c}.wav"></audio></td>' for c in cols) + "</tr>" for s in a.songs)
    html = f"""<!doctype html><meta charset="utf-8"><title>{a.title}</title>
<style>body{{font-family:sans-serif;margin:2em;max-width:1200px}}table{{border-collapse:collapse}}
td,th{{border:1px solid #ccc;padding:6px 10px;text-align:left}}audio{{width:220px}}th small{{font-weight:normal}}</style>
<h1>{a.title}</h1>
<p>{a.desc}</p>
<table><tr><th></th>{head}</tr>{rows}</table>
"""
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    print("wrote", out_dir / "index.html")


if __name__ == "__main__":
    main()
