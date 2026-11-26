"""低音のファントム倍音(弦の張力の揺れ・縦振動)の聴き比べと数値。  python bass_phantom.py

out/bass_phantom/ に、非線形のオフ(今の音)とオン(strings.Nonlinear())の wav と、スペクトルの図、report.md を書く。
  - 音: G2 単音(mf・ff)、A1・C2・C3 の単音(mf・ff)、C1–G1–C2–G2–C3 の分散和音(サスティンペダルあり)
  - 音量: 正規化しない。全部同じ固定ゲイン(engine の CAL_GAIN − 6 dB。CAL_GAIN は C4・vel 100 の単音のピークが
    −12 dBFS になる値。オンの ff でピークが 0 dBFS を超えないように 6 dB 下げた)
  - 切り替え: off(今の音)/ long(縦振動だけ、Bank & Sujbert。横の弦はオフとビット単位で同じ = ピッチグライドなし)/
    tension(張力の揺れだけ、Kirchhoff–Carrier。ピッチグライド)/ both(両方)
  - 参考: G2 ff と分散和音は、縦振動だけで縦の重みを半分(−6 dB)にしたもの(long-half)も書く
  - アタック(5–60 ms)の 2 kHz 以上のうち、倍音の線から外れた(非調波の)エネルギーの割合
  - 数値(弦の出力 = 駒の力で測る。響板・部屋は線形なので、オンとオフの差はそのまま残る):
      縦の力(ファントム倍音・縦の共振)の帯域レベル / 横の力の帯域レベル、縦の共振の付近のピーク、
      ピッチグライド(単弦で測る)、強さとの関係(強さ2倍で何 dB 増えるか)、張力の揺れ ΔT/T0
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, hilbert, sosfiltfilt

import strings
from engine.render import CAL_GAIN
from params import FS, string_phys
from perform import Note, render_performance

OUT = Path(__file__).parent / "out" / "bass_phantom"
MF, FF = 2.5, 5.0   # ハンマーの速さ [m/s](analyze.py と同じ)
GAIN = CAL_GAIN * 10 ** (-6 / 20)


def midi(m):
    return 440.0 * 2 ** ((m - 69) / 12)


NOTES = {"A1": midi(33), "C2": midi(36), "G2": midi(43), "C3": midi(48)}
BANDS = [(250, 500), (500, 1000), (1000, 2000), (2000, 4000), (4000, 8000)]


def spectrum(x, t0=0.05, t1=1.05):
    seg = x[int(t0 * FS):int(t1 * FS)]
    X = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) ** 2
    return np.fft.rfftfreq(len(seg), 1 / FS), X


def band_db(fr, X, a, b):
    return 10 * np.log10(X[(fr >= a) & (fr < b)].sum() + 1e-30)


def f1_track(x, f0, t0, t1):
    y = sosfiltfilt(butter(2, [f0 * 0.9, f0 * 1.1], "bandpass", fs=FS, output="sos"), x)
    ph = np.unwrap(np.angle(hilbert(y)))
    a, b = int(t0 * FS), int(t1 * FS)
    return np.polyfit(np.arange(a, b) / FS, ph[a:b], 1)[0] / (2 * np.pi)


def string_numbers(name, f0, vel, dur=2.0):
    """1音の数値(弦の出力で)。"""
    on, p, sc, hf, info = strings.render_note(f0, vel, dur, nonlinear=True, return_info=True)
    tr = on - info["F_long"]                      # 横の力(張力の揺れ込み)
    fr, Xt = spectrum(tr)
    _, Xl = spectrum(info["F_long"])
    _, Xo = spectrum(on)
    rel = [band_db(fr, Xl, a, b) - band_db(fr, Xt, a, b) for a, b in BANDS]
    tot = [band_db(fr, Xo, a, b) - band_db(fr, Xt, a, b) for a, b in BANDS]
    # 縦の第1モードの付近(±15%)で、いちばん大きい縦の成分と、その付近のいちばん大きい横の倍音の比
    fL1 = info["f_long"][0] if info["f_long"] else None
    pk = None
    if fL1:
        m = (fr > 0.85 * fL1) & (fr < 1.15 * fL1)
        pk = (float(fr[m][np.argmax(Xl[m])]), 10 * np.log10(Xl[m].max() / Xt[m].max()))
    # ピッチグライド(単弦。複弦はうなりで基音の位相が跳ぶので測れない)
    off1 = strings.render_note(f0, vel, 3.0, detune_cents=[0.0])
    on1, *_, i1 = strings.render_note(f0, vel, 3.0, detune_cents=[0.0], nonlinear=True, return_info=True)
    t1 = on1 - i1["F_long"]
    glide = [1200 * np.log2(f1_track(t1, f0, a, b) / f1_track(off1, f0, a, b))
             for a, b in [(0.02, 0.1), (0.1, 0.3), (0.5, 1.0), (2.0, 2.9)]]
    pitch_off = 1200 * np.log2(f1_track(off1, f0, 1.0, 2.9) / f0)
    i = np.nonzero(hf != 0)[0].max() + 1
    T0 = info["phys"].T0
    return dict(name=name, f0=f0, vel=vel, rel=rel, tot=tot, peak=pk, fL=info["f_long"], glide=glide,
                pitch_off=pitch_off, dT_peak=100 * info["dT"].max() / T0,
                dT_after=100 * info["dT"][i:i + int(0.2 * FS)].mean() / T0, fr=fr, Xt=Xt, Xl=Xl, Xo=Xo)


def vel_scaling(f0):
    """強さ 1・2・4 m/s で、縦の力(1–4 kHz)と横の力(同じ帯域)のレベル。"""
    rows = []
    for v in (1.0, 2.0, 4.0):
        on, *_, info = strings.render_note(f0, v, 1.2, nonlinear=True, return_info=True)
        fr, Xt = spectrum(on - info["F_long"])
        _, Xl = spectrum(info["F_long"])
        rows.append((v, band_db(fr, Xt, 1000, 4000), band_db(fr, Xl, 1000, 4000)))
    return rows


def partial_lines(off, f0, B, fmax=10000.0):
    """オフの音(0.05–2.05 s、1 Hz 刻み)のスペクトルから、横の倍音の線の周波数を拾う(複弦は束で1本)。"""
    seg = off[int(0.05 * FS):int(2.05 * FS)]
    X = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), 2 * FS))
    fr = np.fft.rfftfreq(2 * FS, 1 / FS)
    lines = []
    n = 1
    while True:
        fe = n * f0 * np.sqrt(1 + B * n * n)
        if fe > fmax:
            break
        m = (fr > fe - 0.3 * f0) & (fr < fe + 0.3 * f0)
        lines.append(float(fr[m][np.argmax(X[m])]))
        n += 1
    return np.array(lines)


ATT = (0.005, 0.060)   # アタックの区間 [s]
W_LINE = 25.0          # 倍音の線とみなす幅 ±[Hz](55 ms の Hann の主ローブの半分は 36 Hz)


def attack_inharmonic(f0, vel, mode):
    """アタック(5–60 ms)の 2–10 kHz で、(1) 倍音の線から ±W_LINE より外のエネルギーの割合 [%]、
    (2) 縦の経路のエネルギー / (横 + 縦) [%](成分で分けた割合。線の上に重なるものも含む)。"""
    off, p, *_ = strings.render_note(f0, vel, 2.1, return_info=True)
    lines = partial_lines(off, f0, p.B)
    if mode == "off":
        x, xl = off, np.zeros_like(off)
    else:
        x, *_, info = strings.render_note(f0, vel, 2.1, nonlinear=mode, return_info=True)
        xl = info["F_long"]
    a, b = int(ATT[0] * FS), int(ATT[1] * FS)
    nfft = 1 << 16
    win = np.hanning(b - a)
    fr = np.fft.rfftfreq(nfft, 1 / FS)
    X = np.abs(np.fft.rfft(x[a:b] * win, nfft)) ** 2
    XL = np.abs(np.fft.rfft(xl[a:b] * win, nfft)) ** 2
    XT = np.abs(np.fft.rfft((x - xl)[a:b] * win, nfft)) ** 2
    hi = (fr >= 2000) & (fr < 10000)
    near = np.min(np.abs(fr[:, None] - lines[None, :]), axis=1) <= W_LINE
    off_line = 100 * X[hi & ~near].sum() / X[hi].sum()
    share = 100 * XL[hi].sum() / (XL[hi].sum() + XT[hi].sum())
    # アタックの 2–5 kHz と持続部(0.3–1.3 s)の 2–5 kHz の差(短い区間の値は区間の長さで割ってそろえる)
    def lev(y, t0, t1):
        s = y[int(t0 * FS):int(t1 * FS)]
        Y = np.abs(np.fft.rfft(s * np.hanning(len(s)), nfft)) ** 2
        return 10 * np.log10(Y[(fr >= 2000) & (fr < 5000)].sum() / len(s))
    att_vs_sus = lev(x, *ATT) - lev(x, 0.3, 1.3)
    return off_line, share, att_vs_sus


def speed():
    """弦の計算(4 s の単音)の時間 [s]: オフ / 張力の揺れだけ / 両方。numba のコンパイルは除く、3 回の最小。"""
    import time
    rows = []
    for name, f0 in (("A1", NOTES["A1"]), ("G2", NOTES["G2"]), ("C4", midi(60))):
        ts = []
        for nl in (False, strings.Nonlinear(longitudinal=False), True):
            strings.render_note(f0, 2.0, 0.05, nonlinear=nl)
            best = 1e9
            for _ in range(3):
                t = time.perf_counter()
                strings.render_note(f0, 4.0, 4.0, nonlinear=nl)
                best = min(best, time.perf_counter() - t)
            ts.append(best)
        rows.append((name, *ts))
    return rows


def audio(notes, pedal, length, nl):
    y = render_performance(notes, pedal, length=length, normalize=False, nonlinear=nl)
    return (y * GAIN).astype(np.float32)


def write_wavs():
    files = []
    pieces = []
    for name, f0 in NOTES.items():
        for lab, v in (("mf", MF), ("ff", FF)):
            pieces.append((f"{name}_{lab}", [Note(0.0, f0, v, 3.0)], (), 5.0))
    arp = [Note(0.4 * i, midi(m), 4.0, 4.0 - 0.4 * i) for i, m in enumerate((24, 31, 36, 43, 48))]
    pieces.append(("arp_C1-G1-C2-G2-C3_pedal", arp, [(0.0, 1.0), (6.0, 0.0)], 8.0))
    peaks = []
    for stem, notes, pedal, length in pieces:
        variants = [("off", False), ("long", "long"), ("tension", "tension"), ("both", "both")]
        if stem.startswith(("G2_ff", "arp")):
            variants.append(("long-half", strings.Nonlinear(tension=False, long_gain=0.5)))
        for tag, nl in variants:
            y = audio(notes, pedal, length, nl)
            path = OUT / f"{stem}_{tag}.wav"
            wavfile.write(path, FS, y)
            files.append(path)
            peaks.append((path.name, 20 * np.log10(np.abs(y).max() + 1e-12)))
    return files, peaks


def plot(rows, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(len(rows), 1, figsize=(12, 3.0 * len(rows)), sharex=True)
    for ax, r in zip(axes, rows):
        fr = r["fr"]
        ref = r["Xt"].max()
        sm = lambda X: 10 * np.log10(np.convolve(X, np.ones(5) / 5, "same") / ref + 1e-20)
        ax.plot(fr, sm(r["Xt"]), lw=0.6, color="0.55", label="off-like: transverse only")
        ax.plot(fr, sm(r["Xo"]), lw=0.6, color="C0", alpha=0.8, label="on: total")
        ax.plot(fr, sm(r["Xl"]), lw=0.7, color="C3", label="on - transverse = longitudinal path")
        for f in r["fL"]:
            ax.axvline(f, color="C3", ls=":", lw=0.8)
        ax.set(xlim=(0, 6000), ylim=(-100, 5), ylabel="dB",
               title=f"{r['name']} vel {r['vel']} m/s  (dotted: longitudinal modes)")
        ax.grid(alpha=0.3)
        ax.legend(fontsize=7, loc="upper right")
    axes[-1].set_xlabel("Hz")
    fig.tight_layout()
    fig.savefig(path, dpi=100)
    plt.close(fig)


def band_plot(rows, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(8, 4))
    c = [np.sqrt(a * b) for a, b in BANDS]
    for r in rows:
        ax.semilogx(c, r["tot"], "o-", label=f"{r['name']} v={r['vel']}")
    ax.set(xlabel="Hz", ylabel="dB", title="on - off (band level of the string output)")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(path, dpi=100)
    plt.close(fig)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, f0 in NOTES.items():
        for v in (MF, FF):
            r = string_numbers(name, f0, v)
            rows.append(r)
            print(name, v, [round(x, 1) for x in r["rel"]], r["peak"], [round(g, 2) for g in r["glide"]])
    scal = {name: vel_scaling(f0) for name, f0 in (("A1", NOTES["A1"]), ("G2", NOTES["G2"]))}
    plot(rows, OUT / "spectra.png")
    band_plot(rows, OUT / "bands.png")
    files, peaks = write_wavs()
    sp = speed()
    att = []
    for name in ("A1", "C2", "G2"):
        for lab, v in (("mf", MF), ("ff", FF)):
            att.append((name, lab, [attack_inharmonic(NOTES[name], v, m) for m in ("off", "long", "tension", "both")]))

    L = []
    L.append("# 低音のファントム倍音(張力の揺れ・縦振動)— オフ / オン\n")
    L.append("`python bass_phantom.py` で作り直せる。式と理由は `strings.NONLINEAR_DOC`。"
             "音量は正規化せず、全ファイル同じ固定ゲイン(engine の CAL_GAIN − 6 dB)。\n")
    L.append("ファイル名の末尾: `off` = 今の音、`long` = 縦振動だけ(`nonlinear=\"long\"`、横の弦はオフとビット単位で同じ"
             " = ピッチグライドなし)、`tension` = 張力の揺れだけ(`\"tension\"`)、`both` = 両方(`True`)、"
             "`long-half` = 縦振動だけで縦の重みを半分(`Nonlinear(tension=False, long_gain=0.5)`)。"
             "下の数値の表は、ことわりがなければ both。\n")
    L.append("## 弦の物性(params.string_phys)\n")
    L.append("| 音 | f0 [Hz] | L [m] | EA [kN] | T0 [N] | f_L1 [Hz](f_L1/f0) | 解いた縦のモード |")
    L.append("|---|---|---|---|---|---|---|")
    for name, f0 in NOTES.items():
        ph = string_phys(f0)
        r = next(r for r in rows if r["name"] == name)
        L.append(f"| {name} | {f0:.1f} | {ph.L:.2f} | {ph.EA / 1e3:.0f} | {ph.T0:.0f} | "
                 f"{ph.long_ratio * f0:.0f}({ph.long_ratio:.1f}) | {len(r['fL'])} 本(〜{max(r['fL']):.0f} Hz) |")
    L.append("\n## 縦の力(ファントム倍音・縦の共振)のレベル\n")
    L.append("弦の出力(駒の力)の 0.05–1.05 s。縦の経路(H_l を通した縦の力)の帯域レベル − 横の力の帯域レベル [dB]。"
             "0 dB なら、その帯域では縦の成分が横の倍音と同じ強さ。\n")
    L.append("| 音 | 強さ | " + " | ".join(f"{a}–{b} Hz" for a, b in BANDS) + " | 縦の第1モード付近のピーク |")
    L.append("|---|---|" + "---|" * len(BANDS) + "---|")
    for r in rows:
        pk = f"{r['peak'][0]:.0f} Hz で横の最大 {r['peak'][1]:+.1f} dB" if r["peak"] else "-"
        L.append(f"| {r['name']} | {'mf' if r['vel'] == MF else 'ff'} | " +
                 " | ".join(f"{x:+.1f}" for x in r["rel"]) + f" | {pk} |")
    L.append("\nオン − オフ(全体の帯域レベルの差 [dB]、弦の出力):\n")
    L.append("| 音 | 強さ | " + " | ".join(f"{a}–{b} Hz" for a, b in BANDS) + " |")
    L.append("|---|---|" + "---|" * len(BANDS))
    for r in rows:
        L.append(f"| {r['name']} | {'mf' if r['vel'] == MF else 'ff'} | " + " | ".join(f"{x:+.1f}" for x in r["tot"]) + " |")
    L.append("\n![spectra](spectra.png)\n")
    L.append("![bands](bands.png)\n")
    L.append("## 強さとの関係(1–4 kHz)\n")
    L.append("| 音 | 強さ [m/s] | 横 [dB] | 縦 [dB] | 縦 − 横 [dB] |")
    L.append("|---|---|---|---|---|")
    for name, sr in scal.items():
        for v, t, l in sr:
            L.append(f"| {name} | {v} | {t:.1f} | {l:.1f} | {l - t:+.1f} |")
    for name, sr in scal.items():
        dt = [sr[i + 1][1] - sr[i][1] for i in range(2)]
        dl = [sr[i + 1][2] - sr[i][2] for i in range(2)]
        L.append(f"\n{name}: 強さ2倍ごとに 横 +{dt[0]:.1f} / +{dt[1]:.1f} dB、縦 +{dl[0]:.1f} / +{dl[1]:.1f} dB"
                 "(縦は横の振れの2乗で駆動されるので、相対的に強く弾くほど大きい)")
    L.append("\n## ピッチグライド(単弦、both − off [セント])と張力の揺れ\n")
    L.append("ピッチグライドは張力の揺れ(tension / both)だけから出る(tension と both は同じ値)。long(縦振動だけ)では"
             "横の弦がオフとビット単位で同じなので 0。目安(依頼の前提): 実物は低音の ff で数セント、mf ではほぼ聞こえない程度。\n")
    L.append("| 音 | 強さ | 0.02–0.1 s | 0.1–0.3 s | 0.5–1 s | 2–2.9 s | オフの音程 [セント] | ΔT/T0 最大 | ΔT/T0(ハンマーが離れて 0.2 s)|")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        g = r["glide"]
        L.append(f"| {r['name']} | {'mf' if r['vel'] == MF else 'ff'} | " + " | ".join(f"{x:+.2f}" for x in g) +
                 f" | {r['pitch_off']:+.2f} | {r['dT_peak']:.2f} % | {r['dT_after']:.2f} % |")
    L.append("\n## アタック(5–60 ms)の非調波の成分(2–10 kHz、弦の出力)\n")
    L.append(f"倍音の線 = オフの音の長い区間のスペクトルから拾った横の倍音の周波数(複弦は束で1本)。その ±{W_LINE:.0f} Hz より"
             "外のエネルギーの割合を「非調波」とする(オフでも窓の漏れで少し出るので、オフとの差を見る)。"
             "「縦の経路の割合」は成分で分けた値(縦の力のうち倍音の線に重なるもの = 2 f_n や近いファントムも含む)。"
             "「アタック − 持続」は 2–5 kHz の(長さあたりの)レベルの、5–60 ms と 0.3–1.3 s の差。\n")
    L.append("| 音 | 強さ | 非調波 off | long | tension | both | 縦の経路の割合 long | both | アタック − 持続 off | long | both |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for name, lab, r in att:
        L.append(f"| {name} | {lab} | " + " | ".join(f"{x[0]:.1f} %" for x in r) + " | " +
                 f"{r[1][1]:.0f} % | {r[3][1]:.0f} % | {r[0][2]:+.1f} dB | {r[1][2]:+.1f} dB | {r[3][2]:+.1f} dB |")
    L.append("\n## 速さ(弦の計算、4 s の単音、1 スレッド)\n")
    L.append("| 音 | オフ [s] | 張力の揺れだけ [s] | 両方 [s] | 両方 / オフ |")
    L.append("|---|---|---|---|---|")
    for name, a, b, c in sp:
        L.append(f"| {name} | {a:.3f} | {b:.3f} | {c:.3f} | ×{c / a:.1f} |")
    L.append("\n## ファイル(固定ゲイン、ピーク [dBFS])\n")
    for name, pk in peaks:
        L.append(f"- `{name}` {pk:.1f}")
    (OUT / "report.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("wrote", OUT / "report.md")
    for f in files:
        print(f)


if __name__ == "__main__":
    main()
