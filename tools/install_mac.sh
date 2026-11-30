#!/bin/bash
# physpiano を Mac に入れる(ソースからビルドする)。リポジトリの直下で:
#
#   bash tools/install_mac.sh                 # .venv を作って Python のパッケージを入れる
#   bash tools/install_mac.sh --python PATH   # パッケージの入った Python をそのまま使う(.venv を作らない)
#
# すること: ① 道具を確かめる ② Python の環境 ③ エディタ(editor/dist)④ physpiano Link(VST3・AU)を
# ~/Library/Audio/Plug-Ins に入れる ⑤ Link がエンジンを起動する方法(install.json)を書く。
# 何度やり直してもよい(できているものは作り直すだけ)。手順の説明は INSTALL.md。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PY_GIVEN=""
while [ $# -gt 0 ]; do
    case "$1" in
        --python) PY_GIVEN="$2"; shift 2 ;;
        *) echo "知らないオプション: $1"; exit 2 ;;
    esac
done

step() { printf '\n\033[1m== %s\033[0m\n' "$1"; }
fail() { printf '\033[31m%s\033[0m\n' "$1"; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || fail "$1 がない。入れ方: $2"; }
py_ok() { "$1" -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 13) else 1)' 2>/dev/null; }

step "1/5 道具を確かめる"
xcode-select -p >/dev/null 2>&1 || fail "Xcode の Command Line Tools がない。入れ方: xcode-select --install"
need git "xcode-select --install"
need cmake "brew install cmake"
need npm "brew install node"
if [ -n "$PY_GIVEN" ]; then
    py_ok "$PY_GIVEN" || fail "$PY_GIVEN は Python 3.10〜3.13 ではない"
    PY="$PY_GIVEN"
else
    PY=""
    for c in python3.13 python3.12 python3.11 python3.10 python3; do
        if command -v "$c" >/dev/null 2>&1 && py_ok "$c"; then PY="$(command -v "$c")"; break; fi
    done
    [ -n "$PY" ] || fail "Python 3.10〜3.13 がない。入れ方: brew install python@3.12"
fi
echo "Python: $PY ($("$PY" --version))"

step "2/5 Python の環境"
if [ -n "$PY_GIVEN" ]; then
    ENGINE_PY="$PY"
else
    [ -x .venv/bin/python ] || "$PY" -m venv .venv
    ENGINE_PY="$ROOT/.venv/bin/python"
    "$ENGINE_PY" -m pip install --upgrade pip
    "$ENGINE_PY" -m pip install -r requirements.txt
fi
"$ENGINE_PY" -c "import numpy, scipy, numba, aiohttp, sounddevice" \
    || fail "エンジンに要るパッケージが読み込めない(pip install -r requirements.txt)"

step "3/5 エディタ(editor/dist)"
(cd editor && npm ci && npm run build)

step "4/5 physpiano Link(VST3・AU)"
# JUCE は手元になければ GitHub から取ってくる(初回は数分)。-DJUCE_DIR=... で手元のものを使える
cmake -S link -B link/build -DCMAKE_BUILD_TYPE=Release
cmake --build link/build --target PhyspianoLink_All -j "$(sysctl -n hw.ncpu)"
echo "入れた場所: ~/Library/Audio/Plug-Ins/VST3/physpiano Link.vst3 と ~/Library/Audio/Plug-Ins/Components/physpiano Link.component"
# AU の一覧を読み直させる(Logic などが新しい AU に気づくように)
killall -9 AudioComponentRegistrar >/dev/null 2>&1 || true

step "5/5 Link がエンジンを起動する方法(install.json)"
"$ENGINE_PY" -m engine --write-install

printf '\n\033[1mできた。\033[0m DAW を開いて、インストゥルメントのトラックに「physpiano Link」を挿す。\n'
echo "初めての起動は数十秒かかる(numba が計算の部品を作る)。2 回目からは 10 秒ほど。"
echo "うまくいかないときの記録: ~/Library/Application Support/physpiano/link.log と engine.log"
