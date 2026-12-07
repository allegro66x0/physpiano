"""書き出しの高速化で音が変わっていないことの確認と、前後の時間。  python tests_speed.py

参照には、高速化する前の numba の関数(strings._simulate と sympathetic._run_coupled)をそのまま
写したもの(_simulate_ref・_run_coupled_ref)を使い、音も1つずつ順に計算する。
同じ入力で、正規化する前の配列の相対 RMS 誤差 ‖新 − 参照‖ / ‖参照‖ が TOL 以下であることを確かめる。

ずれる理由(どれも近似ではなく、浮動小数の丸めの順番が変わるだけ):
  - 弦: 半陰的な係数で割る代わりに逆数を掛ける(1 回あたり 1e-16)。ボルトのビビりのように
    当たったり離れたりする物体があると丸めのずれが育つので、そのときは以前と同じ割り算にしてあり、
    結果はビット単位で同じになる(test_strings で確かめる)
  - 共鳴弦: fastmath で和の順番が変わる・出力係数を状態に掛けておく・ブロックごとに
    「入力なしの応答 + インパルス応答のたたみ込み」に分けて並列に解く(式としては厳密に同じ)
  - 音ごとの並列化は足す順番を変えないので、1つずつ計算したときとビット単位で同じ
"""
from __future__ import annotations

import math
import time

import numpy as np
from numba import njit

import perform
import strings
import sympathetic
from params import FS, Prep
from perform import Note, render_performance
import legacy_defaults  # noqa: E402  以前の既定(版 1・響板 v1・非線形なし・ストレッチなし)で比べる
legacy_defaults.pin()

TOL = 1e-6


def rel_rms(a, ref):
    return float(np.sqrt(np.sum((a - ref) ** 2) / max(np.sum(ref**2), 1e-300)))


