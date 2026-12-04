"""低音の弦の減衰・ハンマー・アタックの直し(params.TONE_PRESETS)の聴き比べと測定。

    python bass_strings.py            # out/bass_strings/ に wav と report.md
    python bass_strings.py --no-wav   # report.md だけ

wav は render_performance(..., normalize=False) と同じ段(弦 → 共鳴弦 → 響板・部屋)を通し、
エンジンと同じ固定ゲイン(engine/render.py の CAL_GAIN = 0.01849、gain_db = 0)をかけて 32 bit float で書く
(正規化しないので、版のあいだの音量の差もそのまま聞こえる)。
"""
from __future__ import annotations

import argparse
import math
import time
from pathlib import Path

import numpy as np
from scipy.io import wavfile

import params
from params import FS, NoteParams
from perform import Note, render_performance
from bass_measure import (BANDS, WINDOWS, attack_bands, centroid, contributions, fmt_row, head_levels, hz,
                          model_t60, note_audio, partial_env, partial_freqs, partial_t60, render_note)

OUT = Path(__file__).parent / "out" / "bass_strings"
CAL_GAIN = 0.01849  # engine/render.py の CAL_GAIN(gain_db = 0 で C4・vel 100 の単音のピークが −12 dBFS)

# 聴き比べる組み合わせ(名前, 説明, TONE_PRESETS に足す中身)
VARIANTS = [
    ("v1", "今の音(版 1)", dict(loss2=False, hammer2=False, beta_H=0.0, strike_spread=0.0)),
    ("loss", "損失の直しだけ", dict(loss2=True, hammer2=False, beta_H=0.0, strike_spread=0.0)),
    ("hammer", "ハンマーの直しだけ", dict(loss2=False, hammer2=True, beta_H=0.0, strike_spread=0.0)),
    ("v2", "損失 + ハンマー(版 2)", dict(loss2=True, hammer2=True, beta_H=0.0, strike_spread=0.0)),
    ("hyst", "フェルトのヒステリシスだけ(β = 5e-5 s)", dict(loss2=False, hammer2=False, beta_H=5e-5, strike_spread=0.0)),
    ("spread", "打つ時刻のずれだけ(0.15 ms)", dict(loss2=False, hammer2=False, beta_H=0.0, strike_spread=0.15e-3)),
    ("v2_hyst", "版 2 + ヒステリシス(β = 5e-5 s)", dict(loss2=True, hammer2=True, beta_H=5e-5, strike_spread=0.0)),
    ("v3", "版 2 + 打つ時刻のずれ 0.15 ms(版 3)", dict(loss2=True, hammer2=True, beta_H=0.0, strike_spread=0.15e-3)),
]
for key, _, kw in VARIANTS:
    params.TONE_PRESETS.setdefault(key, kw)

MF, F = 2.5, 4.0


def use(key):
    params.TONE_VERSION = key


def write(path, y):
    y = (np.asarray(y) * CAL_GAIN).astype(np.float32)
    wavfile.write(path, FS, y)
    return 20 * math.log10(float(np.max(np.abs(y))) + 1e-12)


def render_wavs():
    OUT.mkdir(parents=True, exist_ok=True)
    singles = [("G2_mf", hz("G2"), MF), ("G2_f", hz("G2"), F), ("A1_mf", hz("A1"), MF),
               ("C2_mf", hz("C2"), MF), ("C3_mf", hz("C3"), MF)]
    rows = []
    for key, desc, _ in VARIANTS:
        use(key)
        for name, f0, vel in singles:
            y = render_performance([Note(0.0, f0, vel, 4.0)], pedal=(), tail=2.0, normalize=False)
            pk = write(OUT / f"{name}_{key}.wav", y)
            rows.append((f"{name}_{key}.wav", desc, pk))
        # C1–G1–C2–G2–C3 の分散和音(ペダルあり)
        ns = [Note(0.45 * i, hz(n), MF, 0.4) for i, n in enumerate(["C1", "G1", "C2", "G2", "C3"])]
        y = render_performance(ns, pedal=[(0.0, 1.0), (6.5, 0.0)], length=8.5, normalize=False)
        pk = write(OUT / f"arpeggio_{key}.wav", y)
        rows.append((f"arpeggio_{key}.wav", desc, pk))
    use(1)
    return rows


