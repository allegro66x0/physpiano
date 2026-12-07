"""今の既定の音のゴールデン(安全網)。

エンジンの書き出し(engine.render.render_offline。製品で鳴る経路)で、既定の音を決まった曲で鳴らし、
音の形を表す数(音量の時間変化・帯域ごとのエネルギー・左右の相関・ピーク)を golden/default_sound.json と比べる。
- 曲: A0・G2・C4・A4・C6・C8 を pp(30)と ff(110)で 1 秒ずつ、サステインペダルを踏んだ和音、仕込み(ゴム)の 1 音
- サンプルをそのまま比べないのは、OS・numba のキャッシュの有無で float32 の最後の桁が変わるため(1e-10 ほど)。
  比べる数には幅を持たせ(音量 0.1 dB・帯域 0.2 dB・相関 0.01)、意味のある違いだけ拾う
- 既定の音を**わざと**変えたとき(版を上げる・響板の曲線を作り直すなど)は、聴いて確かめてから
  `python tests_golden.py --update` で書き直し、コミットに「ゴールデンを更新」と理由を書く
- refs/ などの大きなデータは読まない(CI で回る)

使い方: python tests_golden.py [--update]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

GOLDEN = HERE / "golden" / "default_sound.json"
FS = 44100
BPM = 120.0                       # 1 拍 = 0.5 秒
SINGLE = [(k, v) for k in (21, 43, 60, 69, 84, 108) for v in (30, 110)]   # A0・G2・C4・A4・C6・C8 × pp・ff
STEP = 8.0                        # 1 音ごとの間 [拍](4 秒。離鍵・部屋の響きが十分小さくなる)
CHORD_BEAT = len(SINGLE) * STEP   # 和音(ペダルあり)の始まり [拍]
PREP_BEAT = CHORD_BEAT + 16.0     # 仕込みの 1 音
END_BEAT = PREP_BEAT + 8.0

# 比べるときの幅
TOL_ENV_DB = 0.1      # 50 ms ごとの音量(基準が −60 dB より大きいところだけ)
TOL_BAND_DB = 0.2     # 1/3 オクターブごとのエネルギー(その区間のいちばん大きい帯域から 60 dB 以内だけ)
TOL_CORR = 0.01       # 左右の相関
TOL_PEAK_DB = 0.05


def project() -> dict:
    notes = [{"id": f"s{i}", "beat": i * STEP, "len": 2.0, "key": k, "cents": 0.0, "vel": v}
             for i, (k, v) in enumerate(SINGLE)]
    notes += [{"id": f"c{k}", "beat": CHORD_BEAT, "len": 1.0, "key": k, "cents": 0.0, "vel": 80} for k in (48, 52, 55, 60)]
    notes.append({"id": "p", "beat": PREP_BEAT, "len": 2.0, "key": 62, "cents": 0.0, "vel": 90})
    return {
        "format": "physpiano/1", "id": "00000000-0000-4000-8000-00000000901d", "engine_version": None,
        "tempo": [{"beat": 0, "bpm": BPM}], "meter": [{"bar": 1, "num": 4, "den": 4}], "tuning": None,
        "instrument": {"voicing": [[21, 0.0], [108, 0.0]], "warmth_db": 3.0, "resonance": 1.0,
                       "room": {"wet": 0.3, "room_size": 1.0, "lid": 1.0, "width": 1.0, "brightness": 0.0},
                       "gain_db": 0.0},
        "preparations": {"toml": 'prep = [\n  { keys = "D4", object = "rubber" },\n]\n'},
        "notes": notes,
        # 和音の少し前から踏み、和音を離したあとも 3.5 秒踏んだまま
        "pedals": {"sustain": [[CHORD_BEAT - 0.5, 1.0], [CHORD_BEAT + 8.0, 0.0]], "soft": [], "sostenuto": []},
    }


def segments() -> list[tuple[str, float, float]]:
    """(名前, 始まり [秒], 終わり [秒])"""
    s = 60.0 / BPM
    names = {21: "A0", 43: "G2", 60: "C4", 69: "A4", 84: "C6", 108: "C8"}
    out = [(f"{names[k]}_{'pp' if v < 64 else 'ff'}", i * STEP * s, (i + 1) * STEP * s) for i, (k, v) in enumerate(SINGLE)]
    out.append(("chord_pedal", CHORD_BEAT * s, PREP_BEAT * s))
    out.append(("prep_rubber_D4", PREP_BEAT * s, END_BEAT * s))
    return out


def render() -> np.ndarray:
    from engine.project import compile_project
    from engine.render import render_offline
    cp = compile_project(project(), FS)
    if cp.silent:
        raise SystemExit(f"鳴らない音符がある: {cp.silent}")
    y, _ = render_offline(cp, FS)
    return np.asarray(y, dtype=np.float64)


def _db(x):
    return np.round(10.0 * np.log10(np.maximum(x, 1e-12)), 3)


def _bands(mono: np.ndarray) -> list[float]:
    """1/3 オクターブ(31.5 Hz〜16 kHz)ごとのエネルギー [dB]"""
    n = len(mono)
    spec = np.abs(np.fft.rfft(mono * np.hanning(n))) ** 2
    f = np.fft.rfftfreq(n, 1.0 / FS)
    centers = 1000.0 * 2.0 ** (np.arange(-15, 13) / 3.0)
    out = []
    for c in centers:
        m = (f >= c * 2 ** (-1 / 6)) & (f < c * 2 ** (1 / 6))
        out.append(float(_db(spec[m].sum() / n)))
    return out


def features(y: np.ndarray, t0: float, t1: float) -> dict:
    seg = y[int(round(t0 * FS)):int(round(t1 * FS))]
    if len(seg) == 0:
        raise SystemExit(f"区間が空({t0}〜{t1} 秒。書き出しが短い)")
    ms = (seg ** 2).mean(axis=1)
    hop = int(0.05 * FS)
    nfr = len(ms) // hop
    env = _db(ms[:nfr * hop].reshape(nfr, hop).mean(axis=1))
    mono = seg.mean(axis=1)
    a = seg[:FS, 0] - seg[:FS, 0].mean()
    b = seg[:FS, 1] - seg[:FS, 1].mean()
    corr = float(np.dot(a, b) / max(np.sqrt(np.dot(a, a) * np.dot(b, b)), 1e-30))
    return {
        "env_db": [float(v) for v in env],
        "bands_attack_db": _bands(mono[: FS // 2]),          # 打鍵から 0.5 秒
        "bands_body_db": _bands(mono[FS // 2: 2 * FS]),      # 0.5〜2 秒
        "corr_lr": round(corr, 4),
        "peak_db": float(_db(np.max(np.abs(seg)) ** 2)),
    }


def measure() -> dict:
    import body
    import params
    import strings
    y = render()
    return {
        "about": "今の既定の音のゴールデン。tests_golden.py が作る。わざと音を変えたら --update で書き直す",
        "defaults": {"tone_version": params.TONE_VERSION, "board": body.BOARD, "nonlinear": str(strings.NONLINEAR), "fs": FS},
        "length_s": round(len(y) / FS, 3),
        "segments": {name: features(y, t0, t1) for name, t0, t1 in segments()},
    }


def compare(ref: dict, now: dict) -> list[str]:
    bad = []
    if ref["defaults"] != now["defaults"]:
        bad.append(f"既定の設定が違う: ゴールデン {ref['defaults']}、今 {now['defaults']}")
    if abs(ref["length_s"] - now["length_s"]) > 0.01:
        bad.append(f"書き出しの長さが違う: {ref['length_s']} → {now['length_s']} 秒")
    for name, r in ref["segments"].items():
        n = now["segments"].get(name)
        if n is None:
            bad.append(f"{name}: 区間がない")
            continue
        re_, ne = np.array(r["env_db"]), np.array(n["env_db"])
        if len(re_) != len(ne):
            bad.append(f"{name}: 音量の列の長さが違う")
        else:
            m = re_ > -60.0
            d = np.abs(re_ - ne)[m]
            if d.size and d.max() > TOL_ENV_DB:
                i = int(np.argmax(np.where(m, np.abs(re_ - ne), 0)))
                bad.append(f"{name}: 音量が {i * 50} ms で {ne[i] - re_[i]:+.2f} dB 違う(最大)")
        for key in ("bands_attack_db", "bands_body_db"):
            rb, nb = np.array(r[key]), np.array(n[key])
            m = rb > rb.max() - 60.0
            d = np.abs(rb - nb)[m]
            if d.size and d.max() > TOL_BAND_DB:
                i = int(np.argmax(np.where(m, np.abs(rb - nb), 0)))
                hz = 1000.0 * 2.0 ** ((i - 15) / 3.0)
                bad.append(f"{name}: {key} の {hz:.0f} Hz 帯が {nb[i] - rb[i]:+.2f} dB 違う(最大)")
        if abs(r["corr_lr"] - n["corr_lr"]) > TOL_CORR:
            bad.append(f"{name}: 左右の相関 {r['corr_lr']} → {n['corr_lr']}")
        if abs(r["peak_db"] - n["peak_db"]) > TOL_PEAK_DB:
            bad.append(f"{name}: ピーク {r['peak_db']} → {n['peak_db']} dB")
    return bad


def main():
    import time
    t = time.time()
    now = measure()
    if "--update" in sys.argv:
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(now, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"書いた: {GOLDEN}({time.time() - t:.1f} s)")
        return
    if not GOLDEN.exists():
        raise SystemExit(f"{GOLDEN} がない。python tests_golden.py --update で作る")
    bad = compare(json.loads(GOLDEN.read_text(encoding="utf-8")), now)
    if bad:
        print("既定の音がゴールデンと違う(わざと変えたなら、聴いて確かめてから --update で書き直す):")
        for b in bad:
            print("  " + b)
        sys.exit(1)
    print(f"ok  既定の音がゴールデンと同じ({len(now['segments'])} 区間、{time.time() - t:.1f} s)")


if __name__ == "__main__":
    main()
