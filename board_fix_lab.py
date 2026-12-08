"""響板の伝わり方の補正(body.BOARD_SPECS の fix)を、Iowa と Salamander の録音だけから作り直す(2026-12-08)。

v5・v6 の補正の作り方(docs/ruler.md「音色の版 6」、body.py の V5_FIX・V6_FIX のコメント)を、手順として書き起こしたもの。
市販の音源(UAD Ravel)は読まない(refs/ravel/ と analysis/ruler/*ravel* は開かない)。

    python board_fix_lab.py measure                 # 録音と physpiano(v4 の響板 = 補正なし)を倍音ごとに測る → analysis/ruler/board_fix_v4.json
    python board_fix_lab.py curve                   # 曲線の表と、候補(CANDIDATES)の (Hz, dB) の点を出す
    python board_fix_lab.py measure --board v10     # 候補の響板で測り直す → analysis/ruler/board_fix_v10.json
    python board_fix_lab.py curve --tag v10         # 〃 の残り(録音 − 候補。補正が効いていれば 0 に近い)
    python board_fix_lab.py loud v8 v10             # 鍵ごとの大きさ(K 特性、0〜0.4 s)を 2 つの響板で比べる

■ 手順
  1. 録音の単音と、同じ鍵・強さの physpiano(響板 v4)を、打鍵の時刻でそろえる(打鍵の時刻は _onset。2026-12-08 に、
     Iowa の pp で雑音の始まりを打鍵と取りちがえていたのを直した。直す前の結果が analysis/ruler/board_fix_v4.json)
     (録音: Iowa = Steinway B の pp・mf・ff の全部、Salamander = Yamaha C5 の 12 音 × pp・mf・ff に近い段)
  2. 倍音ごとに、中心のまわりをガウス窓で取り出した複素包絡の、打鍵から 0.05〜0.3 s の RMS(hybrid_lab.decompose と同じ)。
     左右は別々に測って、パワーで平均する(モノに混ぜない)
  3. 録音の倍音は、雑音の床より SNR_DB 以上大きいものだけ使う(雑音の床 = 同じ窓で測った、打鍵の前と最後の 1 秒の小さいほう。
     打鍵の前は、録音の頭のほぼ無音を除く)
  4. 差 d = 録音 − physpiano [dB] を、周波数の関数 c(f) と、音ごとの音量のずれ o の和に分ける。
     c は 1/6 オクターブの区間ごとの中央値(1 つの音の中では区間の中の倍音を平均してから、音どうしの中央値をとる。
     倍音の多い低音に引っぱられないように)。o は音ごとの (d − c) の中央値。録音のゲインは分からないので o は捨てる
  5. 400 Hz〜4 kHz の中央値を 0 dB にそろえ(全体の大きさを変えない。body の fix と同じ約束)、3 区間(1/2 オクターブ)でならす
  6. 倍音のある音が MIN_REC(125 Hz より下は 2)より少ない区間は使わず、測れた端の値で平らにのばす

■ Iowa の弱いところの扱い(2026-12-08 に決めた)
  - 雑音の床(−71 dBFS。16 bit の DAT): 手順 3 で、倍音ごとに雑音の床より 15 dB 以上大きいものだけ使う。
    6 kHz より上は残る倍音が少ない(7 kHz で 7 音、9 kHz で 3 音)ので、6.3 kHz より上は雑音の少ない Salamander と合わせて
    当てはめる(CANDIDATES の V10_FIX。Iowa だけの V10B_FIX は、測れた端から手順 6 で平らにのばす)
  - 左右でうなりの位相が違う: 手順 2 で、左右を別々に測ってパワーで平均する。モノに混ぜると、左右で逆の位相の倍音が
    打ち消し合って、その倍音だけ低く測れる(measure の "Rm" に、モノに混ぜた値も残す。curve --mono で比べられる)
  - マイクが弦の 20 cm 上(低域が少ない): 左右を別々に測ると、250 Hz より下は Salamander(マイクは弦の約 12 cm 上)とよく
    そろう。ただ低音の区間は倍音のある音が少ないので、150 Hz より下(300 Hz まで少しずつ移る)は 2 台を合わせて当てはめる
    (CANDIDATES の V10_FIX)。どちらも弦に近いマイクで、遠いマイクの録音では確かめていない
"""
from __future__ import annotations

