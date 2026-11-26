"""ストレッチ調律の測定と聴き比べ。  python stretch_lab.py [--no-wav] [--no-measure]

1. 和音の中で一致すべき倍音どうしのずれ [セント] とうなりの速さ [Hz] を、弦の倍音(tuning.partial_ratios。
   差分法の格子の固有振動数で、書き出した音と 0.1 セント以内で一致する)から計算する。
   ストレッチなし / 0.5 / 1(と、オクターブの合わせ方の候補)を比べる。
2. 書き出した音でも確かめる: 和音の各音を1音ずつ書き出し(響板・部屋まで通した wav、ユニゾンのずれは 0 にして
   調律だけを見る)、スペクトルのピークから倍音の周波数を測って、同じずれ・うなりを出す。
3. out/stretch/ に聴き比べの wav(engine の CAL_GAIN を固定でかけ、正規化しない)と report.md を書く。
"""
from __future__ import annotations

import argparse
import math
import time
from pathlib import Path

import numpy as np

from tuning import KeyMap, OCTAVE_RULES, equal_temperament, partial_ratios, stretched

HERE = Path(__file__).resolve().parent
OUT = HERE / "out" / "stretch"
FS = 44100
NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def name(m):
    return f"{NAMES[m % 12]}{m // 12 - 1}"


def tuning_for(strength, rule="mix"):
    """12 平均律 A4 = 440 Hz(engine の tuning: null と同じ)にストレッチをかけたもの。"""
    tu = equal_temperament(12, kbm=KeyMap(ref_key=69, ref_hz=440.0))
    return stretched(tu, strength, rule=rule) if strength else tu


# 一致すべき倍音の組(下の音の p 倍音 = 上の音の q 倍音)。半音の数 → [(p, q), ...]
COINCIDENCES = {
    12: [(2, 1), (4, 2), (6, 3)], 24: [(4, 1), (8, 2)], 36: [(8, 1)],
    7: [(3, 2), (6, 4)], 19: [(3, 1), (6, 2)], 31: [(6, 1)],
    5: [(4, 3)], 17: [(8, 3)],
    4: [(5, 4)], 16: [(5, 2)], 28: [(5, 1)],
    3: [(6, 5)], 8: [(8, 5)], 9: [(5, 3)], 21: [(10, 3)],
}
PERFECT = {12, 24, 36, 7, 19, 31, 5, 17}   # オクターブ・5度・4度の仲間(平均律でも一致させたい音程)
F_PART_MAX = 5000.0                        # これより高い倍音どうしは数えない

CHORDS = [
    ("C2+C3", [36, 48]),
    ("C3–G3", [48, 55]),
    ("C4–E4–G4–C5", [60, 64, 67, 72]),
    ("C2–C3–G3–C4–E4", [36, 48, 55, 60, 64]),
    ("C5–C6", [72, 84]),
    ("C6–C7", [84, 96]),
]


def pairs(chord):
    """和音の中の (下の鍵, 上の鍵, p, q)。"""
    out = []
    for i, lo in enumerate(chord):
        for hi in chord[i + 1:]:
            for p, q in COINCIDENCES.get(hi - lo, []):
                out.append((lo, hi, p, q))
    return out


def coincidence(f_lo, f_hi, p, q, part_lo=None, part_hi=None):
    """(ずれ [セント](上の音の q 倍音 − 下の音の p 倍音), うなり [Hz])。part_* は倍音の周波数の関数 n → Hz。"""
    a = part_lo(p) if part_lo else f_lo * partial_ratios(f_lo, [p])[0]
    b = part_hi(q) if part_hi else f_hi * partial_ratios(f_hi, [q])[0]
    return 1200 * math.log2(b / a), abs(b - a), a


def chord_rows(chord, tu, parts=None):
    """[(下, 上, p, q, ずれ, うなり)](倍音が F_PART_MAX 以下のもの)。parts: 鍵 → (n → Hz)(測った倍音)。"""
    rows = []
    for lo, hi, p, q in pairs(chord):
        fl, fh = tu.hz(lo), tu.hz(hi)
        if p * fl > F_PART_MAX:
            continue
        pl = parts.get(lo) if parts else None
        ph = parts.get(hi) if parts else None
        c, b, _ = coincidence(fl, fh, p, q, pl, ph)
        rows.append((lo, hi, p, q, c, b))
    return rows


def perfect_beat(rows):
    """オクターブ・5度・4度の仲間のうなりの合計 [Hz](和音の濁りの目安。3度・6度は平均律のままでもうなる)。"""
    return sum(b for lo, hi, p, q, c, b in rows if hi - lo in PERFECT)


