"""打鍵・離鍵の音の部品(担当: 響板)。版の中身(spec。body.V4_ACTION など)から、音・駒の力の列を作る。

どれも版を引数に取らない関数で、spec・f0・速さ・fs が同じなら、いつも同じ列を返す(乱数の種は f0 と速さで決まる)。
響板の版から spec を選ぶこと・キャッシュ・足す位置は body.py が受け持つ(body.action_noise など、同じ名前の薄い関数と
add_note_parts)。実行中に変えて試す値(ACTION_PRE_RANGE・BOARD_SPECS など)も body に置く(ここに置くと
`body.X = ...` が効かず、params.defaults_sig にも入らない)。

  ここの関数      body の関数      版の中身のキー   返すもの                              乱数の種
  noise           action_noise     "action"         (pre, ステレオの音 (n, 2))            [f0·100, 速さ·1000]
  noise_force     action_force     "action_board"   (pre, 駒の力の列)                     [f0·100, 速さ·1000, 1]
  key_force       key_force        "key"            (pre, 駒の力の列)                     [f0·100, 速さ·1000, 2]
  release_force   release_force    "release"        駒の力の列(先頭 = 鍵を離した瞬間)    [f0·100, 3]

pre は打鍵より前から鳴るサンプル数(列は打鍵の pre サンプル前から始まる)。

部品を足すとき: ここに関数を書き、body に薄い関数(版 → spec・キャッシュ)を書いて、body の add_note_parts・note_pre・
max_pre_s に足す。乱数の種の最後の数は、ほかの部品と重ならないものにする(今は なし・1・2・3)。
"""
from __future__ import annotations

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt


def curve(pts, f0):
    """折れ線 [(f0 [Hz], 値)] の、f0 での値(log f0 で直線補間。端の外は端の値)。"""
    return float(np.interp(np.log(f0), np.log([f for f, _ in pts]), [a for _, a in pts]))


def noise(f0, speed, fs, ac, pre_range):
    """アクションのノイズ(spec は V4_ACTION の形)→ (pre, ステレオの音 (n, 2))。響板を通さない。
    pre は ac["pre_s"] を速さで伸ばし、pre_range [s] の中に収めたもの。その音域で量(ac["level"])が 0 以下のときは
    呼ばない(body.action_noise が先に見る)。"""
    lv = curve(ac["level"], f0)
    rng = np.random.default_rng([int(round(f0 * 100)), int(round(speed * 1000))])
    pre = int(np.clip(ac["pre_s"] * (2.26 / speed) ** ac["pre_exp"], *pre_range) * fs)
    nb = int(ac["burst_s"] * 6 * fs)
    tb = np.arange(nb) / fs
    env = (1 - np.exp(-tb / 0.0005)) * np.exp(-tb / ac["burst_s"])
    fc = min(curve(ac["corner"], f0), 0.4 * fs)
    t_lo, t_hi = ac["t60"]
    n_ir = int(t_lo * 1.2 * fs)
    t = np.arange(n_ir) / fs
    lp = butter(int(ac.get("lp_order", 2)), fc, "lowpass", fs=fs, output="sos")
    hp = butter(2, 60.0, "highpass", fs=fs, output="sos")
    split = butter(2, 0.5 * fc, "lowpass", fs=fs, output="sos")
    chans = []
    for _ in range(2):   # 左右で別々の雑音(左右の相関を小さく)
        e = np.zeros(pre + nb)
        e[:nb] += ac["pre_gain"] * rng.standard_normal(nb) * env
        e[pre:pre + nb] += rng.standard_normal(nb) * env
        w = rng.standard_normal(n_ir)
        low = sosfilt(split, w)
        ir = low * np.exp(-t * 6.91 / t_lo) + (w - low) * np.exp(-t * 6.91 / t_hi)
        ir = sosfilt(hp, sosfilt(lp, ir))
        ir /= np.sqrt(np.sum(ir ** 2))
        chans.append(fftconvolve(e, ir))
    y = np.stack(chans, axis=1) * (ac["gain"] * lv * (speed / 2.26) ** ac["speed_exp"])
    return pre, y


