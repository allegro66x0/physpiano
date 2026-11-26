"""低音の響板(v1 = いまの響板、v2 = 低中音域を実物に寄せた響板)の測定と聴き比べ。

    python tests_bass_board.py            # 測定 + wav + 図 + out/bass_board/report.md
    python tests_bass_board.py --metrics  # 測定だけ(表を表示)

測るもの(響板だけ = body._soundboard_pair の L、駒の力 → 音圧):
  - 周波数特性 50 Hz〜5 kHz と、低中音域(100〜600 Hz)の山谷の深さ(1/2 オクターブの対数平均からのずれ)
  - モードの減衰: 設計の Q と、IR のオクターブ帯域ごとの T60(Schroeder の積分、−5〜−25 dB の傾き)から逆算した Q
  - IR のエネルギーの時間変化(0〜10 ms・10〜50 ms・50〜200 ms・200 ms〜 の割合、−20/−40 dB に落ちる時刻)
  - G2(98 Hz)の倍音 1〜16 ごとの色付け: 響板を通した音(wet=0)と弦(駒の力)のレベルの差(平均を 0)
書き出し(正規化しない、固定ゲイン GAIN): out/bass_board/{v1,v2}_*.wav
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

import body
from params import FS, NoteParams
from perform import Note, render_performance
from strings import render_note

OUT = Path(__file__).parent / "out" / "bass_board"
BOARDS = ("v1", "v2")
GAIN = 0.03      # 固定ゲイン(正規化しない)。v1 の G2 f の山 ≈ −6 dBFS になる程度
VEL = {"mf": 2.5, "f": 4.0}


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


NAMES = {"A1": 33, "C1": 24, "G1": 31, "C2": 36, "G2": 43, "C3": 48, "C4": 60}


# ----------------------------------------------------------------------------
# 響板の特性
# ----------------------------------------------------------------------------
def board_ir(board, ch=0):
    return body._soundboard_pair(FS, 7, board=board)[:, ch]


def response(board, nfft=1 << 18):
    h = board_ir(board)
    H = np.fft.rfft(h, nfft)
    fr = np.fft.rfftfreq(nfft, 1 / FS)
    db = 20 * np.log10(np.abs(H) + 1e-300)
    band = (fr > 200) & (fr < 4000)
    return fr, db - np.median(db[band])


def peaks_valleys(fr, db, f_lo=100.0, f_hi=600.0):
    """f_lo〜f_hi の山谷: 1/2 オクターブの対数平均からのずれの分布。"""
    floor = body._smooth_logdb(db, fr, frac=2)
    m = (fr >= f_lo) & (fr <= f_hi)
    dev = (db - floor)[m]
    return dict(peak99=float(np.percentile(dev, 99)), max=float(dev.max()),
                valley01=float(np.percentile(dev, 1)), min=float(dev.min()),
                std=float(dev.std()), p2v=float(np.percentile(dev, 99) - np.percentile(dev, 1)))


def band_t60(h, fc):
    sos = butter(3, [fc / np.sqrt(2), min(fc * np.sqrt(2), FS * 0.45)], "bandpass", fs=FS, output="sos")
    y = sosfilt(sos, h)
    e = np.cumsum((y**2)[::-1])[::-1]
    # 最初の直接の成分(最小位相の頭)とフィルタ自身の鳴りを除いて、モードの尾の傾きを測る:
    # max(30 ms, 4 周期) から先の EDC の、その点から 0〜−20 dB の傾き(T20 × 3)
    i0 = int(max(0.03, 4.0 / fc) * FS)
    edc = 10 * np.log10(e[i0:] / e[i0] + 1e-300)
    t = np.arange(len(edc)) / FS
    m = edc > -20
    if m.sum() < 10:
        return None
    slope = np.polyfit(t[m], edc[m], 1)[0]
    return float(-60 / slope)


def energy_profile(h):
    e = h**2
    tot = e.sum()
    edges = [0, 0.010, 0.050, 0.200, len(h) / FS]
    frac = [float(e[int(a * FS):int(b * FS)].sum() / tot) for a, b in zip(edges[:-1], edges[1:])]
    edc = 10 * np.log10(np.cumsum(e[::-1])[::-1] / tot + 1e-300)
    t20 = float(np.argmax(edc < -20) / FS)
    t40 = float(np.argmax(edc < -40) / FS)
    return frac, t20, t40


def design_q(board):
    fm, Q = body._modes(FS, 7, board=board)
    out = {}
    for lo, hi in [(50, 150), (150, 300), (300, 600), (600, 1200), (1200, 5000)]:
        m = (fm >= lo) & (fm < hi)
        out[f"{lo}-{hi}"] = (float(np.median(Q[m])), float(Q[m].min()), float(Q[m].max()))
    return fm, Q, out


def board_metrics(board):
    fr, db = response(board)
    h = board_ir(board)
    lowb = sosfilt(butter(3, [50, 300], "bandpass", fs=FS, output="sos"), h)
    t60 = {fc: band_t60(h, fc) for fc in (63, 125, 250, 500, 1000, 2000, 4000)}
    qeff = {fc: (None if v is None else np.pi * fc * v / np.log(1000)) for fc, v in t60.items()}
    frac, t20, t40 = energy_profile(h)
    lfrac, lt20, lt40 = energy_profile(lowb)
    fm, Q, qd = design_q(board)
    return dict(pv=peaks_valleys(fr, db), pv_mid=peaks_valleys(fr, db, 600, 1500),
                t60=t60, qeff=qeff, qdesign=qd, frac=frac, t20=t20, t40=t40,
                low_frac=lfrac, low_t20=lt20, low_t40=lt40, ir_len=len(h) / FS,
                overlap150=float(0.05 * 150 / np.median(Q[(fm > 100) & (fm < 200)])),
                overlap550=float(0.05 * 550 / np.median(Q[(fm > 450) & (fm < 650)])))


# ----------------------------------------------------------------------------
# G2 の倍音ごとの色付け
# ----------------------------------------------------------------------------
_STR: dict = {}


def string_force(name, vel, dur=4.0):
    key = (name, vel, dur)
    if key not in _STR:
        _STR[key] = render_note(hz(NAMES[name]), vel, dur)
    return _STR[key]


def partial_levels(s, f0, B, N=16, t0=0.05, t1=1.0):
    seg = s[int(t0 * FS):int(t1 * FS)]
    seg = seg * np.hanning(len(seg))
    nfft = 1 << 20
    X = np.abs(np.fft.rfft(seg, nfft))
    fr = np.fft.rfftfreq(nfft, 1 / FS)
    out = []
    for n in range(1, N + 1):
        fe = n * f0 * np.sqrt(1 + B * n * n)
        m = (fr > fe * 0.985) & (fr < fe * 1.015)
        out.append(20 * np.log10(X[m].max()))
    return np.array(out)


def coloring(board, name="G2", vel=2.5):
    f0 = hz(NAMES[name])
    B = NoteParams(f0).B
    x = string_force(name, vel)
    y = body.to_audio(x, wet=0.0, f0=f0, normalize=False, board=board).mean(axis=1)
    ps, py = partial_levels(x, f0, B), partial_levels(y, f0, B)
    d = py - ps
    d -= d.mean()
    return d, ps - ps.max(), py - py.max()


def fine(board, name, d):
    """色付け d から、目標 T(f) のなめらかな傾き(放射効率・ふくらみ・高域の上がり)を除いた分 = モードの山谷の色。"""
    f0 = hz(NAMES[name])
    B = NoteParams(f0).B
    n = np.arange(1, len(d) + 1)
    t = body._target_db(n * f0 * np.sqrt(1 + B * n * n), 0.0, None, board)
    r = d - t
    return r - r.mean()


def spread_over_keys(board, lo=28, hi=55):
    """MIDI lo〜hi の各鍵で、倍音 1〜16 のうち 700 Hz 以下の倍音の位置での響板の利得(弦は計算せず、
    ±1 Hz のパワー平均)から目標 T(f) を引いたばらつき = モードの山谷が付ける色の大きさ。
    → (標準偏差の平均, いちばん持ち上がる倍音の中央値, いちばん沈む倍音の中央値, 全鍵で最も沈む倍音)"""
    h = body._soundboard_pair(FS, 7, board=board).mean(axis=1)
    nfft = 1 << 19
    P = np.abs(np.fft.rfft(h, nfft)) ** 2
    fr = np.fft.rfftfreq(nfft, 1 / FS)
    w = int(1.0 / fr[1])
    cs = np.concatenate([[0], np.cumsum(P)])
    Ps = (cs[2 * w + 1:] - cs[:-2 * w - 1]) / (2 * w + 1)
    frs = fr[w:-w]
    sd, mx, mn = [], [], []
    for m in range(lo, hi + 1):
        f0 = hz(m)
        B = NoteParams(f0).B
        n = np.arange(1, 17)
        fn = n * f0 * np.sqrt(1 + B * n * n)
        fn = fn[fn < 700]
        r = 10 * np.log10(np.interp(fn, frs, Ps)) - body._target_db(fn, 0.0, None, board)
        r -= r.mean()
        sd.append(r.std()); mx.append(r.max()); mn.append(r.min())
    return float(np.mean(sd)), float(np.median(mx)), float(np.median(mn)), float(np.min(mn))


# ----------------------------------------------------------------------------
# 書き出し
# ----------------------------------------------------------------------------
def write(path, y):
    peak = float(np.max(np.abs(y)))
    if peak > 1.0:
        print(f"  注意: {path.name} が 0 dBFS を超えた(山 {20*np.log10(peak):+.1f} dBFS)。切り詰める")
    wavfile.write(path, FS, np.clip(y, -1, 1).astype(np.float32))
    return 20 * np.log10(peak + 1e-12)


def renders():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    singles = [("G2", "mf"), ("G2", "f"), ("A1", "mf"), ("C2", "mf"), ("C3", "mf"), ("C4", "mf")]
    for board in BOARDS:
        for name, dyn in singles:
            f0 = hz(NAMES[name])
            x = string_force(name, VEL[dyn])
            y = body.to_audio(x, f0=f0, normalize=False, tail=True, board=board) * GAIN
            p = write(OUT / f"{board}_{name}_{dyn}.wav", y)
            rows.append((f"{board}_{name}_{dyn}.wav", p))
        notes = [Note(t=0.45 * i, f0=hz(NAMES[nm]), vel=2.5, dur=3.0) for i, nm in enumerate(["C1", "G1", "C2", "G2", "C3"])]
        y = render_performance(notes, pedal=[(0.0, 1.0), (5.5, 0.0)], tail=3.0, normalize=False, board=board) * GAIN
        p = write(OUT / f"{board}_arp_C1-G1-C2-G2-C3_pedal.wav", y)
        rows.append((f"{board}_arp_C1-G1-C2-G2-C3_pedal.wav", p))
    return rows


# ----------------------------------------------------------------------------
# 図と表
# ----------------------------------------------------------------------------
def figures(cols):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(2, 1, figsize=(11, 7.5))
    for board, c in zip(BOARDS, ["tab:blue", "tab:red"]):
        fr, db = response(board)
        m = (fr >= 40) & (fr <= 5000)
        ax[0].semilogx(fr[m], db[m], color=c, lw=0.7, label=f"{board} (raw)")
        tgt = body._target_db(np.maximum(fr[m], 1), 0.0, None, board)
        ax[0].semilogx(fr[m], tgt - np.median(tgt[(fr[m] > 200) & (fr[m] < 4000)]), "--", color=c, lw=1.2,
                       label=f"{board} target T(f)")
        m2 = (fr >= 50) & (fr <= 700)
        ax[1].plot(fr[m2], db[m2], color=c, lw=0.8, label=board)
    f0 = hz(NAMES["G2"])
    B = NoteParams(f0).B
    for n in range(1, 8):
        ax[1].axvline(n * f0 * np.sqrt(1 + B * n * n), color="gray", lw=0.6, ls=":")
    ax[0].set(xlim=(40, 5000), ylim=(-40, 25), xlabel="Hz", ylabel="dB",
              title="soundboard response (bridge force -> pressure, L), 0 dB = median 200-4000 Hz")
    ax[1].set(xlim=(50, 700), ylim=(-40, 25), xlabel="Hz", ylabel="dB",
              title="low-mid range (linear axis). dotted = G2 partials 1-7")
    for a in ax:
        a.grid(alpha=0.3)
        a.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "response.png", dpi=110)
    plt.close(fig)

    fig, ax = plt.subplots(1, 2, figsize=(12, 4))
    k = np.arange(1, 17)
    for i, (board, c) in enumerate(zip(BOARDS, ["tab:blue", "tab:red"])):
        d = cols[board]["G2"]
        ax[0].bar(k + (i - 0.5) * 0.4, d, 0.4, color=c, label=f"{board} (std {d.std():.1f} dB)")
        ax[1].plot(k, cols[board]["G2_out"], "o-", color=c, label=f"{board} out")
    ax[1].plot(k, cols["v1"]["G2_str"], "k.--", label="string (bridge force)")
    ax[0].set(xlabel="partial", ylabel="dB", title="G2 mf: board coloring per partial (out - string, mean 0)")
    ax[1].set(xlabel="partial", ylabel="dB (max = 0)", title="G2 mf: partial levels")
    for a in ax:
        a.grid(alpha=0.3)
        a.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "g2_coloring.png", dpi=110)
    plt.close(fig)

    fig, ax = plt.subplots(1, 2, figsize=(12, 4))
    for board, c in zip(BOARDS, ["tab:blue", "tab:red"]):
        h = board_ir(board)
        for j, (lo, hi) in enumerate([(50, 300), (300, 5000)]):
            y = sosfilt(butter(3, [lo, hi], "bandpass", fs=FS, output="sos"), h)
            e = np.cumsum((y**2)[::-1])[::-1]
            t = np.arange(len(e)) / FS
            ax[j].plot(t, 10 * np.log10(e / e[0] + 1e-300), color=c, label=board)
            ax[j].set(title=f"IR energy decay (Schroeder), {lo}-{hi} Hz", xlabel="s", ylabel="dB", ylim=(-70, 2), xlim=(0, 1.0))
    for a in ax:
        a.grid(alpha=0.3)
        a.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "ir_decay.png", dpi=110)
    plt.close(fig)


def fmt(v, nd=1):
    return "–" if v is None else f"{v:.{nd}f}"


def tables(mets, cols):
    L = []
    a, b = mets["v1"], mets["v2"]
    L.append("| 項目 | 実物(文献) | v1(いま) | v2(新) |")
    L.append("|---|---|---|---|")
    L.append(f"| 最初のモード・間隔 | アップライト 81 Hz・約 22 Hz・0.06 個/Hz(Ege 2013)、小型グランドの間隔 約 22 Hz(Suzuki 1986) "
             f"| 55 Hz・平均 20 Hz(0.05 個/Hz) | 同じ |")
    qd1, qd2 = a["qdesign"], b["qdesign"]
    L.append(f"| モードの Q(設計、中央値 50–150 / 300–600 / 1.2–5 kHz) | η 1〜3 %、平均 2.3 % → Q 33〜100、平均 43(Ege 2013)。"
             f"数 kHz まで 2 % ± 1 %(Boutillon・Ege 2013) | {qd1['50-150'][0]:.0f} / {qd1['300-600'][0]:.0f} / {qd1['1200-5000'][0]:.0f} "
             f"| {qd2['50-150'][0]:.0f} / {qd2['300-600'][0]:.0f} / {qd2['1200-5000'][0]:.0f}(範囲 {min(v[1] for v in qd2.values()):.0f}〜{max(v[2] for v in qd2.values()):.0f}) |")
    L.append(f"| モードの重なり μ = n·f/Q(150 Hz / 550 Hz) | 約 30 % / 約 70 %(Ege 2013) "
             f"| {a['overlap150']*100:.0f} % / {a['overlap550']*100:.0f} % | {b['overlap150']*100:.0f} % / {b['overlap550']*100:.0f} % |")
    for key, lab in [("pv", "100–600 Hz"), ("pv_mid", "600–1500 Hz")]:
        p1, p2 = a[key], b[key]
        L.append(f"| 山谷({lab}、1/2 oct の対数平均から。99 % 点 / 1 % 点 / 標準偏差) | 低中音域で ±10 dB 前後"
                 f"(Wogram 1980、Giordano 1997・1998 の駆動点インピーダンスの図からの概略) "
                 f"| {p1['peak99']:+.1f} / {p1['valley01']:+.1f} / {p1['std']:.1f} dB "
                 f"| {p2['peak99']:+.1f} / {p2['valley01']:+.1f} / {p2['std']:.1f} dB |")
    for fc in (63, 125, 250, 500, 1000, 2000):
        L.append(f"| IR の尾の T60・実効 Q({fc} Hz 帯、30 ms 以降) | Q 43 なら T60 = {6.91*43/(np.pi*fc):.2f} s "
                 f"| {fmt(a['t60'][fc], 2)} s・Q {fmt(a['qeff'][fc], 0)} | {fmt(b['t60'][fc], 2)} s・Q {fmt(b['qeff'][fc], 0)} |")
    f1, f2 = a["frac"], b["frac"]
    L.append("| IR のエネルギー 0–10 / 10–50 / 50–200 / 200 ms– | – | "
             + " / ".join(f"{v*100:.1f} %" for v in f1) + " | " + " / ".join(f"{v*100:.1f} %" for v in f2) + " |")
    f1, f2 = a["low_frac"], b["low_frac"]
    L.append("| 〃(50–300 Hz 帯だけ) | – | "
             + " / ".join(f"{v*100:.1f} %" for v in f1) + " | " + " / ".join(f"{v*100:.1f} %" for v in f2) + " |")
    L.append(f"| −20 / −40 dB に落ちる時刻(全帯域 / 50–300 Hz) | – | {a['t20']*1e3:.0f} / {a['t40']*1e3:.0f} ms・"
             f"{a['low_t20']*1e3:.0f} / {a['low_t40']*1e3:.0f} ms | {b['t20']*1e3:.0f} / {b['t40']*1e3:.0f} ms・"
             f"{b['low_t20']*1e3:.0f} / {b['low_t40']*1e3:.0f} ms |")
    L.append(f"| IR の長さ | – | {a['ir_len']:.1f} s | {b['ir_len']:.1f} s |")
    L.append("| 放射効率 | 1 kHz 付近まで低く、1〜1.6 kHz にかけてなめらかに上がる(Suzuki 1986)。"
             "コインシデンス 1.5〜1.8 kHz(Boutillon・Ege 2013) | 70 Hz 以下 −6 dB/oct(双極子)、"
             "400 Hz〜1.2 kHz +3 dB/oct、1.2〜6 kHz +6 dB/oct。100〜400 Hz は平ら "
             f"| v1 + 60〜{body.V2_RAD_F:.0f} Hz に +{body.V2_RAD_DB_OCT:.0f} dB/oct(低いほど弱く) |")
    L.append(f"| ノックの結合(f0 の半分より下を何倍) | – | f0 ≤ 150 Hz で 1、それより上 0.25(段) "
             f"| {body.V2_KNOCK_F[0]:.0f} Hz 以下 {body.V2_KNOCK_BASS} → {body.V2_KNOCK_F[1]:.0f} Hz で 0.25(対数でなめらか) |")
    sp = {bd: spread_over_keys(bd) for bd in BOARDS}
    L.append("| 倍音ごとの色(E1〜G3 の 28 鍵、700 Hz 以下の倍音での響板の利得 − 目標 T(f)。標準偏差の平均 / "
             "最も上がる倍音の中央値 / 最も沈む倍音の中央値 / 全鍵で最も沈む倍音) | – | "
             + " | ".join(f"{v[0]:.1f} / {v[1]:+.1f} / {v[2]:+.1f} / {v[3]:+.1f} dB" for v in sp.values()) + " |")
    tab1 = "\n".join(L)
    L = ["| 倍音 | " + " | ".join(str(k) for k in range(1, 17)) + " | ばらつき(うち山谷の分) |",
         "|---|" + "---|" * 17]
    for board in BOARDS:
        d = cols[board]["G2"]
        L.append(f"| {board} | " + " | ".join(f"{v:+.1f}" for v in d) + f" | {d.std():.1f} dB({fine(board, 'G2', d).std():.1f} dB) |")
    L.append("| 弦(最大 = 0) | " + " | ".join(f"{v:.1f}" for v in cols["v1"]["G2_str"]) + " | |")
    for board in BOARDS:
        L.append(f"| {board} の音(最大 = 0) | " + " | ".join(f"{v:.1f}" for v in cols[board]["G2_out"]) + " | |")
    return tab1, "\n".join(L)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--metrics", action="store_true")
    a = ap.parse_args()
    mets = {b: board_metrics(b) for b in BOARDS}
    cols = {}
    for b in BOARDS:
        d, s, o = coloring(b, "G2", 2.5)
        cols[b] = dict(G2=d, G2_str=s, G2_out=o)
        for nm in ("A1", "C2", "C3"):
            cols[b][nm] = coloring(b, nm, 2.5)[0]
    tab1, tab2 = tables(mets, cols)
    print(tab1)
    print(tab2)
    for nm in ("A1", "C2", "C3"):
        print(nm, " ".join(f"{b}: {cols[b][nm].std():.1f} dB (fine {fine(b, nm, cols[b][nm]).std():.1f})" for b in BOARDS))
    if a.metrics:
        return
    OUT.mkdir(parents=True, exist_ok=True)
    figures(cols)
    rows = renders()
    for r in rows:
        print(f"{r[0]:42s} peak {r[1]:+.1f} dBFS")
    other = "\n".join(f"| {nm} | " + " | ".join(f"{cols[b][nm].std():.1f} dB" for b in BOARDS) + " |" for nm in ("A1", "C2", "G2", "C3"))
    wavs = "\n".join(f"| {r[0]} | {r[1]:+.1f} dBFS |" for r in rows)
    md = REPORT.format(tab1=tab1, tab2=tab2, other=other, wavs=wavs, gain=GAIN,
                       peak=body.V2_PEAK_DB, dip=body.V2_DIP_DB, eta=body.V2_ETA * 100,
                       smix=body.V2_SMOOTH_MIX, rad=body.V2_RAD_DB_OCT, radf=body.V2_RAD_F,
                       k0=body.V2_KNOCK_F[0], k1=body.V2_KNOCK_F[1], kb=body.V2_KNOCK_BASS)
    (OUT / "report.md").write_text(md, encoding="utf-8")
    (OUT / "metrics.json").write_text(json.dumps({b: {k: v for k, v in m.items()} for b, m in mets.items()},
                                                 ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("wrote", OUT)


REPORT = """# 低音の響板: v1(いま)と v2(実物寄り)