def keyboard_octave_score(tu, lo=21, hi=96):
    """鍵盤全体のオクターブ(lo〜hi の各鍵とその1オクターブ上)の 2:1・4:2・6:3 のうなり [Hz] の、
    重み 1/k をかけた合計(k = 上の音の倍音の番号。高い倍音ほど弱いので軽く)。"""
    s = 0.0
    for m in range(lo, hi + 1):
        fl, fh = tu.hz(m), tu.hz(m + 12)
        for p, q in COINCIDENCES[12]:
            if p * fl > F_PART_MAX:
                continue
            _, b, _ = coincidence(fl, fh, p, q)
            s += b / q
    return s


# ----------------------------------------------------------------------------
# 書き出した音で測る
# ----------------------------------------------------------------------------
def render_single(f0, dur=4.0):
    from perform import Note, render_performance
    y = render_performance([Note(t=0.0, f0=f0, vel=2.5, dur=dur)], [], length=dur, resonance=0.0,
                           normalize=False, tone={"detune": 0.0}, string_f0s=[f0])
    return y.mean(axis=1) if y.ndim == 2 else y


def measured_partials(f0, ns, dur=4.0):
    """1音を書き出して、n 倍音の周波数をスペクトルのピーク(放物線補間)から測る → {n: Hz}。"""
    x = render_single(f0, dur)[int(0.25 * FS):]
    N = len(x)
    nfft = 1 << int(math.ceil(math.log2(8 * N)))
    X = np.abs(np.fft.rfft(x * np.hanning(N), nfft))
    fr = np.fft.rfftfreq(nfft, 1 / FS)
    out = {}
    for n in ns:
        fp = f0 * partial_ratios(f0, [n])[0]
        if fp > 0.45 * FS:
            continue
        bw = max(2.0, 0.25 * f0)
        sel = (fr > fp - bw) & (fr < fp + bw)
        i = int(np.argmax(np.where(sel, X, 0)))
        a, b, c = np.log(X[i - 1:i + 2] + 1e-30)
        out[n] = fr[i] + 0.5 * (a - c) / (a - 2 * b + c) * (fr[1] - fr[0])
    return out


def measured_rows(chord, tu, cache):
    parts = {}
    need = {}
    for lo, hi, p, q in pairs(chord):
        need.setdefault(lo, set()).add(p)
        need.setdefault(hi, set()).add(q)
    for m, ns in need.items():
        f = tu.hz(m)
        key = (round(f, 6), tuple(sorted(ns)))
        if key not in cache:
            cache[key] = measured_partials(f, sorted(ns))
        d = cache[key]
        parts[m] = (lambda d: (lambda n: d[n]))(d)
    return chord_rows(chord, tu, parts)


# ----------------------------------------------------------------------------
# 聴き比べ
# ----------------------------------------------------------------------------
def pieces(tu):
    """聴き比べの曲 {名前: (notes, pedal, length)}。鍵 → 周波数は tu。"""
    from bass_compare import pieces as bass_pieces
    from perform import Note
    hz = tu.hz
    MF, F = 2.0, 3.5

    def chord(ms, vel=MF, dur=4.0, t=0.0):
        return [Note(t=t + 0.01 * i, f0=hz(m), vel=vel, dur=dur) for i, m in enumerate(ms)]

    out = {
        "C4E4G4C5_pedal": (chord([60, 64, 67, 72]), [(0.0, 1.0)], 6.0),
        "C2C3G3C4E4": (chord([36, 48, 55, 60, 64]), [], 6.0),
        "C1C2C3": (chord([24, 36, 48], vel=F), [], 6.0),
        "C5C6C7": (chord([72, 84, 96]), [], 5.0),
    }
    # bass_compare.py の prog(12 平均律の周波数で書いてあるので、鍵に戻してから tu で周波数にする)
    prog, prog_pedal, _ = bass_pieces()["prog"]
    for nt in prog:
        nt.f0 = hz(round(69 + 12 * math.log2(nt.f0 / 440.0)))
    out["prog"] = (prog, prog_pedal, None)
    # 両手の進行(左手 = 低音のオクターブ、右手 = 中音の和音。C – Am – F – G、1 小節 2 s、ペダルを踏み替え)
    two, pedal = [], []
    bars = [(36, [60, 64, 67, 72]), (33, [60, 64, 69, 72]), (29, [60, 65, 69, 72]), (31, [59, 62, 67, 71])]
    for i, (b, ch) in enumerate(bars):
        t = 2.0 * i
        two += [Note(t=t, f0=hz(b), vel=F, dur=1.9), Note(t=t, f0=hz(b + 12), vel=F, dur=1.9)]
        two += chord(ch, vel=MF, dur=1.9, t=t + 0.03)
        pedal += [(max(0.0, t - 0.05), 0.0), (t + 0.08, 1.0)]
    out["two_hands"] = (two, pedal, None)
    return out


