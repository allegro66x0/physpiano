"""参考の音源(手元の DAW のピアノ音源など)で鳴らしてもらう MIDI を書き、返ってきた WAV を単音に切り分ける。

    python ref_midi.py write              # out/ref_midi/ に notes.mid(単音)と pieces.mid(聴き比べの曲)を書く
    python ref_midi.py check refs/ravel/notes.wav   # 書き出した WAV の打鍵の時刻が予定どおりか確かめる

notes.mid: ruler.py と同じ 12 音(A0〜C8)× 強さ 16 段(ruler.PHYS_VELS)の単音。1 音 6.5 秒押さえて 1.5 秒あける(1 音 8 秒、
           全部で 192 音・25.6 分)。同じ鍵が続かないように、強さごとに低音から高音へ回す(ダンパーのない最高音域の余韻が
           次の同じ鍵に混ざらないように)。ペダルなし。テンポ 120(1 拍 0.5 秒)。最初の音は 2 秒から。
pieces.mid: ref_lab.py の聴き比べの曲(treble・bass・sustain・scale)を 4 秒ずつあけて順に。

書き出した WAV(どのサンプルレートでも、ステレオでもよい)は refs/<名前>/notes.wav・pieces.wav に置く(refs/ は
.gitignore。録音はリポジトリに入れない・配らない)。ruler.py ref --source <名前> と ref_lab.py --source <名前> が読む。
DAW の書き出しで先頭がずれても、最初の打鍵を探して合わせる(slice_notes)。
"""
from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path

import numpy as np

import ruler

ROOT = Path(__file__).parent
OUT = ROOT / "out" / "ref_midi"
TPQ = 480
BPM = 120
LEAD_S = 2.0
HOLD_S = 6.5
GAP_S = 1.5


def note_schedule():
    """notes.mid の音: [(開始 [s], MIDI ノート, ベロシティ, 長さ [s])]"""
    out, t = [], LEAD_S
    for v in ruler.PHYS_VELS:
        for name in ruler.NOTE_NAMES:
            out.append((t, ruler.note_midi(name), v, HOLD_S))
            t += HOLD_S + GAP_S
    return out


def piece_schedule():
    """pieces.mid の音と、曲ごとの区間: ([(開始, ノート, ベロシティ, 長さ)], {曲: (開始, 終わり)})"""
    import ref_lab
    out, spans, t = [], {}, LEAD_S
    for name, notes in ref_lab.pieces().items():
        end = max(a + d for a, _, _, d in notes)
        out += [(t + a, m, v, d) for a, m, v, d in notes]
        spans[name] = (t, t + end + 2.0)
        t += end + 4.0
    return out, spans


def _varlen(n):
    b = [n & 0x7F]
    n >>= 7
    while n:
        b.insert(0, (n & 0x7F) | 0x80)
        n >>= 7
    return bytes(b)


def write_midi(path, notes):
    """1 トラックの SMF(形式 0)。notes = [(開始 [s], ノート, ベロシティ, 長さ [s])]"""
    tick = lambda s: int(round(s * BPM / 60 * TPQ))  # noqa: E731
    ev = []
    for t, m, v, d in notes:
        ev.append((tick(t), 1, bytes([0x90, m, max(1, min(127, v))])))
        ev.append((tick(t + d), 0, bytes([0x80, m, 64])))
    ev.sort(key=lambda e: (e[0], e[1]))
    trk = bytearray(b"\x00\xFF\x51\x03" + struct.pack(">I", 60_000_000 // BPM)[1:])
    trk += b"\x00\xB0\x40\x00"   # サスティンペダルを離す
    now = 0
    for t, _, msg in ev:
        trk += _varlen(t - now) + msg
        now = t
    trk += b"\x00\xFF\x2F\x00"
    data = b"MThd" + struct.pack(">IHHH", 6, 0, 1, TPQ) + b"MTrk" + struct.pack(">I", len(trk)) + bytes(trk)
    Path(path).write_bytes(data)


def _read(path):
    import soundfile as sf
    x, fs = sf.read(path, dtype="float64")
    return ruler._mono(x), fs


def _offset(x, fs, t_first):
    """最初の打鍵が予定(t_first 秒)からどれだけずれているか [s]"""
    i = ruler.onset(x[: int((t_first + 3.0) * fs)], fs)
    return i / fs - t_first


def slice_notes(path):
    """notes.wav → [(MIDI ノート, ベロシティ, 波形, fs)]。各音は予定の時刻の 0.3 秒前から 8 秒(次の音の手前まで)"""
    x, fs = _read(path)
    sch = note_schedule()
    off = _offset(x, fs, sch[0][0])
    out = []
    for t, m, v, _ in sch:
        a = int((t + off - 0.3) * fs)
        b = int((t + off + HOLD_S + GAP_S - 0.35) * fs)
        out.append((m, v, x[max(0, a):b], fs))
    return out


def slice_pieces(path):
    """pieces.wav → {曲: (波形 (ステレオのまま), fs)}"""
    import soundfile as sf
    xs, fs = sf.read(path, dtype="float64")
    _, spans = piece_schedule()
    off = _offset(ruler._mono(xs), fs, min(a for a, _ in spans.values()))
    return {k: (xs[int((a + off) * fs):int((b + off) * fs)], fs) for k, (a, b) in spans.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("write")
    c = sub.add_parser("check")
    c.add_argument("wav")
    a = ap.parse_args()
    if a.cmd == "write":
        OUT.mkdir(parents=True, exist_ok=True)
        ns = note_schedule()
        write_midi(OUT / "notes.mid", ns)
        ps, spans = piece_schedule()
        write_midi(OUT / "pieces.mid", ps)
        (OUT / "pieces.json").write_text(json.dumps(spans, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"wrote {OUT / 'notes.mid'}({len(ns)} 音、{(ns[-1][0] + HOLD_S + GAP_S) / 60:.1f} 分)")
        print(f"wrote {OUT / 'pieces.mid'}({len(ps)} 音、{max(b for _, b in spans.values()) / 60:.1f} 分)")
    else:
        x, fs = _read(a.wav)
        sch = note_schedule()
        off = _offset(x, fs, sch[0][0])
        late = []
        for t, m, v, _ in sch[:: max(1, len(sch) // 12)]:
            w = x[int((t + off - 0.3) * fs):int((t + off + 1.0) * fs)]
            late.append((m, v, round((ruler.onset(w, fs) / fs - 0.3) * 1e3, 1)))
        print(f"先頭のずれ {off * 1e3:.0f} ms。打鍵の時刻のずれ(予定に対して ms): {late}")


if __name__ == "__main__":
    main()
