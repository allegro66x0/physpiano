"""幾何学的な非線形(張力の揺れ・縦振動・ファントム倍音)の確認。  python tests_nonlinear.py

1) 既定(nonlinear=False)はビット単位で以前と同じ: 非線形を入れる前の strings._simulate
   (3fe7ce3 のまま)を _simulate_prev に写し、tests_speed.py と同じ形で差し替えて比べる。
   1音(複弦・単弦・高音・ソフトペダル・プリペアド)と演奏全体(共鳴弦・響板まで)。
2) 離散エネルギー: 損失なし・駒を固定にすると、ハンマーが離れたあと一定(相対 1e-9 以内)。
   損失ありなら増えない。非線形をオンにしても同じ(階数1の陰解法の保存則)。
3) オンにしたとき: 発散しない(ff・最低音・高音・ボルト・重り・ゴム)、ピッチは上ずってから
   オフの音程に戻る、縦の力は強さに対して2乗で増える。
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
from numba import njit

import perform
import strings
from params import FS, NoteParams, Prep
from perform import Note, render_performance
import legacy_defaults  # noqa: E402  以前の既定(版 1・響板 v1・非線形なし・ストレッチなし)で比べる
legacy_defaults.pin()


# ----------------------------------------------------------------------------
# 参照: 非線形を入れる前の strings._simulate(3fe7ce3 のまま)
# ----------------------------------------------------------------------------
@njit(cache=True, nogil=True)
def _simulate_prev(S, Ns, nsteps, k, hs, g2s, kap2s, s0s, s1s, s0rels, rel_step, m_s,
              ga, gb,
              c_str, c_idx, c_w, c_m, c_K, c_a, c_gap, c_R, c_one, c_beta, c_y, c_y1, n_hammer,
              Mb, Kb, Rb, os, exact_div=True):
    """S 本の弦(長さの違う格子 Ns[s]、配列は最大長でとる)+ 共有の駒。

    ga, gb : (S, Nmax+1) 各格子点の地面ばね・ダンパーの係数(半陰的)
    c_*    : 接触する物体。c_str = どの弦か。先頭 n_hammer 個がハンマー(各弦に1つ)。
             位置は格子点 c_idx と c_idx+1 の線形補間(重み c_w と 1−c_w)。力の配り方と
             変位の読み方を同じ重みにしているのでエネルギー的に整合する
    exact_div : True なら半陰的な係数で割る(以前と同じ丸め)。False なら逆数を掛ける(約2倍速いが、
             丸めが 1e-16 ほど変わる。ボルトのビビりのように当たったり離れたりする物体があると、
             このずれが育って波形が変わるので、そのときは True にする)
    戻り値 : 駒に加わる力 [N](全弦の合計)、ハンマー1つあたりの平均の力 [N]
    """
    Nmax = 0
    for s in range(S):
        if Ns[s] > Nmax:
            Nmax = Ns[s]
    u = np.zeros((S, Nmax + 1))
    u1 = np.zeros((S, Nmax + 1))
    un = np.zeros((S, Nmax + 1))
    wu = np.zeros((S, Nmax + 1))
    wu1 = np.zeros((S, Nmax + 1))
    # 半陰的な減衰・地面ばねの係数は時間によらないので、離す前と後の2組を先に作っておく
    # (毎ステップ計算していたのと同じ式・同じ順番なので、exact_div なら結果はビット単位で以前と同じ)
    Dh = np.ones((S, Nmax + 1))
    Ph = np.zeros((S, Nmax + 1))
    Dr = np.ones((S, Nmax + 1))
    Pr = np.zeros((S, Nmax + 1))
    iDh = np.ones((S, Nmax + 1))
    iDr = np.ones((S, Nmax + 1))
    for s in range(S):
        s0kh = s0s[s] * k
        s0kr = s0rels[s] * k
        for l in range(1, Ns[s]):
            Dh[s, l] = 1 + s0kh + ga[s, l] + gb[s, l]
            Ph[s, l] = 1 - s0kh + ga[s, l] - gb[s, l]
            Dr[s, l] = 1 + s0kr + ga[s, l] + gb[s, l]
            Pr[s, l] = 1 - s0kr + ga[s, l] - gb[s, l]
            iDh[s, l] = 1.0 / Dh[s, l]
            iDr[s, l] = 1.0 / Dr[s, l]
    out = np.zeros(nsteps // os + 1)
    hf = np.zeros(nsteps // os + 1)

    C = c_idx.shape[0]
    y = c_y.copy()
    y1 = c_y1.copy()

    # 駒
    w = 0.0
    w1 = 0.0
    bA = Mb / (k * k) + 0.5 * Kb + 0.5 * Rb / k
    T = np.zeros(S)  # 弦の張力(正規化座標で T/L に相当: 力 = T · ∂u/∂x')
    for s in range(S):
        T[s] = m_s * g2s[s]

    oi = 0
    for n in range(nsteps):
        released = n >= rel_step
        D = Dr if released else Dh
        P = Pr if released else Ph
        iD = iDr if released else iDh

        # 1) 各弦を、物体がないとして進める(端 u[N] = w)
        for s in range(S):
            N = Ns[s]
            h = hs[s]
            ih2 = 1.0 / (h * h)
            gk2 = g2s[s] * k * k
            kk2 = kap2s[s] * k * k
            s1 = s1s[s]
            u[s, N] = w
            for l in range(1, N):
                wu[s, l] = (u[s, l + 1] - 2 * u[s, l] + u[s, l - 1]) * ih2
            wu[s, 0] = 0.0
            wu[s, N] = 0.0
            if exact_div:
                for l in range(1, N):
                    ww = (wu[s, l + 1] - 2 * wu[s, l] + wu[s, l - 1]) * ih2
                    A = 2 * u[s, l] + gk2 * wu[s, l] - kk2 * ww + 2 * s1 * k * (wu[s, l] - wu1[s, l])
                    un[s, l] = (A - P[s, l] * u1[s, l]) / D[s, l]
            else:
                for l in range(1, N):
                    ww = (wu[s, l + 1] - 2 * wu[s, l] + wu[s, l - 1]) * ih2
                    A = 2 * u[s, l] + gk2 * wu[s, l] - kk2 * ww + 2 * s1 * k * (wu[s, l] - wu1[s, l])
                    un[s, l] = (A - P[s, l] * u1[s, l]) * iD[s, l]

        # 2) 接触する物体(ハンマー・ボルト・重り)の力を陰的に解いて補正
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

        # 3) 駒: M w'' = −K w − R w' + Σ T (u[N−1] − w)/h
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

        # 時刻を1つ進める(コピーせず配列を入れ替える。un は次のステップで全部書き直される)
        u1, u, un = u, un, u1
        wu1, wu = wu, wu1
    return out, hf



class previous:
    """with previous(): の中では、非線形を入れる前の _simulate で計算する。"""

    def __enter__(self):
        self.saved = strings._simulate
        # 非線形の引数と、駒から見た響板のモード(bm_m・bm_k・bm_c。長さ 0 のとき)を落とす
        strings._simulate = lambda *a: _simulate_prev(*(a[:30] + a[33:35]))

    def __exit__(self, *exc):
        strings._simulate = self.saved


def midi(m):
    return 440.0 * 2 ** ((m - 69) / 12)


CASES = [
    (261.63, 2.0, 1.0, dict(hold=0.7)),
    (32.7, 3.0, 1.0, dict()),
    (98.0, 5.0, 1.0, dict(hold=0.5)),
    (3520.0, 1.0, 0.6, dict(hold=0.3)),
    (440 * 2 ** (1 / 48), 0.5, 0.8, dict(una_corda=1.0)),
    (130.81, 3.0, 0.8, dict(preps=(Prep(pos=0.31, K=3e4, R=0.8),), una_corda=0.4)),
    (130.81, 3.0, 0.8, dict(preps=(Prep(pos=0.23, mass=4e-3, Kc=3e5, Rc=0.05),))),
    (130.81, 3.0, 0.8, dict(preps=(Prep(pos=0.17, mass=2e-3, Kc=2e5, Rc=0.02, gap=3e-5),))),
]


def test_default_bitwise():
    """既定(と nonlinear=False を明示)が以前とビット単位で同じ。"""
    for f0, v, d, kw in CASES:
        new = strings.render_note(f0, v, d, **kw)
        new2 = strings.render_note(f0, v, d, nonlinear=False, **kw)
        with previous():
            ref = strings.render_note(f0, v, d, **kw)
        assert np.array_equal(new, ref) and np.array_equal(new2, ref), (f0, kw)
    print(f"    1音 {len(CASES)} 通り: ビット単位で同じ")


def test_performance_bitwise():
    """演奏全体(弦・共鳴弦・響板、正規化しない)も既定ならビット単位で同じ。"""
    notes = [Note(0.0, midi(36), 3.0, 1.0), Note(0.0, midi(43), 2.5, 1.0), Note(0.3, midi(60), 2.0, 0.5),
             Note(0.6, midi(64), 2.0, 0.5, preps=(Prep(pos=0.2, mass=2e-3, Kc=2e5, Rc=0.02, gap=3e-5),))]
    pedal = [(0.05, 1.0), (1.5, 0.0)]
    new = render_performance(notes, pedal, length=2.0, normalize=False)
    new2 = render_performance(notes, pedal, length=2.0, normalize=False, nonlinear=False)
    with previous():
        ref = render_performance(notes, pedal, length=2.0, normalize=False)
    assert np.array_equal(new, ref) and np.array_equal(new2, ref)
    on = render_performance(notes, pedal, length=2.0, normalize=False, nonlinear=True)
    assert np.all(np.isfinite(on)) and not np.array_equal(on, ref)
    print("    演奏全体: ビット単位で同じ(nonlinear=True は違う音になる)")


def test_switches():
    """切り替え: "long"(縦振動だけ)は横の弦がオフとビット単位で同じ(ピッチグライドなし)。
    "tension"(張力の揺れだけ)は縦の力を足さない。"off" はオフ。"""
    bolt = Prep(pos=0.17, mass=2e-3, Kc=2e5, Rc=0.02, gap=3e-5)
    for f0, v, kw in [(98.0, 5.0, {}), (55.0, 5.0, {}), (130.81, 3.0, dict(preps=(bolt,)))]:
        off = strings.render_note(f0, v, 0.8, **kw)
        assert np.array_equal(strings.render_note(f0, v, 0.8, nonlinear="off", **kw), off)
        _, *_, il = strings.render_note(f0, v, 0.8, nonlinear="long", return_info=True, **kw)
        assert np.array_equal(il["F_trans"], off) and np.any(il["F_long"] != 0), f0
        xt, *_, it = strings.render_note(f0, v, 0.8, nonlinear="tension", return_info=True, **kw)
        assert not np.any(it["F_long"]) and not np.array_equal(xt, off), f0
    try:
        strings.render_note(98.0, 2.0, 0.1, nonlinear="longg")
        raise AssertionError("知らない名前でエラーにならない")
    except ValueError:
        pass
    print("    long = 横はオフとビット単位で同じ、tension = 縦の力なし")


def _energy(f0, v, nl, loss=False, preps=(), dur=0.6):
    p = NoteParams(f0)
    if not loss:
        p = replace(p, T60_low=1e12, T60_high=1e12)
    cfg = strings.Nonlinear(energy=True) if nl else strings.Nonlinear(tension=False, longitudinal=False,
                                                                       energy=True)
    x, _, sc, hf, info = strings.render_note(f0, v, dur, params=p, detune_cents=[0.0], preps=preps,
                                             bridge=strings.Bridge(1e20, 0.0, 0.0), nonlinear=cfg,
                                             return_info=True)
    i = np.nonzero(hf != 0)[0].max() + 2
    return info["energy"][i:], info


def test_energy():
    """損失なし・駒固定: ハンマーが離れたあと離散エネルギーが一定。損失ありなら増えない。"""
    worst = 0.0
    for f0, v in [(27.5, 6.0), (55.0, 8.0), (98.0, 20.0), (261.63, 6.0)]:
        for nl in (False, True):
            H, _ = _energy(f0, v, nl)
            drift = (H.max() - H.min()) / H[0]
            assert drift < 1e-9, (f0, v, nl, drift)
            worst = max(worst, drift)
            H, _ = _energy(f0, v, nl, loss=True)
            assert np.all(np.diff(H) <= 1e-12 * H[0]), (f0, v, nl)
    print(f"    損失なしのエネルギーのずれ 最大 {worst:.1e}(相対)、損失ありは単調に減る")


def test_no_blowup():
    """オンで発散しない: ff・最低音・高音・ボルト・重り・ゴム・ソフトペダル。"""
    bolt = Prep(pos=0.17, mass=2e-3, Kc=2e5, Rc=0.02, gap=3e-5)
    weight = Prep(pos=0.23, mass=6e-3, Kc=3e5, Rc=0.05)
    rubber = Prep(pos=0.31, K=3e4, R=0.8)
    cases = [(27.5, 8.0, {}), (27.5, 5.0, dict(preps=(bolt,))), (55.0, 8.0, dict(preps=(bolt, weight))),
             (98.0, 10.0, {}), (98.0, 6.0, dict(preps=(rubber,), una_corda=1.0)), (65.41, 6.0, dict(preps=(weight,))),
             (4186.0, 6.0, {}), (1046.5, 6.0, dict(preps=(bolt,)))]
    for f0, v, kw in cases:
        x = strings.render_note(f0, v, 3.0, nonlinear=True, **kw)
        assert np.all(np.isfinite(x)), (f0, v, kw)
        e0 = np.sqrt(np.mean(x[int(0.05 * FS):int(0.3 * FS)] ** 2))
        e1 = np.sqrt(np.mean(x[int(2.7 * FS):] ** 2))
        assert e1 < e0, (f0, v, kw, e0, e1)   # 減衰している
    # 損失なし・駒固定・ボルトのビビり: 弦のエネルギーはボルトとやりとりして上下する(線形でも +10% ほど)が、
    # 非線形をオンにしても線形と同じ範囲に収まり、増え続けない
    bolt0 = (Prep(pos=0.17, mass=2e-3, Kc=2e5, Rc=0.0, gap=3e-5),)
    H, _ = _energy(55.0, 8.0, True, preps=bolt0, dur=2.0)
    Hl, _ = _energy(55.0, 8.0, False, preps=bolt0, dur=2.0)
    q = len(H) // 4
    assert H.max() / H[0] < 1.02 * Hl.max() / Hl[0], (H.max() / H[0], Hl.max() / Hl[0])
    assert H[-q:].max() <= H[:q].max() * 1.001, (H[-q:].max(), H[:q].max())
    print(f"    {len(cases)} 通り発散なし")


def test_not_chaotic():
    """オンでも、強さを 1e-12 だけ変えたときの差が育たない(丸めのずれが指数的に増えない)。
    格子の上限(Nonlinear.grid_top)を外すと、高めにデチューンした弦で 1e-2 まで育っていた。"""
    def spread(f0, v, **kw):
        a = strings.render_note(f0, v, 0.8, nonlinear=True, **kw)
        b = strings.render_note(f0, v * (1 + 1e-12), 0.8, nonlinear=True, **kw)
        i = int(0.4 * FS)
        return float(np.sqrt(np.sum((a - b)[i:] ** 2) / np.sum(a[i:] ** 2)))
    worst = max(spread(98.0, 5.0, detune_cents=[0.85]), spread(98.0, 5.0), spread(55.0, 8.0),
                spread(130.81, 15.0), spread(32.7, 15.0))
    assert worst < 1e-8, worst
    print(f"    1e-12 の違いが 0.4–0.8 s で {worst:.1e}(育たない)")


def _f1_track(x, f0, t0, t1):
    """基音の瞬時周波数(帯域通過 + ヒルベルトの位相の傾き)を区間で平均 [Hz]。"""
    from scipy.signal import butter, hilbert, sosfiltfilt
    y = sosfiltfilt(butter(2, [f0 * 0.9, f0 * 1.1], "bandpass", fs=FS, output="sos"), x)
    ph = np.unwrap(np.angle(hilbert(y)))
    a, b = int(t0 * FS), int(t1 * FS)
    return np.polyfit(np.arange(a, b) / FS, ph[a:b], 1)[0] / (2 * np.pi)


def test_glide_and_scaling():
    """オンでは強く弾いた直後に上ずり、あとでオフの音程に戻る。縦の力は強さの2乗で増える。
    音程は単弦で測る(複弦はうなりで基音の位相が跳ぶので、瞬時周波数が測れない)。"""
    f0 = midi(43)
    off = strings.render_note(f0, 5.0, 3.0, detune_cents=[0.0])
    on, *_, info = strings.render_note(f0, 5.0, 3.0, nonlinear=True, return_info=True, detune_cents=[0.0])
    tr = on - info["F_long"]
    early = 1200 * np.log2(_f1_track(tr, f0, 0.05, 0.25) / _f1_track(off, f0, 0.05, 0.25))
    late = 1200 * np.log2(_f1_track(tr, f0, 2.0, 2.9) / _f1_track(off, f0, 2.0, 2.9))
    assert 0.3 < early < 15.0 and 0.0 <= late < early / 2, (early, late)
    assert abs(1200 * np.log2(_f1_track(off, f0, 2.0, 2.9) / f0)) < 1.0   # オフの音程の補正は ±1 セント
    lv = []
    for v in (1.0, 2.0, 4.0):
        x, *_, info = strings.render_note(f0, v, 0.6, nonlinear=True, return_info=True)
        lv.append(np.sqrt(np.mean(info["dT"][int(0.05 * FS):] ** 2)))
    r1, r2 = 20 * np.log10(lv[1] / lv[0]), 20 * np.log10(lv[2] / lv[1])
    assert r1 > 9.0 and r2 > 9.0, (r1, r2)   # 線形なら 6 dB、2乗なら 12 dB(フェルトの非線形で少しずれる)
    print(f"    G2 ff(単弦): 基音の上ずり {early:+.2f} セント(0.05–0.25 s)→ {late:+.2f} セント(2–2.9 s)、"
          f"張力の揺れは強さ2倍で +{r1:.1f} / +{r2:.1f} dB")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