def write_wavs(strengths):
    from scipy.io import wavfile
    from engine.render import CAL_GAIN
    from perform import render_performance
    from render_midi import string_f0s_for
    OUT.mkdir(parents=True, exist_ok=True)
    peaks = {}
    for s in strengths:
        tu = tuning_for(s)
        kw = {"string_f0s": string_f0s_for(tu)} if s else {}   # なしは既定の共鳴弦(12 平均律)のまま
        t0 = time.time()
        for key, (notes, pedal, length) in pieces(tu).items():
            y = render_performance(notes, pedal, length=length, normalize=False, tail=3.0, **kw) * CAL_GAIN
            fn = OUT / f"{key}_stretch{s:g}.wav"
            wavfile.write(fn, FS, y.astype(np.float32))
            peaks[(s, key)] = 20 * np.log10(np.max(np.abs(y)) + 1e-12)
        print(f"ストレッチ {s:g}: {time.time() - t0:.1f} s")
    return peaks


# ----------------------------------------------------------------------------
def fmt_rows(rows_by):
    """rows_by: {列名: rows}(同じ並び)→ markdown の表の行。"""
    cols = list(rows_by)
    base = rows_by[cols[0]]
    lines = ["| 組 | 倍音 | " + " | ".join(f"{c} [c / Hz]" for c in cols) + " |",
             "|---|---|" + "---|" * len(cols)]
    for i, (lo, hi, p, q, _, _) in enumerate(base):
        cells = [f"{rows_by[c][i][4]:+.2f} / {rows_by[c][i][5]:.2f}" for c in cols]
        lines.append(f"| {name(lo)}–{name(hi)} | {p}:{q} | " + " | ".join(cells) + " |")
    lines.append("| **オクターブ・5度・4度のうなりの合計** | | "
                 + " | ".join(f"**{perfect_beat(rows_by[c]):.2f} Hz**" for c in cols) + " |")
    return lines


