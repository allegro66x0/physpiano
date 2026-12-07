"""選べる版の音のゴールデン(安全網)。

保存したプロジェクトは instrument.tone の version(音色の版)・nonlinear(弦の非線形)・board(響板の版)で版を指すので、
画面で選べる版は、どれも前と同じ音で鳴らなければならない。tests_golden.py は今の既定の音だけを見るので、こちらは
選べる版を 1 つずつ(ほかの 2 つは今の既定の版を明示)鳴らして、golden/versions.json と比べる。
- 版はすべて明示する(ストレッチも)。エンジンの既定を上げても、このゴールデンは変わらない(既定の音は tests_golden.py)
- 曲: 低音〜高音の 6 音、ペダルあり(共鳴弦)。エンジンの書き出し(engine.render.render_offline)で鳴らす
- 比べる数と幅は tests_golden.py と同じ(OS・numba のキャッシュの有無で最後の桁が変わるため)
- 選べる版の音を**わざと**変えたときだけ、聴いて確かめてから `python tests_versions.py --update` で書き直す
  (選べる版の音を変えると、その版を指す保存したプロジェクトの音が変わる)
- 同じ PC で整理の前後をビット単位で比べるのは tools/snapshot.py

使い方: python tests_versions.py [--update]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import tests_golden  # noqa: E402

GOLDEN = HERE / "golden" / "versions.json"
FS = tests_golden.FS
BASE = {"version": 6, "nonlinear": "physical3", "board": "v8"}   # 版 0.4.0 の既定を明示したもの


def configs() -> dict:
    """名前 → (instrument.tone, instrument.stretch)。選択肢は docs/schema/project.schema.json の enum(画面と同じ)"""
    sch = json.loads((HERE / "docs" / "schema" / "project.schema.json").read_text(encoding="utf-8"))
    props = sch["properties"]["instrument"]["properties"]["tone"]["properties"]
    out = {"base": (dict(BASE), 1.0)}
    for item in ("board", "version", "nonlinear"):
        for v in props[item]["enum"]:
            if v != BASE[item]:
                out[f"{item}_{v}"] = ({**BASE, item: v}, 1.0)
    out["legacy"] = ({"version": 1, "nonlinear": "off", "board": "v1"}, 0.0)   # 2026-11-27 までの既定
    return out


def project(tone: dict, stretch: float) -> dict:
    d = json.loads((HERE / "docs" / "schema" / "examples" / "project_min.json").read_text(encoding="utf-8"))
    d["notes"] = [{"id": f"n{i}", "beat": 0.5 * i, "len": 1.0, "key": k, "cents": 0.0, "vel": v}
                  for i, (k, v) in enumerate([(33, 90), (45, 70), (60, 80), (76, 60), (93, 100), (100, 40)])]
    d["pedals"]["sustain"] = [[0.0, 1.0], [3.0, 0.0]]
    d["instrument"]["tone"] = dict(tone)
    d["instrument"]["stretch"] = stretch
    return d


def measure() -> dict:
    from engine import render
    from engine.project import compile_project
    cache = render.StringCache()
    out = {}
    for name, (tone, stretch) in configs().items():
        cp = compile_project(project(tone, stretch), FS)
        if cp.silent:
            raise SystemExit(f"{name}: 鳴らない音符がある: {cp.silent}")
        y, _ = render.render_offline(cp, FS, cache)
        y = np.asarray(y, dtype=np.float64)
        end = len(y) / FS
        out[name] = {
            "defaults": {**tone, "stretch": stretch, "fs": FS},
            "length_s": round(end, 3),
            "segments": {"all": tests_golden.features(y, 0.0, end),
                         "from_1s": tests_golden.features(y, 1.0, end)},   # 高音の 2 音(A6・E7)から
        }
    return out


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    t = time.time()
    now = measure()
    if "--update" in sys.argv:
        GOLDEN.parent.mkdir(exist_ok=True)
        doc = {"about": "選べる版の音のゴールデン。tests_versions.py が作る。選べる版の音をわざと変えたら --update で書き直す",
               "configs": now}
        GOLDEN.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"書いた: {GOLDEN}({len(now)} 組、{time.time() - t:.1f} s)")
        return
    if not GOLDEN.exists():
        raise SystemExit(f"{GOLDEN} がない。python tests_versions.py --update で作る")
    ref = json.loads(GOLDEN.read_text(encoding="utf-8"))["configs"]
    bad = []
    for name in sorted(set(ref) | set(now)):
        if name not in now:
            bad.append(f"{name}: 今は鳴らしていない(選択肢から消えた?)")
        elif name not in ref:
            bad.append(f"{name}: ゴールデンにない(選択肢が増えたなら、聴いて確かめてから --update)")
        else:
            bad += [f"{name}: {b}" for b in tests_golden.compare(ref[name], now[name])]
    if bad:
        print("選べる版の音がゴールデンと違う(わざと変えたなら、聴いて確かめてから --update で書き直す):")
        for b in bad:
            print("  " + b)
        sys.exit(1)
    print(f"ok  選べる版の音がゴールデンと同じ({len(now)} 組、{time.time() - t:.1f} s)")


if __name__ == "__main__":
    main()
