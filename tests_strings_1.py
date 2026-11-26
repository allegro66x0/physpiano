"""弦担当のテスト: 音程・二段階減衰・プリペアドの安定・速度。"""
import time
import numpy as np
from scipy.signal import butter, sosfiltfilt
from strings import render_note, unison_layout, default_bridge
from params import FS, Prep, NoteParams

def env_db(x, f, hop=0.1):
    sos = butter(2, [f * 0.97, f * 1.03], "bandpass", fs=FS, output="sos")
    y = sosfiltfilt(sos, x); H = int(hop * FS)
    e = np.array([np.sqrt(np.mean(y[i:i + H] ** 2)) for i in range(0, len(y) - H + 1, H)])
    return 20 * np.log10(e / e.max() + 1e-30)

def pitch_cents(x, f0):
    """基音付近(±7 セント)のパワーの重心。複弦のうなりの固まりの平均の音程。"""
    seg = x[int(0.3 * FS):]; seg = seg * np.hanning(len(seg))
    X = np.abs(np.fft.rfft(seg, 64 * FS)) ** 2; fr = np.fft.rfftfreq(64 * FS, 1 / FS)
    m = (fr > f0 * 0.996) & (fr < f0 * 1.004)
    return 1200 * np.log2((X[m] * fr[m]).sum() / X[m].sum() / f0)

if __name__ == "__main__":
    for f0 in [32.7, 55, 110, 261.63, 523.25, 1046.5, 2093, 4186]:
        t = time.time(); x = render_note(f0, 2.5, 4.0); el = time.time() - t
        e = env_db(x, f0)
        e = env_db(x, f0)
        print(f"f0={f0:7.1f} S={len(unison_layout(f0))} R={default_bridge(f0, None, len(unison_layout(f0))).R:6.0f} t={el:5.2f}s finite={np.isfinite(x).all()} "
              f"pitch={pitch_cents(x, f0):+.2f}c env(0.5,1,2,3,3.9s)={[round(e[i]) for i in (5,10,20,30,38)]}")

    # プリペアド: 4 秒で減衰すること
    preps = {"rubber": (Prep(pos=0.31, K=3e4, R=0.8),), "weight": (Prep(pos=0.23, mass=4e-3, Kc=3e5, Rc=0.05),),
             "rattle": (Prep(pos=0.17, mass=2e-3, Kc=2e5, Rc=0.02, gap=3e-5),),
             "stiffbolt": (Prep(pos=0.2, mass=5e-3, Kc=1e9, alpha=1.5, gap=2e-5, Rc=0.01),)}
    for name, pr in preps.items():
        x = render_note(130.81, 3.0, 4.0, preps=pr)
        rms = [20 * np.log10(np.std(x[int(t * FS):int((t + 0.25) * FS)]) + 1e-30) for t in (0, 1, 2, 3.5)]
        print(name, "finite", np.isfinite(x).all(), "rms dB", [round(r) for r in rms])
    # C4 mf の基音の包絡(0.1 秒ごと)
    x = render_note(261.63, 2.5, 6.0)
    print("C4 env 0.1s:", [round(v) for v in env_db(x, 261.63)])
