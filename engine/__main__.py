"""python -m engine [--port 47110] [--fs 48000] [--threads N] [--no-audio] [--allow-origin URL ...]"""
from __future__ import annotations

import argparse
import asyncio
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m engine", description="physpiano のエディタ用エンジン(HTTP + WebSocket)")
    ap.add_argument("--port", type=int, default=None, help="ポート(省くと 47110 から空いているもの)")
    ap.add_argument("--fs", type=int, default=None, help="サンプルレート(省くと出力装置の既定。装置がなければ 44100)")
    ap.add_argument("--threads", type=int, default=None, help="計算に使うスレッドの総数(省くと コア数 − 2)")
    ap.add_argument("--no-audio", action="store_true", help="音声の出力装置を使わない(再生・試聴は error を返す)")
    ap.add_argument("--static", default=None, help="画面の静的ファイルの場所(省くと editor/dist)")
    ap.add_argument("--allow-origin", action="append", default=[], help="WebSocket を許す Origin を足す(開発用。例 http://localhost:5173)")
    ap.add_argument("--no-low-priority", action="store_true", help="プロセスの優先度を下げない")
    a = ap.parse_args(argv)

    from . import threads
    threads.configure(a.threads, lower_priority=not a.no_low_priority)   # numba を import する前に
    sys.setswitchinterval(0.002)   # 音声のコールバックが GIL を長く待たないように
    from .server import serve
    try:
        asyncio.run(serve(fs=a.fs, audio=not a.no_audio, port=a.port, static_dir=a.static,
                          allow_origins=a.allow_origin))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
