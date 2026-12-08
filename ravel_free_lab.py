"""Ravel を測って決めた既定の値を、Iowa と Salamander だけで測り直す(2026-12-08、まだ既定は変えない)。

公開の前に、市販の音源(UAD Ravel)を測って決めた値を、Iowa(University of Iowa MIS の Steinway B)と
Salamander(Yamaha C5、CC-BY)だけで測り直すと、どれだけ動くかを調べる。結果は docs/ravel_free_audit.md にまとめる。
市販の音源は読まない(refs/ravel/ と、analysis/ruler/ の ravel・hybrid_resid・partials_* のファイルは開かない)。
既定の値(body.py・params.py・strings.py)は書き換えない。測るときだけ、このプロセスの中で値を入れ替える。

    python ravel_free_lab.py all            # 全部の項目を測る → analysis/ravel_free.json(書き出しがないと 1〜2 時間、あれば 5 分)
    python ravel_free_lab.py action prompt  # 項目を選んで測り直す(ほかの項目の結果は json に残す)
    python ravel_free_lab.py report         # json から表を出す(docs/ravel_free_audit.md の表のもと)

physpiano の書き出しは out/ravel_free/cache/ に残す(同じ設定なら書き出し直さない)。

■ 共通の決まり(測る前に決めた。今の定数に合わせて変えていない)
  - 録音: Iowa は refs/iowa の pp・mf・ff(mf は A1〜C5 の半音ずつと F#5・C6・C7・C8)、Salamander は 12 音 × pp・mf・ff に
    近い段(v2・v10・v16)。比べる physpiano の強さは pp = 30、mf = 76、ff = 124(board_fix_lab と同じ)
  - physpiano: 今の既定の弦・響板は v10(Ravel を使わない候補。v8 は全体の補正に Ravel が入っている)
  - 左右は別々に測ってパワーで平均する(board_fix_lab と同じ。Iowa は左右でうなりの位相が違い、モノに混ぜると倍音が
    打ち消し合う)。元の値を決めたときはモノだったので、比べるためにモノの値も残す
  - 録音ごとに「Iowa だけ」「Salamander だけ」「2 つを合わせたもの(音・強さごとの値をまとめて中央値)」を出す
  - 雑音の床(打鍵の前と最後の 1 秒の小さいほう)に近いものは使わないか、印を付ける
  - 打鍵の時刻は board_fix_lab._onset(ピークの −30 dB と雑音の床の +15 dB の高いほう)。ruler.onset は Iowa の pp で
    雑音の始まり(ファイルの頭のほぼ無音のあと)を打鍵と取りちがえる

■ 項目(元の値を決めた手順 → ここでの測り方)
  action    body.V4_ACTION の level・gain(30)・corner(打鍵まわりの、倍音の外の音)
            元: 録音 2 つ(Salamander・Ravel)の打鍵音から弦の倍音を除いた残りに、V4_ACTION だけで合う量 = level × 30
            (そのあと聴いて −18 dB = × 0.125)。角は残りの帯域が落ちはじめる周波数
            ここ: 倍音を除いた残り(hybrid_lab.decompose)の、打鍵の −0.02〜0.12 s・60 Hz〜12 kHz のエネルギーを、倍音の和の
            0.05〜0.5 s のエネルギーで割った比 r。physpiano は V4_ACTION を外した音と、level × gain = 1 にした音を書き出し、差
            (= V4_ACTION だけの音)のエネルギーを同じ窓で測る。r が録音と同じになる level × gain を「録音に合う量」とし、
            今の 30 × level と比べる。角は、録音の残りのスペクトル(1/3 オクターブ、雑音の床 +10 dB より上の区間)に
            「平ら → −12 dB/oct」の形を当てはめた折れ点。physpiano の V4_ACTION だけの音にも同じ当てはめをして
            「今の corner × 録音 / physpiano」にするつもりだったが、V4_ACTION は 4 次(−24 dB/oct)で形が違い、較正に
            ならなかったので、録音の折れ点をそのまま今の corner と並べる(目安)
  treble_lp body.V4_TREBLE_LP(C7・C8 の第 2 倍音が基音より何 dB 下か)
            元: 0.05〜0.35 s の平均で、C7 の第 2 倍音 − 基音(録音 2 つは −35〜−41 dB)
            ここ: 同じ窓で、倍音ごとの複素包絡の RMS の比。physpiano は高音のローパスを外した音で測り、4 次のバターワースの
            ローパス(遮断 k·f0)で録音と同じ比になる k を出す
  prompt    params._PROMPT5・_AFTER5 の A3・A#3 の点(二段減衰の初期の T60)
            元: 物差しの基音の T60(0.15〜1 s)。録音 2 つの A3 は 8.5〜11 s、C4 は 2〜3.4 s
            ここ: 同じ T60 を A3 の前後の半音ずつで測り、physpiano の A3・A#3 を初期の倍率(tone.prompt)を変えて書き出して、
            録音と同じ T60 になる点の値を出す
  inharm    params._INHARM5(中高音の弦の硬さ B の倍率)
            元: 物差しの B(倍音の周波数に当てはめた値)が、録音の A4〜C6 の 0.6〜0.75 倍、C4 で 0.8 倍
            ここ: 同じ当てはめで、録音の B ÷ physpiano(inharm5 を外した音)の B = 要る倍率
  t60_high  params の t60_high5 = 2.0(高い倍音の T60 にかける倍率)
            元: 第 8〜12 倍音の T60(0.2〜3 s の傾き、partial_lab)が録音の半分(A3 3.6 s・録音 6.2 s、C4 2.9 s・5.7 s)
            ここ: 同じ T60 の中央値を、physpiano を t60_high5 = 1・2・3・4 で書き出して測り、録音と同じになる倍率を出す
  long_fade strings.LONG_FADE_PHYS2・PHYS3(縦振動の重みの音域の弱め方)
            元: 2〜6 kHz・0.05〜0.5 s の「倍音の外 ÷ 全体」(hybrid_lab.resid_ratio)が録音に合う縦の重み
            ここ: 縦の重みを g にした音 = 重み 0 の音 + g × (重み 1 の音 − 重み 0 の音)(縦の力は出力に足すだけなので線形)を
            作って同じ比を測り、録音と同じになる g を半音ずつ出す。physpiano の倍音の中心と幅は重み 0 の音で決めて、どの g でも
            同じにする(g ごとに当てはめ直すと、縦の山を倍音と取りちがえて比が g で飛んだ。lf_quad)
  note_fix  body.V6_FIX の 8 kHz より上(E5 から上にかける 1 音ずつの補正の上側。v5 の上限 +18 dB を借りた点)
            元: v5・v6 の「録音 − physpiano」の曲線(board_fix_lab に書き起こしたもの)
            ここ: board_fix_lab の measure(響板 v4)の結果を E5 から上の音だけで当てはめた曲線と、響板 v10 で測り直した
            残り(録音 − v10)の E5 から上。board_fix_lab の打鍵の時刻を直したので(2026-12-08)、先に測り直しておく:
                python board_fix_lab.py measure --board v4 --tag v4o
                python board_fix_lab.py measure --board v10 --tag v10o
            直す前の board_fix_v4.json(v10 の候補を作ったもの)とも比べ、候補の曲線がどれだけ動くかも出す
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfiltfilt

import board_fix_lab
import hybrid_lab
import partial_lab
import ruler

ROOT = Path(__file__).parent
FS = 48000
OUT = ROOT / "analysis" / "ravel_free.json"
CACHE = ROOT / "out" / "ravel_free" / "cache"
BOARD_REF = "v10"
VELS = board_fix_lab.VELS          # {"pp": 30, "mf": 76, "ff": 124}
DYN_OF_VEL = {v: d for d, v in VELS.items()}
PRE = hybrid_lab.PRE               # 打鍵の前に残す長さ [s]
SOURCES = ("iowa", "salamander")
NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def name(m):
    return f"{NAMES[int(m) % 12]}{int(m) // 12 - 1}"


def hz(m):
    return ruler.midi_hz(m)


# ----------------------------------------------------------------------------
# 録音
# ----------------------------------------------------------------------------
def rec_items(src, notes=None, dyns=("pp", "mf", "ff")):
    """[(鍵, 強さの名前, パス)]。Iowa は refs/iowa の全部、Salamander は 12 音 × pp・mf・ff に近い段"""
    items = board_fix_lab.iowa_items() if src == "iowa" else board_fix_lab.salamander_items()
    return [(m, d, p) for m, d, p in items if (notes is None or m in notes) and d in dyns]


_LOADED: dict = {}


def load_rec(path):
    """録音(ステレオ、48 kHz)。同じプロセスの中では読み直さない"""
    k = str(path)
    if k not in _LOADED:
        _LOADED[k] = board_fix_lab.load(path)
    return _LOADED[k]


def onset_st(x2):
    """打鍵の時刻 [サンプル](board_fix_lab._onset: ピークの −30 dB と雑音の床の +15 dB の高いほう。ruler.onset は Iowa の pp で
    雑音の始まりを打鍵と取りちがえる)"""
    return board_fix_lab._onset(np.asarray(x2, dtype=np.float64))


def align_st(x2, i0, dur):
    """打鍵の PRE 秒前から dur 秒ぶん(足りなければ 0 で埋める)"""
    s = max(0, i0 - int(PRE * FS))
    n = int((dur + PRE) * FS)
    y = x2[s: s + n]
    return np.pad(y, ((0, n - len(y)), (0, 0)))


def noise_segs(x2, i0):
    """雑音の床を測るところ(board_fix_lab と同じ): 打鍵の前(0.15 s 以上あれば最後の 1 秒)と、録音の最後の 1 秒。
    打鍵の前は、録音の頭のほぼ無音(Iowa は雑音が始まる前に −90 dBFS くらいの無音がある)を除く"""
    segs = []
    start = board_fix_lab._noise_start(x2)
    pre = x2[start: max(start, i0 - int(0.02 * FS))]
    if len(pre) >= int(0.15 * FS):
        segs.append(pre[-int(1.0 * FS):])
    if len(x2) - i0 > 6 * FS:
        segs.append(x2[-int(1.0 * FS):])
    return segs


# ----------------------------------------------------------------------------
# physpiano
# ----------------------------------------------------------------------------
@contextmanager
def phys_state(board=BOARD_REF, spec=None, params=None, mods=None):
    """響板の版・版の中身(spec: BOARD_SPECS[board] の上書き。1 段目ごと入れ替える)・NoteParams の既定
    (params: partial_lab.override)・モジュールの値(mods: {"strings.X": 値})を、このプロセスの中だけ入れ替える"""
    import importlib
    import body
    saved_board = body.BOARD
    saved_spec = body.BOARD_SPECS.get(board)
    saved_mods = {}
    try:
        body.BOARD = board
        if spec:
            body.BOARD_SPECS[board] = dict(body.BOARD_SPECS[board], **spec)
        for k, v in (mods or {}).items():
            mod, attr = k.rsplit(".", 1)
            m = importlib.import_module(mod)
            saved_mods[k] = getattr(m, attr)
            setattr(m, attr, v)
        partial_lab.override(dict(params or {}))
        yield
    finally:
        partial_lab.override({})
        for k, v in saved_mods.items():
            mod, attr = k.rsplit(".", 1)
            setattr(importlib.import_module(mod), attr, v)
        if saved_spec is not None:
            body.BOARD_SPECS[board] = saved_spec
        body.BOARD = saved_board


def render(midi, vel, hold=3.0, sets=(), board=BOARD_REF, spec=None, params=None, mods=None):
    """physpiano の単音(ステレオ float64)。鍵を hold 秒押さえる。同じ設定の書き出しは out/ravel_free/cache/ から読む"""
    import params as pm
    with phys_state(board, spec, params, mods):
        key = repr((int(midi), int(vel), float(hold), tuple(sets), sorted((params or {}).items()), board, pm.defaults_sig()))
        h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]
        p = CACHE / f"{h}.npy"
        if p.exists():
            return np.load(p).astype(np.float64)
        from engine import render as er
        from engine.project import compile_project
        doc = ruler.base_project(None, list(sets))
        doc["notes"] = [{"id": "n", "beat": 0, "len": 2 * hold, "key": int(midi), "cents": 0.0, "vel": int(vel)}]
        y, _ = er.render_offline(compile_project(doc, FS), FS)
        y = np.asarray(y, dtype=np.float32)
        CACHE.mkdir(parents=True, exist_ok=True)
        np.save(p, y)
        return y.astype(np.float64)


# ----------------------------------------------------------------------------
# 共通の測り方
# ----------------------------------------------------------------------------
def _energy(x, t0, t1):
    """打鍵(PRE 秒目)から t0〜t1 秒のエネルギー"""
    return float(np.sum(x[max(0, int((PRE + t0) * FS)): int((PRE + t1) * FS)] ** 2)) + 1e-30


def _env_rms(a, t0, t1):
    """複素包絡 a の、打鍵から t0〜t1 秒の RMS"""
    return float(np.sqrt(np.mean(np.abs(a[int((PRE + t0) * FS): int((PRE + t1) * FS)]) ** 2))) + 1e-20


def frames_st(x2, win_s, hop_s=0.01):
    """左右の短時間パワースペクトルの平均(ruler._frames と同じ窓)"""
    S0, fr, t = ruler._frames(x2[:, 0], FS, win_s, hop_s)
    S1 = ruler._frames(x2[:, 1], FS, win_s, hop_s)[0]
    return 0.5 * (S0 + S1), fr, t


def partials_st(x2, f_nom, t0=0.03, win=1.0, n_max=40, f_max=12000.0):
    """ruler.partials と同じ探し方で、スペクトルを左右のパワーの平均にしたもの → (f0, B, [(n, f_n, dB)])"""
    seg = x2[int(t0 * FS): int((t0 + win) * FS)]
    X0, fr = ruler._spectrum(seg[:, 0], FS)
    X = 0.5 * (X0 + ruler._spectrum(seg[:, 1], FS)[0])
    top = 10 * np.log10(X.max() + 1e-30)
    floor = float(np.median(10 * np.log10(X[fr < min(f_max, FS / 2)] + 1e-30)))
    found = []
    f0, B = f_nom, 0.0
    miss = 0
    for n in range(1, n_max + 1):
        if found:
            f0, B = ruler._fit_b([(k, f) for k, f, _ in found])
        fc = n * f0 * math.sqrt(1 + B * n * n)
        if fc > min(f_max, 0.45 * FS):
            break
        half = 0.25 * f0 if found else 0.06 * f_nom
        p = ruler._peak(X, fr, fc - half, fc + half)
        if p is None or p[1] < top - 75 or p[1] < floor + 15:
            miss += 1
            if miss >= 4 and n > 6:
                break
            continue
        miss = 0
        found.append((n, p[0], p[1]))
    if len(found) >= 4:
        f0, B = ruler._fit_b([(k, f) for k, f, _ in found])
        good = [(k, f, d) for k, f, d in found if abs(f / (k * f0 * math.sqrt(1 + B * k * k)) - 1) < 0.005]
        if len(good) >= 3:
            found = good
    f0, B = ruler._fit_b([(k, f) for k, f, _ in found]) if found else (f_nom, 0.0)
    if len(found) < 4:
        B = 0.0
    if found and found[0][0] == 1:
        f0 = found[0][1] / math.sqrt(1 + B)
    return f0, B, found


def _dup(x):
    """モノ → 左右に同じもの(モノの値を同じ関数で測るため)"""
    m = np.asarray(x, dtype=np.float64)
    m = m.mean(axis=1) if m.ndim > 1 else m
    return np.stack([m, m], axis=1)


def band_tracks(x2, midi, ns, mono=False):
    """倍音 n ごとの帯域(±0.4 f0)の包絡 [dB] と雑音の床(ruler.measure と同じ: 録音が長ければ最後の 0.5 s)。
    → dict(t, f0, B, tracks={n: (db, floor)})"""
    x2 = _dup(x2) if mono else np.asarray(x2, dtype=np.float64)
    i0 = onset_st(x2)
    tail = x2[-int(0.5 * FS):] if len(x2) - i0 > (ruler.MEASURE_S + 2) * FS else None
    seg = x2[i0: i0 + int(ruler.MEASURE_S * FS)]
    f0, B, _ = partials_st(seg, hz(midi))
    win = min(max(4.0 / f0, 0.025), 0.2)
    S, fr, t = frames_st(seg, win)
    St = frames_st(tail, win)[0] if tail is not None else None
    out = {}
    for n in ns:
        f = n * f0 * math.sqrt(1 + B * n * n)
        if f > min(12000.0, 0.45 * FS):
            break
        m = (fr > f - 0.4 * f0) & (fr < f + 0.4 * f0)
        db = 10 * np.log10(S[:, m].sum(axis=1) + 1e-30)
        fl = float(10 * np.log10(St[:, m].sum(axis=1).mean() + 1e-30)) if St is not None else -np.inf
        out[n] = (db, fl)
    return dict(t=t, f0=f0, B=B, tracks=out)


def slope_t60(t, db, lo, hi, floor, min_pts=8, top_db=50.0):
    """ruler._slope と同じ(top − 50 dB と 雑音の床 + 10 dB より上の点を直線で当てる)→ T60 [s] か None"""
    top = float(db.max())
    m = (t >= lo) & (t <= hi) & (db > top - top_db) & (db > floor + 10)
    if m.sum() < min_pts:
        return None
    a = float(np.polyfit(t[m], db[m], 1)[0])
    return None if a >= -0.5 else round(min(-60.0 / a, 120.0), 3)


def _med(v):
    v = [x for x in v if x is not None and np.isfinite(x)]
    return float(np.median(v)) if v else None


def _r(v, k=3):
    return None if v is None or not np.isfinite(v) else round(float(v), k)


def summarize(rows, key, by=("iowa", "salamander")):
    """行の key の中央値を、録音ごと(Iowa だけ・Salamander だけ)と 2 つを合わせたもので"""
    out = {}
    for s in by:
        out[s] = _med([r.get(key) for r in rows if r["src"] == s])
    out["both"] = _med([r.get(key) for r in rows if r["src"] in by])
    return out


# ----------------------------------------------------------------------------
# 1. アクションのノイズ(body.V4_ACTION)
# ----------------------------------------------------------------------------
ACT_NOTES = (57, 60, 69, 72, 78, 84, 96, 108)     # A3 C4 A4 C5 F#5 C6 C7 C8(Iowa に pp・mf・ff があり、Salamander にもある音)
ACT_WIN = (-0.02, 0.12)       # 残りを測る窓 [s](打鍵から。先触れも入れる)
ACT_HARM_WIN = (0.05, 0.5)    # 倍音の和の大きさを測る窓 [s]
ACT_BAND = (60.0, 12000.0)    # 残りを測る帯域 [Hz](V4_ACTION は 60 Hz のハイパスがある)
ACT_DUR = 1.2
ACT_FIT = (150.0, 10000.0)    # 角を当てはめる帯域 [Hz]


def _third_oct(P, fr, lo=100.0, hi=12500.0):
    """パワースペクトル → 1/3 オクターブの区間の (中心, 平均の密度 dB)"""
    k = np.arange(math.floor(3 * math.log2(lo / 1000)), math.ceil(3 * math.log2(hi / 1000)) + 1)
    fc = 1000.0 * 2.0 ** (k / 3)
    out = []
    for f in fc:
        m = (fr >= f * 2 ** (-1 / 6)) & (fr < f * 2 ** (1 / 6))
        out.append(10 * math.log10(float(np.mean(P[m])) + 1e-30) if m.any() else np.nan)
    return fc, np.array(out)


def corner_fit(fc, L, band=ACT_FIT, Ln=None):
    """L(f) = L0 − 10 log10(1 + (f/fc)^4)(平ら → −12 dB/oct)を当てはめた折れ点 [Hz]。
    Ln(雑音の床の同じ区間の値)があれば、床の +10 dB より下の区間は使わない"""
    sel = (fc >= band[0]) & (fc <= band[1]) & np.isfinite(L)
    if Ln is not None:
        sel &= L > Ln + 10.0
    if sel.sum() < 5:
        return None
    f, y = fc[sel], L[sel]
    best = None
    for c in np.geomspace(50.0, 12000.0, 400):
        shape = -10 * np.log10(1 + (f / c) ** 4)
        L0 = float(np.mean(y - shape))
        err = float(np.sum((y - L0 - shape) ** 2))
        if best is None or err < best[0]:
            best = (err, c)
    return float(best[1])


def _seg_spec(x, t0, t1):
    """打鍵から t0〜t1 秒を Hann の窓で切ったパワースペクトル"""
    s = x[max(0, int((PRE + t0) * FS)): int((PRE + t1) * FS)]
    nfft = 1 << int(math.ceil(math.log2(len(s) * 2)))
    return np.abs(np.fft.rfft(s * np.hanning(len(s)), nfft)) ** 2, np.fft.rfftfreq(nfft, 1 / FS)


def resid_onset(x2, midi, noise=True):
    """打鍵まわりの、倍音の外の残り → dict(Eh, Er, Ef(雑音の床を同じ窓・帯域で), spec(1/3 オクターブ))。左右を足す"""
    i0 = onset_st(x2)
    xa = align_st(x2, i0, ACT_DUR)
    sos = butter(4, ACT_BAND, "bandpass", fs=FS, output="sos")
    Eh = Er = 0.0
    P = None
    for c in range(2):
        d = hybrid_lab.decompose(xa[:, c], midi)
        Eh += _energy(d["harm"], *ACT_HARM_WIN)
        Er += _energy(sosfiltfilt(sos, d["resid"]), *ACT_WIN)
        Pc, fr = _seg_spec(d["resid"], *ACT_WIN)
        P = Pc if P is None else P + Pc
    Ef, Ln = None, None
    if noise:
        n = int((ACT_WIN[1] - ACT_WIN[0]) * FS)
        segs = noise_segs(x2, i0)
        es = [sum(float(np.mean(sosfiltfilt(sos, s[:, c]) ** 2)) * n for c in range(2)) for s in segs]
        if es:
            Ef = min(es)
            q = segs[int(np.argmin(es))]
            w = np.hanning(n)
            nfft = 1 << int(math.ceil(math.log2(n * 2)))
            # 同じ長さの窓で、雑音の床のスペクトル(窓をずらして平均)
            Pn, k = 0.0, 0
            for a in range(0, len(q) - n + 1, n // 2):
                for c in range(2):
                    Pn = Pn + np.abs(np.fft.rfft(q[a:a + n, c] * w, nfft)) ** 2
                    k += 1
            if k:
                Ln = _third_oct(Pn / k, np.fft.rfftfreq(nfft, 1 / FS))[1]
    fc, L = _third_oct(P / 2, fr)
    return dict(Eh=Eh, Er=Er, Ef=Ef, fc=fc, L=L, Ln=Ln)


def action_amount_now(f0):
    """今の V4_ACTION の、録音に合わせた量(30 × level)と、鳴っている量(gain × level)"""
    import body
    ac = body.V4_ACTION
    lv = body._pts(ac["level"], f0)
    return 30.0 * lv, ac["gain"] * lv, lv


def corner_now(f0):
    import body
    return float(np.exp(np.interp(np.log(f0), np.log([f for f, _ in body.V4_ACTION["corner"]]),
                                  np.log([c for _, c in body.V4_ACTION["corner"]]))))


def measure_action():
    import body
    unit = dict(body.V4_ACTION, level=((20.0, 1.0), (20000.0, 1.0)), gain=1.0)
    phys = {}
    for m in ACT_NOTES:
        for dyn, v in VELS.items():
            y_off = render(m, v, hold=1.5, spec={"action": None})
            y_unit = render(m, v, hold=1.5, spec={"action": unit})
            i0 = onset_st(y_off)
            ro = resid_onset(y_off, m, noise=False)
            da = align_st(y_unit - y_off, i0, ACT_DUR)
            sos = butter(4, ACT_BAND, "bandpass", fs=FS, output="sos")
            Ea = sum(_energy(sosfiltfilt(sos, da[:, c]), *ACT_WIN) for c in range(2))
            phys[(m, dyn)] = dict(Eh=ro["Eh"], Er_off=ro["Er"], Ea=Ea)
            print(f"  action phys {name(m)} {dyn}", flush=True)
    rows = []
    for src in SOURCES:
        for m, dyn, path in rec_items(src, ACT_NOTES):
            x2 = load_rec(path)
            r = resid_onset(x2, m)
            ph = phys[(m, dyn)]
            snr = 10 * math.log10(r["Er"] / r["Ef"]) if r["Ef"] else None
            Er = r["Er"] - (r["Ef"] or 0.0)
            ok = Er > 0 and (snr is None or snr >= 6.0)
            ratio = Er / r["Eh"] if Er > 0 else None
            f0 = hz(m)
            matched_now, playing_now, lv = action_amount_now(f0)
            # (i) V4_ACTION だけで録音の残りに合う量(元の「30」と同じ意味)
            A1 = math.sqrt(ratio * ph["Eh"] / ph["Ea"]) if ok else None
            # 雑音の床に埋もれたとき: 床を引かない残り(= 上限)で出す
            A1_up = math.sqrt(r["Er"] / r["Eh"] * ph["Eh"] / ph["Ea"]) if not ok else None
            # (ii) physpiano のほかの残り(響板を通すアクションの音・鍵の底の音・縦振動・アタックのにじみ)を引いた量
            need = (ratio * ph["Eh"] - ph["Er_off"]) if ok else None
            A2 = math.sqrt(need / ph["Ea"]) if (need is not None and need > 0) else (0.0 if ok else None)
            # 今の音の残り ÷ 録音の残り [dB](今の量で鳴らしたとき)
            now_db = 10 * math.log10((ph["Er_off"] + playing_now ** 2 * ph["Ea"]) / (ratio * ph["Eh"])) if ok else None
            fc_rec = corner_fit(r["fc"], r["L"], Ln=r["Ln"]) if ok else None
            c_now = corner_now(f0)
            rows.append(dict(src=src, midi=m, note=name(m), dyn=dyn, snr_db=_r(snr, 1), ok=bool(ok),
                             ratio_db=_r(10 * math.log10(ratio), 1) if ratio else None,
                             A_match=_r(A1, 2), A_match_upper=_r(A1_up, 2), A_match_ii=_r(A2, 2),
                             A_now_matched=_r(matched_now, 2),
                             A_now_playing=_r(playing_now, 3), level_now=_r(lv, 3),
                             diff_db=_r(20 * math.log10(A1 / matched_now), 1) if (A1 and matched_now > 0) else None,
                             total_now_vs_rec_db=_r(now_db, 1),
                             corner_meas=_r(fc_rec, 0), corner_now=_r(c_now, 0)))
            print(f"  action {src} {name(m)} {dyn}: 比 {rows[-1]['ratio_db']} dB(床から {rows[-1]['snr_db']})、"
                  f"合う量 {rows[-1]['A_match']}(今 {matched_now:.1f})、角 {rows[-1]['corner_meas']}(今 {c_now:.0f})", flush=True)
    # まとめ: 鍵ごと(強さの中央値)→ 録音ごと
    summ = {}
    for m in ACT_NOTES:
        rs = [r for r in rows if r["midi"] == m and r["ok"]]
        f0 = hz(m)
        matched_now, playing_now, lv = action_amount_now(f0)
        s = dict(note=name(m), level_now=_r(lv, 3), A_now_matched=_r(matched_now, 2), corner_now=_r(corner_now(f0), 0))
        for k in ("A_match", "A_match_ii", "corner_meas", "total_now_vs_rec_db", "ratio_db"):
            s[k] = {kk: _r(vv, 2) for kk, vv in summarize(rs, k).items()}
        s["corner_meas_by_dyn"] = {dd: {kk: _r(vv, 0) for kk, vv in summarize([r for r in rs if r["dyn"] == dd], "corner_meas").items()}
                                   for dd in VELS}
        s["A_match_by_dyn"] = {dd: {kk: _r(vv, 2) for kk, vv in summarize([r for r in rs if r["dyn"] == dd], "A_match").items()}
                               for dd in VELS}
        # 雑音の床に埋もれた録音だけのとき: 上限
        rs_up = [r for r in rows if r["midi"] == m and not r["ok"]]
        s["A_match_upper"] = {kk: _r(vv, 2) for kk, vv in summarize(rs_up, "A_match_upper").items()}
        s["n_ok"] = {kk: sum(1 for r in rs if (kk == "both" or r["src"] == kk)) for kk in ("iowa", "salamander", "both")}
        s["diff_db"] = {kk: (_r(20 * math.log10(vv / matched_now), 1) if (vv and matched_now > 0) else None)
                        for kk, vv in s["A_match"].items()}
        s["level_new"] = {kk: (_r(vv / 30.0, 3) if vv is not None else None) for kk, vv in s["A_match"].items()}
        summ[name(m)] = s
    # 全体の倍率(level の形を今のままにしたときの gain): 今の level > 0 の鍵の、合う量 ÷ (30 × level) の中央値
    gain = {}
    for kk in ("iowa", "salamander", "both"):
        q = [summ[name(m)]["A_match"][kk] / summ[name(m)]["A_now_matched"] for m in ACT_NOTES
             if summ[name(m)]["A_match"][kk] and summ[name(m)]["A_now_matched"]]
        gain[kk] = dict(gain=_r(30.0 * float(np.median(q)), 2) if q else None,
                        db=_r(20 * math.log10(float(np.median(q))), 1) if q else None)
    # 速さの指数: 強さごとの「合う量」が 速さ^(e − 今の指数) で変わるなら、録音に合う指数は e。鍵ごとに
    # log(合う量) を log(速さ) に直線で当てはめた傾きの中央値 + 今の指数(1.3)
    import midi_io
    sp = {dd: midi_io.velocity_to_speed(v) for dd, v in VELS.items()}
    exp_need = {}
    for kk in ("iowa", "salamander", "both"):
        sl = []
        for m in ACT_NOTES:
            xy = [(math.log(sp[dd]), math.log(summ[name(m)]["A_match_by_dyn"][dd][kk])) for dd in VELS
                  if summ[name(m)]["A_match_by_dyn"][dd][kk]]
            if len(xy) >= 2:
                sl.append(float(np.polyfit([x for x, _ in xy], [y for _, y in xy], 1)[0]))
        exp_need[kk] = _r(body.V4_ACTION["speed_exp"] + float(np.median(sl)), 2) if sl else None
    return dict(rows=rows, by_note=summ, gain_same_shape=gain, speed_exp_need=exp_need,
                now=dict(level=[list(p) for p in body.V4_ACTION["level"]], gain_matched=30.0,
                         gain_playing=body.V4_ACTION["gain"], corner=[list(p) for p in body.V4_ACTION["corner"]]),
                method=dict(win=ACT_WIN, harm_win=ACT_HARM_WIN, band=ACT_BAND, fit=ACT_FIT, board=BOARD_REF))


# ----------------------------------------------------------------------------
# 2. 高音のローパス(body.V4_TREBLE_LP)
# ----------------------------------------------------------------------------
TLP_NOTES = (84, 96, 108)     # C6 C7 C8
TLP_WIN = (0.05, 0.35)
TLP_SNR = 10.0                # 第 2 倍音が雑音の床よりこれだけ上なら測れたとする


def h2_minus_h1(x2, midi, noise=True):
    """第 2 倍音 − 基音 [dB](0.05〜0.35 s の複素包絡の RMS、左右をパワーで平均)と、第 2 倍音の雑音の床からの高さ"""
    i0 = onset_st(x2)
    xa = align_st(x2, i0, 1.2)
    ds = [hybrid_lab.decompose(xa[:, c], midi) for c in range(2)]
    P = {n: np.mean([_env_rms(d["parts"][n][1], *TLP_WIN) ** 2 for d in ds]) for n in (1, 2)}
    # 元の測り方(モノに混ぜる)。左右で第 2 倍音の位相が逆だと打ち消し合って低く出る
    dm = hybrid_lab.decompose(xa.mean(axis=1), midi)
    mono = 20 * math.log10(_env_rms(dm["parts"][2][1], *TLP_WIN) / _env_rms(dm["parts"][1][1], *TLP_WIN))
    f2 = 0.5 * (ds[0]["parts"][2][0] + ds[1]["parts"][2][0])
    snr = None
    if noise:
        segs = noise_segs(x2, i0)
        if segs:
            nz = min(np.mean([board_fix_lab._band_rms(s[:, c], f2, ds[0]["sigma"]) ** 2 for c in range(2)]) for s in segs)
            snr = 10 * math.log10(P[2] / nz)
    return 10 * math.log10(P[2] / P[1]), snr, 0.5 * (ds[0]["f0"] + ds[1]["f0"]), mono


def lp_rel_att(k, order=4):
    """遮断 k·f0 の order 次のバターワースで、第 2 倍音が基音よりどれだけ余計に下がるか [dB]"""
    return 10 * math.log10(1 + (2.0 / k) ** (2 * order)) - 10 * math.log10(1 + (1.0 / k) ** (2 * order))


def solve_k(att, order=4):
    """lp_rel_att(k) = att になる k(att ≤ 0 なら None = かけなくてよい、届かなければ 0)"""
    if att <= 0.05:
        return None
    if att >= lp_rel_att(0.05, order) - 0.05:
        return 0.0
    lo, hi = 0.05, 100.0
    for _ in range(80):
        mid = math.sqrt(lo * hi)
        if lp_rel_att(mid, order) > att:
            lo = mid
        else:
            hi = mid
    return math.sqrt(lo * hi)


def k_now(f0):
    import body
    pts, order, start = body.V4_TREBLE_LP
    if f0 < start:
        return None
    if f0 >= pts[0][0]:
        return float(np.exp(np.interp(np.log(f0), np.log([f for f, _ in pts]), np.log([v for _, v in pts]))))
    return pts[0][1] * (pts[0][0] / f0) ** 3


def measure_treble_lp():
    phys = {}
    for m in TLP_NOTES:
        for dyn, v in VELS.items():
            hn = h2_minus_h1(render(m, v, hold=1.5, spec={"treble_lp": None}), m, noise=False)
            hw = h2_minus_h1(render(m, v, hold=1.5), m, noise=False)
            dn, dw = hn[0], hw[0]
            phys[(m, dyn)] = (dn, dw, hn[3], hw[3])
            print(f"  treble_lp phys {name(m)} {dyn}: ローパスなし {dn:+.1f}、今 {dw:+.1f} dB", flush=True)
    rows = []
    for src in SOURCES:
        for m, dyn, path in rec_items(src, TLP_NOTES):
            d, snr, f0m, dmono = h2_minus_h1(load_rec(path), m)
            dn, dw, dn_m, dw_m = phys[(m, dyn)]
            ok = snr is None or snr >= TLP_SNR
            k = solve_k(dn - d) if ok else None
            km = solve_k(dn_m - dmono) if ok else None
            rows.append(dict(src=src, midi=m, note=name(m), dyn=dyn, f0_rec=_r(f0m, 1), h21_rec=_r(d, 1), snr_db=_r(snr, 1),
                             ok=bool(ok), h21_phys_nolp=_r(dn, 1), h21_phys_now=_r(dw, 1),
                             k_now=_r(k_now(hz(m)), 3), att_now=_r(dn - dw, 1), att_need=_r(dn - d, 1) if ok else None,
                             k_need=_r(k, 3) if k is not None else ("なし" if ok else None),
                             h21_rec_mono=_r(dmono, 1), h21_phys_nolp_mono=_r(dn_m, 1), h21_phys_now_mono=_r(dw_m, 1),
                             att_need_mono=_r(dn_m - dmono, 1) if ok else None,
                             k_need_mono=_r(km, 3) if km is not None else ("なし" if ok else None)))
            print(f"  treble_lp {src} {name(m)} {dyn}: 録音 {d:+.1f} dB(床から {snr if snr is None else round(snr, 1)})、"
                  f"要る k {rows[-1]['k_need']}(今 {k_now(hz(m)):.2f})", flush=True)
    summ = {}
    for m in TLP_NOTES:
        s = dict(note=name(m), k_now=_r(k_now(hz(m)), 3))
        for dyns, lab in ((("mf", "ff"), "mf_ff"), (("pp", "mf", "ff"), "all")):
            rs = [r for r in rows if r["midi"] == m and r["ok"] and r["dyn"] in dyns]
            s[f"h21_rec_{lab}"] = {k: _r(v, 1) for k, v in summarize(rs, "h21_rec").items()}
            s[f"att_need_{lab}"] = {k: _r(v, 1) for k, v in summarize(rs, "att_need").items()}
            s[f"k_need_{lab}"] = {k: (_r(solve_k(v), 3) if (v is not None and solve_k(v) is not None) else
                                     ("なし" if v is not None else None)) for k, v in s[f"att_need_{lab}"].items()}
        for lab, dyns in (("mf_ff", ("mf", "ff")), ("all", ("pp", "mf", "ff"))):
            rs = [r for r in rows if r["midi"] == m and r["ok"] and r["dyn"] in dyns]
            s[f"att_need_mono_{lab}"] = {k: _r(v, 1) for k, v in summarize(rs, "att_need_mono").items()}
            s[f"k_need_mono_{lab}"] = {k: (_r(solve_k(v), 3) if (v is not None and solve_k(v) is not None) else
                                          ("なし" if v is not None else None)) for k, v in s[f"att_need_mono_{lab}"].items()}
        s["h21_phys_now"] = {d: _r(phys[(m, d)][1], 1) for d in VELS}
        s["h21_phys_now_mono"] = {d: _r(phys[(m, d)][3], 1) for d in VELS}
        s["h21_phys_nolp"] = {d: _r(phys[(m, d)][0], 1) for d in VELS}
        summ[name(m)] = s
    return dict(rows=rows, by_note=summ, method=dict(win=TLP_WIN, snr_db=TLP_SNR, board=BOARD_REF, order=4))


# ----------------------------------------------------------------------------
# 3. 二段減衰の初期(params._PROMPT5・_AFTER5 の A3・A#3)
# ----------------------------------------------------------------------------
PROMPT_NOTES = (53, 55, 56, 57, 58, 59, 60, 61, 62)   # F3 G3 G#3 A3 A#3 B3 C4 C#4 D4(Iowa の mf は半音ずつある)
PROMPT_SWEEP_NOTES = (57, 58, 59)
PROMPT_SCALES = (0.5, 0.75, 1.0, 1.3, 1.6, 2.0, 2.3)   # tone.prompt = 0.6 × これ(音域の値にかける倍率)
HOLD_T60 = 8.0


def t60_fund(x2, midi, mono=False):
    bt = band_tracks(x2, midi, (1,), mono=mono)
    db, fl = bt["tracks"][1]
    return slope_t60(bt["t"], db, 0.15, 1.0, fl), slope_t60(bt["t"], db, 1.5, ruler.MEASURE_S, fl)


def measure_prompt():
    import params as pm
    import strings
    rows = []
    for src in SOURCES:
        for m, dyn, path in rec_items(src, PROMPT_NOTES):
            x2 = load_rec(path)
            e, l_ = t60_fund(x2, m)
            em, lm = t60_fund(x2, m, mono=True)
            rows.append(dict(src=src, midi=m, note=name(m), dyn=dyn, t60_early=e, t60_late=l_, t60_early_mono=em,
                             t60_late_mono=lm))
            print(f"  prompt {src} {name(m)} {dyn}: 初期 {e} s(モノ {em})、余韻 {l_} s", flush=True)
    phys = []
    for m in PROMPT_NOTES:
        for dyn, v in VELS.items():
            if dyn != "mf" and m not in (57, 60):
                continue
            e, l_ = t60_fund(render(m, v, hold=HOLD_T60), m)
            phys.append(dict(midi=m, note=name(m), dyn=dyn, t60_early=e, t60_late=l_,
                             prompt_pt=_r(pm._PROMPT5(hz(m)), 3), after_pt=_r(pm._AFTER5(hz(m)), 3)))
            print(f"  prompt phys {name(m)} {dyn}: 初期 {e} s、余韻 {l_} s", flush=True)
    sweep = {}
    for m in PROMPT_SWEEP_NOTES:
        pts = []
        for s in PROMPT_SCALES:
            e, l_ = t60_fund(render(m, VELS["mf"], hold=HOLD_T60, sets=[f"tone.prompt={0.6 * s:.6g}"]), m)
            p = pm.NoteParams(f0=hz(m), prompt=0.6 * s)
            pr, af = strings.two_stage_ratios(p)
            pts.append(dict(scale=s, prompt_pt=_r(pr, 3), after_pt=_r(af, 3), t60_early=e, t60_late=l_))
            print(f"  prompt sweep {name(m)} ×{s}: 点 {pr:.3f} → 初期 {e} s", flush=True)
        sweep[name(m)] = pts
    # 録音と同じ初期の T60 になる点の値(mf どうし)
    fit = {}
    for m in PROMPT_SWEEP_NOTES:
        pts = [p for p in sweep[name(m)] if p["t60_early"]]
        xs = np.array([p["prompt_pt"] for p in pts])
        ys = np.array([p["t60_early"] for p in pts])
        o = np.argsort(ys)
        tgt = {}
        for lab, dyns in (("mf", ("mf",)), ("all", ("pp", "mf", "ff"))):
            rs = [r for r in rows if r["midi"] == m and r["dyn"] in dyns]
            for k, v in summarize(rs, "t60_early").items():
                if v is None:
                    tgt[f"{k}_{lab}"] = None
                    continue
                inside = ys.min() <= v <= ys.max()
                tgt[f"{k}_{lab}"] = dict(t60=_r(v, 2), prompt_pt=_r(float(np.interp(v, ys[o], xs[o])), 3) if inside else None,
                                         note=None if inside else ("書き出した範囲より長い" if v > ys.max() else "書き出した範囲より短い"))
        fit[name(m)] = dict(now=dict(prompt_pt=_r(pm._PROMPT5(hz(m)), 3), after_pt=_r(pm._AFTER5(hz(m)), 3)), target=tgt)
    summ = {}
    for m in PROMPT_NOTES:
        rs = [r for r in rows if r["midi"] == m]
        s = dict(note=name(m))
        for lab, dyns in (("mf", ("mf",)), ("all", ("pp", "mf", "ff"))):
            q = [r for r in rs if r["dyn"] in dyns]
            s[f"t60_early_{lab}"] = {k: _r(v, 2) for k, v in summarize(q, "t60_early").items()}
            s[f"t60_early_mono_{lab}"] = {k: _r(v, 2) for k, v in summarize(q, "t60_early_mono").items()}
        s["phys_mf"] = next((p["t60_early"] for p in phys if p["midi"] == m and p["dyn"] == "mf"), None)
        summ[name(m)] = s
    return dict(rows=rows, phys=phys, sweep=sweep, fit=fit, by_note=summ, method=dict(board=BOARD_REF, hold=HOLD_T60))


# ----------------------------------------------------------------------------
# 4. 中高音の弦の硬さ(params._INHARM5)
# ----------------------------------------------------------------------------
INH_NOTES = (60, 62, 64, 66, 67, 69, 71, 72, 78, 84, 96, 108)


def b_of(x2, midi):
    i0 = onset_st(x2)
    seg = x2[i0: i0 + int(ruler.MEASURE_S * FS)]
    f0, B, found = partials_st(seg, hz(midi))
    return (B if len(found) >= 4 and B > 0 else None), len(found)


def measure_inharm():
    import params as pm
    phys = {}
    for m in INH_NOTES:
        for dyn in ("mf",):
            b_off, n_off = b_of(render(m, VELS[dyn], hold=1.5, params={"inharm5": False}), m)
            b_on, n_on = b_of(render(m, VELS[dyn], hold=1.5), m)
            phys[m] = dict(B_off=b_off, B_on=b_on, n_off=n_off, n_on=n_on)
            print(f"  inharm phys {name(m)}: B 外す {b_off}、今 {b_on}", flush=True)
    rows = []
    for src in SOURCES:
        for m, dyn, path in rec_items(src, INH_NOTES):
            B, n = b_of(load_rec(path), m)
            po, pn = phys[m]["B_off"], phys[m]["B_on"]
            rows.append(dict(src=src, midi=m, note=name(m), dyn=dyn, B_rec=B, n_partials=n,
                             mult_need=_r(B / po, 3) if (B and po) else None,
                             ratio_now=_r(pn / B, 3) if (B and pn) else None))
            print(f"  inharm {src} {name(m)} {dyn}: B {B}(倍音 {n})→ 要る倍率 {rows[-1]['mult_need']}", flush=True)
    summ = {}
    for m in INH_NOTES:
        rs = [r for r in rows if r["midi"] == m]
        f0 = hz(m)
        p = pm.NoteParams(f0=f0)
        need = {k: _r(v, 3) for k, v in summarize(rs, "mult_need").items()}
        now = float(pm._INHARM5(f0))
        # 第 8 倍音の高さ(基音から)がどれだけ動くか [セント]: B を now → need 倍に
        cents = {}
        for k, v in need.items():
            if v is None:
                cents[k] = None
                continue
            B1 = p.B
            B2 = p.B * v / now
            n = 8
            c = 1200 * math.log2(math.sqrt(1 + B2 * n * n) / math.sqrt(1 + B2)) - 1200 * math.log2(math.sqrt(1 + B1 * n * n) / math.sqrt(1 + B1))
            cents[k] = _r(c, 1)
        summ[name(m)] = dict(note=name(m), now=_r(now, 3), need=need, B_phys_off=phys[m]["B_off"], B_phys_now=phys[m]["B_on"],
                             B_rec={k: v for k, v in summarize(rs, "B_rec").items()}, cents_p8=cents,
                             ratio_now={k: _r(v, 3) for k, v in summarize(rs, "ratio_now").items()})
    return dict(rows=rows, by_note=summ, method=dict(board=BOARD_REF, note="B は ruler.partials と同じ当てはめ(左右のパワーの平均)"))


# ----------------------------------------------------------------------------
# 5. 高い倍音の T60(params の t60_high5)
# ----------------------------------------------------------------------------
TH_NOTES = (45, 57, 60, 69, 72)      # A2 A3 C4 A4 C5
TH_PARTIALS = tuple(range(8, 13))
TH_SCALES = (1.0, 2.0, 3.0, 4.0)


def t60_high(x2, midi, mono=False):
    """第 8〜12 倍音の T60(0.2〜3 s、partial_lab と同じ決まり: 20 点以上)の中央値と、測れた倍音の数"""
    bt = band_tracks(x2, midi, TH_PARTIALS, mono=mono)
    vals = []
    for n, (db, fl) in bt["tracks"].items():
        v = slope_t60(bt["t"], db, partial_lab.T_FIT[0], partial_lab.T_FIT[1], fl, min_pts=20)
        if v is not None:
            vals.append(v)
    return (float(np.median(vals)) if vals else None), len(vals)


def measure_t60_high():
    rows = []
    for src in SOURCES:
        for m, dyn, path in rec_items(src, TH_NOTES, dyns=("mf",)):
            x2 = load_rec(path)
            t, n = t60_high(x2, m)
            tm, _ = t60_high(x2, m, mono=True)
            rows.append(dict(src=src, midi=m, note=name(m), dyn=dyn, t60=_r(t, 2), n=n, t60_mono=_r(tm, 2)))
            print(f"  t60_high {src} {name(m)}: {t} s(倍音 {n}、モノ {tm})", flush=True)
    sweep = {}
    for m in TH_NOTES:
        pts = []
        for s in TH_SCALES:
            t, n = t60_high(render(m, VELS["mf"], hold=HOLD_T60, params={"t60_high5": s}), m)
            pts.append(dict(scale=s, t60=_r(t, 2), n=n))
            print(f"  t60_high phys {name(m)} ×{s}: {t} s", flush=True)
        sweep[name(m)] = pts
    summ = {}
    for m in TH_NOTES:
        rs = [r for r in rows if r["midi"] == m]
        pts = [p for p in sweep[name(m)] if p["t60"]]
        xs = np.array([p["scale"] for p in pts])
        ys = np.array([p["t60"] for p in pts])
        need = {}
        for k, v in summarize(rs, "t60").items():
            if v is None or len(pts) < 2:
                need[k] = None
                continue
            o = np.argsort(ys)
            if v < ys.min():
                need[k] = f"< {xs[o][0]:g}"
            elif v > ys.max():
                need[k] = f"> {xs[o][-1]:g}"
            else:
                need[k] = _r(float(np.exp(np.interp(math.log(v), np.log(ys[o]), np.log(xs[o])))), 2)
        summ[name(m)] = dict(note=name(m), rec={k: _r(v, 2) for k, v in summarize(rs, "t60").items()},
                             rec_mono={k: _r(v, 2) for k, v in summarize(rs, "t60_mono").items()},
                             phys_now=next((p["t60"] for p in pts if p["scale"] == 2.0), None), need=need)
    # 全体の 1 つの値: 鍵ごとの要る倍率(数のもの)の中央値
    overall = {}
    for k in ("iowa", "salamander", "both"):
        q = [summ[name(m)]["need"][k] for m in TH_NOTES if isinstance(summ[name(m)]["need"][k], float)]
        overall[k] = _r(float(np.median(q)), 2) if q else None
    return dict(rows=rows, sweep=sweep, by_note=summ, overall=overall, now=2.0,
                method=dict(board=BOARD_REF, partials=list(TH_PARTIALS), t_fit=partial_lab.T_FIT))


# ----------------------------------------------------------------------------
# 6. 縦振動の重みの音域の弱め方(strings.LONG_FADE_PHYS2・PHYS3)
# ----------------------------------------------------------------------------
LF_NOTES = tuple(range(33, 73))       # A1〜C5(Iowa の mf は半音ずつ)
LF_BAND = (2000.0, 6000.0)
LF_WIN = (0.05, 0.5)
LF_DUR = 1.5
LF_GRID = (0.0, 0.01, 0.02, 0.035, 0.05, 0.07, 0.1, 0.15, 0.22, 0.3, 0.45, 0.65, 1.0, 1.5, 2.2)
LF_FINE = tuple(np.round(np.arange(0.0, 3.0001, 0.002), 3))   # 要る重みを探す細かい格子(0〜3)


def lf_ratio(x2, midi, mono=False):
    """「倍音の外 ÷ 全体」[dB](2〜6 kHz、0.05〜0.5 s。hybrid_lab.resid_ratio と同じ)。左右のエネルギーを足して割る"""
    x2 = _dup(x2) if mono else x2
    i0 = onset_st(x2)
    xa = align_st(x2, i0, LF_DUR)
    sos = butter(4, LF_BAND, "bandpass", fs=FS, output="sos")
    er = et = 0.0
    for c in ((0,) if mono else (0, 1)):
        d = hybrid_lab.decompose(xa[:, c], midi)
        er += _energy(sosfiltfilt(sos, d["resid"]), *LF_WIN)
        et += _energy(sosfiltfilt(sos, d["harm"] + d["resid"]), *LF_WIN)
    return 10 * math.log10(er / et)


def fade_w(f0, fade):
    import strings
    return strings.long_fade_weight(f0, fade)


def measure_long_fade():
    import strings
    rows = []
    for src in SOURCES:
        for m, dyn, path in rec_items(src, LF_NOTES, dyns=("mf",)):
            x2 = load_rec(path)
            rows.append(dict(src=src, midi=m, note=name(m), dyn=dyn, r_db=_r(lf_ratio(x2, m), 2),
                             r_db_mono=_r(lf_ratio(x2, m, mono=True), 2)))
            print(f"  long_fade {src} {name(m)}: {rows[-1]['r_db']} dB(モノ {rows[-1]['r_db_mono']})", flush=True)
    phys, phys_mono, fine, fine_m = {}, {}, {}, {}
    for m in LF_NOTES:
        y0 = render(m, VELS["mf"], hold=2.0, sets=["tone.nonlinear=both", "tone.long=0"])
        y1 = render(m, VELS["mf"], hold=2.0, sets=["tone.nonlinear=both"])
        n = min(len(y0), len(y1))
        # 打鍵の時刻は重み 0 の音でそろえる(縦の音で onset がずれないように)
        i0 = onset_st(y0)
        a0, a1 = align_st(y0[:n], i0, LF_DUR), align_st(y1[:n], i0, LF_DUR)
        q, qm = lf_quad(a0, a1, m), lf_quad(_dup(a0), _dup(a1), m, chans=(0,))
        phys[m], phys_mono[m] = [lf_ratio_g(q, g) for g in LF_GRID], [lf_ratio_g(qm, g) for g in LF_GRID]
        fine[m], fine_m[m] = [lf_ratio_g(q, g) for g in LF_FINE], [lf_ratio_g(qm, g) for g in LF_FINE]
        print(f"  long_fade phys {name(m)}: g=0 {phys[m][0]:+.1f}、g=1 {phys[m][LF_GRID.index(1.0)]:+.1f} dB", flush=True)
    # 確かめ: 線形の組み立てと、実際にその重みで書き出した音が同じか(A2 と C4、g = 0.3)
    check = {}
    for m in (45, 60):
        y = render(m, VELS["mf"], hold=2.0, sets=["tone.nonlinear=both", "tone.long=0.3"])
        y0 = render(m, VELS["mf"], hold=2.0, sets=["tone.nonlinear=both", "tone.long=0"])
        y1 = render(m, VELS["mf"], hold=2.0, sets=["tone.nonlinear=both"])
        n = min(len(y), len(y0), len(y1))
        err = float(np.max(np.abs(y[:n] - (0.7 * y0[:n] + 0.3 * y1[:n])))) / (float(np.max(np.abs(y[:n]))) + 1e-30)
        check[name(m)] = _r(err, 6)
    fgrid = np.array(LF_FINE)

    def solve(curve, target):
        c = np.array(curve)
        if target <= c[0]:
            return 0.0, "重み 0 でも録音より多い"
        if target >= c.max():
            return float(fgrid[int(np.argmax(c))]), f"> {fgrid[int(np.argmax(c))]:g}(この範囲で届かない)"
        # 最初に target を超えるところ(細かい格子の直線補間)
        i = int(np.argmax(c >= target))
        g = float(fgrid[i - 1] + (target - c[i - 1]) / (c[i] - c[i - 1]) * (fgrid[i] - fgrid[i - 1]))
        return g, None

    for r in rows:
        g, note = solve(fine[r["midi"]], r["r_db"])
        r["w_need"] = _r(g, 3)
        r["w_note"] = note
        # モノ(左右を足した 1 本)どうしでくらべた値。hybrid_lab の元の測り方はモノ
        gm, note_m = solve(fine_m[r["midi"]], r["r_db_mono"])
        r["w_need_mono"] = _r(gm, 3)
        r["w_note_mono"] = note_m
    summ = {}
    for m in LF_NOTES:
        f0 = hz(m)
        rs = [r for r in rows if r["midi"] == m]
        w3, w2 = fade_w(f0, strings.LONG_FADE_PHYS3), fade_w(f0, strings.LONG_FADE_PHYS2)
        c = np.array(phys[m])
        r_now = float(np.interp(w3, fgrid, np.array(fine[m])))
        for r in rs:
            # 今の重みの physpiano − 録音 [dB](+ なら physpiano のほうが倍音の外が多い)
            r["diff_now_db"] = _r(r_now - r["r_db"], 1)
        need = {k: _r(v, 3) for k, v in summarize(rs, "w_need").items()}
        need_m = {k: _r(v, 3) for k, v in summarize(rs, "w_need_mono").items()}
        summ[name(m)] = dict(note=name(m), f0=_r(f0, 1), w_phys3=_r(w3, 3), w_phys2=_r(w2, 3), need=need,
                             need_mono=need_m,
                             r_rec={k: _r(v, 1) for k, v in summarize(rs, "r_db").items()},
                             r_phys_now=_r(r_now, 1), r_phys_w0=_r(float(c[0]), 1),
                             r_phys_w1=_r(float(c[list(LF_GRID).index(1.0)]), 1),
                             diff_now_db={k: _r(v, 1) for k, v in summarize(rs, "diff_now_db").items()})
    # 点の列の点と点の間ごと(下の点を含み、上の点を含まない。最後は 440 Hz から C5 まで)
    regions = {}
    knots = [f for f, _ in strings.LONG_FADE_PHYS3] + [600.0]
    for a, b in zip(knots[:-1], knots[1:]):
        near = [m for m in LF_NOTES if a * 2 ** (-1 / 24) <= hz(m) < b * 2 ** (-1 / 24)]
        if not near:
            continue
        rs = [r for r in rows if r["midi"] in near]
        regions[f"{a:g}-{b:g}"] = dict(notes=[name(m) for m in near],
                                       w_now=[_r(fade_w(hz(m), strings.LONG_FADE_PHYS3), 3) for m in near],
                                       need={k: _r(v, 3) for k, v in summarize(rs, "w_need").items()},
                                       need_mono={k: _r(v, 3) for k, v in summarize(rs, "w_need_mono").items()},
                                       diff_now_db={k: _r(v, 1) for k, v in summarize(rs, "diff_now_db").items()})
    # 点の列の点ごと(その周波数に近い鍵: ±1 半音)
    points = {}
    for f, w in strings.LONG_FADE_PHYS3:
        mm = 69 + 12 * math.log2(f / 440.0)
        near = [m for m in LF_NOTES if abs(m - mm) <= 1.0]
        rs = [r for r in rows if r["midi"] in near]
        points[f"{f:g}"] = dict(now_phys3=w, now_phys2=_r(fade_w(f, strings.LONG_FADE_PHYS2), 3),
                                notes=[name(m) for m in near],
                                need={k: _r(v, 3) for k, v in summarize(rs, "w_need").items()},
                                need_mono={k: _r(v, 3) for k, v in summarize(rs, "w_need_mono").items()})
    return dict(rows=rows, phys_curve={name(m): [_r(v, 2) for v in phys[m]] for m in LF_NOTES},
                phys_curve_mono={name(m): [_r(v, 2) for v in phys_mono[m]] for m in LF_NOTES}, grid=list(LF_GRID),
                by_note=summ, points=points, regions=regions, linear_check=check,
                method=dict(board=BOARD_REF, band=LF_BAND, win=LF_WIN, nonlinear="both(音域の弱め方なし)+ tone.long = g",
                            phys="倍音の中心と幅は重み 0 の音で決め、どの重みでも同じ中心で取り出す(lf_quad)"))


def harm_fixed(x, centers, sigma, fs=FS):
    """hybrid_lab.decompose と同じ取り出し方(ガウス窓)で、中心と幅を与えて倍音の和を出す(x について線形)"""
    L = 1 << int(math.ceil(math.log2(len(x) + fs)))
    X = np.fft.fft(x, L)
    t = np.arange(len(x)) / fs
    harm = np.zeros(len(x))
    w = int(math.ceil(6 * sigma * L / fs))
    for fn in centers:
        k0 = int(round(fn * L / fs))
        idx = np.arange(k0 - w, k0 + w + 1)
        A = np.zeros(L, complex)
        A[(idx - k0) % L] = X[idx % L] * np.exp(-0.5 * ((idx * fs / L - fn) / sigma) ** 2)
        a = np.fft.ifft(A)[: len(x)] * np.exp(2j * np.pi * (k0 * fs / L - fn) * t)
        harm += 2 * np.real(a * np.exp(2j * np.pi * fn * t))
    return harm


def lf_quad(a0, a1, midi, chans=(0, 1)):
    """重み g の音 a0 + g (a1 − a0) の「倍音の外」と「全体」のエネルギーを、g の 2 次式の係数で返す。
    倍音の中心と幅は重み 0 の音(横の振動だけ)で決めて、どの g でも同じにする。縦の力は出力に足すだけなので、横の倍音の
    位置は g で変わらない。g ごとに decompose で当てはめ直すと、縦の山を倍音と取りちがえたり、B の当てはめが外れたりして、
    比が g で飛ぶ(A1 で g = 0.035 だけ −1.9 dB など)"""
    sos = butter(4, LF_BAND, "bandpass", fs=FS, output="sos")
    i0, i1 = int((PRE + LF_WIN[0]) * FS), int((PRE + LF_WIN[1]) * FS)
    co = np.zeros((2, 3))
    for c in chans:
        d0 = hybrid_lab.decompose(a0[:, c], midi)
        cen = [d0["parts"][k][0] for k in sorted(d0["parts"])]
        h1 = harm_fixed(a1[:, c], cen, d0["sigma"])
        R0, R1 = sosfiltfilt(sos, a0[:, c] - d0["harm"]), sosfiltfilt(sos, a1[:, c] - h1)
        X0, X1 = sosfiltfilt(sos, a0[:, c]), sosfiltfilt(sos, a1[:, c])
        for j, (u0, u1) in enumerate(((R0, R1), (X0, X1))):
            u, du = u0[i0:i1], (u1 - u0)[i0:i1]
            co[j] += (float(np.sum(u * u)), 2 * float(np.sum(u * du)), float(np.sum(du * du)))
    return co


def lf_ratio_g(co, g):
    er = co[0, 0] + co[0, 1] * g + co[0, 2] * g * g
    et = co[1, 0] + co[1, 1] * g + co[1, 2] * g * g
    return 10 * math.log10(max(er, 1e-30) / max(et, 1e-30))


# ----------------------------------------------------------------------------
# 7. 1 音ずつの補正の上側(body.V6_FIX の 8 kHz より上)
# ----------------------------------------------------------------------------
NF_LOW_KEY = 76        # E5(1 音ずつの補正の重みが 1 になる鍵)
NF_TAGS = ("v4", "v4o", "v10o")   # board_fix_lab の measure の結果(v4o・v10o は打鍵の時刻を直したあと)
NF_FREQS = (2400.0, 3000.0, 3800.0, 4600.0, 5500.0, 7000.0, 8700.0, 10000.0, 12000.0, 16000.0)


def _curve_at(fc, c, f):
    ok = np.isfinite(c)
    return float(np.interp(math.log(f), np.log(fc[ok]), c[ok])) if ok.any() else None


def measure_note_fix():
    import body
    out = {}
    fc = board_fix_lab.bins()
    data = {}
    # v4・v10 は打鍵の時刻を直す前(board_fix_lab の 2026-12-08 の直し)、v4o・v10o は直したあと
    for tag in NF_TAGS:
        p = ruler.DATA / f"board_fix_{tag}.json"
        if not p.exists():
            continue
        rows, _ = board_fix_lab.load_rows(tag, SOURCES)
        data[tag] = rows
    res = {}
    for tag, rows in data.items():
        by = {"iowa": [r for r in rows if r["src"] == "iowa"], "salamander": [r for r in rows if r["src"] == "salamander"],
              "both": rows}
        for lo_key, lab in ((NF_LOW_KEY, "E5+"), (69, "A4+"), (0, "all")):
            for k, rs in by.items():
                pts = board_fix_lab.points(rs, notes=(lo_key, 127))
                f_, c, cnt, iqr, _ = board_fix_lab.fit(pts)
                sm = board_fix_lab.smooth(f_, c)
                raw_ok = np.isfinite(c)
                hi_meas = float(f_[raw_ok].max()) if raw_ok.any() else None
                # 区間ごとの、雑音の床より上の倍音がある音の数(8 kHz より上)
                res[(tag, lab, k)] = dict(
                    at={f"{f:g}": _r(_curve_at(f_, sm, f), 1) for f in NF_FREQS},
                    raw_at={f"{f:g}": _r(_curve_at(f_, np.where(raw_ok, c, np.nan), f), 1) if hi_meas and f <= hi_meas else None
                            for f in NF_FREQS},
                    highest_measured_hz=_r(hi_meas, 0),
                    count_above_8k={f"{f:.0f}": int(n) for f, n in zip(f_, cnt) if f >= 7900 and n > 0},
                    curve=[[_r(f, 0), _r(v, 2)] for f, v in zip(f_, sm)],
                    points=list(board_fix_lab.simplify(f_, sm)))
    out["fits"] = {f"{t}|{l}|{k}": v for (t, l, k), v in res.items()}
    # 打鍵の時刻を直した board_fix_v4o で、全体の補正の候補(V10_FIX など)を作り直すと、どれだけ動くか
    if "v4" in data and "v4o" in data:
        fa, _, Ca, _ = board_fix_lab.curves("v4")
        fb, _, Cb, _ = board_fix_lab.curves("v4o")
        sel = (fa >= 30.0) & (fa <= 16000.0)
        cand = {}
        for nm, (desc, make) in board_fix_lab.CANDIDATES.items():
            a, b = make(Ca, fa), make(Cb, fb)
            d = (b - a)[sel]
            k = int(np.argmax(np.abs(d)))
            cand[nm] = dict(max_abs_db=_r(float(np.abs(d).max()), 1), at_hz=_r(float(fa[sel][k]), 0),
                            median_abs_db=_r(float(np.median(np.abs(d))), 2),
                            points_new=list(board_fix_lab.simplify(fb, b)))
        out["v10_refit_onset"] = cand
    out["V6_FIX_at"] = {f"{f:g}": _r(body._fix_db(body.V6_FIX, np.array([f]))[0], 1) for f in NF_FREQS}
    out["V10_FIX_at"] = {f"{f:g}": _r(body._fix_db(body.V10_FIX, np.array([f]))[0], 1) for f in NF_FREQS}
    out["fc"] = [float(f) for f in fc]
    return out


# ----------------------------------------------------------------------------
# まとめ
# ----------------------------------------------------------------------------
ITEMS = {"action": measure_action, "treble_lp": measure_treble_lp, "prompt": measure_prompt, "inharm": measure_inharm,
         "t60_high": measure_t60_high, "long_fade": measure_long_fade, "note_fix": measure_note_fix}


def _json_default(o):
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o))


def run(items):
    for it in items:
        t = time.time()
        print(f"== {it}", flush=True)
        res = ITEMS[it]()
        res["seconds"] = round(time.time() - t, 1)
        # 書く直前に読み直す(ほかの項目を別に動かしていても消さないように)
        data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
        data["meta"] = dict(board=BOARD_REF, sources=list(SOURCES), vels=VELS, fs=FS,
                            note="Ravel を読まずに、Iowa と Salamander だけで測った値(ravel_free_lab.py)。既定の値は変えていない")
        data[it] = res
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=_json_default), encoding="utf-8")
        print(f"== {it} おわり({time.time() - t:.0f} s)→ {OUT}", flush=True)


def report():
    """json の要点を表で出す(docs/ravel_free_audit.md を書くときのもと)"""
    d = json.loads(OUT.read_text(encoding="utf-8"))
    J = lambda v: json.dumps(v, ensure_ascii=False)  # noqa: E731
    for it in ITEMS:
        if it not in d:
            continue
        print(f"\n## {it}")
        x = d[it]
        if "by_note" in x:
            for k, v in x["by_note"].items():
                print(f"{k}: {J(v)}")
        for k in ("gain_same_shape", "speed_exp_need", "overall", "fit", "points", "regions", "linear_check"):
            if k in x:
                print(f"{k}: {J(x[k])}")
        if it == "note_fix":
            print("V6_FIX:", J(x["V6_FIX_at"]))
            print("V10_FIX:", J(x["V10_FIX_at"]))
            for k, v in x["fits"].items():
                print(k, J(v["at"]), "測れた上限", v["highest_measured_hz"], "8k より上の音の数", J(v["count_above_8k"]))


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("items", nargs="+", help=f"all・report か、項目({' '.join(ITEMS)})")
    a = ap.parse_args(argv)
    if a.items == ["report"]:
        report()
        return
    items = list(ITEMS) if a.items == ["all"] else a.items
    bad = [i for i in items if i not in ITEMS]
    if bad:
        sys.exit(f"知らない項目: {bad}")
    run(items)


if __name__ == "__main__":
    main()
