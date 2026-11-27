"""C5 あたりの「ピッチのブレたノイズ」の聴き比べ。  python long_c5_lab.py → out/long_c5/index.html

エンジンと同じ経路(engine.render.render_offline)で、1 つずつ成分を外した音を書く:
  今の既定(本番)/ 試聴の音(下書き)/ 縦振動なし / 弦の非線形なし / 共鳴弦なし / 調律の狂い 0 /
  部屋の残響なし / 参考に縦振動を 10 倍
ペダルなし(単音)と、ペダルを踏んだまま(共鳴弦が鳴る)の2通り。鍵は C5 と E5。
"""
from __future__ import annotations

import copy
import html
import json
import sys
from pathlib import Path

import numpy as np
from scipy.io import wavfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import strings  # noqa: E402
from engine import render  # noqa: E402
from engine.project import compile_project  # noqa: E402

FS = 44100
OUT = HERE / "out" / "long_c5"


def project(key, pedal):
    d = json.loads((HERE / "docs" / "schema" / "examples" / "project_min.json").read_text(encoding="utf-8"))
    d["tempo"] = [{"beat": 0, "bpm": 60}]
    d["notes"] = [{"id": "a", "beat": 0.0, "len": 1.5, "key": key, "cents": 0.0, "vel": 90},
                  {"id": "b", "beat": 2.5, "len": 0.5, "key": key, "cents": 0.0, "vel": 110}]
    if pedal:
        d["pedals"]["sustain"] = [[0.0, 1.0], [5.0, 0.0]]
    return d


def offline(d):
    y, _ = render.render_offline(compile_project(d, FS), FS, render.StringCache())
    return y


def draft(d, key):
    r = render.Renderer(FS)
    try:
        a = r.audition_audio(compile_project(d, FS), key, 0.0, 90, 1.5)
    finally:
        r.close()
    return a


CASES = [
    ("now", "今の既定(本番。縦は A4 から上なし)", lambda d, k: offline(d)),
    ("before", "直す前の既定(縦 0.1 を全音域)", None),
    ("draft", "試聴の音(下書き。鍵盤のクリック)", lambda d, k: draft(d, k)),
    ("nolong", "縦振動なし(張力の揺れだけ)", None),
    ("nononlin", "弦の非線形なし", None),
    ("noreso", "共鳴弦なし", lambda d, k: offline({**d, "instrument": {**d["instrument"], "resonance": 0.0}})),
    ("mistune0", "調律の狂い 0(調律したて)", lambda d, k: offline({**d, "instrument": {**d["instrument"], "mistune": 0.0}})),
    ("dryroom", "部屋の残響なし(wet 0)",
     lambda d, k: offline({**d, "instrument": {**d["instrument"], "room": {**d["instrument"]["room"], "wet": 0.0}}})),
    ("long10", "参考: 縦振動を 10 倍(どんな音か分かるように)", None),
]


def with_nonlinear(value):
    def f(d, k):
        old = strings.NONLINEAR
        strings.NONLINEAR = value
        try:
            return offline(d)
        finally:
            strings.NONLINEAR = old
    return f


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    fns = dict((c[0], c[2]) for c in CASES)
    fns["nolong"] = with_nonlinear("tension")
    fns["nononlin"] = with_nonlinear(False)
    fns["before"] = with_nonlinear(strings.Nonlinear(long_gain=strings.LONG_GAIN_SOFT))
    fns["long10"] = with_nonlinear(strings.Nonlinear(long_gain=10 * strings.LONG_GAIN_SOFT))
    rows = []
    for key, kname in ((72, "C5"), (76, "E5")):
        for pedal in (False, True):
            d = project(key, pedal)
            for cid, label, _ in CASES:
                y = fns[cid](copy.deepcopy(d), key)
                name = f"{kname}_{'pedal' if pedal else 'dry'}_{cid}.wav"
                wavfile.write(OUT / name, FS, np.asarray(y, np.float32))
                rows.append((kname, pedal, label, name))
                print("書いた", name)
    body = []
    cur = None
    for kname, pedal, label, name in rows:
        head = f"{kname} · {'ペダルを踏んだまま(共鳴弦が鳴る)' if pedal else 'ペダルなし'}"
        if head != cur:
            body.append(f"<h2>{html.escape(head)}</h2>")
            cur = head
        body.append(f'<div class="r"><span>{html.escape(label)}</span><audio controls preload="none" src="{name}"></audio></div>')
    (OUT / "index.html").write_text(
        "<!doctype html><meta charset=utf-8><title>C5 のノイズ</title>"
        "<style>body{font-family:'Yu Gothic UI',sans-serif;background:#ecebe7;color:#262624;padding:20px;max-width:760px}"
        "h1{font-size:18px}h2{font-size:14px;margin:22px 0 6px;border-bottom:1px solid #bdbcb7;padding-bottom:4px}"
        ".r{display:flex;align-items:center;gap:12px;margin:4px 0}.r span{width:300px;font-size:13px}"
        "p{font-size:13px;color:#555;line-height:1.6}</style>"
        "<h1>C5 あたりの「ピッチのブレたノイズ」</h1>"
        "<p>エンジンと同じ経路で、成分を1つずつ外した音。1 音目 vel 90(1.5 秒押さえる)、2 音目 vel 110。"
        "音量は正規化していない(本番と同じ較正)。ノイズが消えたものが原因。</p>" + "".join(body), encoding="utf-8")
    print("→", OUT / "index.html")


if __name__ == "__main__":
    main()
