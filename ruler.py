"""音の物差し: physpiano の単音と、参考のピアノの単音(録音)を同じ測り方で測って比べる(docs/sound_research.md §1・§5 の I)。

    python ruler.py ref                       # refs/salamander/ を測る → analysis/ruler/salamander.json
    python ruler.py physpiano --tag now       # 今の既定の音で同じ鍵・強さを書き出して測る → analysis/ruler/now.json
    python ruler.py physpiano --tag dry --set room.wet=0      # 楽器の値を変えて(instrument の中の名前)
    python ruler.py physpiano --tag mine --project my.json   # 自分のプロジェクトの楽器で
    python ruler.py compare salamander now    # 比べるページ → out/ruler/salamander_vs_now.html
    python ruler.py wav some.wav --midi 60    # 1 つの wav を測って表示

参考の音: Salamander Grand Piano V3(Yamaha C5、Alexander Holm、CC BY 3.0)。リポジトリには入れない(refs/ は .gitignore)。
落とし方は docs/ruler.md。

■ 測るもの(単音ごと。録音でも physpiano でも同じ関数 measure で)
  打鍵の時刻(onset)は包絡がピークの −30 dB を超えたところ。時刻はそこから数える。ステレオは左右の平均。
  f0・B       … 倍音のピークの周波数を (f_n / n)² = f0² (1 + B n²) に当てはめる。B = 弦の硬さ(inharmonicity)
  cents       … f0 の、12 平均律(A4 = 440 Hz)からのずれ [セント](ストレッチ)
  level_db    … 打鍵から 0.5 s の RMS [dBFS]。録音と physpiano で絶対値は比べない(強さによる変わり方だけ比べる)
  centroid    … スペクトル重心 / f0。t = 0.05・0.5・2 s(明るさと、明るさの減り方)
  profile_db  … t ≈ 0.1 s の第 1〜16 倍音のレベル [dB、いちばん強い倍音 = 0]
  t60_early / t60_late … 倍音ごとの減衰。0.15〜1.0 s と 1.5〜6 s の傾きを T60 [s] に直したもの。
                録音が長ければ最後の 0.5 s を雑音の床とし、その +10 dB より下は使わない
  two_stage   … 基音〜第 3 倍音の late の傾き / early の傾き の中央値(1 より小さいほど二段減衰がはっきり)
  wobble_db   … 基音〜第 3 倍音の包絡の、直線からのずれの RMS [dB] の平均(うなり・凸凹の大きさ)
  noise_db    … 打鍵直後の窓で、倍音の外にあるエネルギーの割合 [dB](ハンマー・打撃の雑音)
  rise_ms     … 打鍵から包絡のピークまで [ms]
  bloom_db    … 第 1・2 倍音が倍音全体に占める割合の、0.1 s → 1.0 s での増え方 [dB](低音のふくらみ)
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import re
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parent
REFS = ROOT / "refs"
DATA = ROOT / "analysis" / "ruler"
PAGES = ROOT / "out" / "ruler"

HOLD_S = 8.0          # 鍵を押さえる長さ(physpiano の書き出し)。録音は鍵を押さえたまま 20 秒あまり
MEASURE_S = 6.0       # 測るのに使う長さ
N_PROFILE = 16
N_DECAY = 8

# Salamander の 16 段の強さ(sfz の lovel〜hivel)。段の真ん中の MIDI ベロシティで比べる
SALAMANDER_VEL = [(1, 26), (27, 34), (35, 36), (37, 43), (44, 46), (47, 50), (51, 56), (57, 64), (65, 72),
                  (73, 80), (81, 88), (89, 96), (97, 104), (105, 112), (113, 120), (121, 127)]
NOTE_NAMES = ["A0", "A1", "C2", "A2", "A3", "C4", "A4", "C5", "F#5", "C6", "C7", "C8"]
# 比べるときの代表の強さ(pp・mf・ff に近い段)
PP, MF, FF = 30, 76, 124


def layer_vel(k: int) -> int:
    lo, hi = SALAMANDER_VEL[k - 1]
    return (lo + hi) // 2 if k > 1 else 20     # いちばん弱い段は 1〜26 と広いので、実際に鳴る強さに寄せる


PHYS_VELS = [layer_vel(k) for k in range(1, 17)]


def note_midi(name: str) -> int:
    m = re.fullmatch(r"([A-G])(#?)(-?\d)", name)
    if not m:
        raise ValueError(name)
    pc = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[m.group(1)] + (1 if m.group(2) else 0)
    return 12 * (int(m.group(3)) + 1) + pc


def midi_hz(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


# ----------------------------------------------------------------------------
# 測る
# ----------------------------------------------------------------------------
def _mono(x) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    return x.mean(axis=1) if x.ndim > 1 else x


def _env_db(x, fs, hop_s=0.001):
    n = max(1, int(hop_s * fs))
    m = len(x) // n
    return 10 * np.log10(np.mean(x[: m * n].reshape(m, n) ** 2, axis=1) + 1e-30)


def onset(x, fs) -> int:
    """包絡(1 ms)がピークの −30 dB を超えた最初のところ [サンプル]"""
    e = _env_db(x, fs)
    i = int(np.argmax(e > e.max() - 30))
    return i * max(1, int(0.001 * fs))


def _spectrum(seg, fs, pad=4):
    w = np.hanning(len(seg))
    nfft = 1 << int(math.ceil(math.log2(len(seg) * pad)))
    X = np.abs(np.fft.rfft(seg * w, nfft)) ** 2
    return X, np.fft.rfftfreq(nfft, 1 / fs)


def _peak(X, fr, lo, hi):
    """[lo, hi] の中のいちばん大きいピーク → (周波数(放物線で補間), dB)。なければ None"""
    i0, i1 = np.searchsorted(fr, [lo, hi])
    if i1 - i0 < 3:
        return None
    k = i0 + int(np.argmax(X[i0:i1]))
    if k <= 0 or k >= len(X) - 1:
        return None
    a, b, c = (10 * np.log10(X[k - 1:k + 2] + 1e-30))
    d = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
    return float(fr[k] + d * (fr[1] - fr[0])), float(b - 0.25 * (a - c) * d)


def _fit_b(found):
    """[(n, f_n)] → (f0, B)。(f_n / n)² = f0² + f0² B n² を最小二乗で"""
    n = np.array([p[0] for p in found], float)
    y = (np.array([p[1] for p in found]) / n) ** 2
    if len(found) < 3:
        return float(np.sqrt(np.mean(y))), 0.0
    A = np.stack([np.ones_like(n), n * n], axis=1)
    a, b = np.linalg.lstsq(A, y, rcond=None)[0]
    if a <= 0:
        return float(np.sqrt(np.mean(y))), 0.0
    return float(np.sqrt(a)), float(max(b / a, 0.0))


def partials(x, fs, f_nom, t0=0.03, win=1.0, n_max=40, f_max=12000.0):
    """倍音のピークを低いほうから順に探す → (f0, B, [(n, f_n, dB)])"""
    seg = x[int(t0 * fs): int((t0 + win) * fs)]
    X, fr = _spectrum(seg, fs)
    top = 10 * np.log10(X.max() + 1e-30)
    floor = float(np.median(10 * np.log10(X[fr < min(f_max, fs / 2)] + 1e-30)))
    found: list[tuple[int, float, float]] = []
    f0, B = f_nom, 0.0
    miss = 0
    for n in range(1, n_max + 1):
        if found:
            f0, B = _fit_b([(k, f) for k, f, _ in found])
        fc = n * f0 * math.sqrt(1 + B * n * n)
        if fc > min(f_max, 0.45 * fs):
            break
        half = 0.25 * f0 if found else 0.06 * f_nom
        p = _peak(X, fr, fc - half, fc + half)
        if p is None or p[1] < top - 75 or p[1] < floor + 15:
            miss += 1
            if miss >= 4 and n > 6:
                break
            continue
        miss = 0
        found.append((n, p[0], p[1]))
    if len(found) >= 4:   # はずれを除いて当て直す(0.5 % より外れた倍音)
        f0, B = _fit_b([(k, f) for k, f, _ in found])
        good = [(k, f, d) for k, f, d in found if abs(f / (k * f0 * math.sqrt(1 + B * k * k)) - 1) < 0.005]
        if len(good) >= 3:
            found = good
    f0, B = _fit_b([(k, f) for k, f, _ in found]) if found else (f_nom, 0.0)
    if len(found) < 4:
        B = 0.0          # 倍音が少ない(高音)と B は決まらない
    if found and found[0][0] == 1:
        f0 = found[0][1] / math.sqrt(1 + B)   # 音の高さは第 1 倍音から(高音で当てはめがぶれても)
    return f0, B, found


def _frames(x, fs, win_s, hop_s=0.01):
    L = int(win_s * fs)
    hop = int(hop_s * fs)
    if len(x) < L:
        x = np.pad(x, (0, L - len(x)))
    m = 1 + (len(x) - L) // hop
    idx = np.arange(L)[None, :] + hop * np.arange(m)[:, None]
    nfft = 1 << int(math.ceil(math.log2(L * 2)))
    S = np.abs(np.fft.rfft(x[idx] * np.hanning(L), nfft, axis=1)) ** 2
    t = (np.arange(m) * hop + L / 2) / fs
    return S, np.fft.rfftfreq(nfft, 1 / fs), t


def _slope(t, db, lo, hi, top, floor=-np.inf):
    m = (t >= lo) & (t <= hi) & (db > top - 50) & (db > floor + 10)
    if m.sum() < 8:
        return None, None
    a, b = np.polyfit(t[m], db[m], 1)
    resid = db[m] - (a * t[m] + b)
    return float(a), float(np.sqrt(np.mean(resid ** 2)))


def _t60(s):
    return None if s is None or s >= -0.5 else round(min(-60.0 / s, 120.0), 3)


def measure(x, fs, midi: float) -> dict:
    x = _mono(x)
    i0 = onset(x, fs)
    # 雑音の床: 録音が十分に長ければ最後の 0.5 s(倍音の帯域ごと)。包絡がその +10 dB より下のところは傾きに使わない
    tail = x[-int(0.5 * fs):] if len(x) - i0 > (MEASURE_S + 2) * fs else None
    x = x[i0: i0 + int(MEASURE_S * fs)]
    f_nom = midi_hz(midi)
    f0, B, found = partials(x, fs, f_nom)
    fn = lambda n: n * f0 * math.sqrt(1 + B * n * n)  # noqa: E731

    level = 10 * np.log10(np.mean(x[: int(0.5 * fs)] ** 2) + 1e-30)
    peak = 20 * np.log10(np.max(np.abs(x)) + 1e-30)
    e1 = _env_db(x[: int(0.3 * fs)], fs)
    rise = float(np.argmax(e1)) * 1.0

    # 倍音ごとの包絡(帯域 ±0.4 f0 のエネルギー)
    win = min(max(4.0 / f0, 0.025), 0.2)
    S, fr, t = _frames(x, fs, win)
    St = _frames(tail, fs, win)[0] if tail is not None else None
    bands, floors = {}, {}
    for n in range(1, max(N_PROFILE, N_DECAY) + 1):
        f = fn(n)
        if f > min(12000.0, 0.45 * fs):
            break
        m = (fr > f - 0.4 * f0) & (fr < f + 0.4 * f0)
        bands[n] = 10 * np.log10(S[:, m].sum(axis=1) + 1e-30)
        floors[n] = float(10 * np.log10(St[:, m].sum(axis=1).mean() + 1e-30)) if St is not None else -np.inf
    ti = lambda s: int(np.argmin(np.abs(t - s)))  # noqa: E731
    k01, k10 = ti(0.1), ti(1.0)
    prof = {n: float(b[k01]) for n, b in bands.items() if n <= N_PROFILE}
    pmax = max(prof.values()) if prof else 0.0
    profile = [round(prof[n] - pmax, 1) if n in prof else None for n in range(1, N_PROFILE + 1)]

    early, late, wob, ratio = [], [], [], []
    for n in range(1, N_DECAY + 1):
        if n not in bands:
            early.append(None)
            late.append(None)
            continue
        db = bands[n]
        top = float(db.max())
        se, _ = _slope(t, db, 0.15, 1.0, top, floors[n])
        sl, _ = _slope(t, db, 1.5, MEASURE_S, top, floors[n])
        early.append(_t60(se))
        late.append(_t60(sl))
        if n <= 3:
            _, r = _slope(t, db, 0.2, 3.0, top, floors[n])
            if r is not None:
                wob.append(r)
            if se is not None and sl is not None and se < -0.5:
                ratio.append(sl / se)

    def share(k):
        tot = sum(10 ** (b[k] / 10) for b in bands.values())
        low = sum(10 ** (bands[n][k] / 10) for n in (1, 2) if n in bands)
        return 10 * np.log10(low / tot + 1e-30)
    bloom = share(k10) - share(k01) if bands else None

    # 明るさ: 0.5 f0 〜 16 kHz の重心 / f0
    Sc, frc, tc = _frames(x, fs, 0.04)
    band = (frc > 0.5 * f0) & (frc < 16000)
    cen = (Sc[:, band] * frc[band]).sum(axis=1) / (Sc[:, band].sum(axis=1) + 1e-30)
    centroid = {}
    for s in (0.05, 0.5, 2.0):
        m = np.abs(tc - s) <= 0.03
        centroid[str(s)] = round(float(np.mean(cen[m])) / f0, 3) if m.any() else None

    # 雑音: 打鍵直後の窓で、倍音の外(±max(0.12 f0, 2.2 / 窓))のエネルギー
    wa = max(0.1, 12.0 / f0)
    Xa, fra = _spectrum(x[: int(wa * fs)], fs, pad=2)
    sel = (fra > 0.5 * f0) & (fra < 12000)
    half = max(0.12 * f0, 2.2 / wa)
    comb = np.zeros_like(sel)
    n = 1
    while fn(n) < 12000 + f0:
        comb |= np.abs(fra - fn(n)) < half
        n += 1
    tot = Xa[sel].sum()
    noise = 10 * np.log10(Xa[sel & ~comb].sum() / (tot + 1e-30) + 1e-30)

    r = dict(midi=midi, f0=round(f0, 4), B=float(f"{B:.4g}") if len(found) >= 4 else None,
             cents=round(1200 * math.log2(f0 / f_nom), 2), n_partials=len(found),
             level_db=round(float(level), 2), peak_db=round(float(peak), 2), rise_ms=round(rise, 1),
             centroid=centroid, profile_db=profile, t60_early=early, t60_late=late,
             two_stage=round(float(np.median(ratio)), 3) if ratio else None,
             wobble_db=round(float(np.mean(wob)), 2) if wob else None,
             noise_db=round(float(noise), 1), bloom_db=None if bloom is None else round(float(bloom), 2))
    return r


# ----------------------------------------------------------------------------
# 参考の音(Salamander)
# ----------------------------------------------------------------------------
def measure_ref_midi(name: str) -> list[dict]:
    """ref_midi.py の notes.mid を手元の音源で鳴らした refs/<name>/notes.wav を測る。"""
    import ref_midi
    path = REFS / name / "notes.wav"
    if not path.exists():
        sys.exit(f"{path} がない。python ref_midi.py write の notes.mid を鳴らして書き出す")
    rows = []
    for m, v, x, fs in ref_midi.slice_notes(path):
        r = measure(x, fs, m)
        r.update(vel=v)
        rows.append(r)
    return rows


def measure_salamander(root: Path) -> list[dict]:
    import soundfile as sf
    rows = []
    for name in NOTE_NAMES:
        for k in range(1, 17):
            p = root / "Samples" / f"{name}v{k}.flac"
            if not p.exists():
                continue
            x, fs = sf.read(p, dtype="float64")
            r = measure(x, fs, note_midi(name))
            r.update(vel=layer_vel(k), layer=k, file=p.name)
            rows.append(r)
            print(f"{name:>4} v{k:<2} f0={r['f0']:8.2f} B={r['B'] or 0:.2e} cen={r['centroid']['0.05']} "
                  f"T60={r['t60_early'][0]} lvl={r['level_db']}", flush=True)
    if not rows:
        sys.exit(f"{root / 'Samples'} に音がない。docs/ruler.md を見て落とす")
    return rows


# ----------------------------------------------------------------------------
# physpiano
# ----------------------------------------------------------------------------
def _set(d: dict, path: str, value: str):
    keys = path.split(".")
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    try:
        v = json.loads(value)
    except json.JSONDecodeError:
        v = value
    d[keys[-1]] = v


def base_project(project: str | None, sets: list[str]) -> dict:
    if project:
        doc = json.loads(Path(project).read_text(encoding="utf-8"))
    else:
        doc = json.loads((ROOT / "docs" / "schema" / "examples" / "project_min.json").read_text(encoding="utf-8"))
    for s in sets:
        k, _, v = s.partition("=")
        _set(doc["instrument"], k, v)
    doc["notes"] = []
    doc["pedals"] = {"sustain": [], "soft": [], "sostenuto": []}
    doc["preparations"] = doc.get("preparations")
    doc["tempo"] = [{"beat": 0, "bpm": 120}]
    return doc


def measure_physpiano(doc: dict, notes: list[int], vels: list[int], fs=48000) -> list[dict]:
    from engine import render
    from engine.project import compile_project
    cache = render.StringCache()
    rows = []
    for m in notes:
        for v in vels:
            d = json.loads(json.dumps(doc))
            d["notes"] = [{"id": "n", "beat": 0, "len": HOLD_S * 2, "key": m, "cents": 0.0, "vel": v}]
            t = time.time()
            y, _ = render.render_offline(compile_project(d, fs), fs, cache=cache)
            r = measure(y, fs, m)
            r.update(vel=v)
            rows.append(r)
            print(f"{m:>4} v{v:<3} f0={r['f0']:8.2f} B={r['B'] or 0:.2e} cen={r['centroid']['0.05']} "
                  f"T60={r['t60_early'][0]} lvl={r['level_db']} ({time.time() - t:.1f} s)", flush=True)
    return rows


# ----------------------------------------------------------------------------
# 比べる
# ----------------------------------------------------------------------------
def _at(rows, midi, vel):
    c = [r for r in rows if r["midi"] == midi]
    return min(c, key=lambda r: abs(r["vel"] - vel)) if c else None


def _med(vals):
    v = [x for x in vals if x is not None and np.isfinite(x)]
    return float(np.median(v)) if v else None


def _rel_level(rows, midi):
    """その鍵の level_db を、mf の段を 0 dB にした [(vel, dB)]"""
    c = sorted([r for r in rows if r["midi"] == midi], key=lambda r: r["vel"])
    ref = _at(rows, midi, MF)
    return [(r["vel"], r["level_db"] - ref["level_db"]) for r in c] if ref else []


def axis_summary(rows) -> dict:
    """§1 の軸ごとの代表の数(鍵ごとの値の中央値)"""
    notes = sorted({r["midi"] for r in rows})
    out = {}
    mf = [_at(rows, m, MF) for m in notes]
    out["brightness"] = _med([r["centroid"]["0.05"] for r in mf])          # 1 明るさ
    out["brightness_decay"] = _med([(r["centroid"]["2.0"] or np.nan) / (r["centroid"]["0.05"] or np.nan) for r in mf])
    out["sustain_t60"] = _med([r["t60_early"][0] for r in mf if r["midi"] <= 84])   # 3 余韻(基音)
    out["sustain_late_t60"] = _med([r["t60_late"][0] for r in mf if r["midi"] <= 84])
    out["two_stage"] = _med([r["two_stage"] for r in mf])                   # 4 二段減衰
    out["wobble_db"] = _med([r["wobble_db"] for r in mf])                   # 4 うなり
    out["noise_db"] = _med([r["noise_db"] for r in mf])                     # 5 雑音
    out["B_C4"] = next((r["B"] for r in mf if r["midi"] == 60), None)        # 6 弦の硬さ
    # 7 アタックの硬さ: pp → ff で重心が何倍になるか / 強弱の幅 [dB]
    br, dr, dt = [], [], []
    for m in notes:
        a, b = _at(rows, m, PP), _at(rows, m, FF)
        if a and b and a["centroid"]["0.05"] and b["centroid"]["0.05"]:
            br.append(b["centroid"]["0.05"] / a["centroid"]["0.05"])
            (dt if m >= 84 else dr).append(b["level_db"] - a["level_db"])
    out["bright_pp_to_ff"] = _med(br)
    out["dyn_range_db"] = _med(dr)
    out["dyn_range_treble_db"] = _med(dt)
    out["two_stage_treble"] = _med([r["two_stage"] for r in mf if r["midi"] >= 72])
    out["bloom_db"] = _med([r["bloom_db"] for r in mf if r["midi"] <= 48])    # 8 低音のふくらみ
    # 音域の音量の釣り合い(mf と ff で、C4 との差)
    for key, m, v in (("level_A1_mf", 33, MF), ("level_C7_mf", 96, MF), ("level_C7_ff", 96, FF), ("level_C8_ff", 108, FF)):
        a, c = _at(rows, m, v), _at(rows, 60, v)
        out[key] = (a["level_db"] - c["level_db"]) if (a and c and a["midi"] == m) else None
    out["stretch_C7_cents"] = next((r["cents"] - (_at(rows, 60, MF) or r)["cents"] for r in mf if r["midi"] == 96), None)
    out["stretch_A0_cents"] = next((r["cents"] - (_at(rows, 60, MF) or r)["cents"] for r in mf if r["midi"] == 21), None)
    return out


AXES = [  # (キー, 名前, 単位, 比べ方("ratio" = 何倍、"diff" = 差), 大きいときの言葉, 小さいときの言葉)
    ("brightness", "1 明るさ(mf の重心 / f0、打鍵直後)", "", "ratio", "明るい", "暗い"),
    ("brightness_decay", "1 明るさの残り方(2 s の重心 ÷ 打鍵直後)", "", "ratio", "明るさが残る", "早く丸くなる"),
    ("sustain_t60", "3 余韻(基音の T60、0.15〜1 s)", "s", "ratio", "長い", "短い"),
    ("sustain_late_t60", "3 余韻の後半(基音の T60、1.5〜6 s)", "s", "ratio", "長い", "短い"),
    ("two_stage", "4 二段減衰(後半の傾き ÷ 前半。小さいほどはっきり)", "", "ratio", "二段が弱い", "二段が強い"),
    ("two_stage_treble", "4 二段減衰(C5 以上)", "", "ratio", "二段が弱い", "二段が強い"),
    ("wobble_db", "4 うなり・凸凹(包絡の直線からのずれ)", "dB", "diff", "揺れる", "揺れない"),
    ("noise_db", "5 打鍵の雑音(倍音の外の割合)", "dB", "diff", "雑音が多い", "雑音が少ない"),
    ("B_C4", "6 弦の硬さ B(C4)", "", "ratio", "硬い(弦が短い)", "柔らかい(弦が長い)"),
    ("bright_pp_to_ff", "7 強さで明るくなる度合い(ff の重心 ÷ pp)", "", "ratio", "強く弾くと硬くなる", "強さで音色が変わらない"),
    ("dyn_range_db", "7 強弱の幅(pp → ff のレベル差、C6 より下)", "dB", "diff", "幅が広い", "幅が狭い"),
    ("dyn_range_treble_db", "7 強弱の幅(C6 以上)", "dB", "diff", "幅が広い", "幅が狭い"),
    ("bloom_db", "8 低音のふくらみ(低い倍音の割合の増え方、C3 以下)", "dB", "diff", "ふくらむ", "締まる"),
    ("level_A1_mf", "音量の釣り合い: A1 − C4(mf)", "dB", "diff", "大きい", "小さい"),
    ("level_C7_mf", "音量の釣り合い: C7 − C4(mf)", "dB", "diff", "大きい", "小さい"),
    ("level_C7_ff", "音量の釣り合い: C7 − C4(ff)", "dB", "diff", "大きい", "小さい"),
    ("level_C8_ff", "音量の釣り合い: C8 − C4(ff)", "dB", "diff", "大きい", "小さい"),
    ("stretch_A0_cents", "調律: A0 の C4 からのずれ", "¢", "diff", "高い", "低い"),
    ("stretch_C7_cents", "調律: C7 の C4 からのずれ", "¢", "diff", "高い", "低い"),
]


def _fmt(v, unit=""):
    if v is None:
        return "—"
    if abs(v) < 1e-2 and v != 0:
        return f"{v:.2e}"
    return f"{v:.3g}{(' ' + unit) if unit else ''}"


def verdict(key, a, b):
    """参考 a に対する physpiano b のひとこと"""
    spec = next(s for s in AXES if s[0] == key)
    if a is None or b is None:
        return "—"
    if spec[3] == "ratio":
        if a <= 0 or b <= 0:
            return "—"
        q = b / a
        if 0.9 <= q <= 1.11:
            return "≈ 同じ"
        return f"{q:.2f} 倍({spec[4] if q > 1 else spec[5]})"
    d = b - a
    tol = 1.0 if spec[2] in ("dB", "¢") else 0.05
    if abs(d) <= tol:
        return "≈ 同じ"
    return f"{d:+.1f} {spec[2]}({spec[4] if d > 0 else spec[5]})"


def _plots(ref, now, names):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    have = {f.name for f in font_manager.fontManager.ttflist}
    plt.rcParams["font.family"] = [f for f in ("Yu Gothic", "Meiryo", "Hiragino Sans", "Hiragino Kaku Gothic ProN",
                                               "Noto Sans CJK JP") if f in have] + ["DejaVu Sans"]
    figs = {}
    notes = sorted({r["midi"] for r in ref} & {r["midi"] for r in now})
    cmap = plt.get_cmap("viridis")
    col = {m: cmap(i / max(1, len(notes) - 1)) for i, m in enumerate(notes)}
    sty = [(ref, ":", names[0]), (now, "-", names[1])]

    def save(key, fig):
        buf = io.BytesIO()
        fig.tight_layout()
        fig.savefig(buf, format="png", dpi=100)
        plt.close(fig)
        figs[key] = base64.b64encode(buf.getvalue()).decode()

    # 明るさと強さ
    fig, ax = plt.subplots(1, 2, figsize=(13, 4.2))
    for rows, ls, lab in sty:
        for m in notes:
            c = sorted([r for r in rows if r["midi"] == m], key=lambda r: r["vel"])
            ax[0].plot([r["vel"] for r in c], [r["centroid"]["0.05"] for r in c], ls, color=col[m],
                       label=f"{lab} {m}" if ls == "-" else None)
            rl = _rel_level(rows, m)
            ax[1].plot([v for v, _ in rl], [d for _, d in rl], ls, color=col[m])
    ax[0].set(title=f"明るさ(重心 / f0、打鍵直後)— 点線 = {names[0]}", xlabel="MIDI ベロシティ", yscale="log")
    ax[1].set(title="強さとレベル(mf = 0 dB)", xlabel="MIDI ベロシティ", ylabel="dB")
    ax[0].legend(fontsize=6, ncol=2)
    for a in ax:
        a.grid(alpha=0.3)
    save("bright", fig)

    # 明るさ ⇔ レベル(ベロシティの対応に左右されない比べ方)
    fig, ax = plt.subplots(figsize=(6.5, 4.2))
    for rows, ls, lab in sty:
        for m in notes:
            c = sorted([r for r in rows if r["midi"] == m], key=lambda r: r["vel"])
            ref_l = (_at(rows, m, MF) or c[0])["level_db"]
            ax.plot([r["level_db"] - ref_l for r in c], [r["centroid"]["0.05"] for r in c], ls, color=col[m])
    ax.set(title="レベル(mf = 0 dB)ごとの明るさ", xlabel="dB", ylabel="重心 / f0", yscale="log")
    ax.grid(alpha=0.3)
    save("bright_level", fig)

    # 倍音の並びと減衰(mf)
    fig, ax = plt.subplots(1, 2, figsize=(13, 4.2))
    for rows, ls, lab in sty:
        for m in notes:
            r = _at(rows, m, MF)
            p = [np.nan if v is None else v for v in r["profile_db"]]
            ax[0].plot(range(1, len(p) + 1), p, ls, color=col[m], label=f"{m}" if ls == "-" else None)
            t = [np.nan if v is None else v for v in r["t60_early"]]
            ax[1].semilogy(range(1, len(t) + 1), t, ls, color=col[m])
    ax[0].set(title="倍音の並び(mf、t ≈ 0.1 s)", xlabel="倍音", ylabel="dB")
    ax[1].set(title="倍音ごとの T60(mf、0.15〜1 s)", xlabel="倍音", ylabel="s")
    ax[0].legend(fontsize=6, ncol=2)
    for a in ax:
        a.grid(alpha=0.3)
    save("partials", fig)

    # 鍵盤に沿って
    keys = [("B", "弦の硬さ B", True), ("cents", "f0 のずれ [¢](12 平均律から)", False),
            ("two_stage", "二段減衰(小さいほど強い)", False), ("wobble_db", "うなり・凸凹 [dB]", False),
            ("noise_db", "打鍵の雑音 [dB]", False), ("bloom_db", "低音のふくらみ [dB]", False)]
    fig, ax = plt.subplots(2, 3, figsize=(15, 7))
    for a, (k, title, logy) in zip(ax.flat, keys):
        for rows, ls, lab in sty:
            mf = [_at(rows, m, MF) for m in notes]
            a.plot(notes, [np.nan if r[k] is None else r[k] for r in mf], ls + "o", label=lab, ms=4)
        a.set(title=title + "(mf)", xlabel="MIDI", yscale="log" if logy else "linear")
        a.grid(alpha=0.3)
        a.legend(fontsize=7)
    save("keyboard", fig)
    return figs


def compare(a_tag, b_tag):
    import html as H
    A = json.loads((DATA / f"{a_tag}.json").read_text(encoding="utf-8"))
    Bd = json.loads((DATA / f"{b_tag}.json").read_text(encoding="utf-8"))
    ra, rb = A["rows"], Bd["rows"]
    sa, sb = axis_summary(ra), axis_summary(rb)
    figs = _plots(ra, rb, (a_tag, b_tag))
    rows_html = "".join(
        f"<tr><td>{H.escape(name)}</td><td>{_fmt(sa[k], u)}</td><td>{_fmt(sb[k], u)}</td><td>{H.escape(verdict(k, sa[k], sb[k]))}</td></tr>"
        for k, name, u, *_ in AXES)
    notes = sorted({r["midi"] for r in ra} & {r["midi"] for r in rb})
    cells = []
    for m in notes:
        x, y = _at(ra, m, MF), _at(rb, m, MF)
        cells.append(
            f"<tr><td>{m}</td><td>{_fmt(x['centroid']['0.05'])} / {_fmt(y['centroid']['0.05'])}</td>"
            f"<td>{_fmt(x['t60_early'][0], 's')} / {_fmt(y['t60_early'][0], 's')}</td>"
            f"<td>{_fmt(x['two_stage'])} / {_fmt(y['two_stage'])}</td>"
            f"<td>{_fmt(x['wobble_db'])} / {_fmt(y['wobble_db'])}</td>"
            f"<td>{_fmt(x['noise_db'])} / {_fmt(y['noise_db'])}</td>"
            f"<td>{_fmt(x['B'])} / {_fmt(y['B'])}</td><td>{_fmt(x['cents'])} / {_fmt(y['cents'])}</td></tr>")
    img = lambda k: f'<img src="data:image/png;base64,{figs[k]}">'  # noqa: E731
    page = f"""<!doctype html><meta charset="utf-8"><title>物差し: {H.escape(a_tag)} と {H.escape(b_tag)}</title>
