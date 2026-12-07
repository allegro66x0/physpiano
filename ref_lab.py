"""参考の録音(Salamander Grand)と今の physpiano を、同じ音・同じ強さで並べた wav を書く(聴き比べ用。docs/ruler.md)。

    python ref_lab.py                  # out/tone_lab/ref/ に ref_*.wav(Salamander)と phys_*.wav(physpiano の今の既定)を書く
    python ref_lab.py --source ravel   # out/tone_lab/ref_ravel/ に、refs/ravel/pieces.wav(ref_midi.py の pieces.mid)と並べて

録音は refs/salamander/(ruler.py と同じ。12 音 × 16 段)。録音にある音だけを使う。
- treble : C6・C7・C8 を pp → ff の 4 段で(0.5 s 押さえる)
- bass   : A1・C2・A2 を pp〜ff で
- sustain: C4・A4・C6 を 6 秒ずつ押さえる
- scale  : A0〜C8 の 12 音を mf で
録音は鍵を押さえたままの単音なので、鍵を離したところから T60 0.25 s で消す(ダンパーの代わり)。
各曲で録音と physpiano の RMS をそろえ、両方に同じ固定ゲイン(全体のピーク −1 dBFS)をかける。
physpiano はエンジンの書き出し(engine.render.render_offline)で、既定の楽器(部屋の残響 0.3 など)のまま。
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from scipy.io import wavfile

import ruler

ROOT = Path(__file__).parent
OUT = ROOT / "out" / "tone_lab" / "ref"
FS = 48000
NAMES = {ruler.note_midi(n): n for n in ruler.NOTE_NAMES}


def pieces():
    treble, t = [], 0.0
    for m in (84, 96, 108):
        for v in (30, 60, 90, 124):
            treble.append((t, m, v, 0.5))
            t += 0.8
        t += 0.4
    bass = [(0.0, 33, 40, 1.5), (1.8, 36, 76, 1.5), (3.6, 33, 115, 1.5), (5.4, 45, 76, 1.5), (7.2, 36, 60, 2.5)]
    sustain = [(0.0, 60, 76, 6.0), (7.0, 69, 76, 6.0), (14.0, 84, 76, 6.0)]
    scale = [(1.3 * i, m, 76, 1.2) for i, m in enumerate(sorted(NAMES))]
    return {"treble": treble, "bass": bass, "sustain": sustain, "scale": scale}


IOWA_NAMES = ['C', 'Db', 'D', 'Eb', 'E', 'F', 'Gb', 'G', 'Ab', 'A', 'Bb', 'B']
IOWA_DYN = ((45, "pp"), (100, "mf"), (128, "ff"))   # MIDI の強さ → Iowa の 3 段(この値以下ならその段)


def iowa_path(m, v):
    """University of Iowa MIS の Steinway B(refs/iowa/Piano.<pp|mf|ff>.<音名>.aiff)。強さ v に近い段"""
    dyn = next(d for lim, d in IOWA_DYN if v <= lim)
    return ROOT / "refs" / "iowa" / f"Piano.{dyn}.{IOWA_NAMES[m % 12]}{m // 12 - 1}.aiff"


def load_iowa(m, v, fs=FS):
    """Iowa の単音(ステレオ、fs に変換)。なければ None。L は低音弦の上、R は高音弦の上の 20 cm のマイク"""
    import soundfile as sf
    from scipy.signal import resample_poly
    p = iowa_path(m, v)
    if not p.exists():
        return None
    x, fs0 = sf.read(p, dtype="float64", always_2d=True)
    if fs0 != fs:
        g = math.gcd(int(fs), int(fs0))
        x = resample_poly(x, int(fs) // g, int(fs0) // g, axis=0)
    return x


def render_ref(notes, tail=2.0, src="salamander"):
    """録音の単音を並べた曲(ステレオ)。src = "salamander"(Yamaha C5、16 段)か "iowa"(Steinway B、3 段)。
    録音にない音があれば None"""
    import soundfile as sf
    n = int((max(t + d for t, _, _, d in notes) + tail) * FS)
    y = np.zeros((n, 2))
    for t, m, v, d in notes:
        if src == "iowa":
            x, fs = load_iowa(m, v), FS
            if x is None:
                # mf は A1〜C5 しか落としていない。ほかの音は近いほうの段(pp か ff)で代える(2026-12-04)
                x = load_iowa(m, 30 if v < 76 else 127)
            if x is None:
                return None
        else:
            k = min(range(1, 17), key=lambda k: abs(ruler.layer_vel(k) - v))
            x, fs = sf.read(ROOT / "refs" / "salamander" / "Samples" / f"{NAMES[m]}v{k}.flac", dtype="float64")
        if fs != FS:
            raise ValueError(f"{fs} Hz の録音は読まない(48 kHz だけ)")
        x = x[max(0, ruler.onset(ruler._mono(x), fs) - int(0.002 * fs)):]
        hold = int(d * fs)
        env = np.ones(len(x))
        tt = np.arange(len(x) - hold) / fs
        env[hold:] = 10 ** (-3 * tt / 0.25)   # T60 0.25 s
        x = (x * env[:, None])[: n - int(t * fs)]
        i0 = int(t * fs)
        y[i0:i0 + len(x)] += x
    return y


def render_phys(notes, tail=2.0):
    from engine import render
    from engine.project import compile_project
    doc = ruler.base_project(None, [])
    doc["notes"] = [{"id": f"n{i}", "beat": 2 * t, "len": 2 * d, "key": m, "cents": 0.0, "vel": v}
                    for i, (t, m, v, d) in enumerate(notes)]
    y, _ = render.render_offline(compile_project(doc, FS), FS)
    n = int((max(t + d for t, _, _, d in notes) + tail) * FS)
    return np.asarray(y, dtype=np.float64)[:n]


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="salamander",
                    help="salamander か、ref_midi.py の pieces.mid を鳴らした refs/<名前>/pieces.wav の名前(例 ravel)")
    src = ap.parse_args().source
    out = OUT if src == "salamander" else OUT.parent / f"ref_{src}"
    out.mkdir(parents=True, exist_ok=True)
    given = None
    if src != "salamander":
        import ref_midi
        given = ref_midi.slice_pieces(ROOT / "refs" / src / "pieces.wav")
    ys = {}
    for name, notes in pieces().items():
        if given is not None:
            a, fs_ = given[name]
            if fs_ != FS:
                raise ValueError(f"{fs_} Hz の録音は読まない(48 kHz だけ)")
            a = a if a.ndim == 2 else np.stack([a, a], axis=1)
        else:
            a = render_ref(notes)
        b = render_phys(notes)
        n = min(len(a), len(b))
        a, b = a[:n], b[:n]
        b *= np.sqrt(np.mean(a ** 2)) / (np.sqrt(np.mean(b ** 2)) + 1e-30)
        ys[name] = (a, b)
        print(name, flush=True)
    g = 10 ** (-1 / 20) / max(float(np.max(np.abs(y))) for p in ys.values() for y in p)
    for name, (a, b) in ys.items():
        wavfile.write(out / f"ref_{name}.wav", FS, (a * g).astype(np.float32))
        wavfile.write(out / f"phys_{name}.wav", FS, (b * g).astype(np.float32))
    print("wrote", out)


if __name__ == "__main__":
    main()
