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
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
from numba import get_num_threads, njit, prange

from params import FS, NoteParams
from strings import default_bridge, internal_params, string_cents, unison_layout, _loss_coeffs

BLOCK = 64  # ダンパーの状態を更新する間隔 [サンプル]
PAR_MIN_THREADS = 4  # numba のスレッドがこれ以上あれば _run_coupled_par(モードを組に分けて並列)を使う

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


def _grid_partials(ip, fc, fs, os_, nmax):
    """弾いた弦(strings.render_note)と同じ格子の、倍音 1..nmax の周波数 [Hz](損失なしの分散関係)。
    格子の基音は fc ちょうど(γ を補正してある)で、上の倍音には離散化の分散(連続の式より少し低い)が入る。"""
    import strings
    sc = strings._tune_at(ip, fs, os_, fc, disp_ref=strings.DISP_REF_HZ)   # 弾いた弦と同じ数値分散の補正
    out = []
    for n in range(1, min(nmax, sc.N - 1) + 1):
        lam = (4 / sc.h**2) * math.sin(math.pi * n * sc.h / 2) ** 2
        arg = (sc.k / 2) * math.sqrt(sc.gamma**2 * lam + sc.kappa**2 * lam**2)
        if arg >= 1.0:
            break
        out.append(2 * math.asin(arg) / sc.k / (2 * math.pi))
    return out


def build_bank(f0s, fs=FS, voicing=0.0, fmax=10000.0, kmax=40, loss2=None, tune2=None,
               mistune=1.0, mistune_seed=0, tone=None) -> StringBank:
    """共鳴弦のモードの並び。
    tone  : 音色の版(NoteParams.tone。None なら params.TONE_VERSION)。弾いた弦と同じ版にする(弦の硬さ B・二段減衰・
            駒など、版で決まる値がそろう)。以前は版を渡せず、perform.render_performance(tone={"tone": 5}) でも共鳴弦だけ
            既定の版の B などで作っていた(loss2・tune2 だけが渡した版の値)
    loss2 : 弦の減衰の直し(strings.end_loss_layer と同じ形の損失を、モードの減衰に strings.end_loss_modal で
            入れる)。None なら NoteParams の版(tone)の値。False なら以前とビット単位で同じ
    tune2 : 倍音の周波数を弾いた弦とそろえる(NoteParams.sym_tune2。None なら版の値)。
            False(版 1〜3)は n·f0·√(1 + B n²) で、基音が f0·√(1 + B) と弾いた弦より高い(C6 +1.9、C7 +4.8 セント)。
            また弾いた弦(差分法)の倍音は格子の分散で連続の式より少し低い(C5 の 4 倍音で −2.8 セント)。
            True では弾いた弦と同じ格子(strings._tune_at、同じ os)の固有振動数を使う
    mistune, mistune_seed : 調律の狂い(NoteParams.mistune)。弾いた弦と同じずれ(strings.string_cents)"""
    from dataclasses import replace
    k = 1.0 / fs
    grp, cth, rf, gn = [], [], [], []
    sig_d = []
    for g, f0 in enumerate(f0s):
        p = NoteParams(float(f0), voicing=voicing, mistune=float(mistune), mistune_seed=int(mistune_seed), tone=tone)
        l2 = bool(getattr(p, "loss2", False)) if loss2 is None else bool(loss2)
        t2 = bool(getattr(p, "sym_tune2", False)) if tune2 is None else bool(tune2)
        cents = string_cents(p, p.n_strings)
        ip = internal_params(p)
        gamma = 2 * p.f0
        kappa = gamma * math.sqrt(p.B) / math.pi
        s0, s1 = _loss_coeffs(gamma, kappa, ip.T60_low, p.f0, ip.T60_high, max(p.f_high, 2 * p.f0))
        br = default_bridge(p.f0, p, len(cents))
        extra = None
        if l2:
            from strings import end_loss_modal  # (使うときだけ読む: 古い strings.py と組み合わせるテストのため)
            s0, s1, extra = end_loss_modal(ip, br, gamma, kappa, s0, s1)
        Z0 = 2.0 * p.m_s * p.f0
        sig_b0 = 2.0 * p.f0 * Z0 / br.R
        sig_d.append(3 * math.log(10) / p.T60_release)
        os_ = None
        if t2:
            from strings import tune_scheme
            # render_note と同じ: 全弦で共通の時間刻み(いちばん細かいものに合わせる)
            os_ = max(tune_scheme(replace(ip, f0=p.f0 * 2 ** (c / 1200))).os for c in cents)
        for c in cents:
            fc = p.f0 * 2 ** (c / 1200)
            fgrid = _grid_partials(ip, fc, fs, os_, kmax) if t2 else None
            for n in range(1, kmax + 1):
                if t2:
                    if n > len(fgrid):
                        break
                    fn = fgrid[n - 1]
                else:
                    fn = n * fc * math.sqrt(1 + p.B * n * n)
                if fn > min(fmax, fs * 0.45):
                    break
                w = 2 * math.pi * fn
                xi = (-gamma**2 + math.sqrt(gamma**4 + 4 * kappa**2 * w**2)) / (2 * kappa**2)
                sig = s0 + s1 * xi + sig_b0 / (1 + (w * br.M / br.R) ** 2)
                if extra is not None:
                    sig += extra(n)
                grp.append(g)
                cth.append(math.cos(w * k))
                rf.append(math.exp(-sig * k))
                gn.append(2 * p.m_s * gamma**2)
    return StringBank(np.asarray(f0s, float), np.array(grp, np.int64), np.array(cth), np.array(rf),
                      np.array(sig_d), np.array(gn))


