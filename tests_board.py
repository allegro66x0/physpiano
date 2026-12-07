"""響板の版(body.BOARD / to_audio(board=))の確認。  python tests_board.py

1. 既定(board を渡さない = v1)の出力が、v2 を入れる前の body.py(3fe7ce3)とビット単位で同じ
   (参照は git show 3fe7ce3:body.py を一時ファイルに書いて読み込む。git がなければ飛ばす)
2. board="v1" を渡しても同じ。v2 を先に作っても(IR のキャッシュ)v1 は変わらない
3. body.BOARD = "v2" にすると、board を渡さない呼び出し(bridge_coupling・render_performance も)が v2 になる
4. v2 の響板: 有限、低中音域の谷が浅い(倍音が1本だけ消えない)、山は深い
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

import body
import perform
from params import FS
from perform import Note, render_performance
from strings import render_note
import legacy_defaults  # noqa: E402  以前の既定(版 1・響板 v1・非線形なし・ストレッチなし)で比べる
legacy_defaults.pin()

REF_COMMIT = "3fe7ce3"
HERE = Path(__file__).parent
FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def load_ref():
    try:
        src = subprocess.run(["git", "show", f"{REF_COMMIT}:body.py"], cwd=HERE, capture_output=True,
                             check=True).stdout
    except Exception as e:  # noqa: BLE001
        print(f"skip: 参照の body.py を git から読めない({e})")
        return None
    d = Path(tempfile.mkdtemp())
    p = d / "body_ref.py"
    p.write_bytes(src)
    spec = importlib.util.spec_from_file_location("body_ref", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def same(a, b):
    return a.shape == b.shape and np.array_equal(a, b)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    g2, c4 = 97.99886, 261.6256
    xg = render_note(g2, 2.5, 1.5)
    xc = render_note(c4, 2.5, 1.5)
    chord = xg + np.concatenate([np.zeros(2000), xc[:-2000]])
    cases = [
        ("G2 既定", xg, {}),
        ("G2 f0 あり wet=0", xg, dict(f0=g2, wet=0.0)),
        ("C4 f0 あり(ノック 0.25)", xc, dict(f0=c4)),
        ("和音 tail・正規化なし", chord, dict(tail=True, normalize=False)),
        ("つまみ(warmth・brightness・lid・width・room)", chord,
         dict(warmth_db=5.0, brightness=1.0, lid=0.5, width=1.3, room_size=0.8, wet=0.5)),
    ]
    ref = load_ref()
    outs = {}
    for name, x, kw in cases:
        y = body.to_audio(x, **kw)
        outs[name] = y
        if ref is not None:
            check(same(y, ref.to_audio(x, **kw)), f"既定 = 3fe7ce3 とビット単位で同じ: {name}")
    if ref is not None:
        for f0 in (55.0, 140.0, 151.0, 261.6, 1046.5):
            check(same(body.bridge_coupling(xc, f0), ref.bridge_coupling(xc, f0)),
                  f"bridge_coupling 既定 = 3fe7ce3: f0 {f0}")
        check(same(body._total_ir(FS, 0.3, 1.0, 1.0, 1.0, 0.0, 7, 3.0), ref._total_ir(FS, 0.3, 1.0, 1.0, 1.0, 0.0, 7, 3.0)),
              "_total_ir の位置引数の呼び方(engine/render.py の ir_len)= 3fe7ce3")
        # 共鳴弦あり(perform.body_part)の参照: 同じ組み立てを 3fe7ce3 の to_audio で
        Fs = np.random.default_rng(1).standard_normal(len(chord)) * 0.01
        y = perform.body_part(chord, Fs, FS, tail=True)
        Fd = perform.fftconvolve(Fs, perform._decorrelator(FS))[: len(Fs)]
        yr = ref.to_audio(chord, fs=FS, normalize=False, tail=True) + \
            ref.to_audio(Fd, fs=FS, normalize=False, tail=True, seed=7 + perform.SYM_SEED_OFFSET)
        check(same(y, yr), "perform.body_part(共鳴弦あり)既定 = 3fe7ce3")

    # v2 を作ってから v1(キャッシュの鍵が混ざらない)
    for name, x, kw in cases:
        body.to_audio(x, board="v2", **kw)
    for name, x, kw in cases:
        check(same(body.to_audio(x, board="v1", **kw), outs[name]), f"board='v1'(v2 のあと)= 既定: {name}")
    y2 = body.to_audio(xg, board="v2", f0=g2, wet=0.0)
    check(not np.allclose(y2, outs["G2 f0 あり wet=0"]), "v2 は v1 と違う音になる")
    check(bool(np.all(np.isfinite(y2))), "v2 の出力が有限")

    # 演奏: 既定 = board='v1'、BOARD='v2' = board='v2'
    notes = [Note(0.0, 65.406, 2.5, 0.8), Note(0.3, g2, 2.5, 0.8), Note(0.6, c4, 2.0, 0.5)]
    kw = dict(pedal=[(0.0, 1.0), (1.2, 0.0)], tail=0.5, normalize=False)
    pa = render_performance(notes, **kw)
    check(same(pa, render_performance(notes, board="v1", **kw)), "render_performance: 既定 = board='v1'")
    pv2 = render_performance(notes, board="v2", **kw)
    body.BOARD = "v2"
    try:
        check(same(render_performance(notes, **kw), pv2), "body.BOARD='v2' で render_performance の既定が v2")
        check(same(body.to_audio(xg, f0=g2, wet=0.0), y2), "body.BOARD='v2' で to_audio の既定が v2")
        check(same(body.bridge_coupling(xc, c4), body.bridge_coupling(xc, c4, board="v2")),
              "body.BOARD='v2' で bridge_coupling の既定が v2")
    finally:
        body.BOARD = "v1"
    check(same(body.to_audio(xg), outs["G2 既定"]), "BOARD を戻すと v1 に戻る")
    try:
        body.to_audio(xg, board="v99")
        check(False, "知らない board はエラー")
    except ValueError:
        check(True, "知らない board はエラー")

    # v2 の響板の形
    h = body._soundboard_pair(FS, 7, board="v2")
    H = np.fft.rfft(h[:, 0], 1 << 18)
    fr = np.fft.rfftfreq(1 << 18, 1 / FS)
    db = 20 * np.log10(np.abs(H) + 1e-300)
    dev = db - body._smooth_logdb(db, fr, frac=2)
    m = (fr >= 100) & (fr <= 600)
    lo, hi = np.percentile(dev[m], 0.1), np.percentile(dev[m], 99.9)
    print(f"     v2 の 100〜600 Hz の山谷: {lo:+.1f} / {hi:+.1f} dB(0.1 % / 99.9 % 点)")
    check(lo > -(body.V2_DIP_DB + 2.5), f"v2 の谷が浅い(> −{body.V2_DIP_DB + 2.5:.1f} dB)")
    check(hi > 7.0, "v2 の山が深い(> +7 dB)")

    print("\n" + ("全部 ok" if not FAILS else f"{len(FAILS)} 件 FAIL"))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
