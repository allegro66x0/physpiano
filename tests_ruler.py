"""物差し(ruler.py)の確認: 答えのわかっている合成音を測って、測り方が合っているか。

    python tests_ruler.py
"""
from __future__ import annotations

import math
import sys
import time

import numpy as np

import ruler

FS = 48000


def synth(f0=110.0, B=4e-4, dur=6.0, pre=0.2, t60=lambda n: 8.0 / (1 + 0.3 * n), amp=lambda n: 1.0 / n,
          n_max=40, two=None, noise=0.0, seed=0):
    """硬い弦のような合成音: f_n = n f0 √(1 + B n²)、倍音ごとに T60 で減衰。two = (切り替わる時刻, 後半の T60 の倍率)"""
    t = np.arange(int(dur * FS)) / FS
    y = np.zeros_like(t)
    for n in range(1, n_max + 1):
        f = n * f0 * math.sqrt(1 + B * n * n)
        if f > 0.45 * FS:
            break
        k = 6.91 / t60(n)                  # ln(1000) / T60
        env = np.exp(-k * t)
        if two:
            tc, mul = two
            env = np.where(t < tc, env, np.exp(-k * tc) * np.exp(-k / mul * (t - tc)))
        y += amp(n) * env * np.sin(2 * math.pi * f * t + 0.3 * n)
    if noise:
        rng = np.random.default_rng(seed)
        burst = rng.standard_normal(int(0.01 * FS)) * noise
        y[: len(burst)] += burst
    return np.concatenate([np.zeros(int(pre * FS)), y])


def test_onset_f0_B():
    for f0, B in [(65.4, 1.5e-4), (110.0, 4e-4), (523.25, 9e-4)]:
        x = synth(f0, B)
        i = ruler.onset(x, FS)
        assert abs(i / FS - 0.2) < 0.003, i / FS
        r = ruler.measure(x, FS, 12 * math.log2(f0 / 440) + 69)
        assert abs(1200 * math.log2(r["f0"] / f0)) < 0.5, (f0, r["f0"])
        assert abs(r["B"] / B - 1) < 0.08, (f0, B, r["B"])
        assert abs(r["cents"]) < 0.5


def test_t60_and_profile():
    x = synth(220.0, 3e-4)
    r = ruler.measure(x, FS, 57)
    for n in (1, 2, 4):
        want = 8.0 / (1 + 0.3 * n)
        assert abs(r["t60_early"][n - 1] / want - 1) < 0.1, (n, r["t60_early"][n - 1], want)
    # 振幅 1/n → 第 2 倍音は第 1 の −6 dB
    assert r["profile_db"][0] == 0.0 and abs(r["profile_db"][1] + 6.0) < 1.0, r["profile_db"][:3]
    assert r["two_stage"] is not None and abs(r["two_stage"] - 1) < 0.1     # 1 本の傾き
    assert r["wobble_db"] < 0.5


def test_two_stage_and_wobble():
    x = synth(220.0, 3e-4, two=(1.2, 4.0))       # 1.2 s から減衰が 1/4 に
    r = ruler.measure(x, FS, 57)
    assert r["two_stage"] < 0.4, r["two_stage"]
    # うなり: 基音のすぐ隣にもう 1 本(1.5 Hz ずらす)
    t = np.arange(6 * FS) / FS
    y = synth(220.0, 3e-4, pre=0.0)[: len(t)] + 0.8 * np.exp(-0.5 * t) * np.sin(2 * math.pi * 221.5 * t)
    r2 = ruler.measure(np.concatenate([np.zeros(FS // 5), y]), FS, 57)
    assert r2["wobble_db"] > 1.0, r2["wobble_db"]


def test_brightness_and_noise():
    dull = ruler.measure(synth(220.0, 3e-4, amp=lambda n: 1.0 / n ** 2), FS, 57)
    bright = ruler.measure(synth(220.0, 3e-4, amp=lambda n: 1.0 / n), FS, 57)
    assert bright["centroid"]["0.05"] > 1.3 * dull["centroid"]["0.05"]
    # 倍音の減衰が速いほど、明るさは時間とともに減る
    assert bright["centroid"]["2.0"] < bright["centroid"]["0.05"]
    clean = ruler.measure(synth(220.0, 3e-4), FS, 57)
    noisy = ruler.measure(synth(220.0, 3e-4, noise=3.0), FS, 57)
    assert noisy["noise_db"] > clean["noise_db"] + 6, (clean["noise_db"], noisy["noise_db"])


def test_bloom():
    # 高い倍音ほど速く減る → 低い倍音の割合が増える(bloom > 0)
    r = ruler.measure(synth(65.4, 1.5e-4, t60=lambda n: 20.0 / n), FS, 36)
    flat = ruler.measure(synth(65.4, 1.5e-4, t60=lambda n: 10.0), FS, 36)
    assert abs(flat["bloom_db"]) < 0.15 and r["bloom_db"] > flat["bloom_db"] + 0.4, (flat["bloom_db"], r["bloom_db"])


def test_note_names_and_summary():
    assert ruler.note_midi("A0") == 21 and ruler.note_midi("C4") == 60 and ruler.note_midi("F#5") == 78
    assert ruler.layer_vel(10) == 76 and ruler.layer_vel(16) == 124
    rows = []
    for m in (36, 60):
        for v, a in ((30, lambda n: 1.0 / n ** 2), (76, lambda n: 1.0 / n ** 1.5), (124, lambda n: 1.0 / n)):
            r = ruler.measure(synth(ruler.midi_hz(m), 3e-4, amp=a) * (v / 76), FS, m)
            r["vel"] = v
            rows.append(r)
    s = ruler.axis_summary(rows)
    assert s["bright_pp_to_ff"] > 1.2 and s["dyn_range_db"] > 10
    assert ruler.verdict("brightness", 2.0, 2.05) == "≈ 同じ"
    assert "明るい" in ruler.verdict("brightness", 2.0, 3.0)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    for name, fn in list(globals().items()):
        if name.startswith("test_") and (not args or any(a in name for a in args)):
            t = time.time()
            fn()
            print(f"ok  {name}  ({time.time() - t:.1f} s)")
