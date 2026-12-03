"""録音と physpiano の単音を部品に分けて、1 つずつ入れ替えた音を作る(合成による分析。2026-12-03)。

つまみを足して近づけるやり方で、中低音の「弦の音そのまま」感が直らなかった。そこで、どの部品を入れ替えると本物らしさが
移るのかを耳で確かめて、直すところを決める。

    python hybrid_lab.py                       # out/tone_lab/hybrid/ に wav と index.html、analysis/ruler/hybrid_*.json に数
    python hybrid_lab.py --notes 45 57 60 --ref salamander --vel 76
    python hybrid_lab.py --resid-only          # 残りの割合の表だけ(全音域、録音 2 つと physpiano)
    python hybrid_lab.py --with-resid          # 両方

■ 分け方(decompose)
  倍音 n ごとに、測った中心周波数 f_n のまわりをガウス窓(標準偏差 σ = min(f0/6, SIG_MAX))で取り出して複素包絡 a_n(t)
  にする(FFT の上で。リンギングがないのでアタックの前ににじまない)。倍音 = 2 Re(a_n e^{j2πf_n t})。残り = 元 − 倍音の和。
  うなり・二段減衰・ピッチの揺れは a_n の大きさと位相に入る。倍音から離れた成分(打鍵のノック、縦振動の山、雑音、
  響板・部屋の残り、σ より速いアタックの立ち上がり)は残りに入る。
■ 部品(physpiano の音 P に録音 R の部品を 1 つずつ入れる。逆も)
  S 倍音の釣り合い … 倍音ごとの大きさ(0.05〜0.3 s の RMS)
  E 包絡の形      … |a_n(t)| / 大きさ(うなり・二段減衰・減り方)
  F 周波数と位相  … f_n と a_n の位相(インハーモニシティ・ピッチの揺れ)
  N 残り          … 倍音の外の成分
  録音は、倍音の和の 0.05〜0.5 s のエネルギーが P と同じになるように音量を合わせてから入れ替える。
■ 残りの割合(resid_table)
  残り / 元 のエネルギー [dB] を、時間の窓(0〜0.05・0.05〜0.5・0.5〜2 s)と帯域(〜500・500〜2k・2k〜6k Hz)ごとに。
  縦振動・ファントム倍音・雑音がどれくらい倍音の外で鳴っているかの目安。
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
from scipy.io import wavfile

import ruler

ROOT = Path(__file__).parent
OUT = ROOT / "out" / "tone_lab" / "hybrid"
FS = 48000
DUR = 4.0           # 打鍵から何秒使うか
PRE = 0.03          # 打鍵の前に残す長さ [s]
SIG_MAX = 15.0      # 倍音を取り出すガウス窓の標準偏差の上限 [Hz](時間の広がり 1/(2πσ) ≈ 11 ms)
N_MAX = 80
F_MAX = 14000.0
WIN_S = (0.05, 0.3)  # 倍音の大きさを測る窓 [s](打鍵から)
NAMES = {33: "A1", 36: "C2", 43: "G2", 45: "A2", 48: "C3", 57: "A3", 60: "C4", 69: "A4", 72: "C5", 78: "F#5", 84: "C6"}


# ----------------------------------------------------------------------------
# 音を読む・書き出す
# ----------------------------------------------------------------------------
_SLICES: dict = {}


def load_ref(src, midi, vel):
    """録音の単音(モノ)。なければ None。src = salamander・iowa・refs/<名前>/notes.wav の名前(ravel など)"""
    if src == "iowa":
        import ref_lab
        x = ref_lab.load_iowa(midi, vel, FS)
        return None if x is None else ruler._mono(x)
    if src == "salamander":
        import soundfile as sf
        name = next((n for n in ruler.NOTE_NAMES if ruler.note_midi(n) == midi), None)
        if name is None:
            return None
        k = min(range(1, 17), key=lambda k: abs(ruler.layer_vel(k) - vel))
        p = ruler.REFS / "salamander" / "Samples" / f"{name}v{k}.flac"
        if not p.exists():
            return None
        x, fs = sf.read(p, dtype="float64")
    else:
        if src not in _SLICES:
            import ref_midi
            _SLICES[src] = {(m, vv): (x, fs) for m, vv, x, fs in ref_midi.slice_notes(ruler.REFS / src / "notes.wav")}
        v = min(ruler.PHYS_VELS, key=lambda v: abs(v - vel))
        if (midi, v) not in _SLICES[src]:
            return None
        x, fs = _SLICES[src][(midi, v)]
    if fs != FS:
        raise ValueError(f"{fs} Hz の録音は読まない({FS} Hz だけ)")
    return ruler._mono(x)


def render_phys(midi, vel, sets=()):
    from engine import render
    from engine.project import compile_project
    doc = ruler.base_project(None, list(sets))
    doc["notes"] = [{"id": "n", "beat": 0, "len": 2 * (DUR + 1.0), "key": midi, "cents": 0.0, "vel": vel}]
    y, _ = render.render_offline(compile_project(doc, FS), FS)
    return ruler._mono(np.asarray(y, dtype=np.float64))


def align(x, fs=FS):
    """打鍵の PRE 秒前から DUR 秒ぶん(足りなければ 0 で埋める)"""
    i0 = ruler.onset(x, fs)
    s = max(0, i0 - int(PRE * fs))
    y = x[s: s + int((DUR + PRE) * fs)]
    return np.pad(y, (0, int((DUR + PRE) * fs) - len(y)))


# ----------------------------------------------------------------------------
# 分ける
# ----------------------------------------------------------------------------
def decompose(x, midi, fs=FS):
    """→ dict(f0, B, sigma, parts={n: (f_n, a_n)}, harm, resid)"""
    i_on = int(PRE * fs)
    f0, B, found = ruler.partials(x[i_on:], fs, ruler.midi_hz(midi))
    fmap = {n: f for n, f, _ in found}
    sigma = min(f0 / 6.0, SIG_MAX)
    L = 1 << int(math.ceil(math.log2(len(x) + fs)))
    X = np.fft.fft(x, L)
    t = np.arange(len(x)) / fs
    # 倍音の中心を追いかける(2026-12-03): 当てはめた B の式から外れた倍音(physpiano の差分法の数値分散で高い倍音が
    # 低くずれる。C4 の第 30 倍音で −500 Hz)も倍音として取り出す。前の 2 本の間隔から外挿して、その ±0.2 f0 の山に合わせる
    X1, fr1 = ruler._spectrum(x[i_on: i_on + fs], fs)
    floor = float(np.median(10 * np.log10(X1[fr1 < min(F_MAX, 0.45 * fs)] + 1e-30)))
    centers = []
    parts, harm = {}, np.zeros(len(x))
    for n in range(1, N_MAX + 1):
        if n in fmap and n <= 3:
            fn = fmap[n]
        else:
            pred = (2 * centers[-1] - centers[-2]) if len(centers) >= 2 else \
                fmap.get(n, n * f0 * math.sqrt(1 + B * n * n))
            pk = ruler._peak(X1, fr1, pred - 0.2 * f0, pred + 0.2 * f0)
            fn = pk[0] if pk is not None and pk[1] > floor + 12 else pred
        centers.append(fn)
        if fn > min(F_MAX, 0.45 * fs):
            break
        k0 = int(round(fn * L / fs))
        w = int(math.ceil(6 * sigma * L / fs))
        idx = np.arange(k0 - w, k0 + w + 1)
        A = np.zeros(L, complex)
        A[(idx - k0) % L] = X[idx % L] * np.exp(-0.5 * ((idx * fs / L - fn) / sigma) ** 2)
        a = np.fft.ifft(A)[: len(x)] * np.exp(2j * np.pi * (k0 * fs / L - fn) * t)
        parts[n] = (fn, a)
        harm += 2 * np.real(a * np.exp(2j * np.pi * fn * t))
    return dict(f0=f0, B=B, sigma=sigma, parts=parts, harm=harm, resid=x - harm)


def _level(a, fs=FS):
    i0, i1 = int((PRE + WIN_S[0]) * fs), int((PRE + WIN_S[1]) * fs)
    return float(np.sqrt(np.mean(np.abs(a[i0:i1]) ** 2))) + 1e-20


def _energy(x, t0, t1, fs=FS):
    return float(np.sum(x[int((PRE + t0) * fs): int((PRE + t1) * fs)] ** 2)) + 1e-30


def build(base, donor, swap, fs=FS):
    """base の倍音・残りに、donor の部品 swap(S・E・F・N の集合)を入れた波形"""
    t = np.arange(len(base["harm"])) / fs
    y = np.zeros(len(t))
    for n, (fb, ab) in base["parts"].items():
        if n not in donor["parts"]:
            y += 2 * np.real(ab * np.exp(2j * np.pi * fb * t))
            continue
        fd, ad = donor["parts"][n]
        Lb, Ld = _level(ab), _level(ad)
        level = Ld if "S" in swap else Lb
        shape = (np.abs(ad) / Ld) if "E" in swap else (np.abs(ab) / Lb)
        f, ph = (fd, np.angle(ad)) if "F" in swap else (fb, np.angle(ab))
        y += 2 * level * shape * np.cos(2 * np.pi * f * t + ph)
    return y + (donor["resid"] if "N" in swap else base["resid"])


def scaled(d, g):
    return dict(d, parts={n: (f, a * g) for n, (f, a) in d["parts"].items()}, harm=d["harm"] * g, resid=d["resid"] * g)


# ----------------------------------------------------------------------------
# 数
# ----------------------------------------------------------------------------
BANDS = ((0, 500), (500, 2000), (2000, 6000), (6000, 12000))
TWINS = ((0.0, 0.05), (0.05, 0.5), (0.5, 2.0))


def resid_ratio(d, fs=FS):
    """{(t0, t1, lo, hi): 残り / 元 [dB]}"""
    from scipy.signal import butter, sosfiltfilt
    x = d["harm"] + d["resid"]
    out = {}
    for lo, hi in BANDS:
        sos = butter(4, [max(lo, 20), hi], btype="band", fs=fs, output="sos")
        xb, rb = sosfiltfilt(sos, x), sosfiltfilt(sos, d["resid"])
        for t0, t1 in TWINS:
            out[f"{t0}-{t1}s {lo}-{hi}Hz"] = round(10 * math.log10(_energy(rb, t0, t1) / _energy(xb, t0, t1)), 1)
    return out


def balance(dp, dr):
    """倍音ごとの大きさの差 P − R [dB](録音の基音 = 0 にそろえたときの各倍音の dB も)"""
    rows = []
    r1 = _level(dr["parts"][1][1]) if 1 in dr["parts"] else None
    p1 = _level(dp["parts"][1][1]) if 1 in dp["parts"] else None
    for n in sorted(set(dp["parts"]) & set(dr["parts"])):
        lp, lr = _level(dp["parts"][n][1]), _level(dr["parts"][n][1])
        rows.append(dict(n=n, P=round(20 * math.log10(lp / p1), 1) if p1 else None,
                         R=round(20 * math.log10(lr / r1), 1) if r1 else None))
    return rows


# ----------------------------------------------------------------------------
# まとめ
# ----------------------------------------------------------------------------
VARIANTS = [  # (名前, 土台, 入れる部品, 説明)
    ("P", "P", "", "physpiano(今の既定)"),
    ("P+S", "P", "S", "倍音の釣り合いを録音に"),
    ("P+E", "P", "E", "包絡の形(うなり・減り方)を録音に"),
    ("P+F", "P", "F", "周波数と位相を録音に"),
    ("P+N", "P", "N", "倍音の外(雑音・ノック・縦振動・響板)を録音に"),
    ("R", "R", "", "録音"),
    ("R+S", "R", "S", "倍音の釣り合いを physpiano に"),
    ("R+E", "R", "E", "包絡の形を physpiano に"),
    ("R+F", "R", "F", "周波数と位相を physpiano に"),
    ("R+N", "R", "N", "倍音の外を physpiano に"),
]
FIX = ("P補正", "試作: 縦振動を音域ごとに弱め、帯域の釣り合いを EQ で直した physpiano")


def resid_table(refs, vel, notes):
    rows = []
    for m in notes:
        for src in ["physpiano"] + refs:
            x = render_phys(m, vel) if src == "physpiano" else load_ref(src, m, vel)
            if x is None:
                continue
            d = decompose(align(x), m)
            rows.append(dict(src=src, midi=m, **resid_ratio(d)))
            print(f"  残り {NAMES.get(m, m)} {src}", flush=True)
    return rows


def print_resid(rows):
    keys = [k for k in rows[0] if k not in ("src", "midi")]
    pick = [k for k in keys if k.startswith("0.05-0.5s")] + [k for k in keys if k.startswith("0.5-2.0s")]
    print("残り / 元 [dB](倍音の外のエネルギー。大きいほど雑音・縦振動・ノックが多い)")
    print(f"{'':>4} {'':>11} " + " ".join(f"{k.replace('Hz', ''):>16}" for k in pick))
    for r in rows:
        print(f"{NAMES.get(r['midi'], r['midi']):>4} {r['src']:>11} " + " ".join(f"{r[k]:>16.1f}" for k in pick))


# 試作の補正(「P補正」。2026-12-03 の分析で分かった 2 つを雑に直した、耳で確かめるための音。物理の直し方ではない)
# 1) 縦振動の倍率(tone.long)を音域ごとに: 2〜6 kHz の倍音の外のエネルギーを録音(Salamander・Ravel)に合わせる値
LONG_FIX = ((55.0, 1.0), (70.0, 0.4), (110.0, 0.4), (220.0, 0.07), (262.0, 0.04), (440.0, 0.0))
# 2) 帯域の釣り合い: 全音域の倍音の大きさの差(physpiano − 録音、2 つの録音・3 つの強さの中央値)を打ち消す EQ [dB]
#    (帯域の中心 [Hz], dB)。8 kHz より上は録音との差が −22〜−49 dB あるが、+12 dB で止める
EQ_FIX = ((80.0, 2.5), (210.0, -4.5), (420.0, -4.0), (850.0, -4.5), (1750.0, -1.5), (3500.0, -1.5), (6300.0, 9.0),
          (10000.0, 12.0))


def long_fix(f0):
    fs_, gs = zip(*LONG_FIX)
    return float(np.interp(math.log(f0), np.log(fs_), gs))


def eq_fix(x, fs=FS):
    L = 1 << int(math.ceil(math.log2(len(x) + fs // 2)))
    fr = np.fft.rfftfreq(L, 1 / fs)
    fc, db = zip(*EQ_FIX)
    g = 10 ** (np.interp(np.log(np.maximum(fr, 20.0)), np.log(fc), db) / 20)
    return np.fft.irfft(np.fft.rfft(x, L) * g, L)[: len(x)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--notes", nargs="*", type=int, default=[36, 45, 57, 60])
    ap.add_argument("--ref", default="salamander", help="入れ替えに使う録音(salamander か refs/<名前>/notes.wav の名前)")
    ap.add_argument("--vel", type=int, default=ruler.MF)
    ap.add_argument("--resid-only", action="store_true", help="残りの割合の表だけ")
    ap.add_argument("--with-resid", action="store_true", help="入れ替えの前に残りの割合の表も作る")
    ap.add_argument("--resid-notes", nargs="*", type=int, default=[33, 36, 45, 57, 60, 69, 72, 84])
    ap.add_argument("--cand", default="", help="physpiano を候補の設定にする(modal_lab の書き方 k:v,...。"
                    "例 strings.NONLINEAR:physical2,body.BOARD:v5,b_spread:0.015)")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    out_dir = Path(a.out)
    if a.cand:
        import modal_lab
        modal_lab.apply_variant(modal_lab.parse_variant("cand=" + a.cand)[1])
    ruler.DATA.mkdir(parents=True, exist_ok=True)

    if a.resid_only or a.with_resid:
        rows = resid_table(["salamander", "ravel"], a.vel, a.resid_notes)
        (ruler.DATA / "hybrid_resid.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print_resid(rows)
    if a.resid_only:
        return

    out_dir.mkdir(parents=True, exist_ok=True)
    stats, files = {}, {}
    for m in a.notes:
        xr = load_ref(a.ref, m, a.vel)
        if xr is None:
            print(f"{a.ref} に {m} がない")
            continue
        dp = decompose(align(render_phys(m, a.vel)), m)
        dr = decompose(align(xr), m)
        g = math.sqrt(_energy(dp["harm"], 0.05, 0.5) / _energy(dr["harm"], 0.05, 0.5))
        dr = scaled(dr, g)
        src = {"P": dp, "R": dr}
        ys = {}
        for name, base, swap, _ in VARIANTS:
            other = "R" if base == "P" else "P"
            ys[name] = build(src[base], src[other], set(swap))
        # 試作の補正: 縦振動を音域ごとに弱め、帯域の釣り合いを EQ で直したもの(音量は P の倍音の和にそろえる)
        if not a.cand:
            xf = align(eq_fix(render_phys(m, a.vel, [f"tone.long={long_fix(ruler.midi_hz(m)):.4g}"])))
            df = decompose(xf, m)
            ys["P補正"] = xf * math.sqrt(_energy(dp["harm"], 0.05, 0.5) / _energy(df["harm"], 0.05, 0.5))
        # 分けて戻すと元に戻ることの確かめ(倍音の和 + 残り = 元)
        err = max(float(np.max(np.abs(build(d, d, set()) - (d["harm"] + d["resid"])))) for d in (dp, dr))
        peak = max(float(np.max(np.abs(y))) for y in ys.values())
        for name, y in ys.items():
            f = f"{NAMES.get(m, m)}_{name.replace('+', '_')}.wav"
            wavfile.write(out_dir / f, FS, (y * 10 ** (-1 / 20) / peak).astype(np.float32))
            files[(m, name)] = f
        stats[m] = dict(f0_P=round(dp["f0"], 3), f0_R=round(dr["f0"], 3), B_P=dp["B"], B_R=dr["B"], sigma=dp["sigma"],
                        recon_err=err, balance=balance(dp, dr))
        print(f"{NAMES.get(m, m)}: σ {dp['sigma']:.1f} Hz、戻したときの誤差 {err:.1e}", flush=True)
    (ruler.DATA / f"hybrid_{a.ref}.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")

    cols = [(n, d) for n, _, _, d in VARIANTS[:5]] + ([] if a.cand else [FIX]) + [(n, d) for n, _, _, d in VARIANTS[5:]]
    head = "".join(f"<th>{n}<br><small>{d}</small></th>" for n, d in cols)
    body = []
    for m in a.notes:
        if (m, "P") not in files:
            continue
        cells = "".join(f'<td><audio controls preload="none" src="{files[(m, n)]}"></audio></td>' for n, _ in cols)
        body.append(f"<tr><th>{NAMES.get(m, m)}</th>{cells}</tr>")
    html = f"""<!doctype html><meta charset="utf-8"><title>部品の入れ替え</title>
