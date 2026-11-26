"""聴き比べ用の音を書き出して、ブラウザで聴けるページを作る。

    python listen.py v2           # 今のエンジンで out/ab/v2/ に書き出す
    python listen.py v1 --legacy  # 凍結した v1(legacy/piano_v1.py)で書き出す
    → out/ab/index.html を開くと、書き出した版が横に並ぶ
"""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parent
AB = ROOT / "out" / "ab"

FS = 44100


def midi(m, cents=0.0):
    return 440.0 * 2 ** ((m - 69 + cents / 100) / 12)


# (名前, 説明, 長さ[s], [(開始, f0, 速さ, 離す時刻 or None)])
PIECES = [
    ("C4_mf", "C4 単音 mf", 5.0, [(0, midi(60), 2.5, None)]),
    ("C4_ff", "C4 単音 ff", 5.0, [(0, midi(60), 5.0, None)]),
    ("A1_mf", "A1 低音 mf", 6.0, [(0, midi(33), 2.5, None)]),
    ("C6_mf", "C6 高音 mf", 4.0, [(0, midi(84), 2.5, None)]),
    ("C7_mf", "C7 最高音域 mf", 3.0, [(0, midi(96), 2.5, None)]),
    ("chord", "C メジャー和音(C2 C3 G3 C4 E4 G4)", 6.0,
     [(0, midi(m), 2.2, None) for m in (36, 48, 55, 60, 64, 67)]),
    ("arpeggio", "アルペジオ(ダンパーあり)", 6.0,
     [(i * 0.25, midi(m), 2.0 + 0.4 * (i % 3), 0.24 * 2) for i, m in enumerate([48, 55, 60, 64, 67, 72, 76, 79, 84, 79, 76, 72, 67, 64, 60])]),
    ("edo19", "19平均律の音階", 7.0, [(s * 0.3, 261.63 * 2 ** (s / 19), 2.2, 0.28) for s in range(20)]),
]


def load_engine(legacy: bool):
    if not legacy:
        import piano
        return piano
    spec = importlib.util.spec_from_file_location("piano_v1", ROOT / "legacy" / "piano_v1.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules["piano_v1"] = mod  # dataclass が自分のモジュールを引けるように
    spec.loader.exec_module(mod)
    return mod


def render(eng, length, events):
    buf = None
    for t0, f0, vel, hold in events:
        x = np.asarray(eng.render_note(f0, vel, length - t0, hold=hold))
        if hasattr(eng, "bridge_coupling"):
            x = eng.bridge_coupling(x, f0)  # 1音ずつ、駒の位置による結合を入れてから混ぜる
        if buf is None:
            buf = np.zeros(int(length * FS))
        i = int(t0 * FS)
        buf[i:i + len(x)] += x
    return eng.to_audio(buf)


def build_index():
    tags = sorted(p.name for p in AB.iterdir() if p.is_dir())
    rows = []
    for name, desc, *_ in PIECES:
        cells = "".join(
            f'<td><audio controls preload="none" src="{t}/{name}.wav"></audio></td>' if (AB / t / f"{name}.wav").exists() else "<td>—</td>"
            for t in tags)
        rows.append(f"<tr><th>{desc}</th>{cells}</tr>")
    head = "".join(f"<th>{t}</th>" for t in tags)
    html = f"""<!doctype html><meta charset="utf-8"><title>physpiano 聴き比べ</title>
<style>body{{font-family:system-ui,sans-serif;margin:2rem;background:#111;color:#eee}}
table{{border-collapse:collapse}}td,th{{padding:.4rem .8rem;border-bottom:1px solid #333;text-align:left}}
audio{{width:260px}}</style>
<h1>physpiano 聴き比べ</h1><table><tr><th></th>{head}</tr>{''.join(rows)}</table>"""
    (AB / "index.html").write_text(html, encoding="utf-8")
    print("wrote", AB / "index.html")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("tag")
    ap.add_argument("--legacy", action="store_true")
    a = ap.parse_args()
    eng = load_engine(a.legacy)
    d = AB / a.tag
    d.mkdir(parents=True, exist_ok=True)
    for name, desc, length, events in PIECES:
        eng.save_wav(d / f"{name}.wav", render(eng, length, events))
        print("wrote", d / f"{name}.wav")
    build_index()
