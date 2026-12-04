"""python -m engine [--port 47110] [--fs 48000] [--threads N] [--no-audio] [--headless] [--idle-exit S] [--allow-origin URL ...]"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import urllib.error
import urllib.request


def running_engine() -> dict | None:
    """engine.json のエンジンが答えれば、その中身。numba などを読み込む前に調べる(二重に起動しない)"""
    from engine import state_dir
    p = state_dir() / "engine.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        req = urllib.request.Request(f"http://127.0.0.1:{int(d['port'])}/link/status?instance=-",
                                     headers={"X-Physpiano-Token": str(d.get("token", ""))})
        urllib.request.urlopen(req, timeout=1.5).close()
        return d
    except urllib.error.HTTPError:
        return d      # 答えた(token が古いなど)。エンジンはいる
    except Exception:
        return None


def main(argv=None):
    # 出力がパイプのとき、Windows の Python は ANSI のコードページで書く。英語の Windows(GitHub の windows-latest も)は
    # cp1252 なので、日本語を print すると UnicodeEncodeError で落ちる(--help の説明も)。エンコーディングは変えず、
    # 表せない字だけ \uXXXX にして続ける(--headless は下で utf-8 にする)。確かめるのは tests_link.py
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(errors="backslashreplace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="python -m engine", description="physpiano のエディタ用エンジン(HTTP + WebSocket)")
    ap.add_argument("--port", type=int, default=None, help="ポート(省くと 47110 から空いているもの)")
    ap.add_argument("--fs", type=int, default=None, help="サンプルレート(省くと出力装置の既定。装置がなければ 44100)")
    ap.add_argument("--threads", type=int, default=None, help="計算に使うスレッドの総数(省くと コア数 − 2)")
    ap.add_argument("--no-audio", action="store_true", help="音声の出力装置を使わない(再生・試聴は error を返す)")
    ap.add_argument("--static", default=None, help="画面の静的ファイルの場所(省くと editor/dist)")
    ap.add_argument("--allow-origin", action="append", default=[], help="WebSocket を許す Origin を足す(開発用。例 http://localhost:5173)")
    ap.add_argument("--no-low-priority", action="store_true", help="プロセスの優先度を下げない")
    ap.add_argument("--headless", action="store_true",
                    help="physpiano Link から起動するとき。もう動いているエンジンがあれば何もせず終わる。"
                         "Link も画面もいなくなって --idle-exit 秒たったら終わる")
    ap.add_argument("--write-install", action="store_true",
                    help="install.json(Link がエンジンを起動する方法)を「この python で、このリポジトリから」に書き直して終わる"
                         "(インストールの手順で使う)")
    ap.add_argument("--idle-exit", type=float, default=None,
                    help="Link も画面もつながっていない時間がこれだけ続いたら終わる(秒。--headless では既定 90、0 で終わらない)")
    a = ap.parse_args(argv)

    if a.write_install:
        from engine import ROOT, state_dir
        p = state_dir() / "install.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"command": [sys.executable, "-m", "engine", "--headless"], "cwd": str(ROOT)},
                                ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"書いた: {p}")
        print(f"  Link はエンジンを {sys.executable} -m engine --headless(cwd {ROOT})で起動する")
        return

    if a.headless:
        # Link が出力を engine.log に向けている。1 行ずつ書く(落ちたときに最後の行が残るように)
        for f in (sys.stdout, sys.stderr):
            try:
                f.reconfigure(encoding="utf-8", line_buffering=True)
            except Exception:
                pass
        if a.port is None:
            d = running_engine()
            if d is not None:
                print(f"physpiano engine: もう動いている(pid {d.get('pid')}, port {d.get('port')})ので終わる")
                return
    idle = a.idle_exit if a.idle_exit is not None else (90.0 if a.headless else 0.0)

    from . import threads
    threads.configure(a.threads, lower_priority=not a.no_low_priority)   # numba を import する前に
    sys.setswitchinterval(0.002)   # 音声のコールバックが GIL を長く待たないように
    from .server import serve
    try:
        asyncio.run(serve(fs=a.fs, audio=not a.no_audio, port=a.port, static_dir=a.static,
                          allow_origins=a.allow_origin, headless=a.headless, idle_exit=idle))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
