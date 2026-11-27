"""音色のバランスの直し(版 4・響板 v3・共鳴弦の loss2・nonlinear "soft")の確認。  python tests_balance.py

1. 既定(版 1・響板 v1・非線形なし)が、直しを入れる前のコミット(ae89824)とビット単位で同じ
   (そのコミットのファイルを一時フォルダに書き出し、別のプロセスで同じ計算をして比べる):
   NoteParams の値(版 1〜3)、共鳴弦のモード、to_audio(v1・v2)、ペダルありの演奏(共鳴弦込み)
2. 版 4 のハンマー: 質量・フェルト・指数は版 1 と同じで、打弦位置だけ版 2(1/8.6)
3. 響板 v3: 有限、1.6 kHz より上の高さが v1 と同じか少し低い(v2 は +3 dB)、131 Hz のモードの山が v2 より低い
4. 共鳴弦の loss2: 基音と f_high のモードの減衰は loss2 なしと同じ(1 % 以内)、中くらいの倍音は短くなる、
   弾いた弦の減衰層(strings.end_loss_layer)の倍音ごとの損失と形が合う
5. 共鳴弦の sym_tune2: 倍音の周波数が弾いた弦(差分法の格子)の倍音と 0.3 セント以内(版 1 は基音が f0·√(1+B))
6. nonlinear "soft" = 両方 + long_gain LONG_GAIN_SOFT
"""
from __future__ import annotations

import math
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

import body
import params
import strings
from params import FS, NoteParams
from perform import Note, render_performance
from strings import default_bridge, end_loss_layer, end_loss_modal, internal_params, tune_scheme
from sympathetic import build_bank, piano_keys
import legacy_defaults  # noqa: E402  以前の既定(版 1・響板 v1・非線形なし・ストレッチなし)で比べる
legacy_defaults.pin()

REF_COMMIT = "ae89824"
HERE = Path(__file__).resolve().parent
FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


# 参照のプロセスと今のプロセスで同じことをする
JOB = r'''
import sys, numpy as np
sys.path.insert(0, sys.argv[1])
try:
    import legacy_defaults; legacy_defaults.pin()
except ImportError:
    pass
from params import NoteParams
import body
from strings import render_note
from sympathetic import build_bank, piano_keys
from perform import Note, render_performance
out = {}
for f0 in (27.5, 41.2, 65.41, 98.0, 130.81, 261.63, 1046.5):
    for tone in (1, 2, 3):
        p = NoteParams(f0, tone=tone)
        out[f"np_{f0}_{tone}"] = np.array([p.M_H, p.K_H, p.alpha_H, p.x_hammer, p.T60_low, p.T60_high, p.B])
_, f0s = piano_keys()
bk = build_bank(f0s)
out["bank_r"] = bk.r_free; out["bank_c"] = bk.cos_th; out["bank_g"] = bk.gain
x = render_note(97.99886, 2.5, 1.2)
for b in ("v1", "v2"):
    out["aud_" + b] = body.to_audio(x, f0=97.99886, board=b, wet=0.3, tail=True, normalize=False)
notes = [Note(0.0, 65.406, 3.0, 0.8), Note(0.0, 130.81, 2.0, 0.8), Note(0.1, 196.0, 2.0, 0.8), Note(0.5, 261.63, 2.0, 0.4)]
out["perf"] = render_performance(notes, [(0.0, 1.0), (1.0, 0.0)], tail=0.6, normalize=False)
np.savez(sys.argv[2], **out)
'''


def run_job(src_dir, out_path):
    d = Path(tempfile.mkdtemp(prefix="physpiano_bal_"))
    job = d / "job.py"
    job.write_text(JOB, encoding="utf-8")
    subprocess.run([sys.executable, str(job), str(src_dir), str(out_path)], check=True, cwd=str(d))
    return dict(np.load(out_path))


def test_bitexact():
    try:
        files = subprocess.run(["git", "ls-tree", "--name-only", REF_COMMIT], cwd=HERE, capture_output=True,
                               check=True, text=True).stdout.split()
    except Exception as e:  # noqa: BLE001
        print(f"skip: 参照のコミットを git から読めない({e})")
        return
    ref = Path(tempfile.mkdtemp(prefix="physpiano_ref_"))
    for name in files:
        if name.endswith(".py"):
            (ref / name).write_bytes(subprocess.run(["git", "show", f"{REF_COMMIT}:{name}"], cwd=HERE,
                                                    capture_output=True, check=True).stdout)
    # 今のファイルも一時フォルダに写してから回す(numba の cache=True のキャッシュは、fastmath・parallel の
    # 関数で、別のときにコンパイルしたものだと丸めが 1e-13 ほど変わることがある。両方とも新しくコンパイルして比べる)
    now = Path(tempfile.mkdtemp(prefix="physpiano_now_"))
    for f in HERE.glob("*.py"):
        (now / f.name).write_bytes(f.read_bytes())
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_out_"))
    a = run_job(ref, tmp / "ref.npz")
    b = run_job(now, tmp / "now.npz")
    bad = [k for k in a if not (a[k].shape == b[k].shape and np.array_equal(a[k], b[k]))]
    check(not bad and set(a) == set(b), f"既定 = {REF_COMMIT} とビット単位で同じ(NoteParams 版 1〜3、共鳴弦、"
                                        f"to_audio v1/v2、ペダルありの演奏){'  違う: ' + ', '.join(bad) if bad else ''}")