import argparse
import json
import math
import re
import time
from pathlib import Path

import numpy as np

import hybrid_lab
import ruler

ROOT = Path(__file__).parent
FS = 48000
DUR = 1.2            # 打鍵から何秒使うか(倍音の中心を探すのに 1 秒、大きさは 0.05〜0.3 s)
SNR_DB = 15.0        # 録音の倍音を使う、雑音の床からの高さ [dB]
PHYS_FLOOR_DB = 80.0  # physpiano の倍音は、いちばん強い倍音からこれより下は使わない(数値の誤差)
MIN_REC = 3          # 区間の値を出すのに要る音の数
MIN_REC_LOW = (125.0, 2)  # この周波数より下は 2 音で出す(70〜100 Hz は Iowa の mf の基音が 2 音ずつしかなく、ほかの音の倍音がない)
FRAC = 6             # 1/FRAC オクターブの区間
SMOOTH = 3           # ならす区間の数(3 = 1/2 オクターブ)
NORM_BAND = (400.0, 4000.0)   # この帯域の中央値を 0 dB にする
VELS = {"pp": ruler.PP, "mf": ruler.MF, "ff": ruler.FF}

IOWA_RE = re.compile(r"Piano\.(pp|mf|ff)\.([A-G]b?)(\d)\.aiff")
IOWA_PC = {n: i for i, n in enumerate(['C', 'Db', 'D', 'Eb', 'E', 'F', 'Gb', 'G', 'Ab', 'A', 'Bb', 'B'])}


# ----------------------------------------------------------------------------
# 録音と physpiano の音
# ----------------------------------------------------------------------------
def iowa_items():
    """refs/iowa の全部 → [(鍵, 強さの名前, パス)]"""
    out = []
    for p in sorted((ruler.REFS / "iowa").glob("Piano.*.aiff")):
        m = IOWA_RE.fullmatch(p.name)
        if m:
            out.append((12 * (int(m.group(3)) + 1) + IOWA_PC[m.group(2)], m.group(1), p))
    return out


def salamander_items():
    """refs/salamander の 12 音 × pp・mf・ff に近い段 → [(鍵, 強さの名前, パス)]"""
    out = []
    for name in ruler.NOTE_NAMES:
        for dyn, v in VELS.items():
            k = min(range(1, 17), key=lambda k: abs(ruler.layer_vel(k) - v))
            p = ruler.REFS / "salamander" / "Samples" / f"{name}v{k}.flac"
            if p.exists():
                out.append((ruler.note_midi(name), dyn, p))
    return out


