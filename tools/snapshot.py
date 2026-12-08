"""整理(音を変えないつもりの変更)の前後で、音がビット単位で同じかを確かめる。

    python tools/snapshot.py save before       # 今のコードで鳴らして out/snapshot/before.npz に書く
    python tools/snapshot.py compare before    # 今のコードで鳴らし直して before と比べる(違えば終了コード 1)

保存先は out/snapshot/(gitignore。リポジトリには入れない)。この PC で、変更の前に save、変更のあとで compare する。
OS や numba のキャッシュの有無で最後の桁が変わることがあるので、別の PC で作ったものとは比べない
(OS をまたいで比べるのは tests_versions.py と tests_golden.py。幅つき)。

鳴らすもの(保存したプロジェクトが指す「選べる版」は、どれも前と同じ音でなければならない):
- エンジン: 短い曲(低音〜高音・ペダルあり)を、省いたとき(エンジンの既定)・選べる版を 1 つずつ(響板 v10・v8・v4・v3・v2・v1、
  音色の版 7〜1、弦の非線形 7 種)・以前の既定の組(版 1・v1・非線形なし・ストレッチ 0)で。
  書き出し(render_offline)・本番の試聴(audition_final)・下書きの試聴(audition_audio)・下書きの混ぜ(_draft_mix)
- 響板(body): 候補を含むすべての版(body.BOARDS)で to_audio・bridge_coupling・1 音ずつの補正・アクションの音・鍵の底・離鍵・
  先触れの長さ
- 研究用の経路: perform.render_performance(既定・v4・v1)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine import threads  # noqa: E402

threads.configure(lower_priority=False)

import numpy as np  # noqa: E402

OUT = ROOT / "out" / "snapshot"
FS = 44100

# エンジンで鳴らす組: 名前 → (instrument.tone に足すもの, instrument.stretch)。None は書かない(エンジンの既定)
EXPLICIT = {"version": 6, "nonlinear": "physical3", "board": "v8"}
CONFIGS = {"omitted": ({}, None), "explicit": (EXPLICIT, 1.0)}
for _b in ("v4", "v3", "v2", "v1"):
    CONFIGS[f"board_{_b}"] = ({**EXPLICIT, "board": _b}, 1.0)
for _v in (5, 4, 3, 2, 1):
    CONFIGS[f"version_{_v}"] = ({**EXPLICIT, "version": _v}, 1.0)
for _nl in ("physical", "soft", "off", "tension", "long", "both"):
    CONFIGS[f"nonlinear_{_nl}"] = ({**EXPLICIT, "nonlinear": _nl}, 1.0)
CONFIGS["legacy"] = ({"version": 1, "nonlinear": "off", "board": "v1"}, 0.0)
# 下書き(試聴と混ぜ)は弦を鍵 × 強さで作り直すので重い。版ごとに 1 つずつ見る
DRAFT_CONFIGS = ("omitted", "board_v4", "board_v1", "version_5", "nonlinear_soft", "legacy")


def song(tone: dict, stretch) -> dict:
    """低音(縦振動・ストレッチが大きい)〜高音(アクションの音・1 音ずつの補正)、ペダルあり(共鳴弦)の短い曲。"""
    d = json.loads((ROOT / "docs" / "schema" / "examples" / "project_min.json").read_text(encoding="utf-8"))
    d["notes"] = [{"id": f"n{i}", "beat": 0.5 * i, "len": 1.0, "key": k, "cents": 0.0, "vel": v}
                  for i, (k, v) in enumerate([(33, 90), (45, 70), (60, 80), (76, 60), (93, 100), (100, 40)])]
    d["pedals"]["sustain"] = [[0.0, 1.0], [3.0, 0.0]]
    if tone:
        d["instrument"]["tone"] = dict(tone)
    if stretch is not None:
        d["instrument"]["stretch"] = stretch
    return d


def engine_sounds(out: dict):
    from engine import render
    from engine.draft import bracket
    from engine.project import compile_project
    cache = render.StringCache()
    r = render.Renderer(FS)
    try:
        for name, (tone, stretch) in CONFIGS.items():
            cp = compile_project(song(tone, stretch), FS)
            assert not cp.silent, (name, cp.silent)
            y, _ = render.render_offline(cp, FS, cache)
            out[f"engine/{name}/offline"] = y
            out[f"engine/{name}/keys"] = np.array([k["f0"] for k in cp.keys])
            for key, vel in ((40, 90), (81, 70)):
                out[f"engine/{name}/final_{key}"] = r.audition_final(cp, key, 0.0, vel, 0.4)
            if name in DRAFT_CONFIGS:
                out[f"engine/{name}/draft_64"] = r.audition_audio(cp, 64, 0.0, 70, 0.4)
                plan = render.make_plan(cp, FS)
                r.drafts.mistune, r.drafts.tone, r.drafts.board = cp.mistune, cp.tone, cp.board
                for jb in plan.jobs:
                    for lv in set(bracket(jb.cn.vel)[:2]):
                        r.drafts.render(jb.cn.f0, lv, jb.cn.voicing)
                out[f"engine/{name}/draft_mix"] = r._draft_mix(cp, plan)
    finally:
        r.close()


def body_sounds(out: dict):
    import body
    x = np.random.default_rng(1).standard_normal(int(0.6 * FS)) * np.exp(-np.arange(int(0.6 * FS)) / (0.1 * FS))
    for b in body.BOARDS:
        out[f"body/{b}/max_pre_s"] = np.array(body.max_pre_s(b))
        for f0 in (98.0, 1318.5):
            out[f"body/{b}/to_audio_{f0:g}"] = body.to_audio(x, f0=f0, board=b, normalize=False)
        for f0 in (55.0, 220.0, 659.26, 2093.0, 4186.0):
            out[f"body/{b}/coupling_{f0:g}"] = body.bridge_coupling(x, f0, board=b)
            h = body.note_fix_fir(f0, board=b)
            out[f"body/{b}/note_fix_{f0:g}"] = np.zeros(0) if h is None else h
            out[f"body/{b}/knock_{f0:g}"] = np.array(body.knock_gain(f0, board=b))
        for f0 in (261.63, 659.26, 2093.0):
            r = body.release_force(f0, board=b)
            out[f"body/{b}/release_{f0:g}"] = np.zeros(0) if r is None else r
            for sp in (0.8, 2.26, 5.0):
                for part in ("action_noise", "action_force", "key_force"):
                    a = getattr(body, part)(f0, sp, board=b)
                    out[f"body/{b}/{part}_{f0:g}_{sp:g}"] = np.zeros(0) if a is None else a[1]
                    out[f"body/{b}/{part}_{f0:g}_{sp:g}_pre"] = np.array(-1 if a is None else a[0])
    out["body/default/to_audio_98"] = body.to_audio(x, f0=98.0, normalize=False)
    out["body/default/to_audio_mix"] = body.to_audio(x, brightness=1.0, wet=0.5)


def perform_sounds(out: dict):
    from perform import Note, render_performance
    notes = [Note(0.0, 65.41, 2.0, 1.0), Note(0.2, 261.63, 0.8, 0.6), Note(0.5, 659.26, 3.0, 0.5),
             Note(0.7, 2093.0, 1.5, 0.3)]
    pedal = [(0.0, 0.0), (0.3, 1.0), (1.2, 0.0)]
    for b in (None, "v4", "v1"):
        out[f"perform/{b or 'default'}"] = render_performance(notes, pedal, length=2.5, tail=0.5, normalize=False, board=b)


def snapshot() -> dict:
    out: dict = {}
    for fn in (body_sounds, perform_sounds, engine_sounds):
        t = time.time()
        fn(out)
        print(f"  {fn.__name__}: {time.time() - t:.1f} s")
    return {k: np.asarray(v) for k, v in out.items()}


def compare(ref: dict, now: dict) -> list[str]:
    bad = []
    for k in sorted(set(ref) | set(now)):
        if k not in now:
            bad.append(f"{k}: 今はない")
        elif k not in ref:
            bad.append(f"{k}: 保存したものにない")
        elif ref[k].shape != now[k].shape:
            bad.append(f"{k}: 形が違う {ref[k].shape} → {now[k].shape}")
        elif not np.array_equal(ref[k], now[k]):
            d = float(np.max(np.abs(ref[k].astype(np.float64) - now[k].astype(np.float64))))
            peak = float(np.max(np.abs(ref[k]))) or 1.0
            bad.append(f"{k}: 違う(最大の差 {d:.3g}、ピークに対して {d / peak:.3g})")
    return bad


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("save", "compare"))
    ap.add_argument("name", help="out/snapshot/<name>.npz")
    a = ap.parse_args()
    path = OUT / f"{a.name}.npz"
    if a.cmd == "compare" and not path.exists():
        raise SystemExit(f"{path} がない(先に save する)")
    t = time.time()
    now = snapshot()
    if a.cmd == "save":
        OUT.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, **now)
        print(f"書いた: {path}({len(now)} 個、{time.time() - t:.1f} s)")
        return
    with np.load(path) as z:
        ref = {k: z[k] for k in z.files}
    bad = compare(ref, now)
    if bad:
        print(f"{len(bad)} 個が違う({len(ref)} 個のうち):")
        for b in bad:
            print("  " + b)
        sys.exit(1)
    print(f"ok  {len(now)} 個すべてビット単位で同じ({time.time() - t:.1f} s)")


if __name__ == "__main__":
    main()