def test_tone4():
    for f0 in (32.7, 55.0, 98.0, 130.81, 261.63, 523.25):
        p1, p4 = NoteParams(f0, tone=1), NoteParams(f0, tone=4)
        same = (p1.M_H, p1.K_H, p1.alpha_H) == (p4.M_H, p4.K_H, p4.alpha_H)
        xh = math.isclose(p4.x_hammer, params._XH2(f0))
        check(same and xh and p4.loss2 and p4.strike_spread == 0.15e-3,
              f"版 4 @ {f0:.1f} Hz: ハンマーは版 1、打弦位置 {p4.x_hammer:.4f}(版 1 {p1.x_hammer:.4f})")
    check(NoteParams(98.0, tone=4, strike=0.9).x_hammer == params._XH2(98.0) * 0.9, "版 4: strike の倍率も効く")


def test_board_v3():
    nfft = 1 << 18
    fr = np.fft.rfftfreq(nfft, 1 / FS)

    def db(board):
        h = body._soundboard_pair(FS, 7, board=board).mean(axis=1)
        return 20 * np.log10(np.abs(np.fft.rfft(h, nfft)) + 1e-30)

    d1, d2, d3 = db("v1"), db("v2"), db("v3")
    check(bool(np.all(np.isfinite(d3))), "v3 の響板が有限")
    m = (fr > 1600) & (fr < 6000)
    pw = lambda d: 10 * np.log10(np.mean(10 ** (d[m] / 10)))
    print(f"     1.6〜6 kHz の高さ(v1 との差): v2 {pw(d2) - pw(d1):+.1f} dB、v3 {pw(d3) - pw(d1):+.1f} dB")
    check(-3.0 < pw(d3) - pw(d1) < 0.5, "v3 の 1.6〜6 kHz は v1 と同じか少し低い(−3〜+0.5 dB)")
    check(pw(d2) - pw(d1) > 2.0, "(参考)v2 の 1.6〜6 kHz は v1 より 2 dB 以上高い")
    i = np.argmin(abs(fr - 131.0))
    print(f"     131 Hz のモードの山(v1 との差): v2 {d2[i] - d1[i]:+.1f}、v3 {d3[i] - d1[i]:+.1f} dB"
          f"(v3 はこのうち約 +2.5 dB が低音の深みの音量合わせ)")
    check(d3[i] - d1[i] < d2[i] - d1[i] - 2.0, "v3 は 131 Hz の山が v2 より 2 dB 以上低い")
    check(body.knock_gain(261.63, board="v3") == 0.25 and body.knock_gain(98.0, board="v3") == 1.0,
          "v3 のノック: 低音 1、C4 で 0.25")
    y = body.to_audio(strings.render_note(97.99886, 2.0, 1.0), f0=97.99886, board="v3", normalize=False)
    check(bool(np.all(np.isfinite(y))), "v3 の to_audio が有限")