def load(path):
    """録音(ステレオ、FS に直す)"""
    import soundfile as sf
    from scipy.signal import resample_poly
    x, fs0 = sf.read(path, dtype="float64", always_2d=True)
    if fs0 != FS:
        g = math.gcd(int(FS), int(fs0))
        x = resample_poly(x, FS // g, int(fs0) // g, axis=0)
    return x if x.shape[1] == 2 else np.repeat(x[:, :1], 2, axis=1)


def render_phys(midi, vel):
    """今の既定の楽器で 1 音(ステレオ)。響板は body.BOARD(measure が入れる)"""
    from engine import render
    from engine.project import compile_project
    doc = ruler.base_project(None, [])
    doc["notes"] = [{"id": "n", "beat": 0, "len": 2 * (DUR + 1.0), "key": midi, "cents": 0.0, "vel": vel}]
    y, _ = render.render_offline(compile_project(doc, FS), FS)
    return np.asarray(y, dtype=np.float64)


# ----------------------------------------------------------------------------
# 倍音ごとの大きさ
# ----------------------------------------------------------------------------
def _env_floor(e):
    """1 ms ごとの包絡 [dB] の雑音の床(ほぼ無音のところを除いた下から 10 %)"""
    v = e[e > -150.0]
    return float(np.percentile(v, 10)) if len(v) else -300.0


def _onset(x2):
    """打鍵の時刻 [サンプル]: 包絡(1 ms、左右の RMS)がピークの −30 dB と、雑音の床の +15 dB の高いほうを超えたところ。
    ruler.onset(ピークの −30 dB だけ)は、Iowa の pp(ピークが雑音の床の 25〜30 dB 上しかない)で、録音の頭の無音のあと
    雑音が始まるところを打鍵と取りちがえていた(2026-12-08 に直した。pp の 11 音と C7 の mf で 0.06〜0.38 s 早かった)。
    physpiano と Salamander は雑音の床が低いので ruler.onset と同じ"""
    e = ruler._env_db(np.sqrt(np.mean(x2 ** 2, axis=1)), FS)
    thr = max(float(e.max()) - 30.0, _env_floor(e) + 15.0)
    return int(np.argmax(e > thr)) * max(1, int(0.001 * FS))


def _noise_start(x2):
    """録音の頭のほぼ無音(Iowa は雑音が始まる前に −90 dBFS くらいの無音がある)が終わるところ [サンプル]"""
    e = ruler._env_db(np.sqrt(np.mean(x2 ** 2, axis=1)), FS)
    return int(np.argmax(e > _env_floor(e) - 6.0)) * max(1, int(0.001 * FS))


def _align(x2, i0):
    s = max(0, i0 - int(hybrid_lab.PRE * FS))
    n = int((DUR + hybrid_lab.PRE) * FS)
    y = x2[s: s + n]
    return np.pad(y, ((0, n - len(y)), (0, 0)))


def _band_rms(x, f, sigma):
    """x のうち f のまわり(ガウス窓 σ)の複素包絡の RMS(端の 30 ms は使わない)。hybrid_lab.decompose と同じ取り出し方"""
    L = 1 << int(math.ceil(math.log2(len(x))))
    X = np.fft.fft(x, L)
    k0 = int(round(f * L / FS))
    w = int(math.ceil(6 * sigma * L / FS))
    idx = np.arange(k0 - w, k0 + w + 1)
    A = np.zeros(L, complex)
    A[(idx - k0) % L] = X[idx % L] * np.exp(-0.5 * ((idx * FS / L - f) / sigma) ** 2)
    a = np.fft.ifft(A)[: len(x)]
    e = int(0.03 * FS)
    return float(np.sqrt(np.mean(np.abs(a[e: len(a) - e]) ** 2))) + 1e-20


def partial_levels(x2, midi, noise=True):
    """ステレオの単音 → [(n, f_n, 左右をパワーで平均した大きさ dB, モノに混ぜた大きさ dB, 雑音の床 dB)]。
    雑音の床は noise=False(physpiano)なら −inf"""
    i0 = _onset(x2)
    xa = _align(x2, i0)
    ds = [hybrid_lab.decompose(xa[:, c], midi) for c in range(2)]
    dm = hybrid_lab.decompose(xa.mean(axis=1), midi)
    segs = []
    if noise:
        a = _noise_start(x2)   # 頭の無音は雑音の床に入れない(入れると床が低く出て、雑音を倍音として使う)
        pre = x2[a: max(a, i0 - int(0.02 * FS))]
        if len(pre) >= int(0.15 * FS):
            segs.append(pre[-int(1.0 * FS):])
        if len(x2) - i0 > 6 * FS:
            segs.append(x2[-int(1.0 * FS):])
    rows = []
    for n in sorted(set(ds[0]["parts"]) & set(ds[1]["parts"])):
        f = 0.5 * (ds[0]["parts"][n][0] + ds[1]["parts"][n][0])
        p = np.mean([hybrid_lab._level(d["parts"][n][1]) ** 2 for d in ds])
        pm = hybrid_lab._level(dm["parts"][n][1]) ** 2 if n in dm["parts"] else np.nan
        if segs:
            sig = ds[0]["sigma"]
            nz = min(np.mean([_band_rms(s[:, c], f, sig) ** 2 for c in range(2)]) for s in segs)
            nzdb = 10 * math.log10(nz)
        else:
            nzdb = -math.inf
        rows.append((n, round(f, 2), round(10 * math.log10(p), 2), round(10 * math.log10(pm), 2) if pm == pm else None,
                     round(nzdb, 2) if np.isfinite(nzdb) else None))
    return rows


def measure(sources, board, tag):
    import body
    saved = body.BOARD
    body.BOARD = board
    phys = {}
    out = []
    try:
        for src in sources:
            items = iowa_items() if src == "iowa" else salamander_items()
            for midi, dyn, path in items:
                t = time.time()
                rec = partial_levels(load(path), midi)
                key = (midi, VELS[dyn])
                if key not in phys:
                    phys[key] = partial_levels(render_phys(*key), midi, noise=False)
                P = {n: db for n, _, db, _, _ in phys[key]}
                top = max(P.values())
                pts = []
                for n, f, R, Rm, nz in rec:
                    if n not in P or P[n] < top - PHYS_FLOOR_DB:
                        continue
                    pts.append(dict(n=n, f=f, R=R, Rm=Rm, N=nz, P=P[n]))
                out.append(dict(src=src, midi=midi, dyn=dyn, file=path.name, pts=pts))
                ok = sum(1 for q in pts if q["N"] is None or q["R"] - q["N"] >= SNR_DB)
                print(f"  {src:>10} {midi:>3} {dyn} 倍音 {len(pts):>2}(雑音の床より {SNR_DB:.0f} dB 上 {ok:>2})"
                      f" {time.time() - t:.1f} s", flush=True)
    finally:
        body.BOARD = saved
    ruler.DATA.mkdir(parents=True, exist_ok=True)
    p = ruler.DATA / f"board_fix_{tag}.json"
    meta = dict(board=board, snr_db=SNR_DB, win_s=list(hybrid_lab.WIN_S), dur=DUR,
                note="R = 録音(左右をパワーで平均)、Rm = 録音をモノに混ぜた値、N = 雑音の床、P = physpiano。どれも dB")
    p.write_text(json.dumps(dict(meta=meta, rows=out), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("wrote", p)


# ----------------------------------------------------------------------------
# 曲線
# ----------------------------------------------------------------------------
def bins():
    """1/FRAC オクターブの区間の中心(1 kHz を通る)、25 Hz〜16 kHz"""
    k = np.arange(math.floor(FRAC * math.log2(25 / 1000)), math.ceil(FRAC * math.log2(16000 / 1000)) + 1)
    return 1000.0 * 2.0 ** (k / FRAC)


def points(rows, mono=False, snr=SNR_DB, dyns=None, notes=None):
    """[(音の番号, f, d)]。d = 録音 − physpiano [dB]"""
    out = []
    for i, r in enumerate(rows):
        if (dyns and r["dyn"] not in dyns) or (notes and not notes[0] <= r["midi"] <= notes[1]):
            continue
        for q in r["pts"]:
            R = q["Rm"] if mono else q["R"]
            if R is None or (q["N"] is not None and q["R"] - q["N"] < snr):
                continue
            out.append((i, q["f"], R - q["P"]))
    return out


def fit(pts, iters=12):
    """d = o(音) + c(f) を当てはめる → (区間の中心, c(NaN = 足りない), 区間ごとの音の数, 四分位の幅, 音ごとの o)"""
    fc = bins()
    if not pts:
        return fc, np.full(len(fc), np.nan), np.zeros(len(fc), int), np.full(len(fc), np.nan), {}
    rec = np.array([p[0] for p in pts])
    f = np.array([p[1] for p in pts])
    d = np.array([p[2] for p in pts])
    b = np.clip(np.round(FRAC * np.log2(f / 1000.0)).astype(int) - int(round(FRAC * math.log2(fc[0] / 1000.0))), 0, len(fc) - 1)
    ids = np.unique(rec)
    lo, hi = NORM_BAND
    band = (f >= lo) & (f <= hi)
    o = {i: float(np.median(d[(rec == i) & band])) if np.any((rec == i) & band) else float(np.median(d[rec == i]))
         for i in ids}
    c = np.zeros(len(fc))
    need = np.where(fc < MIN_REC_LOW[0], MIN_REC_LOW[1], MIN_REC)
    for _ in range(iters):
        r = d - np.array([o[i] for i in rec])
        cell = {}
        for i, bb, v in zip(rec, b, r):
            cell.setdefault((bb, i), []).append(v)
        per = {}
        for (bb, i), vs in cell.items():
            per.setdefault(bb, []).append(float(np.mean(vs)))
        c = np.array([float(np.median(per[k])) if len(per.get(k, [])) >= need[k] else np.nan for k in range(len(fc))])
        cf = _fill(fc, c)
        o = {i: float(np.median(d[rec == i] - np.interp(np.log(f[rec == i]), np.log(fc), cf))) for i in ids}
    cnt = np.array([len(per.get(k, [])) for k in range(len(fc))])
    iqr = np.array([float(np.subtract(*np.percentile(per[k], [75, 25]))) if len(per.get(k, [])) >= need[k] else np.nan
                    for k in range(len(fc))])
    nb = (fc >= lo) & (fc <= hi) & np.isfinite(c)
    shift = float(np.median(c[nb]))
    return fc, c - shift, cnt, iqr, {i: v + shift for i, v in o.items()}


def _fill(fc, c):
    """NaN を端の値で平らにのばす(間の NaN は対数の周波数で直線)"""
    ok = np.isfinite(c)
    if not ok.any():
        return np.zeros_like(c)
    return np.interp(np.log(fc), np.log(fc[ok]), c[ok])


def smooth(fc, c, k=SMOOTH):
    """測れた区間の中だけで k 区間の移動平均(端は短い窓)、外は端の値で平らに"""
    ok = np.isfinite(c)
    y = c.copy()
    h = k // 2
    for i in np.where(ok)[0]:
        w = [c[j] for j in range(i - h, i + h + 1) if 0 <= j < len(c) and ok[j]]
        y[i] = float(np.mean(w))
    return _fill(fc, y)


def blend(fc, low, high, f1, f2):
    """f1 より下は low、f2 より上は high、間は対数の周波数で直線に移る"""
    w = np.clip(np.log(fc / f1) / math.log(f2 / f1), 0.0, 1.0)
    return (1 - w) * low + w * high


def simplify(fc, y, tol=0.75, f_lo=30.0, f_hi=16000.0):
    """曲線を折れ線の点 [(Hz, dB)] にする(Ramer–Douglas–Peucker、log2 f と dB で。ずれ tol dB 以内)。
    点は 0.5 dB に丸め、周波数は区間の中心を 1 Hz(100 Hz から 10 Hz、1 kHz から 100 Hz)に丸める"""
    sel = (fc >= f_lo) & (fc <= f_hi)
    xs, ys = np.log2(fc[sel]), y[sel]
    keep = {0, len(xs) - 1}

    def rdp(i, j):
        if j <= i + 1:
            return
        t = (xs[i + 1:j] - xs[i]) / (xs[j] - xs[i])
        err = np.abs(ys[i + 1:j] - (ys[i] + t * (ys[j] - ys[i])))
        k = int(np.argmax(err))
        if err[k] > tol:
            keep.add(i + 1 + k)
            rdp(i, i + 1 + k)
            rdp(i + 1 + k, j)
    rdp(0, len(xs) - 1)
    out = []
    for i in sorted(keep):
        f = float(2 ** xs[i])
        f = round(f) if f < 100 else (round(f, -1) if f < 1000 else round(f, -2))
        out.append((float(f), float(np.round(ys[i] * 2) / 2) + 0.0))
    return tuple(out)


# 候補の作り方(body.BOARD_SPECS の "v10" など。curve がこの順に点を出す)。
#   (説明, 区間ごとの曲線を作る関数 (曲線の dict) → c)
#   曲線の dict: "iowa" = Iowa だけ、"sal" = Salamander だけ、"both" = 2 つを合わせて当てはめたもの(どれも smooth 済み)
CANDIDATES = {
    "V10_FIX": ("中高域(300 Hz〜4.5 kHz)は Iowa、低域(150 Hz より下)と高域(6.3 kHz より上)は 2 台を合わせて当てはめたもの"
                "(間は対数の周波数で直線に移る)",
                lambda C, fc: blend(fc, blend(fc, C["both"], C["iowa"], 150.0, 300.0), C["both"], 4500.0, 6300.0)),
    "V10B_FIX": ("Iowa だけ(全帯域)",
                 lambda C, fc: C["iowa"]),
    "V10C_FIX": ("Iowa と Salamander を合わせて当てはめたもの(全帯域。2 台でならす)",
                 lambda C, fc: C["both"]),
}


def load_rows(tag, sources):
    p = ruler.DATA / f"board_fix_{tag}.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    return [r for r in data["rows"] if r["src"] in sources], data["meta"]


def curves(tag="v4", mono=False):
    rows, meta = load_rows(tag, ("iowa", "salamander"))
    by = {"iowa": [r for r in rows if r["src"] == "iowa"], "sal": [r for r in rows if r["src"] == "salamander"], "both": rows}
    raw = {k: fit(points(v, mono=mono)) for k, v in by.items()}
    fc = raw["iowa"][0]
    C = {k: smooth(fc, v[1]) for k, v in raw.items()}
    return fc, raw, C, by


def curve_cmd(a):
    fc, raw, C, by = curves(a.tag, a.mono)
    print(f"録音 − physpiano(響板 {a.tag})[dB]。1/{FRAC} オクターブの区間ごとの中央値(400 Hz〜4 kHz の中央値 = 0)、"
          f"雑音の床より {SNR_DB:.0f} dB 上の倍音だけ{'(モノに混ぜた値)' if a.mono else '(左右をパワーで平均)'}")
    dyn = {d: fit(points(by["iowa"], mono=a.mono, dyns=(d,)))[1] for d in VELS}
    lo = fit(points(by["iowa"], mono=a.mono, notes=(0, 59)))[1]
    hi = fit(points(by["iowa"], mono=a.mono, notes=(60, 127)))[1]
    mono = fit(points(by["iowa"], mono=True))[1]
    fmt = lambda v: "     ·" if not np.isfinite(v) else f"{v:+6.1f}"  # noqa: E731
    print(f"{'Hz':>7} | {'Iowa':>6} {'幅':>5} {'音':>3} | {'Sal':>6} {'音':>3} | {'両方':>6} | "
          f"{'pp':>6} {'mf':>6} {'ff':>6} | {'B3以下':>6} {'C4以上':>6} | {'モノ':>6} | {'Iowa平':>6} {'Sal平':>6}")
    for i, f in enumerate(fc):
        if not (np.isfinite(raw["iowa"][1][i]) or np.isfinite(raw["sal"][1][i])):
            continue
        print(f"{f:7.0f} | {fmt(raw['iowa'][1][i])} {fmt(raw['iowa'][3][i])[1:]} {raw['iowa'][2][i]:>3} | "
              f"{fmt(raw['sal'][1][i])} {raw['sal'][2][i]:>3} | {fmt(raw['both'][1][i])} | "
              f"{fmt(dyn['pp'][i])} {fmt(dyn['mf'][i])} {fmt(dyn['ff'][i])} | {fmt(lo[i])} {fmt(hi[i])} | "
              f"{fmt(mono[i] - raw['iowa'][1][i])} | {fmt(C['iowa'][i])} {fmt(C['sal'][i])}")
    print("幅 = 音ごとの値の四分位の幅、音 = その区間に倍音のある音の数、モノ = モノに混ぜたときとの差(Iowa)、"
          "〜平 = 1/2 オクターブでならした値")
    if a.tag != "v4":
        return
    print()
    for name, (desc, make) in CANDIDATES.items():
        pts = simplify(fc, make(C, fc))
        print(f"# {desc}")
        print(f"{name} = {pts}")


# ----------------------------------------------------------------------------
# 鍵ごとの大きさ
# ----------------------------------------------------------------------------
def loud_cmd(a):
    """evenness_lab と同じ大きさ(K 特性、打鍵から 0〜0.4 s、mf)を、整音なし(EVEN_AMOUNT = 0)で 2 つの響板で測る"""
    import body
    import evenness_lab
    keys = list(range(21, 109, a.step))
    L = {}
    saved = body.BOARD, body.EVEN_AMOUNT
    try:
        body.EVEN_AMOUNT = 0.0
        for b in a.boards:
            body.BOARD = b
            L[b] = np.array([evenness_lab.loudness(evenness_lab.render(m)) for m in keys])
            print(f"  {b} 測った", flush=True)
    finally:
        body.BOARD, body.EVEN_AMOUNT = saved
    b0 = a.boards[0]
    dev = {b: evenness_lab.deviation(L[b]) if a.step == 1 else None for b in a.boards}
    names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    print(f"{'鍵':>5} " + " ".join(f"{b + ' − ' + b0:>10}" for b in a.boards[1:])
          + ("   ずれ(" + " / ".join(a.boards) + "、EVEN_DB)" if a.step == 1 else ""))
    ev = dict(body.EVEN_DB)
    for i, m in enumerate(keys):
        s = " ".join(f"{L[b][i] - L[b0][i]:+10.1f}" for b in a.boards[1:])
        if a.step == 1:
            s += "   " + " / ".join(f"{dev[b][i]:+5.1f}" for b in a.boards) + f" / {ev.get(m, 0.0):+5.1f}"
        print(f"{names[m % 12]}{m // 12 - 1:<3} {s}")
    for b in a.boards[1:]:
        dd = L[b] - L[b0]
        print(f"{b} − {b0}: 中央値 {np.median(dd):+.2f} dB、範囲 {dd.min():+.1f}〜{dd.max():+.1f} dB"
              f"(A0〜B2 {np.median(dd[np.array(keys) < 48]):+.2f}、C3〜B4 {np.median(dd[(np.array(keys) >= 48) & (np.array(keys) < 72)]):+.2f}、"
              f"C5 から {np.median(dd[np.array(keys) >= 72]):+.2f})")
        if a.step == 1:
            e = np.array([ev.get(m, 0.0) for m in keys])
            print(f"  ずれと EVEN_DB の差({b}): 標準偏差 {np.std(dev[b] - e):.2f} dB、最大 {np.max(np.abs(dev[b] - e)):.1f} dB"
                  f"({b0}: 標準偏差 {np.std(dev[b0] - e):.2f} dB、最大 {np.max(np.abs(dev[b0] - e)):.1f} dB)")


def main(argv=None):
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure")
    m.add_argument("--board", default="v4", help="physpiano の響板の版(既定 v4 = 補正なし)")
    m.add_argument("--tag", default=None, help="保存の名前(省くと響板の版)")
    m.add_argument("--sources", nargs="*", default=["iowa", "salamander"])
    c = sub.add_parser("curve")
    c.add_argument("--tag", default="v4")
    c.add_argument("--mono", action="store_true", help="録音をモノに混ぜた値で(比べるため)")
    lo = sub.add_parser("loud")
    lo.add_argument("boards", nargs="+")
    lo.add_argument("--step", type=int, default=1, help="鍵の間隔(1 なら整音のずれも出す)")
    a = ap.parse_args(argv)
    if a.cmd == "measure":
        measure(a.sources, a.board, a.tag or a.board)
    elif a.cmd == "curve":
        curve_cmd(a)
    else:
        loud_cmd(a)


if __name__ == "__main__":
    main()