# ----------------------------------------------------------------------------
# 測定
# ----------------------------------------------------------------------------
def band_t60(x, f0, B, lo, hi, a, b):
    """周波数 lo〜hi の倍音のエネルギーの和の T60 [s](区間 a〜b の傾き)。"""
    n = int(hi / f0) + 2
    env, t = partial_env(x, f0, B, n)
    fn = partial_freqs(f0, B, n)
    sel = (fn >= lo) & (fn <= hi)
    db = 10 * np.log10((10 ** (env[sel] / 10)).sum(0) + 1e-300)
    m = (t >= a) & (t <= b)
    s = np.polyfit(t[m], db[m], 1)[0]
    return -60 / s if s < 0 else float("inf")


def fmt(v, w=5, prec=1):
    return fmt_row([v], w, prec).strip()


def md_table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def report(wav_rows):
    t0 = time.time()
    L = []
    w = L.append
    w("# 低音の弦の減衰・ハンマー・アタック(params.TONE_PRESETS)\n")
    w("`python bass_strings.py` が書いた。音は render_note → bridge_coupling → to_audio(wet=0)、"
      "T60 は弦の出力(駒の力)を倍音の周波数で復調して測った。vel は 3 m/s(最初の測定と同じ)。\n")
    w("組み合わせ: " + "、".join(f"`{k}` = {d}" for k, d, _ in VARIANTS) + "\n")

    # ---- 1. 原因(版 1) ----
    w("## 1. 原因(版 1)\n")
    w("### 1a. 損失のモデルの倍音ごとの T60 [s](式の値、うなりなし)\n")
    w("internal = 弦の内部損失だけ(σ0 + σ1 ξ)、bridge1 = 駒の損失だけ(弦1本)、"
      "prompt = 複弦が同位相のとき(内部 + n 本 × 駒、二段減衰の初期)、dephased = 位相がずれたあと(内部 + 1本 × 駒)。\n")
    for name in ["A1", "C2", "G2", "C3"]:
        f0 = hz(name)
        rows = []
        for tone, lab in ((1, "v1"), ("loss", "loss")):
            r, S = model_t60(f0, tone, 16)
            for k in ("internal", "bridge1", "prompt", "dephased"):
                rows.append([f"{lab} {k}"] + [fmt(v) for v in r[k]])
        w(f"**{name}**({f0:.1f} Hz、弦 {S} 本)\n")
        w(md_table(["", *[str(n) for n in range(1, 17)]], rows) + "\n")
    w("版 1 では基音・2倍音だけが「同位相の初期(prompt)」で駒の損失を n 倍受け(G2 で 11.4 s)、"
      "位相がすぐずれる 5〜9 番目の倍音は内部 + 弦1本ぶんの駒だけ(G2 で 15.5〜10.8 s)なので、"
      "最初の数秒は中くらいの倍音のほうが基音より長く残る。内部損失 σ0 + σ1 ξ は f0 と 3 kHz の2点で合わせた "
      "∝ f² の曲線で、500〜900 Hz ではまだ小さい(G2 で 21〜13 s)。弦1本ぶんの駒の損失は倍音によらずほぼ一定"
      "(G2 で 57〜60 s。駒の質量で高域はかえって少し長くなる)。\n")

    w("### 1b. 実際の音での寄与(G2、版 1、倍音ごとの T60 [s]、初期 0.05〜1 s / 余韻 3〜7 s)\n")
    f0 = hz("G2")
    c = contributions(f0, 3.0, 8.0, NoteParams(f0, tone=1))
    rows = []
    for k, lab in (("both", "両方"), ("internal", "内部だけ(駒を固定)"), ("bridge", "駒だけ(内部損失なし)"),
                   ("bridge_1str", "駒だけ・単弦")):
        Te, Tl, d = c[k]
        rows.append([f"{lab} 初期"] + [fmt(v) for v in Te])
        rows.append([f"{lab} 余韻"] + [fmt(v) for v in Tl])
        rows.append([f"{lab} 1.5→2.5 s [dB]"] + [fmt(v, 4, 0) for v in d])
    w(md_table(["", *[str(n) for n in range(1, 17)]], rows) + "\n")
    w("「内部だけ(駒を固定して弦どうしの結合も駒の損失もなし)」でも、初期の T60 と 1.5→2.5 s の減りの"
      "凸凹はほとんど同じ: 1〜2 秒の区間の倍音ごとの減り方は、3 本の弦のわずかなずれ(倍音 n では n × 0.1 Hz)"
      "による**うなり**が大部分で、損失ではない(5〜7 番目は 1 秒前後でいったん下がって 2 秒あたりで戻る)。"
      "損失の違いが見えるのは余韻(3〜7 s)と、うなりをならした値。\n")

    # ---- 2. 中音域 / 基音 の T60 の比 ----
    w("## 2. 500〜1000 Hz の倍音の T60 / 基音の T60\n")
    w("倍音のエネルギーを 500〜1000 Hz でまとめて(うなりを少しならす)測った T60 と、基音の T60 の比。"
      "初期 = 0.3〜2.5 s、余韻 = 3〜7 s、式 = 損失のモデルの dephased(500〜1000 Hz の平均)/ 基音の prompt。"
      "実物は高い倍音ほど速く減る(比 < 1)。∞ と — は、その区間でうなりのせいで減っていない(上がっている)もの。"
      "初期の比が 1 より大きいのは、基音が二段減衰の初期(同位相)にいて、しかも 0.3〜2.5 s にうなりの谷がかかるため。\n")
    rows = []
    for name in ["C2", "G2", "C3"]:
        f0 = hz(name)
        for key, desc, _ in VARIANTS:
            if key in ("hyst", "v2_hyst"):
                continue
            p = NoteParams(f0, tone=key)
            x = render_note(f0, 3.0, 8.0, params=p)
            e1 = band_t60(x, f0, p.B, f0 * 0.9, f0 * 1.1, 0.3, 2.5)
            em = band_t60(x, f0, p.B, 500, 1000, 0.3, 2.5)
            l1 = band_t60(x, f0, p.B, f0 * 0.9, f0 * 1.1, 3.0, 7.0)
            lm = band_t60(x, f0, p.B, 500, 1000, 3.0, 7.0)
            r, S = model_t60(f0, key, int(1000 / f0) + 1)
            fn = partial_freqs(f0, p.B, len(r["dephased"]))
            sel = (fn >= 500) & (fn <= 1000)
            mr = float(np.mean(r["dephased"][sel])) / r["prompt"][0]
            ratio = lambda a, b: "—" if math.isinf(a) or math.isinf(b) else fmt(a / b, 5, 2)
            rows.append([name, key, fmt(e1), fmt(em), ratio(em, e1), fmt(l1), fmt(lm), ratio(lm, l1),
                         fmt(mr, 5, 2)])
    w(md_table(["音", "版", "基音 初期", "500–1k 初期", "比 初期", "基音 余韻", "500–1k 余韻", "比 余韻", "比 式"], rows) + "\n")

    # ---- 3. G2 の前後 ----
    w("## 3. G2 の前後(倍音レベルと倍音ごとの T60)\n")
    f0 = hz("G2")
    rows = []
    for key, desc, _ in VARIANTS:
        if key not in ("v1", "loss", "hammer", "v2", "v3"):
            continue
        p = NoteParams(f0, tone=key)
        rows.append([f"{key} 頭 [dB]"] + [fmt(v, 4, 0) for v in head_levels(f0, 3.0, p, 20)])
    w("### 最初の 0.3 秒の倍音レベル [dB](最大を 0)\n")
    w(md_table(["", *[str(n) for n in range(1, 21)]], rows) + "\n")
    rows = []
    for key in ("v1", "loss", "v2", "v3"):
        p = NoteParams(f0, tone=key)
        x = render_note(f0, 3.0, 8.0, params=p)
        Te, Tl, d = partial_t60(x, f0, p.B, 16)
        rows.append([f"{key} 初期"] + [fmt(v) for v in Te])
        rows.append([f"{key} 余韻"] + [fmt(v) for v in Tl])
        rows.append([f"{key} 1.5→2.5 s [dB]"] + [fmt(v, 4, 0) for v in d])
        r, S = model_t60(f0, key, 16)
        rows.append([f"{key} 式 dephased"] + [fmt(v) for v in r["dephased"]])
    w("### 倍音ごとの T60 [s](初期 0.05〜1 s、余韻 3〜7 s、式 = 位相がずれたあとの損失のモデル)\n")
    w(md_table(["", *[str(n) for n in range(1, 17)]], rows) + "\n")

    # ---- 4. アタック ----
    w("## 4. アタック(帯域ごとのエネルギー [dB]、0.06〜0.2 s の最大の帯域を 0)\n")
    w("「2〜5k の山」= 5〜60 ms の 2〜5 kHz が 60〜200 ms よりどれだけ強いか。重心は音(to_audio)のスペクトル重心 [Hz]。"
      "接触と力のスペクトルはハンマー1つあたりの力(2〜5 kHz の平均レベル、100 Hz 以下の最大を 0 dB)。\n")
    for name in ["G2", "C2", "C3"]:
        f0 = hz(name)
        rows = []
        for key, desc, _ in VARIANTS:
            p = NoteParams(f0, tone=key)
            y, x, hf = note_audio(f0, 3.0, p)
            A = attack_bands(y)
            d25 = 10 * np.log10(np.mean(10 ** (A[:2, 2] / 10))) - A[2, 2]
            on = np.nonzero(hf > 0)[0]
            brk = np.nonzero(np.diff(on) > 1)[0]
            ct = ((on[brk[0]] if len(brk) else on[-1]) - on[0]) / FS * 1e3
            seg = hf[: int(0.02 * FS)]
            X = np.abs(np.fft.rfft(seg, 1 << 15))
            fr = np.fft.rfftfreq(1 << 15, 1 / FS)
            p25 = 20 * np.log10(np.sqrt(np.mean(X[(fr >= 2000) & (fr < 5000)] ** 2)) / X[fr < 100].max())
            rows.append([key] + [fmt_row(A[i], 5, 1).replace("  ", " ").strip() for i in range(3)]
                        + [f"{d25:+.1f}", f"{centroid(y, 0.02, 0.5):.0f}", f"{centroid(y, 0.5, 2.0):.0f}",
                           f"{ct:.2f}", f"{hf.max():.1f}", f"{p25:.1f}"])
        w(f"**{name}**(帯域 " + "、".join(f"{a}–{b}" for a, b in BANDS) + " Hz)\n")
        w(md_table(["版", "5–20 ms", "20–60 ms", "60–200 ms", "2–5k の山 [dB]", "重心 0.02–0.5 s", "重心 0.5–2 s",
                    "接触 [ms]", "力の最大 [N]", "力 2–5k [dB]"], rows) + "\n")
    w("- フェルトのヒステリシスは、ハンマーの力のスペクトルの 2〜5 kHz をほとんど変えず(G2 で −36.6 → −37.3 dB)、"
      "音の 2〜5 kHz の山(+11 dB)も変わらない(β = 5e-5 s で +11.6 dB)。かえって 5 kHz より上が 10 dB ほど増え、"
      "持続音の重心は下がる(暗くなる)。なので版 3 には入れていない。\n"
      "- 2〜5 kHz の一瞬の山は、3 本の弦の高い倍音が「同時に打たれて同位相で足し合わさる」ことで出ている"
      "(同位相の和は振幅 3 倍 = +9.5 dB、位相がばらばらなら平均 +4.8 dB。高い倍音は弦のずれ n × 0.1 Hz で"
      "数十 ms のうちに位相がばらける)。打つ時刻を 0.15 ms ずらすと、最初から位相がそろわなくなって山が消える。\n")

    # ---- 5. ハンマー ----
    w("## 5. ハンマー(版 1 → hammer2)\n")
    rows = []
    for name in ["A0", "C1", "A1", "C2", "G2", "C3", "C4"]:
        f0 = hz(name)
        for key in ("v1", "hammer"):
            p = NoteParams(f0, tone=key)
            cts = []
            for v in (1.0, 3.0, 5.0):
                _, _, _, hf = render_note(f0, v, 0.3, params=p, return_info=True)[:4]
                on = np.nonzero(hf > 0)[0]
                brk = np.nonzero(np.diff(on) > 1)[0]
                cts.append(((on[brk[0]] if len(brk) else on[-1]) - on[0]) / FS * 1e3)
            hl = head_levels(f0, 3.0, p, 20)
            rows.append([name, key, p.n_strings, f"{p.M_H * 1e3:.2f}", f"{p.M_H * p.n_strings * 1e3:.1f}",
                         f"{p.alpha_H:.2f}", f"{p.K_H * 1e-3 ** p.alpha_H:.1f}", f"{p.x_hammer:.4f} (1/{1 / p.x_hammer:.2f})",
                         " / ".join(f"{c:.2f}" for c in cts), f"{np.mean(hl[7:20]):.1f}"])
    w(md_table(["音", "版", "弦", "質量/弦 [g]", "全体 [g]", "α", "1 mm の力 [N]", "打弦位置", "接触 v1/3/5 [ms]",
                "8〜20 番目の平均 [dB]"], rows) + "\n")

    # ---- 6. ファイル ----
    if wav_rows:
        w("## 6. 書き出したファイル(固定ゲイン、正規化なし、32 bit float)\n")
        w(md_table(["ファイル", "版", "ピーク [dBFS]"], [(a, b, f"{c:.1f}") for a, b, c in wav_rows]) + "\n")
    (OUT / "report.md").write_text("\n".join(L), encoding="utf-8")
    print(f"report: {OUT / 'report.md'} ({time.time() - t0:.0f} s)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-wav", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    rows = [] if a.no_wav else render_wavs()
    report(rows)
