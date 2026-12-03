"""倍音ごとの減り方と揺れ方の「並び」を測る(「エレキギターのクリーントーン」感の物差し。docs/ruler.md)。

録音は倍音ごとに減り方がばらばらで、ほとんど揺れない倍音と大きく揺れる倍音が入り混じる。physpiano は
倍音の番号に沿ってなめらかに短くなり、どの倍音も同じように揺れる(2026-12-02 の聴き比べと包絡の比較)。それを数にする。

    python partial_lab.py                          # 録音(Salamander・Ravel)と今の physpiano を測って表を出す
    python partial_lab.py --tag x --set tone.y=1   # physpiano の楽器の値を変えて測る(ruler.py と同じ --set)
    python partial_lab.py --only phys              # physpiano だけ測り直す(録音は analysis/ruler/partials_*.json を読む)
    python partial_lab.py --only phys --tag m2 --param board_modal=2 --compare v5   # 音色の版の値を変えて、保存済みと並べる

各音(NOTES、強さ mf)の倍音 1〜N_MAX(F_MAX まで)について、倍音の帯域(±0.4 f0)の包絡から
  t60 … T_FIT 秒の範囲の直線の傾きを T60 [s] に直したもの
  wob … 同じ範囲を時間の 2 次式で当てたときの残差の RMS [dB](二段減衰の曲がりを除いた、うなりの揺れ)
物差し(音ごと)
  irr  … log2 T60 を倍音の番号の 2 次式で当てたときの残差の RMS。0 = 番号に沿ってなめらか、1 = 2 倍ずれる
  step … 隣り合う倍音の T60 の比 |log2| の中央値(となりの倍音とどれだけ違うか)
  wspr … 倍音どうしの wob の散らばり: 上位 25 % の平均 − 下位 25 % の平均 [dB]
          (大きいほど「揺れない倍音と大きく揺れる倍音が入り混じる」)
  wmed … wob の中央値 [dB](揺れの大きさそのもの)
"""
from __future__ import annotations

import argparse
import json
import math
import time

import numpy as np

import ruler

NOTES = [33, 36, 43, 45, 57, 60, 69, 72]   # A1 C2 G2 A2 A3 C4 A4 C5(G2 は録音にないので physpiano だけ)
VEL = ruler.MF
N_MAX = 24
F_MAX = 6000.0
T_FIT = (0.2, 3.0)
OUT = ruler.DATA


_OVERRIDE: dict = {}


def override(values: dict):
    """これから作る params.NoteParams の既定を上書きする(聴き比べ・測定用。同じプロセスの中だけ)。
    値を渡さずに作った項目(既定のまま)だけを置きかえる。{} で元に戻す。"""
    import dataclasses
    import params
    cls = params.NoteParams
    if not hasattr(cls, "_orig_post_init"):
        cls._orig_post_init = cls.__post_init__
        defaults = {f.name: f.default for f in dataclasses.fields(cls)}

        def post_init(self):
            for k, v in _OVERRIDE.items():
                if getattr(self, k) == defaults[k]:
                    setattr(self, k, v)
            cls._orig_post_init(self)
        cls.__post_init__ = post_init
    unknown = set(values) - {f.name for f in dataclasses.fields(cls)}
    if unknown:
        raise ValueError(f"NoteParams にない名前: {sorted(unknown)}")
    _OVERRIDE.clear()
    _OVERRIDE.update(values)


def partial_tracks(x, fs, midi):
    """倍音ごとの (t60, wob) → {n: (t60 [s] か None, wob [dB] か None)}、f0、B"""
    x = ruler._mono(x)
    i0 = ruler.onset(x, fs)
    tail = x[-int(0.5 * fs):] if len(x) - i0 > (ruler.MEASURE_S + 2) * fs else None
    x = x[i0: i0 + int(ruler.MEASURE_S * fs)]
    f0, B, _ = ruler.partials(x, fs, ruler.midi_hz(midi))
    win = min(max(4.0 / f0, 0.025), 0.2)
    S, fr, t = ruler._frames(x, fs, win)
    St = ruler._frames(tail, fs, win)[0] if tail is not None else None
    res = {}
    for n in range(1, N_MAX + 1):
        f = n * f0 * math.sqrt(1 + B * n * n)
        if f > min(F_MAX, 0.45 * fs):
            break
        m = (fr > f - 0.4 * f0) & (fr < f + 0.4 * f0)
        db = 10 * np.log10(S[:, m].sum(axis=1) + 1e-30)
        floor = float(10 * np.log10(St[:, m].sum(axis=1).mean() + 1e-30)) if St is not None else -np.inf
        top = float(db.max())
        sel = (t >= T_FIT[0]) & (t <= T_FIT[1]) & (db > top - 50) & (db > floor + 10)
        if sel.sum() < 20:
            res[n] = (None, None)
            continue
        tt, yy = t[sel], db[sel]
        a = np.polyfit(tt, yy, 1)[0]
        q = np.polyfit(tt, yy, 2)
        wob = float(np.sqrt(np.mean((yy - np.polyval(q, tt)) ** 2)))
        res[n] = (None if a >= -0.5 else min(-60.0 / a, 120.0), wob)
    return res, f0, B


