"""以前(2026-11-27 まで)の既定に戻す。以前のコミットとビット単位で比べるテスト用。

    import legacy_defaults
    legacy_defaults.pin()   # 音色の版 1・響板 v1・弦の非線形なし・ストレッチなし

今の既定(値は defaults.py。版 7・響板 v10・非線形 "physical3"・ストレッチ 1)は tests_defaults.py で確かめる。
pin() はモジュールの名前(params.TONE_VERSION など。起動時に defaults.py からコピーしたもの)を書き換える。
属性がない古い版のモジュールに対して呼んでも害はない(使われない属性が増えるだけ)。
"""
from __future__ import annotations

from contextlib import contextmanager

LEGACY = {"params.TONE_VERSION": 1, "body.BOARD": "v1", "strings.NONLINEAR": False, "tuning.DEFAULT_STRETCH": 0.0}


_SAVED: dict = {}


def pin():
    import importlib
    for name, value in LEGACY.items():
        mod, attr = name.split(".")
        m = importlib.import_module(mod)
        _SAVED.setdefault(name, getattr(m, attr, None))
        setattr(m, attr, value)


@contextmanager
def current():
    """pin() の中で、一時的に今の既定に戻す(今の既定の音を前提にした確認、例: 音量の較正)。"""
    import importlib
    now = {}
    for name, value in _SAVED.items():
        mod, attr = name.split(".")
        m = importlib.import_module(mod)
        now[name] = getattr(m, attr)
        setattr(m, attr, value)
    try:
        yield
    finally:
        for name, value in now.items():
            mod, attr = name.split(".")
            setattr(importlib.import_module(mod), attr, value)