def noise_force(f0, speed, fs, ac, pre_range):
    """アクションのノイズのうち響板を通す分(spec は V4_ACTION_BOARD の形)→ (pre, 駒の力の列)。
    pre と量の扱いは noise と同じ。"""
    lv = curve(ac["level"], f0)
    rng = np.random.default_rng([int(round(f0 * 100)), int(round(speed * 1000)), 1])
    pre = int(np.clip(ac["pre_s"] * (2.26 / speed) ** ac["pre_exp"], *pre_range) * fs)
    nb = int(ac["burst_s"] * 6 * fs)
    tb = np.arange(nb) / fs
    env = (1 - np.exp(-tb / 0.0005)) * np.exp(-tb / ac["burst_s"])
    e = np.zeros(pre + nb)
    e[:nb] += ac["pre_gain"] * rng.standard_normal(nb) * env
    e[pre:pre + nb] += rng.standard_normal(nb) * env
    n = int(max(b[3] for b in ac["bands"]) * 1.2 * fs)
    t = np.arange(n) / fs
    w = rng.standard_normal(n)
    ir = np.zeros(n)
    for lo, hi, db, t60 in ac["bands"]:
        ir += 10 ** (db / 20) * sosfilt(butter(2, [lo, min(hi, 0.45 * fs)], "bandpass", fs=fs, output="sos"), w) \
            * np.exp(-t * 6.91 / t60)
    if ac.get("lp"):
        fc, order = ac["lp"]
        ir = sosfilt(butter(order, min(fc, 0.45 * fs), "lowpass", fs=fs, output="sos"), ir)
    ir /= np.sqrt(np.sum(ir ** 2))
    y = fftconvolve(e, ir) * (ac["gain"] * lv * (speed / 2.26) ** ac["speed_exp"])
    return pre, y


def _events_force(events, fs, thud_s, tick):
    """[(時刻 [s], 振幅)] の事象(「ゴトッ」+「コツ」)を並べた力の列(時刻 0 = 列の先頭)。"""
    L = max(3, int(thud_s * fs))
    Lt = max(3, int(tick[0] * fs))
    thud = np.hanning(L)
    tk = tick[1] * np.hanning(Lt)
    end = max(t for t, _ in events)
    out = np.zeros(int(end * fs) + L + 2)
    for t, a in events:
        i = int(round(t * fs))
        out[i:i + L] += a * thud
        out[i:i + Lt] += a * tk
    return out


def key_force(f0, speed, fs, k):
    """鍵の底の音(spec は V4_KEY の形。先触れの「カチッ」・主な「ゴトッ」・跳ね返り)→ (pre, 駒の力の列)。
    いちばん早い事象が列の先頭で、pre はそれが弦の打鍵より何サンプル前か(body.max_pre_s はこの上限を spec から出す)。"""
    rng = np.random.default_rng([int(round(f0 * 100)), int(round(speed * 1000)), 2])
    sp, of = zip(*k["offset"])
    t_main = float(np.interp(speed, sp, of))
    jt, ja = k["jitter"]
    ev = [(k["click"][0], k["click"][1]), (0.0, 1.0)]
    t = 0.0
    for gap, db in k["bounces"]:
        t += max(0.005, gap + rng.normal(0.0, jt))
        ev.append((t, 10 ** ((db + rng.normal(0.0, ja)) / 20)))
    t0 = min(et for et, _ in ev) + t_main            # いちばん早い事象の、弦の打鍵に対する時刻(負 = 前)
    ev = [(et + t_main - t0, a) for et, a in ev]
    y = _events_force(ev, fs, k["thud_s"], k["tick"]) * k["amp"] * (speed / 2.26) ** k["speed_exp"]
    pre = int(round(-t0 * fs))
    return pre, y


def release_force(f0, fs, r):
    """離鍵の音(spec は V4_RELEASE の形)→ 駒の力の列(列の先頭 = 鍵を離した瞬間)。"""
    rng = np.random.default_rng([int(round(f0 * 100)), 3])
    jt, ja = r["jitter"]
    ev, t = [], 0.0
    for gap, db in r["events"]:
        t += max(0.0, gap + (rng.normal(0.0, jt) if gap > 0 else 0.0))
        ev.append((t, 10 ** ((db + rng.normal(0.0, ja)) / 20)))
    return _events_force(ev, fs, r["thud_s"], r["tick"]) * r["amp"]