def summarize(tracks):
    ns = np.array([n for n, (t, _) in tracks.items() if t is not None], float)
    t60 = np.array([tracks[int(n)][0] for n in ns])
    wobs = np.array([w for _, w in tracks.values() if w is not None])
    out = dict(n=len(ns))
    if len(ns) >= 5:
        y = np.log2(t60)
        c = np.polyfit(ns, y, 2)
        out["irr"] = round(float(np.sqrt(np.mean((y - np.polyval(c, ns)) ** 2))), 3)
        adj = [abs(math.log2(tracks[n][0] / tracks[n + 1][0])) for n in range(1, N_MAX)
               if tracks.get(n, (None,))[0] and tracks.get(n + 1, (None,))[0]]
        out["step"] = round(float(np.median(adj)), 3) if adj else None
    if len(wobs) >= 5:
        s = np.sort(wobs)
        q = max(1, len(s) // 4)
        out["wspr"] = round(float(s[-q:].mean() - s[:q].mean()), 2)
        out["wmed"] = round(float(np.median(s)), 2)
    return out


def _row(src, midi, x, fs):
    tr, f0, B = partial_tracks(x, fs, midi)
    r = dict(src=src, midi=midi, f0=round(f0, 3), B=float(f"{B:.4g}"),
             t60={n: (None if t is None else round(t, 2)) for n, (t, _) in tr.items()},
             wob={n: (None if w is None else round(w, 2)) for n, (_, w) in tr.items()})
    r.update(summarize(tr))
    return r


def measure_salamander():
    import soundfile as sf
    k = min(range(1, 17), key=lambda k: abs(ruler.layer_vel(k) - VEL))
    rows = []
    for name in ruler.NOTE_NAMES:
        m = ruler.note_midi(name)
        p = ruler.REFS / "salamander" / "Samples" / f"{name}v{k}.flac"
        if m in NOTES and p.exists():
            x, fs = sf.read(p, dtype="float64")
            rows.append(_row("salamander", m, x, fs))
    return rows


def measure_ravel():
    import ref_midi
    path = ruler.REFS / "ravel" / "notes.wav"
    if not path.exists():
        return []
    v = min(ruler.PHYS_VELS, key=lambda v: abs(v - VEL))
    return [_row("ravel", m, x, fs) for m, vv, x, fs in ref_midi.slice_notes(path) if vv == v and m in NOTES]


def measure_phys(tag, sets, project=None, fs=48000):
    from engine import render
    from engine.project import compile_project
    doc = ruler.base_project(project, sets)
    cache = render.StringCache()
    rows = []
    for m in NOTES:
        d = json.loads(json.dumps(doc))
        d["notes"] = [{"id": "n", "beat": 0, "len": ruler.HOLD_S * 2, "key": m, "cents": 0.0, "vel": VEL}]
        t = time.time()
        y, _ = render.render_offline(compile_project(d, fs), fs, cache=cache)
        rows.append(_row(tag, m, y, fs))
        print(f"  {tag} {m} ({time.time() - t:.1f} s)", flush=True)
    return rows


def table(groups):
    names = {m: n for n, m in ((n, ruler.note_midi(n)) for n in ruler.NOTE_NAMES)}
    names.update({43: "G2"})
    keys = ("irr", "step", "wspr", "wmed")
    print(f"{'':>5} " + "  ".join(f"{src:>26}" for src in groups))
    print(f"{'':>5} " + "  ".join(f"{'irr  step  wspr  wmed':>26}" for _ in groups))
    for m in NOTES:
        cells = []
        for src, rows in groups.items():
            r = next((r for r in rows if r["midi"] == m), None)
            cells.append(f"{'—':>26}" if r is None else
                         f"{' '.join(f'{r.get(k):5.2f}' if r.get(k) is not None else '    —' for k in keys):>26}")
        print(f"{names.get(m, m):>5} " + "  ".join(cells))
    print(f"{'中央値':>4} " + "  ".join(
        f"{' '.join(f'{np.median([r[k] for r in rows if r.get(k) is not None]):5.2f}' if any(r.get(k) is not None for r in rows) else '    —' for k in keys):>26}"
        for rows in groups.values()))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", default="now")
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--project")
    ap.add_argument("--only", choices=["phys", "refs"])
    ap.add_argument("--compare", nargs="*", default=[], help="ほかに並べる physpiano のタグ(保存済み)")
    ap.add_argument("--param", action="append", default=[],
                    help="NoteParams の既定を上書きする(override)。例: board_modal=2、detune=0.5")
    a = ap.parse_args(argv)
    override({k: json.loads(v) for k, _, v in (s.partition("=") for s in a.param)})
    OUT.mkdir(parents=True, exist_ok=True)
    groups = {}
    for src, fn in (("salamander", measure_salamander), ("ravel", measure_ravel)):
        p = OUT / f"partials_{src}.json"
        if a.only == "phys" and p.exists():
            groups[src] = json.loads(p.read_text(encoding="utf-8"))
        else:
            groups[src] = fn()
            p.write_text(json.dumps(groups[src], ensure_ascii=False), encoding="utf-8")
    for tag in a.compare:
        groups[tag] = json.loads((OUT / f"partials_{tag}.json").read_text(encoding="utf-8"))
    if a.only != "refs":
        groups[a.tag] = measure_phys(a.tag, a.set, a.project)
        (OUT / f"partials_{a.tag}.json").write_text(json.dumps(groups[a.tag], ensure_ascii=False), encoding="utf-8")
    table(groups)


if __name__ == "__main__":
    main()
