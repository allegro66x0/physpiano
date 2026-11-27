"""physpiano のエディタ用エンジン(docs/app_design.md の「A: エンジン ①」)。

    python -m engine                 # 127.0.0.1 で HTTP + WebSocket のサーバーを立てる

中身:
    project.py  プロジェクト(physpiano/1)の検査と、拍 → 秒・ペダル・音律・仕込み・整音の読み替え
    render.py   書き出し(音ごとの弦のキャッシュ → 共鳴弦 → 響板・部屋)。変更のたびに全体を計算し直す
    draft.py    下書き(鍵 × 強さ 5 段 × 4 秒の力)。本番がない区間と試聴で使う
    player.py   スタンドアロン再生(sounddevice)
    server.py   HTTP + WebSocket(aiohttp)。§4 のメッセージ
    threads.py  スレッドの総数を1か所で決める(numba の set_num_threads も)

リポジトリの直下のモジュール(perform・strings・body …)を import するので、リポジトリの直下から起動する
(`python -m engine`)。直下でないところから import されたときのために、ここで sys.path に足しておく。
"""
from __future__ import annotations

import sys
from pathlib import Path

ENGINE_VERSION = "0.2.0"  # 0.2: 既定の音(版 4・響板 v3・非線形 soft)とストレッチ調律
PROTOCOL = 1

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