@njit(cache=True, nogil=True, fastmath=True)
def _run_coupled(F_played, k, M, R, K, group, cos_th, r_free, gain, sig_damp, engage, gate, block):
    """駒と共鳴弦を双方向に結合して解く。

    駒:     M ÿ + R ẏ + K y = F_played + F_sym     (半陰的)
    共鳴弦: s̈_k + 2σ_k ṡ_k + ω_k² s_k = ÿ          (2次の漸化式)
            F_sym = −Σ gain_k s_k
    F_sym は1サンプル遅れで駒に返す。1サンプルあたりの結合 k²Σgain/M は 1e-3 程度と小さい。
    engage[g, b] : ダンパーのかかり具合 0〜1(ブロックごと)。ダンパーが降りた弦も駒からの入力は受け、
                   強い減衰(T60_release)で鳴る(= 普段から駒にぶら下がっている負荷)
    gate[g, b]   : 入力を通すか(弾いている最中の鍵は 0。差分法の弦と二重にならないように)

    速さのための工夫(式は同じ):
      - ブロックの頭で、計算するモードの状態と係数を連続した配列に詰め直す(番号の引き直しがなくなり、
        内側のループが SIMD で回る。fastmath で F_sym の和の順番が変わるので丸めが 1e-16 程度ずれる)
      - 状態は2本の配列 X, Y を1サンプルごとに役を入れ替えて使う(「1つ前」をコピーしない)
      - 詰めた状態は出力係数 gain をかけた値で持つ(F_sym = −Σ x になり、掛け算と読み込みが1つ減る)
      - ダンパーの減衰 exp(−e σ_d k) は、かかり具合 e が変わったモードだけ計算し直す
      - nogil なので、スレッドが少ないときは render_sympathetic で「実際」と「全部降りた状態」を
        別スレッドで同時に回す(スレッドが多いときは _run_coupled_par)
    """
    n = F_played.shape[0]
    Mn = group.shape[0]
    s = np.zeros(Mn)      # 状態(詰める前の並び)
    s1 = np.zeros(Mn)
    # 詰めた配列(ブロックの中だけ使う)
    pX = np.zeros(Mn)
    pY = np.zeros(Mn)
    pc1 = np.zeros(Mn)
    pc2 = np.zeros(Mn)
    pgi = np.zeros(Mn)
    act = np.zeros(Mn, dtype=np.int64)
    # 係数の控え(e が同じなら計算し直さない)
    c1 = np.zeros(Mn)
    c2 = np.zeros(Mn)
    e_m = np.full(Mn, -1.0)
    out = np.zeros(n)
    k2 = k * k
    y = 0.0
    v = 0.0
    Fs = 0.0
    na = 0
    flip = False          # True なら「いま」が pY、「1つ前」が pX
    nb = (n + block - 1) // block
    for b in range(nb):
        # 前のブロックで詰めた状態を元の並びに戻す
        for j in range(na):
            m = act[j]
            ig = 1.0 / gain[m]
            if flip:
                s[m] = pY[j] * ig
                s1[m] = pX[j] * ig
            else:
                s[m] = pX[j] * ig
                s1[m] = pY[j] * ig
        # ブロックごとに係数を更新し、計算するモードの一覧を作る
        na = 0
        for m in range(Mn):
            g = group[m]
            gin = gate[g, b] * k2
            if gin == 0.0 and abs(s[m]) + abs(s1[m]) < 1e-15:
                s[m] = 0.0
                s1[m] = 0.0
                continue
            e = engage[g, b]
            if e != e_m[m]:
                r = r_free[m] * math.exp(-e * sig_damp[g] * k)
                c1[m] = 2 * r * cos_th[m]
                c2[m] = r * r
                e_m[m] = e
            act[na] = m
            gm = gain[m]
            pX[na] = s[m] * gm
            pY[na] = s1[m] * gm
            pc1[na] = c1[m]
            pc2[na] = c2[m]
            pgi[na] = gin * gm
            na += 1
        flip = False
        i0 = b * block
        i1 = min(n, i0 + block)
        for i in range(i0, i1):
            # 駒
            vn = (v + k * (F_played[i] + Fs - K * y) / M) / (1 + k * R / M)
            a = (vn - v) / k
            v = vn
            y += k * v
            # 共鳴弦(新しい値は「1つ前」の配列に上書きする)
            acc = 0.0
            if flip:
                for j in range(na):
                    xn = pc1[j] * pY[j] - pc2[j] * pX[j] + pgi[j] * a
                    pX[j] = xn
                    acc += xn
            else:
                for j in range(na):
                    xn = pc1[j] * pX[j] - pc2[j] * pY[j] + pgi[j] * a
                    pY[j] = xn
                    acc += xn
            flip = not flip
            Fs = -acc
            out[i] = Fs
    return out


