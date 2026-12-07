"""駒から見た響板のモード(NoteParams.board_modal = α。strings.bridge_modes)の聴き比べ(2026-12-03)。

    python modal_lab.py                                     # out/tone_lab/modal/ に wav と index.html を書く(VARIANTS)
    python modal_lab.py --variants 版5= 強=after_mul:3,board_modal:2,detune:0.5   # 名前=NoteParams の値(partial_lab.override)

「エレキギターのクリーントーン」感(倍音の減り方が番号に沿ってなめらかで、どの倍音もみな深く規則正しくうなる)を直す候補を、
録音(Ravel。refs/ravel/pieces.wav)と並べる。つまみは NoteParams の board_modal(駒から見た響板のモード)・after_mul
(駒の受け持つ損失)・detune(複弦のずれ)。
- bass    : A1・C2・A2 を pp〜ff で(ref_lab.py と同じ)
- g2      : G2 を mf で 4 秒(録音にない音。前から「安っぽい」と言われている音)
- sustain : C4・A4・C6 を 6 秒ずつ(ref_lab.py と同じ)
- scale   : A0〜C8 の 12 音を mf で(ref_lab.py と同じ)
- pp_low・pp_mid・pp_high・ff_low・ff_mid・ff_high: 低音(A1・C2・A2)・中音(A3・C4・A4・C5)・高音(F#5・C6・C7)を pp(30)か
  ff(124)で 2.5 秒ずつ(Iowa に pp・ff のある音。--pieces で選んだときだけ。2026-12-08)
各曲で RMS を録音(g2 は α = 0)にそろえ、全体に同じ固定ゲイン(全体のピーク −1 dBFS)をかける。
--no-ravel なら refs/ravel/ を読まず、左端の候補にそろえる(refs/ravel/pieces.wav がないときも同じ)。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.io import wavfile

import partial_lab
import ref_lab

ROOT = Path(__file__).parent
OUT = ROOT / "out" / "tone_lab" / "modal"
FS = ref_lab.FS
PIECES = ("bass", "g2", "mid", "sustain", "scale", "treble")
# 強さごとの単音(--pieces で選んだときだけ): 名前 → (強さ, 鍵の列)
DYN_PIECES = {f"{d}_{r}": (v, ks) for d, v in (("pp", 30), ("ff", 124))
              for r, ks in (("low", (33, 36, 45)), ("mid", (57, 60, 69, 72)), ("high", (78, 84, 96)))}
LABEL = {"bass": "低音(A1・C2・A2、pp〜ff)", "g2": "G2(mf、4 秒)", "mid": "A3・C4・A4(mf、3 秒ずつ)", "sustain": "C4・A4・C6(6 秒ずつ)",
         "scale": "A0〜C8 の 12 音(mf)", "treble": "C6・C7・C8(pp〜ff)"}
LABEL.update({k: f"{ {'low': '低音(A1・C2・A2)', 'mid': '中音(A3・C4・A4・C5)', 'high': '高音(F#5・C6・C7)'}[k[3:]]}、"
                 f"{k[:2]}、2.5 秒ずつ" for k in DYN_PIECES})


VARIANTS = ["版5="]


def parse_variant(s):
    """"名前=k:v,k:v" → (名前, {k: v})。k に点があればモジュールの値(例 body.BOARD:v5、文字列のまま)、
    なければ NoteParams の値(数)"""
    name, _, kv = s.partition("=")
    out = {}
    for k, _, v in (it.partition(":") for it in kv.split(",") if it):
        if "." in k:
            try:
                out[k] = tuple(float(u) for u in v.split("/")) if "/" in v else float(v)   # 例 body.STEREO_RHO:0.3/0.0
            except ValueError:
                out[k] = v            # そうでなければ文字列(例 body.BOARD:v6)
        else:
            out[k] = float(v)
    return name, out


def apply_variant(kw):
    """モジュールの値を入れて、元の値を返す(NoteParams の値は partial_lab.override)"""
    import importlib
    saved = {}
    for k, v in kw.items():
        if "." in k:
            mod, attr = k.rsplit(".", 1)
            m = importlib.import_module(mod)
            saved[k] = getattr(m, attr)
            setattr(m, attr, v)
    partial_lab.override({k: v for k, v in kw.items() if "." not in k})
    return saved


def restore(saved):
    import importlib
    for k, v in saved.items():
        mod, attr = k.rsplit(".", 1)
        setattr(importlib.import_module(mod), attr, v)
    partial_lab.override({})


def pieces():
    p = ref_lab.pieces()
    p["g2"] = [(0.0, 43, 76, 4.0)]
    p["mid"] = [(0.0, 57, 76, 3.0), (3.5, 60, 76, 3.0), (7.0, 69, 76, 3.0)]
    for k, (v, ks) in DYN_PIECES.items():
        p[k] = [(3.0 * i, m, v, 2.5) for i, m in enumerate(ks)]
    return {k: p[k] for k in PIECES + tuple(DYN_PIECES)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--variants", nargs="*", default=VARIANTS)
    ap.add_argument("--tags", nargs="*", default=[], help="物差しの表に並べる partial_lab.py のタグ")
    ap.add_argument("--out", default=str(OUT), help="書き出す場所")
    ap.add_argument("--pieces", nargs="*", default=None, help=f"書き出す曲(既定は全部: {' '.join(PIECES)}。"
                    f"ほかに {' '.join(DYN_PIECES)})")
    ap.add_argument("--no-ravel", action="store_true", help="Ravel(refs/ravel/)の録音と物差しを読まない")
    ap.add_argument("--yamaha", action="store_true", help="Salamander(Yamaha C5)の録音の列も足す(録音にある音だけの曲)")
    ap.add_argument("--steinway", action="store_true", help="Iowa(Steinway B、refs/iowa)の録音の列も足す(録音にある音だけの曲)")
    ap.add_argument("--title", default="「弦の音そのまま」感の候補")
    ap.add_argument("--desc", default="board_modal = 駒から見た響板のモードの割合、after_mul = 駒の受け持つ損失の倍率、"
                    "detune = 複弦のずれの倍率。版5 が今の既定。各曲の音量は録音(録音のない曲は左端)にそろえてある。")
    a = ap.parse_args(argv)
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    import ref_midi
    rp = ROOT / "refs" / "ravel" / "pieces.wav"
    refs = {} if a.no_ravel or not rp.exists() else ref_midi.slice_pieces(rp)
    variants = [parse_variant(v) for v in a.variants]
    chosen = [n for n in pieces() if n in (a.pieces or PIECES)]
    ys = {}
    for name, notes in pieces().items():
        if name not in chosen:
            continue
        ref = None
        if name in refs:
            r, fs_ = refs[name]
            if fs_ != FS:
                raise ValueError(f"{fs_} Hz の録音は読まない")
            ref = r if r.ndim == 2 else np.stack([r, r], axis=1)
        for vn, kw in variants:
            saved = apply_variant(kw)
            try:
                ys[(name, vn)] = ref_lab.render_phys(notes)
            finally:
                restore(saved)
            print(name, vn, flush=True)
        n = min(len(y) for (k, _), y in ys.items() if k == name)
        if ref is not None:
            n = min(n, len(ref))
            ys[(name, "ravel")] = ref[:n]
        if a.yamaha and all(m in ref_lab.NAMES for _, m, _, _ in notes):
            sal = ref_lab.render_ref(notes)
            n = min(n, len(sal))
            ys[(name, "yamaha")] = sal[:n]
        if a.steinway:
            st = ref_lab.render_ref(notes, src="iowa")
            if st is not None:
                n = min(n, len(st))
                ys[(name, "steinway")] = st[:n]
        target = ys[(name, "ravel")] if ref is not None else ys[(name, variants[0][0])][:n]
        rms = lambda y: float(np.sqrt(np.mean(y ** 2))) + 1e-30  # noqa: E731
        for vn in [v for v, _ in variants] + [r for r in ("yamaha", "steinway") if (name, r) in ys]:
            y = ys[(name, vn)][:n]
            ys[(name, vn)] = y * rms(target[:n]) / rms(y)
        if (name, "ravel") in ys:
            ys[(name, "ravel")] = ys[(name, "ravel")][:n]
    g = 10 ** (-1 / 20) / max(float(np.max(np.abs(y))) for y in ys.values())
    files = {}
    for (name, v), y in ys.items():
        f = f"{name}_{v}.wav"
        wavfile.write(out_dir / f, FS, (y * g).astype(np.float32))
        files[(name, v)] = f
    cols = (["ravel"] if refs else []) + (["yamaha"] if a.yamaha else []) + (["steinway"] if a.steinway else [])         + [vn for vn, _ in variants]
    desc = dict(variants)
    head = "".join(f"<th>{ {'ravel': '録音(Ravel、Steinway B のモデル)', 'yamaha': '録音(Salamander、Yamaha C5)', 'steinway': '録音(Iowa、Steinway B)'}.get(c, c)}<br><small>"
                   f"{', '.join(f'{k}={v}' for k, v in desc.get(c, {}).items())}</small></th>" for c in cols)
    rows = []
    for name in chosen:
        cells = "".join(f'<td><audio controls preload="none" src="{files[(name, c)]}"></audio></td>'
                        if (name, c) in files else "<td>—</td>" for c in cols)
        rows.append(f"<tr><th>{LABEL[name]}</th>{cells}</tr>")
    pl = ROOT / "analysis" / "ruler"
    stats = []
    for tag in ["salamander"] + ([] if a.no_ravel else ["ravel"]) + ["v5"] + a.tags:
        p = pl / f"partials_{tag}.json"
        if p.exists():
            rs = [r for r in json.loads(p.read_text(encoding="utf-8")) if r["midi"] <= 45]
            med = lambda k: np.median([r[k] for r in rs if r.get(k) is not None])  # noqa: E731
            stats.append(f"<tr><th>{tag}</th>" + "".join(f"<td>{med(k):.2f}</td>" for k in ("step", "irr", "wspr", "wmed"))
                         + "</tr>")
    html = f"""<!doctype html><meta charset="utf-8"><title>弦の音そのまま感の候補</title>
<style>body{{font-family:sans-serif;margin:2em;max-width:1200px}}table{{border-collapse:collapse}}
td,th{{border:1px solid #ccc;padding:6px 10px;text-align:left}}audio{{width:150px}}.wrap{{overflow-x:auto}}th small{{font-weight:normal}}</style>
<h1>{a.title}</h1>
<p>{a.desc}</p>
<div class="wrap"><table><tr><th></th>{head}</tr>{''.join(rows)}</table></div>
<h2>物差し(partial_lab.py、低音 A1〜A2 の中央値)</h2>
<p>step = 隣の倍音との T60 の比(log2)、irr = T60 の番号からのずれ、wspr = 揺れの散らばり [dB]、wmed = 揺れの大きさ [dB]</p>
<table><tr><th></th><th>step</th><th>irr</th><th>wspr</th><th>wmed</th></tr>{''.join(stats)}</table>
"""
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    print("wrote", out_dir / "index.html")


if __name__ == "__main__":
    main()
