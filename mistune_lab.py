"""調律の狂い(NoteParams.mistune)の聴き比べ。今の既定の音(版 4・響板 v3・soft)+ ストレッチ 1 で書き出す。
    python mistune_lab.py   → out/tone_lab/mistune/m<強さ>_s<種>_<試し弾き>.wav と index.html
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from scipy.io import wavfile

import balance
from engine.render import CAL_GAIN
from perform import Note, render_performance
from render_midi import string_f0s_for
from strings import string_cents
from params import NoteParams
from tuning import DEFAULT_STRETCH, equal_temperament, stretched

OUT = Path(__file__).resolve().parent / "out" / "tone_lab" / "mistune"
LEVELS = [(0.0, 0), (1.0, 0), (1.5, 0), (2.0, 0), (3.0, 0), (4.0, 0)]
SEEDS = [(2.0, 1), (2.0, 2)]
LABEL = {0.0: "0 調律したて", 1.0: "1 ふつう(既定)", 1.5: "1.5", 2.0: "2 しばらく調律していない", 3.0: "3 ホンキートンク",
         4.0: "4 さらに"}


def pieces(tu):
    base = balance.pieces()
    out = {k: base[k] for k in ("prog", "mid_chord", "C4_mf")}
    hz = tu.hz
    mel = []
    for i, m in enumerate([72, 76, 79, 84, 79, 76, 72]):   # 右手のオクターブの旋律(ずれがいちばん聞こえる)
        mel += [Note(t=0.4 * i, f0=hz(m), vel=1.6, dur=0.38), Note(t=0.4 * i, f0=hz(m - 12), vel=1.4, dur=0.38)]
    out["melody"] = (mel, [], None)
    return out


def retune(notes, tu):
    import dataclasses
    return [dataclasses.replace(nt, f0=tu.hz(round(69 + 12 * math.log2(nt.f0 / 440.0)))) for nt in notes]


ROWS = [("和音の進行(ペダル)", "prog"), ("中音の和音 C4–E4–G4–C5(ペダル)", "mid_chord"),
        ("右手のオクターブの旋律 C5–C6", "melody"), ("C4 mf", "C4_mf")]


def page():
    cols = LEVELS + SEEDS
    head = "".join(f"<th>{LABEL[m] if s == 0 else f'{m:g}(種 {s})'}</th>" for m, s in cols)
    body = ""
    for label, key in ROWS:
        body += f"<tr><td>{label}</td>" + "".join(
            f'<td><audio controls preload="none" src="m{m:g}_s{s}_{key}.wav"></audio></td>' for m, s in cols) + "</tr>\n"
    c4 = {m: ", ".join(f"{c:+.1f}" for c in string_cents(NoteParams(261.63, mistune=m))) for m, _ in LEVELS}
    c4s = "".join(f"<li>{LABEL[m]}: C4 の 3 本の弦 {v} セント</li>" for m, v in c4.items())
    return f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>調律の狂いの聴き比べ</title>
<style>
  :root {{ --bg:#14161a; --panel:#1d2026; --text:#e6e8eb; --muted:#9aa1ab; --line:#2c313a; --accent:#e0b562; }}
  body {{ background:var(--bg); color:var(--text); font-family:system-ui, "Yu Gothic UI", sans-serif; margin:0; padding:16px; }}
  h1 {{ font-size:20px; margin:0 0 4px; }}
  p, li {{ color:var(--muted); font-size:13px; line-height:1.6; }}
  table {{ border-collapse:collapse; width:100%; background:var(--panel); }}
  th, td {{ border-bottom:1px solid var(--line); padding:8px; text-align:left; font-size:13px; vertical-align:middle; }}
  th {{ color:var(--muted); font-weight:600; }}
  audio {{ width:100%; min-width:170px; height:32px; }}
  .wrap {{ overflow-x:auto; }}
  a {{ color:var(--accent); }}
</style></head><body>
<h1>調律の狂いの聴き比べ</h1>
<p><a href="../balance/index.html">新しいバランス</a> ・ <a href="../stretch/index.html">ストレッチ調律</a></p>
<ul>
  <li>音は今の既定(版 4・響板 v3・tension + long 0.1・ストレッチ 1)。つまみは「調律の狂い」だけを動かした</li>
  <li>0〜1: 複弦のずれ幅を 0.3 倍〜1 倍に(うなりがゆっくりになる)。1 より上: ずれ幅が広がり(2 で 4.5 倍、3 で 11 倍)、
      さらに鍵ごとの決まったずれ(標準偏差 2.5 セント × (強さ − 1))と、弦ごとの不揃いが乗る</li>
  <li>同じ鍵はいつも同じずれ。右の 2 列は「種」(ピアノの個体)を変えたもの。共鳴弦も同じずれ</li>
  {c4s}
</ul>
<div class="wrap"><table><thead><tr><th>試し弾き</th>{head}</tr></thead><tbody>
{body}</tbody></table></div>
</body></html>
"""


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    tu = stretched(equal_temperament(12), DEFAULT_STRETCH, fs=44100)
    sf = string_f0s_for(tu)
    pcs = pieces(tu)
    for m, s in LEVELS + SEEDS:
        for key, (notes, pedal, length) in pcs.items():
            nts = notes if key == "melody" else retune(notes, tu)
            y = render_performance(nts, pedal, length=length, normalize=False, tail=2.5, string_f0s=sf,
                                   tone={"mistune": m, "mistune_seed": s}) * CAL_GAIN
            wavfile.write(OUT / f"m{m:g}_s{s}_{key}.wav", 44100, y.astype(np.float32))
        print(f"mistune {m:g} 種 {s}: ok")
    (OUT / "index.html").write_text(page(), encoding="utf-8")
    print(OUT / "index.html")