# ----------------------------------------------------------------------------
# 参照: 高速化する前の numba の関数(9be5294 のまま)
# ----------------------------------------------------------------------------
@njit(cache=True)
def _simulate_ref(S, Ns, nsteps, k, hs, g2s, kap2s, s0s, s1s, s0rels, rel_step, m_s,
                  ga, gb,
                  c_str, c_idx, c_w, c_m, c_K, c_a, c_gap, c_R, c_one, c_beta, c_y, c_y1, n_hammer,
                  Mb, Kb, Rb, os):
    Nmax = 0
    for s in range(S):
        if Ns[s] > Nmax:
            Nmax = Ns[s]
    u = np.zeros((S, Nmax + 1))
    u1 = np.zeros((S, Nmax + 1))
    un = np.zeros((S, Nmax + 1))
    wu = np.zeros((S, Nmax + 1))
    wu1 = np.zeros((S, Nmax + 1))
    D = np.ones((S, Nmax + 1))
    out = np.zeros(nsteps // os + 1)
    hf = np.zeros(nsteps // os + 1)

    C = c_idx.shape[0]
    y = c_y.copy()
    y1 = c_y1.copy()

    w = 0.0
    w1 = 0.0
    bA = Mb / (k * k) + 0.5 * Kb + 0.5 * Rb / k
    T = np.zeros(S)
    for s in range(S):
        T[s] = m_s * g2s[s]

    oi = 0
    for n in range(nsteps):
        released = n >= rel_step
        for s in range(S):
            N = Ns[s]
            h = hs[s]
            ih2 = 1.0 / (h * h)
            gk2 = g2s[s] * k * k
            kk2 = kap2s[s] * k * k
            s1 = s1s[s]
            s0k = (s0rels[s] if released else s0s[s]) * k
            u[s, N] = w
            for l in range(1, N):
                wu[s, l] = (u[s, l + 1] - 2 * u[s, l] + u[s, l - 1]) * ih2
            wu[s, 0] = 0.0
            wu[s, N] = 0.0
            for l in range(1, N):
                ww = (wu[s, l + 1] - 2 * wu[s, l] + wu[s, l - 1]) * ih2
                A = 2 * u[s, l] + gk2 * wu[s, l] - kk2 * ww + 2 * s1 * k * (wu[s, l] - wu1[s, l])
                D[s, l] = 1 + s0k + ga[s, l] + gb[s, l]
                un[s, l] = (A - (1 - s0k + ga[s, l] - gb[s, l]) * u1[s, l]) / D[s, l]

        F_hammer = 0.0
        for i in range(C):
            s = c_str[i]
            j = c_idx[i]
            cw0 = c_w[i]
            cw1 = 1.0 - cw0
            cell = m_s * hs[s]
            yfree = 2 * y[i] - y1[i]
            dfree = yfree - (cw0 * un[s, j] + cw1 * un[s, j + 1])
            dm = y1[i] - (cw0 * u1[s, j] + cw1 * u1[s, j + 1])
            M = k * k * (cw0 * cw0 / (cell * D[s, j]) + cw1 * cw1 / (cell * D[s, j + 1]) + 1 / c_m[i])
            F = strings._solve_contact(dfree, dm, M, c_K[i], c_a[i], c_gap[i], c_R[i], k, c_one[i], c_beta[i])
            un[s, j] += k * k * F * cw0 / (cell * D[s, j])
            un[s, j + 1] += k * k * F * cw1 / (cell * D[s, j + 1])
            y1[i] = y[i]
            y[i] = yfree - k * k * F / c_m[i]
            if i < n_hammer:
                F_hammer += F / n_hammer

        Fs = 0.0
        for s in range(S):
            Fs += T[s] * (u[s, Ns[s] - 1] - w) / hs[s]
        wn = (Mb * (2 * w - w1) / (k * k) - 0.5 * Kb * w1 + 0.5 * Rb * w1 / k + Fs) / bA
        w1 = w
        w = wn
        for s in range(S):
            un[s, Ns[s]] = w

        if n % os == 0:
            Fo = 0.0
            for s in range(S):
                Fo += T[s] * (un[s, Ns[s] - 1] - w) / hs[s]
            out[oi] = Fo
            hf[oi] = F_hammer
            oi += 1

        for s in range(S):
            for l in range(Ns[s] + 1):
                u1[s, l] = u[s, l]
                u[s, l] = un[s, l]
                wu1[s, l] = wu[s, l]
    return out, hf


@njit(cache=True)
def _run_coupled_ref(F_played, k, M, R, K, group, cos_th, r_free, gain, sig_damp, engage, gate, block):
    n = F_played.shape[0]
    Mn = group.shape[0]
    s = np.zeros(Mn)
    s1 = np.zeros(Mn)
    c1 = np.zeros(Mn)
    c2 = np.zeros(Mn)
    gi = np.zeros(Mn)
    act = np.zeros(Mn, dtype=np.int64)
    out = np.zeros(n)
    k2 = k * k
    y = 0.0
    v = 0.0
    Fs = 0.0
    nb = (n + block - 1) // block
    for b in range(nb):
        na = 0
        for m in range(Mn):
            g = group[m]
            e = engage[g, b]
            gin = gate[g, b] * k2
            if gin == 0.0 and abs(s[m]) + abs(s1[m]) < 1e-15:
                s[m] = 0.0
                s1[m] = 0.0
                continue
            r = r_free[m] * math.exp(-e * sig_damp[g] * k)
            c1[m] = 2 * r * cos_th[m]
            c2[m] = r * r
            gi[m] = gin
            act[na] = m
            na += 1
        i0 = b * block
        i1 = min(n, i0 + block)
        for i in range(i0, i1):
            vn = (v + k * (F_played[i] + Fs - K * y) / M) / (1 + k * R / M)
            a = (vn - v) / k
            v = vn
            y += k * v
            Fs = 0.0
            for j in range(na):
                m = act[j]
                xn = c1[m] * s[m] - c2[m] * s1[m] + gi[m] * a
                s1[m] = s[m]
                s[m] = xn
                Fs -= gain[m] * xn
            out[i] = Fs
    return out


def _sym_args(bank, fs=FS, resonance=1.0):
    k = 1.0 / fs
    K = sympathetic.BRIDGE_M * (2 * math.pi * sympathetic.BRIDGE_F) ** 2
    return (k, sympathetic.BRIDGE_M, sympathetic.BRIDGE_R, K, bank.group, bank.cos_th, bank.r_free,
            resonance * bank.gain, bank.sig_damp)


def render_sympathetic_ref(F_played, bank, engage, gate, fs=FS, resonance=1.0):
    args = _sym_args(bank, fs, resonance)
    F = np.ascontiguousarray(F_played, dtype=np.float64)
    gt = np.ascontiguousarray(gate, dtype=np.float64)
    eg = np.ascontiguousarray(engage, dtype=np.float64)
    real = _run_coupled_ref(F, *args, eg, gt, sympathetic.BLOCK)
    if np.all(eg >= 1.0):
        return np.zeros_like(real)
    base = _run_coupled_ref(F, *args, np.ones_like(eg), gt, sympathetic.BLOCK)
    return real - base


class reference:
    """with reference(): の中では、高速化する前の関数で1音ずつ順に計算する。"""

    def __enter__(self):
        self.saved = (strings._simulate, perform.render_sympathetic, perform.WORKERS)
        # 駒から見た響板のモード(bm_m・bm_k・bm_c。長さ 0 のとき)と exact_div を落とす
        strings._simulate = lambda *a: _simulate_ref(*(a[:30] + a[33:34]))
        perform.render_sympathetic = render_sympathetic_ref
        perform.WORKERS = 1

    def __exit__(self, *exc):
        strings._simulate, perform.render_sympathetic, perform.WORKERS = self.saved


# ----------------------------------------------------------------------------
# 代表的な演奏: 和音の進行(I − vi − IV − V − I)+ 旋律 + 和音ごとに踏み替えるサスティンペダル
# ----------------------------------------------------------------------------
def midi(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def song():
    prog = [(48, [60, 64, 67]), (45, [57, 60, 64]), (41, [57, 60, 65]), (43, [55, 59, 62, 67]),
            (36, [60, 64, 67, 72])]
    notes, pedal = [], []
    for i, (bass, ch) in enumerate(prog):
        t = i * 2.4
        notes.append(Note(t, midi(bass), 2.5, 2.2))
        notes.append(Note(t, midi(bass - 12), 2.0, 2.2))
        for m in ch:
            notes.append(Note(t + 0.02, midi(m), 2.0, 1.0))
        for j, m in enumerate((ch[-1] + 12, ch[-1] + 7)):
            notes.append(Note(t + 0.8 + 0.6 * j, midi(m), 1.8, 0.4))
        pedal += [(t + 0.05, 1.0), (t + 2.35, 0.0)]
    pedal[-1] = (12.0, 0.0)
    return notes, pedal


# ----------------------------------------------------------------------------
# テスト
# ----------------------------------------------------------------------------
def test_strings():
    """1音(複弦・単弦・高音・ソフトペダル・プリペアド)。ビビりはビット単位で同じ。"""
    cases = [
        (261.63, 2.0, 1.5, dict(hold=0.7)),
        (32.7, 3.0, 1.0, dict()),
        (82.4, 5.0, 1.0, dict(hold=0.5)),
        (3520.0, 1.0, 0.8, dict(hold=0.3)),
        (440 * 2 ** (1 / 48), 0.5, 1.0, dict(una_corda=1.0)),
        (130.81, 3.0, 1.0, dict(preps=(Prep(pos=0.31, K=3e4, R=0.8),), una_corda=0.4)),
        (130.81, 3.0, 1.0, dict(preps=(Prep(pos=0.23, mass=4e-3, Kc=3e5, Rc=0.05),))),
        (130.81, 3.0, 1.0, dict(preps=(Prep(pos=0.17, mass=2e-3, Kc=2e5, Rc=0.02, gap=3e-5),))),
    ]
    worst = 0.0
    for f0, v, d, kw in cases:
        new = strings.render_note(f0, v, d, **kw)
        with reference():
            ref = strings.render_note(f0, v, d, **kw)
        e = rel_rms(new, ref)
        assert len(new) == len(ref) and e < TOL, (f0, kw, e)
        worst = max(worst, e)
        if any(q.mass > 0 for q in kw.get("preps", ())):
            assert np.array_equal(new, ref), (f0, kw)
    print(f"    弦: 相対 RMS 誤差 最大 {worst:.1e}")


def test_sympathetic():
    """共鳴弦だけ(並列版と、スレッドが少ないときの版の両方)。長さが BLOCK で割り切れない場合も。"""
    notes, pedal = song()
    cap = {}

    def grab(F, bank, engage, gate, fs, res):
        cap.update(F=F, bank=bank, engage=engage, gate=gate)
        return np.zeros(len(F))

    saved = perform.render_sympathetic
    perform.render_sympathetic = grab
    try:
        render_performance(notes[:12], pedal[:4], length=5.0)
    finally:
        perform.render_sympathetic = saved
    bank = cap["bank"]
    worst = 0.0
    for n in (cap["F"].shape[0], 12345, 5007):
        nb = (n + sympathetic.BLOCK - 1) // sympathetic.BLOCK
        F, eg, gt = cap["F"][:n], cap["engage"][:, :nb], cap["gate"][:, :nb]
        ref = render_sympathetic_ref(F, bank, eg, gt)
        new = sympathetic.render_sympathetic(F, bank, eg, gt)
        saved_min = sympathetic.PAR_MIN_THREADS
        sympathetic.PAR_MIN_THREADS = 1 << 30   # スレッドが少ないときの版
        try:
            seq = sympathetic.render_sympathetic(F, bank, eg, gt)
        finally:
            sympathetic.PAR_MIN_THREADS = saved_min
        assert np.any(ref != 0)
        for x in (new, seq):
            e = rel_rms(x, ref)
            assert e < TOL, (n, e)
            worst = max(worst, e)
    print(f"    共鳴弦: 相対 RMS 誤差 最大 {worst:.1e}")


def test_performance():
    """演奏全体(正規化前のステレオ)。前後の時間も出す。"""
    notes, pedal = song()
    render_performance(notes[:3], pedal[:2], length=1.0)  # numba のコンパイルを済ませる
    with reference():
        render_performance(notes[:3], pedal[:2], length=1.0)
        t = time.perf_counter()
        ref = render_performance(notes, pedal, normalize=False)
        t_ref = time.perf_counter() - t
    t = time.perf_counter()
    new = render_performance(notes, pedal, normalize=False)
    t_new = time.perf_counter() - t
    e = rel_rms(new, ref)
    print(f"    {len(notes)} 音・{len(ref) / FS:.1f} s の演奏: 前 {t_ref:.2f} s → 後 {t_new:.2f} s"
          f"(×{t_ref / t_new:.1f})、相対 RMS 誤差 {e:.1e}")
    assert e < TOL, e
    # 音ごとの並列化は足す順番を変えないので、1つずつ計算してもビット単位で同じ
    saved = perform.WORKERS
    perform.WORKERS = 1
    try:
        one = render_performance(notes, pedal, normalize=False)
    finally:
        perform.WORKERS = saved
    assert np.array_equal(one, new)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