<style>body{{font-family:system-ui,"Yu Gothic",sans-serif;max-width:1340px;margin:24px auto;padding:0 16px;color:#222}}
table{{border-collapse:collapse;margin:8px 0 20px}}td,th{{border:1px solid #ccc;padding:4px 10px;font-size:14px}}
th{{background:#f2f2f0}}img{{max-width:100%}}.note{{color:#666;font-size:13px}}</style>
<h1>物差し: <b>{H.escape(a_tag)}</b>(参考)と <b>{H.escape(b_tag)}</b></h1>
<p class="note">{H.escape(A.get('source', ''))} / {H.escape(Bd.get('source', ''))}。測り方は ruler.py の冒頭。
代表の強さ: pp ≈ {PP}、mf ≈ {MF}、ff ≈ {FF}(MIDI)。数は鍵ごとの値の中央値。録音と physpiano のレベルの絶対値は比べない。
近い↔ホール(§1 の軸 2)は単音のこの測り方では測らない。</p>
<h2>軸ごと</h2><table><tr><th>軸</th><th>{H.escape(a_tag)}</th><th>{H.escape(b_tag)}</th><th>{H.escape(b_tag)} は</th></tr>{rows_html}</table>
<h2>明るさと強さ</h2>{img('bright')}{img('bright_level')}
<h2>倍音</h2>{img('partials')}
<h2>鍵盤に沿って</h2>{img('keyboard')}
<h2>鍵ごと(mf、{H.escape(a_tag)} / {H.escape(b_tag)})</h2>
<table><tr><th>MIDI</th><th>明るさ</th><th>T60(基音)</th><th>二段減衰</th><th>うなり dB</th><th>雑音 dB</th><th>B</th><th>¢</th></tr>{''.join(cells)}</table>
"""
    PAGES.mkdir(parents=True, exist_ok=True)
    out = PAGES / f"{a_tag}_vs_{b_tag}.html"
    out.write_text(page, encoding="utf-8")
    print(f"{'軸':<44}{a_tag:>12}{b_tag:>12}  {b_tag} は")
    for k, name, u, *_ in AXES:
        print(f"{name:<44}{_fmt(sa[k], u):>12}{_fmt(sb[k], u):>12}  {verdict(k, sa[k], sb[k])}")
    print("wrote", out)
    return out


def _write(tag, rows, source):
    DATA.mkdir(parents=True, exist_ok=True)
    p = DATA / f"{tag}.json"
    p.write_text(json.dumps(dict(source=source, rows=rows), ensure_ascii=False, indent=0), encoding="utf-8")
    print("wrote", p)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("ref")
    r.add_argument("--dir", default=str(REFS / "salamander"))
    r.add_argument("--tag", default=None)
    r.add_argument("--source", default="salamander", help="salamander(refs/salamander/)か、ref_midi.py で書いた notes.wav の置き場所の名前(例 ravel)")
    p = sub.add_parser("physpiano")
    p.add_argument("--tag", default="now")
    p.add_argument("--project", default=None, help="楽器の値をこのプロジェクト(.json)から")
    p.add_argument("--set", action="append", default=[], help="instrument の値を変える(例 room.wet=0)")
    p.add_argument("--notes", default=",".join(NOTE_NAMES))
    p.add_argument("--vels", default=",".join(map(str, PHYS_VELS)))
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    w = sub.add_parser("wav")
    w.add_argument("path")
    w.add_argument("--midi", type=float, required=True)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # Windows の端末(cp932)でも ≈ などを出せるように

    if a.cmd == "ref":
        if a.source == "salamander":
            _write(a.tag or "salamander", measure_salamander(Path(a.dir)), "Salamander Grand Piano V3(Yamaha C5、CC BY 3.0)")
        else:
            _write(a.tag or a.source, measure_ref_midi(a.source), f"refs/{a.source}/notes.wav(ref_midi.py の notes.mid)")
    elif a.cmd == "physpiano":
        from engine import ENGINE_VERSION
        notes = [note_midi(n) if not n.isdigit() else int(n) for n in a.notes.split(",")]
        vels = [int(v) for v in a.vels.split(",")]
        t = time.time()
        rows = measure_physpiano(base_project(a.project, a.set), notes, vels)
        src = f"physpiano {ENGINE_VERSION}" + (f"(--project {Path(a.project).name})" if a.project else "") \
            + (f"({' '.join(a.set)})" if a.set else "")
        _write(a.tag, rows, src)
        print(f"{time.time() - t:.0f} s")
    elif a.cmd == "compare":
        compare(a.a, a.b)
    elif a.cmd == "wav":
        import soundfile as sf
        x, fs = sf.read(a.path, dtype="float64")
        print(json.dumps(measure(x, fs, a.midi), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
