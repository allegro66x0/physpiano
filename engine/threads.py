"""スレッドの総数を1か所で決める(docs/app_design.md §3.5)。

- 既定は コア数 − 2(DAW や画面の分を残す)。最低 1。
- 弦の計算のスレッドプール(render.py)、perform.WORKERS、numba の並列(共鳴弦の _run_coupled_par)が
  みなこの数を使う。numba の上限は環境変数 NUMBA_NUM_THREADS で、numba を import する前に決める
  必要があるので、`configure()` は perform・strings などを import する前に呼ぶ(engine/__main__.py)。
- numba の set_num_threads はスレッドごとの設定なので、numba の並列関数を呼ぶスレッドの頭で
  `apply_numba()` を呼ぶ。
- エンジンのプロセスの優先度を下げる(Windows: BELOW_NORMAL)。DAW の音を途切れさせないため。
  音声のコールバックのスレッドは PortAudio が自分で優先度を上げる。
"""
from __future__ import annotations

import os
import sys

_N: int | None = None


def default_threads() -> int:
    return max(1, (os.cpu_count() or 1) - 2)


def configure(n: int | None = None, lower_priority: bool = True) -> int:
    """スレッドの総数を決める。numba を import する前に呼ぶこと(後でもよいが、上限はコア数のまま)。"""
    global _N
    _N = max(1, int(n)) if n else default_threads()
    if "numba" not in sys.modules:
        os.environ["NUMBA_NUM_THREADS"] = str(_N)
    import perform
    perform.WORKERS = _N
    if lower_priority:
        _lower_priority()
    return _N


def count() -> int:
    return _N if _N is not None else default_threads()


def apply_numba():
    """呼んだスレッドの numba の並列数を count() にする(上限を超える値は丸める)。"""
    import numba
    n = min(count(), numba.config.NUMBA_NUM_THREADS)
    numba.set_num_threads(max(1, n))


def _lower_priority():
    try:
        if sys.platform == "win32":
            import ctypes
            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            h = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.kernel32.SetPriorityClass(h, BELOW_NORMAL_PRIORITY_CLASS)
        else:
            os.nice(5)
    except Exception:
        pass
