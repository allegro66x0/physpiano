"""body.py のデモを out/body_*.wav に書く(最新の strings.render_note を使う)。

    python tests_body_demo.py
"""
import time
from pathlib import Path

import numpy as np

import body
import strings
from params import FS

# 最新の弦モデルが発散していたら(他の担当が改造中)、凍結した v1 の弦モデルで鳴らす
if not np.all(np.isfinite(strings.render_note(261.63, 2.0, 0.3))):
    import tests_body_strings_frozen as strings  # noqa: F811
    print("strings.py が発散中なので、凍結した v1 の弦モデルを使う")

OUT = Path(__file__).parent / "out"
OUT.mkdir(exist_ok=True)


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def mix(events, length):
    """events: (開始 s, MIDI, velocity, 押さえる長さ s or None)。1音ずつ駒の結合をかけてから混ぜる。"""
    buf = np.zeros(int(length * FS))
    for t0, m, v, hold in events:
        f0 = hz(m)
        x = strings.render_note(f0, v, length - t0, hold=hold)
        x = body.bridge_coupling(x, f0)
        i = int(t0 * FS)
        buf[i:i + len(x)] += x
    return buf


def write(name, y):
    body.save_wav(OUT / f"body_{name}.wav", y)
    print("wrote", OUT / f"body_{name}.wav")


t = time.time()
c4 = body.bridge_coupling(strings.render_note(hz(60), 2.5, 5.0), hz(60))
write("C4", body.to_audio(c4, tail=True))
write("C4_dry", body.to_audio(c4, wet=0.0))
write("C4_lid_closed", body.to_audio(c4, lid=0.0, tail=True))

chord = mix([(0.0, m, 2.2, None) for m in (36, 48, 55, 64, 67, 72)], 6.0)
write("chord", body.to_audio(chord, tail=True))

high = mix([(i * 0.18, m, 3.0, 0.15) for i, m in enumerate([84, 88, 91, 96, 100, 103, 108, 103, 100, 96])], 4.0)
write("high", body.to_audio(high, tail=True))

bass = mix([(0.0, 21, 3.0, None), (1.8, 28, 3.0, None), (3.6, 33, 3.0, None)], 7.0)
write("bass", body.to_audio(bass, tail=True))
print(f"total {time.time() - t:.1f}s")
