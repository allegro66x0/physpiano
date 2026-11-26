"""v1 の音域カーブと今の params.py を、単弦・固定駒で比べる(倍音の強さ)。"""
import math, numpy as np, piano
from piano import FS, NoteParams
from strings import Bridge
RIG = dict(detune_cents=[0.0], bridge=Bridge(M=100.0, K=0.0, R=1e8))

def v1(f0):
    r = f0 / 261.63
    T60L = float(np.clip(9.0 * r ** -0.7, 0.6, 30.0))
    return NoteParams(f0, B=float(np.clip(3.0e-4 * r ** 1.2, 5e-5, 1.5e-2)), T60_low=T60L,
                      T60_high=float(min(0.5 * r ** -0.3, T60L * 0.4)), f_high=4000.0,
                      m_s=float(np.clip(2.44e-3 / r, 3e-4, 6e-2)), M_H=float(np.clip(2.97e-3 * r ** -0.35, 2e-3, 1.2e-2)),
                      K_H=4.5e9 * r ** 0.6, alpha_H=float(np.clip(2.5 + 0.35 * math.log2(r), 2.2, 3.5)), x_hammer=0.12)

def partials(f0, p, vel):
    x = np.asarray(piano.render_note(f0, vel, 0.6, params=p, **RIG))
    seg = x[int(0.01 * FS):int(0.51 * FS)]
    X = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), 8 * len(seg))); fr = np.fft.rfftfreq(8 * len(seg), 1 / FS)
    a = []
    for n in range(1, 31):
        fn = n * f0 * math.sqrt(1 + p.B * n * n)
        if fn > 18000: break
        m = (fr > fn * 0.985) & (fr < fn * 1.015); a.append(X[m].max())
    a = np.array(a); e = a ** 2
    hf = 10 * math.log10(e[4:].sum() / e.sum() + 1e-20) if len(e) > 4 else float("nan")
    return 20 * np.log10(a / a[0]), hf

for m in (33, 60, 69, 84):
    f0 = 440 * 2 ** ((m - 69) / 12)
    for lab, p in (("v1 ", v1(f0)), ("now", NoteParams(f0))):
        s = []
        for vel in (0.8, 2.5, 5.0):
            a, hf = partials(f0, p, vel)
            s.append(f"v{vel}: p5+={hf:6.1f}dB")
        a, _ = partials(f0, p, 2.5)
        print(f"midi{m} {lab} " + " ".join(s) + "  mf p1..12 dB:", np.round(a[:12]).astype(int))