KEYS_SHOWN = [("A0", 21), ("C1", 24), ("C2", 36), ("C3", 48), ("C4", 60), ("A4", 69), ("C5", 72),
              ("C6", 84), ("C7", 96), ("C8", 108)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-wav", action="store_true")
    ap.add_argument("--no-measure", action="store_true", help="書き出した音での測定をとばす")
    a = ap.parse_args()
    md = ["# ストレッチ調律の測定と聴き比べ", "",
          "`python stretch_lab.py` が書いたもの。倍音は弦の差分法の格子の固有振動数(`tuning.partial_ratios`)。",
          "ずれ = 上の音の q 倍音 − 下の音の p 倍音 [セント]、うなり = その周波数の差 [Hz]。", ""]

    # ---- カーブ ----
    md += ["## カーブ(A4 = 440 Hz からのずれ [セント])", "",
           "| 合わせ方 | " + " | ".join(n for n, _ in KEYS_SHOWN) + " |", "|---|" + "---|" * len(KEYS_SHOWN)]
    for rule in OCTAVE_RULES:
        tu = tuning_for(1.0, rule)
        md.append(f"| {rule} | " + " | ".join(f"{1200 * math.log2(tu.hz(m) / (440 * 2 ** ((m - 69) / 12))):+.1f}"
                                              for _, m in KEYS_SHOWN) + " |")
    md += ["| Railsback(実物の目安) | −20〜−30 | | | −3 前後 | −1 前後 | 0 | +1 前後 | +5 前後 | +12 前後 | +20〜+40 |", ""]
    print("\n".join(md[-len(OCTAVE_RULES) - 5:]))

    # ---- 合わせ方の候補の比べ ----
    md += ["## オクターブの合わせ方の候補", "",
           "鍵盤全体(A0〜C7 の各鍵とその 1 オクターブ上)の 2:1・4:2・6:3 のうなりに 1/k をかけた合計と、"
           "下の 6 つの和音のオクターブ・5度・4度のうなりの合計 [Hz]。", "",
           "| 合わせ方 | 鍵盤全体のオクターブ | 和音(6 つの合計) |", "|---|---|---|"]
    tu0 = tuning_for(0)
    md.append(f"| なし(12 平均律) | {keyboard_octave_score(tu0):.1f} | "
              f"{sum(perfect_beat(chord_rows(c, tu0)) for _, c in CHORDS):.2f} |")
    for rule in OCTAVE_RULES:
        tu = tuning_for(1.0, rule)
        md.append(f"| {rule} | {keyboard_octave_score(tu):.1f} | "
                  f"{sum(perfect_beat(chord_rows(c, tu)) for _, c in CHORDS):.2f} |")
    md += ["",
           "既定は mix(低音 C2 以下 6:3 → C3 4:2 → C4〜C5 で 4:2 と 2:1 の折衷 → C6 から上 2:1)。理由:",
           "",
           "- 鍵盤全体のオクターブのうなりがいちばん小さい(12 平均律の約 1/3)。4:2 だけだと和音の合計は少し小さいが、"
           "高音で広げすぎて(C8 +49 セント)高音のオクターブの 2:1 が大きくずれる。6:3 だけは高音でさらに悪い。",
           "- 調律師のやり方に近い: 低音は基音が弱く 3〜8 倍音が聞こえるので高い倍音どうしを、高音は 4 倍音が 4 kHz を超えて弱いので 2:1 を合わせる。",
           "- 低音に 8:4 を混ぜる(A0 で −17 セント、Railsback に近づく)のも試したが、うなりの合計はわずかに増えた。",
           "",
           "注意:",
           "",
           "- 平均律の長3度・短3度・6度はもともと 13〜19 セントずれていて、ストレッチではほとんど変わらない(わずかに広がる)。"
           "4度(G3–C4、G4–C5)は平均律で広いので、ストレッチで少しうなりが増える。減るのはオクターブ・5度と、その仲間。",
           "- 共鳴弦(sympathetic.build_bank)は倍音を n f0 √(1+Bn²) で置いていて、基音が f0 √(1+B) になる"
           "(弾いた弦は基音が f0 ちょうど。C6 で +1.9、C7 で +4.8 セント高い)。差分法の格子の分散も入っていない。"
           "ストレッチとは別の話で、ここでは触っていない。",
           ""]
    print("\n".join(md[-len(OCTAVE_RULES) - 4:]))

    # ---- 和音ごと(計算) ----
    tus = {"なし": tuning_for(0), "0.5": tuning_for(0.5), "1": tuning_for(1.0)}
    md += ["## 和音ごとのずれとうなり(弦の倍音から計算)", ""]
    for nm, ch in CHORDS:
        md += [f"### {nm}", ""] + fmt_rows({k: chord_rows(ch, tu) for k, tu in tus.items()}) + [""]
    print("\n".join(md[-40:]))

    # ---- 和音ごと(書き出した音) ----
    if not a.no_measure:
        md += ["## 書き出した音で測ったずれとうなり", "",
               "和音の各音を1音ずつ書き出し(響板・部屋まで。ユニゾンのずれは 0)、4 s のスペクトルのピークから倍音を測った。", ""]
        cache = {}
        t0 = time.time()
        for nm, ch in CHORDS:
            md += [f"### {nm}(測定)", ""] + fmt_rows({k: measured_rows(ch, tu, cache) for k, tu in tus.items()}) + [""]
        print("\n".join(md[-60:]))
        print(f"測定: {time.time() - t0:.1f} s")

    # ---- 聴き比べ ----
    if not a.no_wav:
        peaks = write_wavs([0, 0.5, 1.0])
        keys = list(pieces(tuning_for(0)))
        md += ["## 聴き比べ(`out/stretch/`)", "",
               "`<曲>_stretch<強さ>.wav`(0 = なし、0.5、1 = 計算どおり)。engine の CAL_GAIN を固定でかけ、正規化しない。"
               "共鳴弦の並びも同じストレッチ。表はピーク [dBFS]。", "",
               "| 曲 | 中身 | " + " | ".join(f"強さ {s:g}" for s in (0, 0.5, 1.0)) + " |", "|---|---|---|---|---|"]
        desc = {"C4E4G4C5_pedal": "C4–E4–G4–C5、ペダルあり", "C2C3G3C4E4": "開いた和音 C2–C3–G3–C4–E4",
                "C1C2C3": "低音のオクターブ C1–C2–C3(f)", "C5C6C7": "高音 C5–C6–C7",
                "prog": "bass_compare.py の prog(左手のオクターブ + 和音)",
                "two_hands": "両手の進行 C–Am–F–G(左手のオクターブ + 中音の和音、4 小節)"}
        for k in keys:
            md.append(f"| `{k}` | {desc[k]} | " + " | ".join(f"{peaks[(s, k)]:.1f}" for s in (0, 0.5, 1.0)) + " |")
        md.append("")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"wrote {OUT / 'report.md'}")


if __name__ == "__main__":
    main()
