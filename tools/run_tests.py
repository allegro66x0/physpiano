"""エンジンのテストをまとめて回す(CI と同じもの + CI に入っていないもの)。かかった時間も出す。

    python tools/run_tests.py            # 全部(この PC で 5 分ほど)
    python tools/run_tests.py --ci       # CI と同じものだけ(.github/workflows/ci.yml の「テスト」から読む)
    python tools/run_tests.py tests_board tests_speed   # 名前で選ぶ
    python tools/run_tests.py --editor   # 加えて、エディタのテスト(npm test)と型検査(tsc --noEmit)

- 出力の文字コードは UTF-8 にする(Windows のコンソール(cp932)では、print で落ちるテストがあるため)
- 1 本ずつ別のプロセスで回す(モジュールの値を書き換えるテストがあるため)。出力は失敗したものだけ見せる
- CI に入っていないものは、時間がかかるか、古いコミット(git show 3fe7ce3 など)と比べるもの。その古いコミットは今の
  ブランチの履歴になく、もとの PC に古いオブジェクトとして残っているだけなので、ほかの clone(CI も)では比べられない
  (tests_engine の 49693a5 との比較も同じ。そのときは飛ばす)。版の音は tests_versions.py が見る
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# CI に入っていないもの(合否を出すもの。tests_bass_board・tests_body_*・tests_params_*・tests_strings_* は測定・試し書き)
EXTRA = ("tests_board", "tests_tone_version", "tests_nonlinear", "tests_tone_knobs", "tests_balance", "tests_speed",
         "tests_stretch", "tests_mistune", "tests_prep_strings", "tests_bend", "tests_sostenuto")


def ci_tests() -> list[str]:
    """ci.yml の engine の「テスト」の行(python tests_xxx.py)の並び"""
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    return re.findall(r"^\s+python (tests_\w+)\.py\s*$", text, flags=re.M)


def run(cmd, cwd, env) -> tuple[int, float, str]:
    t = time.time()
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       shell=(os.name == "nt" and cmd[0] in ("npm", "npx")))
    return p.returncode, time.time() - t, (p.stdout or "") + (p.stderr or "")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("names", nargs="*", help="回すテストの名前(省けば全部)")
    ap.add_argument("--ci", action="store_true", help="CI と同じものだけ")
    ap.add_argument("--editor", action="store_true", help="エディタのテストと型検査も")
    a = ap.parse_args()
    ci = ci_tests()
    names = [n.removesuffix(".py") for n in a.names] or (ci if a.ci else ci + [n for n in EXTRA if n not in ci])
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    jobs = [(n, [sys.executable, f"{n}.py"], ROOT) for n in names]
    if a.editor:
        if not (ROOT / "editor" / "node_modules").exists():
            raise SystemExit("editor/node_modules がない(cd editor && npm ci)")
        jobs += [("editor: npm test", ["npm", "test"], ROOT / "editor"),
                 ("editor: tsc --noEmit", ["npx", "tsc", "--noEmit"], ROOT / "editor")]
    fails, total = [], time.time()
    for name, cmd, cwd in jobs:
        rc, dt, out = run(cmd, cwd, env)
        tag = "CI " if name in ci else "   "
        print(f"{'ok  ' if rc == 0 else 'FAIL'} {tag}{name:28s} {dt:6.1f} s", flush=True)
        if rc != 0:
            fails.append(name)
            print("\n".join("      " + ln for ln in out.rstrip().splitlines()[-30:]))
    print(f"{len(jobs) - len(fails)} / {len(jobs)} ok({time.time() - total:.0f} s)" + (f"  FAIL: {', '.join(fails)}" if fails else ""))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