<style>body{{font-family:sans-serif;margin:1.5em}}table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:4px 6px;
text-align:left;vertical-align:top}}audio{{width:130px}}.wrap{{overflow-x:auto}}th small{{font-weight:normal}}</style>
<h1>録音({a.ref})と physpiano{'(候補: ' + a.cand + ')' if a.cand else ''} の部品の入れ替え</h1>
<p>同じ音・同じ強さ(MIDI {a.vel})の単音を、倍音ごとの<b>釣り合い S</b>・<b>包絡の形 E</b>(うなり・減り方)・<b>周波数と位相 F</b>と、
倍音の外の<b>残り N</b>(雑音・ノック・縦振動・響板)に分けて、1 つずつ入れ替えた。
「P+○」のどれかが録音らしく聞こえたら、その部品が physpiano の違いの元。「R+○」のどれかが安っぽく聞こえたら、同じく。
音量は録音の倍音の和を physpiano にそろえ、各音の 11 個に同じゲイン。
「P補正」は分析で分かった 2 つ(中低音の縦振動が録音より 20 dB 以上多い、150 Hz〜1.2 kHz が 3〜8 dB 多く 5 kHz より上が
大きく足りない)を雑に直した試作(物理の直し方ではない)。</p>
<div class="wrap"><table><tr><th></th>{head}</tr>{''.join(body)}</table></div>"""
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    print("wrote", out_dir / "index.html")


if __name__ == "__main__":
    main()