`python tests_bass_board.py` で作り直せる。v2 は `body.to_audio(..., board="v2")`、
`perform.render_performance(..., board="v2")`、または `body.BOARD = "v2"` で全体を切り替え(既定は v1 のまま)。

## 実物との比較

{tab1}

文献の値: Ege, Boutillon, Rébillat (2013) JSV 332「Vibroacoustics of the piano soundboard: (Non)linearity and modal properties
in the low- and mid-frequency ranges」(アップライトの響板の高分解能モード解析)、Boutillon & Ege (2013)
「Vibroacoustics of the piano soundboard: reduced models, mobility synthesis, and acoustical radiation regime」、
Suzuki (1986) JASA 80、Giordano (1997・1998) JASA、Wogram (1980)、Conklin (1996) JASA 100。
Ege・Boutillon の数値は本文から。駆動点の山谷(±10 dB 前後)と放射効率の形は図からの概略値。

## G2(98 Hz, mf)の倍音ごとの色付け(響板を通した音 − 弦、平均 0)[dB]

{tab2}

![G2 の色付け](g2_coloring.png)

ほかの音の色付けのばらつき(倍音 1〜16 の標準偏差。かっこ内は目標 T(f) のなめらかな傾きを除いた、モードの山谷による分):

| 音 | v1 | v2 |
|---|---|---|
{other}