@njit(cache=True, parallel=True, fastmath=True)
def _run_coupled_par(F_played, k, M, R, K, group, cos_th, r_free, gain, sig_damp, engages, gate, block, nq):
    """_run_coupled と同じ式を、モードを nq 個の組に分けて複数のスレッドで解く。
    engages[r] ごとに別の計算(駒も別)を同時に行い、out[r] を返す。

    駒の加速度 a は前のサンプルの F_sym で決まるので、時間方向には1サンプルずつしか進めない。
    そこでブロック(係数が一定の block サンプル)ごとに、各モードの応答を
        x[i0+t] = (入力なしで進めた分 free[t]) + Σ_{j≤t} h[t−j] a[i0+j]
    に分ける(線形なので厳密に成り立つ)。h はモードのインパルス応答。
      1. 各組が、ブロックの頭の状態から free の和 FREE[t] と h の和 H[t] を並列に計算(H は係数が
         変わったときだけ)
      2. 駒を1サンプルずつ解く: F_sym[t] = −(FREE[t] + Σ H[t−j] a[j])。モードの数によらず block² 程度
      3. 決まった a でモードの状態をブロックの終わりまで並列に進める
    2回ぶんの計算(1, 3)が要るが、スレッドの数だけ速くなる。"""
    n = F_played.shape[0]
    Mn = group.shape[0]
    Rn = engages.shape[0]
    B = block
    nb = (n + B - 1) // B
    NC = Rn * nq
    lo = np.zeros(nq + 1, dtype=np.int64)
    for q in range(nq + 1):
        lo[q] = (q * Mn) // nq
    W = 1
    for q in range(nq):
        W = max(W, lo[q + 1] - lo[q])
    k2 = k * k
    S = np.zeros((NC, W))     # 状態(詰める前の並び、組の中の番号)
    S1 = np.zeros((NC, W))
    C1 = np.zeros((NC, W))
    C2 = np.zeros((NC, W))
    EM = np.full((NC, W), -1.0)
    act = np.zeros((NC, W), dtype=np.int64)
    na = np.zeros(NC, dtype=np.int64)
    pX = np.zeros((NC, W))    # 詰めた状態(出力係数 gain をかけた値)
    pY = np.zeros((NC, W))
    pc1 = np.zeros((NC, W))
    pc2 = np.zeros((NC, W))
    pgi = np.zeros((NC, W))
    tX = np.zeros((NC, W))    # 作業用
    tY = np.zeros((NC, W))
    FREEc = np.zeros((NC, B))
    Hc = np.zeros((NC, B))
    FREE = np.zeros((Rn, B))
    H = np.zeros((Rn, B))
    ab = np.zeros((Rn, B))
    out = np.zeros((Rn, n))
    yb = np.zeros(Rn)
    vb = np.zeros(Rn)
    Fb = np.zeros(Rn)
    for b in range(-1, nb):   # b = −1 は最初のブロックの準備だけ
        if b >= 0:
            # 2. 駒を1サンプルずつ解く
            i0 = b * B
            L = min(B, n - i0)
            for r in range(Rn):
                y = yb[r]
                v = vb[r]
                Fs = Fb[r]
                for t in range(L):
                    vn = (v + k * (F_played[i0 + t] + Fs - K * y) / M) / (1 + k * R / M)
                    a = (vn - v) / k
                    v = vn
                    y += k * v
                    ab[r, t] = a
                    acc = FREE[r, t]
                    for j in range(t + 1):
                        acc += H[r, t - j] * ab[r, j]
                    Fs = -acc
                    out[r, i0 + t] = Fs
                yb[r] = y
                vb[r] = v
                Fb[r] = Fs
        for c in prange(NC):
            r = c // nq
            q = c % nq
            m0 = lo[q]
            m1 = lo[q + 1]
            nac = na[c]
            if b >= 0:
                # 3. 決まった a で状態を進める
                L = min(B, n - b * B)
                for t in range(L):
                    a = ab[r, t]
                    if t % 2 == 0:
                        for j in range(nac):
                            pY[c, j] = pc1[c, j] * pX[c, j] - pc2[c, j] * pY[c, j] + pgi[c, j] * a
                    else:
                        for j in range(nac):
                            pX[c, j] = pc1[c, j] * pY[c, j] - pc2[c, j] * pX[c, j] + pgi[c, j] * a
                odd = L % 2 == 1
                for j in range(nac):
                    l = act[c, j] - m0
                    ig = 1.0 / gain[act[c, j]]
                    if odd:
                        S[c, l] = pY[c, j] * ig
                        S1[c, l] = pX[c, j] * ig
                    else:
                        S[c, l] = pX[c, j] * ig
                        S1[c, l] = pY[c, j] * ig
            bn = b + 1
            if bn < nb:
                # 次のブロックの係数で詰め直す(係数・顔ぶれが変わったら H を計算し直す)
                chg = b < 0
                cnt = 0
                for m in range(m0, m1):
                    l = m - m0
                    g = group[m]
                    gin = gate[g, bn] * k2
                    if gin == 0.0 and abs(S[c, l]) + abs(S1[c, l]) < 1e-15:
                        S[c, l] = 0.0
                        S1[c, l] = 0.0
                        continue
                    e = engages[r, g, bn]
                    if e != EM[c, l]:
                        rr = r_free[m] * math.exp(-e * sig_damp[g] * k)
                        C1[c, l] = 2 * rr * cos_th[m]
                        C2[c, l] = rr * rr
                        EM[c, l] = e
                        chg = True
                    gm = gain[m]
                    gg = gin * gm
                    if cnt >= nac or act[c, cnt] != m or pgi[c, cnt] != gg:
                        chg = True
                    act[c, cnt] = m
                    pX[c, cnt] = S[c, l] * gm
                    pY[c, cnt] = S1[c, l] * gm
                    pc1[c, cnt] = C1[c, l]
                    pc2[c, cnt] = C2[c, l]
                    pgi[c, cnt] = gg
                    cnt += 1
                if cnt != nac:
                    chg = True
                na[c] = cnt
                # 1. 入力なしで進めた分の和
                Lb = min(B, n - bn * B)
                for j in range(cnt):
                    tX[c, j] = pX[c, j]
                    tY[c, j] = pY[c, j]
                for t in range(Lb):
                    acc = 0.0
                    if t % 2 == 0:
                        for j in range(cnt):
                            xn = pc1[c, j] * tX[c, j] - pc2[c, j] * tY[c, j]
                            tY[c, j] = xn
                            acc += xn
                    else:
                        for j in range(cnt):
                            xn = pc1[c, j] * tY[c, j] - pc2[c, j] * tX[c, j]
                            tX[c, j] = xn
                            acc += xn
                    FREEc[c, t] = acc
                # インパルス応答の和
                if chg:
                    for j in range(cnt):
                        tX[c, j] = 0.0
                        tY[c, j] = 0.0
                    for t in range(B):
                        acc = 0.0
                        imp = 1.0 if t == 0 else 0.0
                        if t % 2 == 0:
                            for j in range(cnt):
                                xn = pc1[c, j] * tX[c, j] - pc2[c, j] * tY[c, j] + pgi[c, j] * imp
                                tY[c, j] = xn
                                acc += xn
                        else:
                            for j in range(cnt):
                                xn = pc1[c, j] * tY[c, j] - pc2[c, j] * tX[c, j]
                                tX[c, j] = xn
                                acc += xn
                        Hc[c, t] = acc
        for r in range(Rn):
            for t in range(B):
                f = 0.0
                h = 0.0
                for q in range(nq):
                    f += FREEc[r * nq + q, t]
                    h += Hc[r * nq + q, t]
                FREE[r, t] = f
                H[r, t] = h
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
    if np.all(eg >= 1.0) or resonance == 0:   # (状態を gain で割り戻すので gain = 0 は先に除く)
        return np.zeros(F.shape[0])
    nt = get_num_threads()
    if nt >= PAR_MIN_THREADS:
        # 2回ぶんを1つの関数で、モードを組に分けて全スレッドで解く
        egs = np.ascontiguousarray(np.stack([eg, np.ones_like(eg)]))
        out = _run_coupled_par(F, *args, egs, gt, BLOCK, nt)
        return out[0] - out[1]
    # スレッドが少ないときは、2回の計算を別スレッドで同時に回す(_run_coupled は nogil)
    with ThreadPoolExecutor(2) as ex:
        f_base = ex.submit(_run_coupled, F, *args, np.ones_like(eg), gt, BLOCK)
        real = _run_coupled(F, *args, eg, gt, BLOCK)
        base = f_base.result()
    return real - base
