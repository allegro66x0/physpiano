"""共鳴弦(弾いていない弦が駒を通じて鳴る)。

弾いた弦は strings.py の差分法で解く。弾いていない弦は「倍音ごとの共振器(モード)の集まり」として
表し、駒の加速度で揺する。

導出(弦長 L、x=0 固定、x=L が駒で変位 y_b(t)):
    u = y_b x/L + Σ q_k sin(kπx/L) とおくと、モードの式は
        q̈_k + 2σ_k q̇_k + ω_k² q_k = −ÿ_b · 2(−1)^{k+1}/(kπ)
    駒が弦から受ける力は F = −T u_x(L)。s̈_k + 2σ_k ṡ_k + ω_k² s_k = ÿ_b とおくと
        F = −(2T/L) Σ_k s_k = −2 m_s γ² Σ_k s_k        (T/L = m_s γ²、γ = 2 f0)
    低い周波数では s_k = ÿ_b/ω_k² で F = −(m_s/3) ÿ_b(弦の質量の 1/3 が駒に乗る)になり、
    恣意的な結合係数は入らない。

減衰: 弦の内部損失(strings.internal_params と同じ σ0 + σ1 ξ(ω))+ 駒への損失
    σ_b = 2 f0 Z0 / R(strings.default_bridge と同じ R。駒の質量が効く高域では小さくなる)
ダンパー: 降りているときは T60 = p.T60_release の減衰を足す。ペダル値は 0〜1 で連続(ハーフペダルも可)。

駒と共鳴弦は双方向に結合する(共鳴が育つと駒の動きが抑えられ、共鳴弦どうしもエネルギーを分け合う)。
一方向にすると、C4 を弾いたとき C3・F2・C2 … の倍音がそれぞれ弾いた弦と同じ大きさまで育ってしまう。
近似: 弾いた弦(差分法)は自分の駒で計算するので、共鳴弦からの影響は受けない。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numba import njit

from params import FS, NoteParams
from strings import default_bridge, internal_params, unison_layout, _loss_coeffs

BLOCK = 64  # ダンパーの状態を更新する間隔 [サンプル]

# 共鳴の励振に使う駒(響板の駆動点インピーダンスの代表値)
BRIDGE_M = 0.2          # [kg]
BRIDGE_R = 3000.0       # [N·s/m]
BRIDGE_F = 40.0         # 駒のばねの共振 [Hz]


def piano_keys(lo=21, hi=108):
    """12平均律の鍵盤(MIDI 番号と f0)。"""
    ms = np.arange(lo, hi + 1)
    return ms, 440.0 * 2 ** ((ms - 69) / 12)


@dataclass
class StringBank:
    f0s: np.ndarray        # 各「音」(グループ)の f0
    group: np.ndarray      # モードごとの所属グループ
    cos_th: np.ndarray     # cos(ω_d k)
    r_free: np.ndarray     # ダンパーなしの1サンプルあたりの減衰 exp(−σ k)
    sig_damp: np.ndarray   # グループごとのダンパーの減衰率 σ_d
    gain: np.ndarray       # モードごとの出力係数 2 m_s γ²


def build_bank(f0s, fs=FS, voicing=0.0, fmax=10000.0, kmax=40) -> StringBank:
    k = 1.0 / fs
    grp, cth, rf, gn = [], [], [], []
    sig_d = []
    for g, f0 in enumerate(f0s):
        p = NoteParams(float(f0), voicing=voicing)
        cents = unison_layout(p.f0, p.n_strings)
        ip = internal_params(p)
        gamma = 2 * p.f0
        kappa = gamma * math.sqrt(p.B) / math.pi
        s0, s1 = _loss_coeffs(gamma, kappa, ip.T60_low, p.f0, ip.T60_high, max(p.f_high, 2 * p.f0))
        br = default_bridge(p.f0, p, len(cents))
        Z0 = 2.0 * p.m_s * p.f0
        sig_b0 = 2.0 * p.f0 * Z0 / br.R
        sig_d.append(3 * math.log(10) / p.T60_release)
        for c in cents:
            fc = p.f0 * 2 ** (c / 1200)
            for n in range(1, kmax + 1):
                fn = n * fc * math.sqrt(1 + p.B * n * n)
                if fn > min(fmax, fs * 0.45):
                    break
                w = 2 * math.pi * fn
                xi = (-gamma**2 + math.sqrt(gamma**4 + 4 * kappa**2 * w**2)) / (2 * kappa**2)
                sig = s0 + s1 * xi + sig_b0 / (1 + (w * br.M / br.R) ** 2)
                grp.append(g)
                cth.append(math.cos(w * k))
                rf.append(math.exp(-sig * k))
                gn.append(2 * p.m_s * gamma**2)
    return StringBank(np.asarray(f0s, float), np.array(grp, np.int64), np.array(cth), np.array(rf),
                      np.array(sig_d), np.array(gn))


@njit(cache=True)
def _run_coupled(F_played, k, M, R, K, group, cos_th, r_free, gain, sig_damp, engage, gate, block):
    """駒と共鳴弦を双方向に結合して解く。

    駒:     M ÿ + R ẏ + K y = F_played + F_sym     (半陰的)
    共鳴弦: s̈_k + 2σ_k ṡ_k + ω_k² s_k = ÿ          (2次の漸化式)
            F_sym = −Σ gain_k s_k
    F_sym は1サンプル遅れで駒に返す。1サンプルあたりの結合 k²Σgain/M は 1e-3 程度と小さい。
    engage[g, b] : ダンパーのかかり具合 0〜1(ブロックごと)。ダンパーが降りた弦も駒からの入力は受け、
                   強い減衰(T60_release)で鳴る(= 普段から駒にぶら下がっている負荷)
    gate[g, b]   : 入力を通すか(弾いている最中の鍵は 0。差分法の弦と二重にならないように)
    """
    n = F_played.shape[0]
    Mn = group.shape[0]
    G = engage.shape[0]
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
        # ブロックごとに係数を更新し、計算するモードの一覧を作る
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
            # 駒
            vn = (v + k * (F_played[i] + Fs - K * y) / M) / (1 + k * R / M)
            a = (vn - v) / k
            v = vn
            y += k * v
            # 共鳴弦
            Fs = 0.0
            for j in range(na):
                m = act[j]
                xn = c1[m] * s[m] - c2[m] * s1[m] + gi[m] * a
                s1[m] = s[m]
                s[m] = xn
                Fs -= gain[m] * xn
            out[i] = Fs
    return out


def render_sympathetic(F_played, bank: StringBank, engage, gate, fs=FS, resonance=1.0):
    """弾いた弦が駒に加えた力の合計 F_played から、「ペダルでダンパーが上がったことで増えた」
    共鳴弦の力を返す。

    弦が駒にぶら下がっている負荷(ダンパーが降りていてもある)は、弾いた弦の減衰の値(実物の測定に
    合わせたもの)にすでに含まれている。そのまま足すと二重に数えて、ペダルを踏むと全体が 3 dB ほど
    小さくなってしまう。そこで「実際のダンパーの状態」と「全部ダンパーが降りた状態」の差を返す。
    ペダルを離していて押さえている鍵もなければ、差はちょうど 0 になる。
    resonance は共鳴弦の結合の強さ(物理どおり = 1)。"""
    k = 1.0 / fs
    K = BRIDGE_M * (2 * math.pi * BRIDGE_F) ** 2
    F = np.ascontiguousarray(F_played, dtype=np.float64)
    gt = np.ascontiguousarray(gate, dtype=np.float64)
    eg = np.ascontiguousarray(engage, dtype=np.float64)
    args = (k, BRIDGE_M, BRIDGE_R, K, bank.group, bank.cos_th, bank.r_free, resonance * bank.gain, bank.sig_damp)
    real = _run_coupled(F, *args, eg, gt, BLOCK)
    if np.all(eg >= 1.0):
        return np.zeros_like(real)
    base = _run_coupled(F, *args, np.ones_like(eg), gt, BLOCK)
    return real - base