読み方: v2 の山は鋭い(Q ≈ 43 → 100 Hz で幅 2〜3 Hz)ので、ある音の倍音が山に乗るかどうかは鍵ごとに違う。
G2 はたまたま低い倍音が山を外れて「床」に乗るので、持続音の倍音の色(かっこ内)は v1 と同程度で、
違いは主に (1) 放射効率の傾きで基音が下がる、(2) 打鍵直後に響板のモードが鳴る(IR の減衰の図、50〜300 Hz)
のほう。鍵をまたいだ平均は上の表の「倍音ごとの色」の行(v1 は ±2 dB 程度にそろっている)。

## 周波数特性・IR

![周波数特性](response.png)

![IR の減衰](ir_decay.png)

## v2 で変えたこと(body.py の V2_* 定数)

1. **モードの減衰**: Q を v1 の 10〜30(低いほど小さい)から、実測の損失係数 η = {eta:.1f} %(ばらつきあり、Q ≈ 43)に。
   低いモードは T60 が 1 s 前後になり、打鍵直後に響板自身が鳴ってふくらむ(ボディの鳴り)。
2. **山谷を非対称に**: 局所の対数平均から、山は +{peak:.0f} dB まで、谷は −{dip:.0f} dB で止める(600 Hz まで。
   1 kHz より上は v1 と同じ ±6 dB)。なめらかな成分(駒・枠の直接放射)を 0.8 → {smix} に。
   谷は浅いので倍音が1本だけ消えることはなく、山に当たった倍音が持ち上がって音ごとに違う色が付く。
3. **放射効率**: 60〜{radf:.0f} Hz に +{rad:.0f} dB/oct(低いほど放射しにくい)。低音の基音が弦の出力のまま強く出ない。
4. **ノック**: 準静的な力(f0 の半分より下)の結合を、v1 の「150 Hz で 1 → 0.25 の段」から
   {k0:.0f} Hz 以下 {kb} → {k1:.0f} Hz で 0.25 のなめらかな形に。低音の {kb} 倍(+3 dB)は、弦のモデルに入っていない
   アクション・鍵盤の底・フレーム経由の打撃(Askenfelt 1993)を同じ形の力として足す近似。v2 の響板では
   低いモードが長く鳴るので、ノックが低いモード群を叩いて「ドン」と響く。

## 書き出したもの(正規化しない。固定ゲイン {gain}、wet = 0.3、32 bit float)

| ファイル | 山 |
|---|---|
{wavs}

分散和音は C1–G1–C2–G2–C3 を 0.45 s おきに mf、ダンパーペダルを踏みっぱなし(5.5 s で離す)。
"""

if __name__ == "__main__":
    main()
