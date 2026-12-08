"""physpiano のエディタ用エンジン(docs/app_design.md の「A: エンジン ①」)。

    python -m engine                 # 127.0.0.1 で HTTP + WebSocket のサーバーを立てる

中身:
    project.py  プロジェクト(physpiano/1)の検査と、拍 → 秒・ペダル・音律・仕込み・整音の読み替え
    render.py   書き出し(音ごとの弦のキャッシュ → 共鳴弦 → 響板・部屋)。変更のたびに全体を計算し直す
    draft.py    下書き(鍵 × 強さ 5 段 × 4 秒の力)。本番がない区間と試聴で使う
    player.py   スタンドアロン再生(sounddevice)
    server.py   HTTP + WebSocket(aiohttp)。§4 のメッセージ
    linkapi.py  physpiano Link とのつなぎ(共有バッファ + HTTP。§6.1)
    take.py     TAKE(DAW のトラックに置く BWF の wav を書く。§6.2)
    threads.py  スレッドの総数を1か所で決める(numba の set_num_threads も)

リポジトリの直下のモジュール(perform・strings・body …)を import するので、リポジトリの直下から起動する
(`python -m engine`)。直下でないところから import されたときのために、ここで sys.path に足しておく。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ENGINE_VERSION = "0.5.0"  # 0.5: 音色の版 7・響板 v10(UAD Ravel を測った値をなくした。2026-12-08)。0.4: 音色の版 6・響板 v8・非線形 physical3(2026-12-04)。0.3: 音色の版 5(高音のフェルト・音域ごとの二段減衰)。0.2: 版 4・響板 v3・非線形 soft・ストレッチ調律
PROTOCOL = 1

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def state_dir() -> Path:
    """Link と取り決めたフォルダ(engine.json・install.json・buffers/・link.log・engine.log)。Link の appDataDir と同じ場所。
    Windows: %LOCALAPPDATA%\\physpiano、Mac: ~/Library/Application Support/physpiano、ほか: ~/.local/share/physpiano。
    環境変数 PHYSPIANO_HOME があればそこ(試すとき用。Link も同じ変数を見る)"""
    home = os.environ.get("PHYSPIANO_HOME")
    if home:
        return Path(home)
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "physpiano"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "physpiano"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "physpiano"