def test_bank_loss2():
    f0s = np.array([65.406, 97.99886, 130.81])
    b0 = build_bank(f0s, loss2=False)
    b1 = build_bank(f0s, loss2=True)
    check(np.array_equal(b0.r_free, build_bank(f0s).r_free), "build_bank 既定(版 1)= loss2=False")
    T60 = lambda r: 3 * math.log(10) / (-np.log(r) * FS)
    for g, f0 in enumerate(f0s):
        p = NoteParams(float(f0))
        n_str = len(strings.unison_layout(p.f0, p.n_strings))
        m = np.nonzero(b0.group == g)[0]
        nk = len(m) // n_str           # 1本目の弦のモード(倍音 1, 2, …)
        t0, t1 = T60(b0.r_free[m[:nk]]), T60(b1.r_free[m[:nk]])
        nh = int(max(p.f_high, 2 * f0) / f0)
        ok_ends = abs(t1[0] / t0[0] - 1) < 0.01 and (nh > nk or abs(t1[nh - 1] / t0[nh - 1] - 1) < 0.05)
        mid = slice(2, min(9, nk))
        shorter = bool(np.all(t1[mid] < t0[mid]))
        print(f"     {f0:.1f} Hz の共鳴弦の T60 [s](倍音 1〜8): 今 " + " ".join(f"{x:.1f}" for x in t0[:8]) +
              " / loss2 " + " ".join(f"{x:.1f}" for x in t1[:8]))
        check(ok_ends and shorter, f"共鳴弦の loss2 @ {f0:.1f} Hz: 基音と f_high は同じ、倍音 3〜9 は短い")
        # 弾いた弦(格子の減衰層)と同じ形か: 倍音ごとの足した損失を比べる
        ip = internal_params(p)
        br = default_bridge(p.f0, p, n_str)
        sc = tune_scheme(ip)
        prof, s0d, s1d = end_loss_layer(p, sc, br)
        N = sc.N
        lg = np.arange(N + 1)
        n = np.arange(1, 13)
        u_d = (2.0 / N) * (np.sin(np.pi * np.outer(n, lg) / N) ** 2) @ prof
        gamma = 2 * p.f0
        kappa = gamma * math.sqrt(p.B) / math.pi
        s0, s1 = strings._loss_coeffs(gamma, kappa, ip.T60_low, p.f0, ip.T60_high, max(p.f_high, 2 * p.f0))
        _, _, extra = end_loss_modal(ip, br, gamma, kappa, s0, s1)
        u_m = np.array([extra(k) for k in n])
        rel = np.max(np.abs(u_m - u_d)) / np.max(u_d)
        check(rel < 0.1, f"共鳴弦の足す損失が弾いた弦の減衰層と合う @ {f0:.1f} Hz(最大のずれ {100 * rel:.1f} %)")


def test_bank_tune2():
    """共鳴弦の倍音の周波数(sym_tune2)が、弾いた弦の差分法の倍音(測った値)と合う。"""
    from sympathetic import _grid_partials
    nfft = 1 << 21
    for f0, ns in ((523.25, (1, 2, 4)), (1046.5, (1, 2, 3)), (2093.0, (1, 2))):
        p = NoteParams(f0)
        ip = internal_params(p)
        x = strings.render_note(f0, 2.0, 2.0, params=p, detune_cents=[0.0])[int(0.1 * FS):]
        X = np.abs(np.fft.rfft(x * np.hanning(len(x)), nfft))
        fr = np.fft.rfftfreq(nfft, 1 / FS)
        os_ = tune_scheme(ip).os
        fg = _grid_partials(ip, f0, FS, os_, max(ns))
        errs_new, errs_old = [], []
        for n in ns:
            fo = n * f0 * math.sqrt(1 + p.B * n * n)
            m = (fr > fo * 0.98) & (fr < fo * 1.02)
            i = np.nonzero(m)[0][np.argmax(X[m])]
            a, b, c = np.log(X[i - 1:i + 2])
            fpk = fr[i] + 0.5 * (a - c) / (a - 2 * b + c) * (fr[1] - fr[0])
            errs_new.append(1200 * math.log2(fg[n - 1] / fpk))
            errs_old.append(1200 * math.log2(fo / fpk))
        print(f"     {f0:.0f} Hz の倍音 {ns}: 共鳴弦 − 弾いた弦 [セント] 今 " + " ".join(f"{e:+.2f}" for e in errs_old) +
              " / sym_tune2 " + " ".join(f"{e:+.2f}" for e in errs_new))
        check(max(abs(e) for e in errs_new) < 0.3, f"共鳴弦の sym_tune2 @ {f0:.0f} Hz: 弾いた弦の倍音と 0.3 セント以内")
    b1 = build_bank([1046.5], tune2=False)
    check(np.array_equal(b1.cos_th, build_bank([1046.5]).cos_th), "build_bank 既定(版 1)= tune2=False")


def test_soft():
    c = strings.nonlinear_config("soft")
    check(c.tension and c.longitudinal and c.long_gain == strings.LONG_GAIN_SOFT, 'nonlinear "soft" = 両方 + 弱めた long')


def test_perform_v4():
    notes = [Note(0.0, 65.406, 2.0, 0.6), Note(0.0, 98.0, 2.0, 0.6)]
    kw = dict(length=1.2, normalize=False, tail=0.2)
    a = render_performance(notes, [(0.0, 1.0)], tone={"tone": 4}, board="v3", **kw)
    b = render_performance(notes, [(0.0, 1.0)], tone={"tone": 1}, board="v3", **kw)
    check(bool(np.all(np.isfinite(a))) and not np.allclose(a, b), "演奏: 版 4 + v3(共鳴弦にも loss2)が有限で版 1 と違う")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    test_bitexact()
    test_tone4()
    test_board_v3()
    test_bank_loss2()
    test_bank_tune2()
    test_soft()
    test_perform_v4()
    print("\n" + ("全部 ok" if not FAILS else f"{len(FAILS)} 件 FAIL"))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
