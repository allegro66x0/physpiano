"""音色の版(params.TONE_VERSION)の確認。 python tests_tone_version.py [--ref 3fe7ce3]

1. 既定(版 1)が、版を足す前のコード(--ref のコミットの params.py・strings.py を git から取り出したもの)と
   ビット単位で同じ音を出すこと(NoteParams の値と render_note の出力。整音・離鍵・プリペアド・ソフトペダル込み)
2. TONE_VERSION と NoteParams(tone=) の切り替えが効くこと
3. 版 2: 発散しない、音程が ±1 セント以内、損失のモデルの倍音ごとの T60 が周波数に対して単調、
   強く弾くほど明るい(高い倍音が増える)
"""
from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
import tempfile
from dataclasses import fields
from pathlib import Path

import numpy as np

import params
import strings
from params import FS, NoteParams, Prep
import legacy_defaults  # noqa: E402  以前の既定(版 1・響板 v1・非線形なし・ストレッチなし)で比べる
legacy_defaults.pin()

HERE = Path(__file__).parent


def load_ref(commit):
    """コミットの params.py / strings.py を params_ref / strings_ref として読み込む。"""
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_ref_"))
    for name in ("params", "strings"):
        src = subprocess.run(["git", "show", f"{commit}:{name}.py"], cwd=HERE, capture_output=True,
                             check=True).stdout.decode("utf-8")
        src = src.replace("from params import", "from params_ref import")
        (tmp / f"{name}_ref.py").write_text(src, encoding="utf-8")
    sys.path.insert(0, str(tmp))
    mods = []
    for name in ("params_ref", "strings_ref"):
        spec = importlib.util.spec_from_file_location(name, tmp / f"{name}.py")
        m = importlib.util.module_from_spec(spec)
        sys.modules[name] = m
        spec.loader.exec_module(m)
        mods.append(m)
    return mods


F0S = [27.5, 32.7, 41.2, 55.0, 61.7, 65.41, 89.9, 90.1, 98.0, 110.0, 130.81, 196.0, 261.63,
       440 * 2 ** (1 / 48), 523.25, 1046.5, 2093.0, 3520.0, 4186.0]


def test_bitexact(commit):
    pr, sr = load_ref(commit)
    assert params.TONE_VERSION == 1, "既定は版 1"
    # NoteParams の値
    names = [f.name for f in fields(pr.NoteParams)]
    for f0 in F0S:
        for v in (0.0, 0.6, -1.0):
            a, b = NoteParams(f0, voicing=v), pr.NoteParams(f0, voicing=v)
            for n in names:
                assert getattr(a, n) == getattr(b, n), (f0, v, n, getattr(a, n), getattr(b, n))
    # 音(render_note の出力とハンマーの力)
    cases = []
    for f0 in [27.5, 41.2, 55.0, 98.0, 130.81, 261.63, 440 * 2 ** (1 / 48), 1046.5, 3520.0]:
        cases.append((f0, dict(velocity=3.0, duration=0.4)))
    cases += [
        (98.0, dict(velocity=1.0, duration=0.5, hold=0.2)),
        (65.41, dict(velocity=5.0, duration=0.4, una_corda=0.7)),
        (196.0, dict(velocity=2.0, duration=0.4, una_corda=1.0)),
        (146.8, dict(velocity=2.5, duration=0.4, preps=[Prep(pos=0.15, mass=3e-3, Kc=1e8, Rc=0.5, gap=5e-5, alpha=1.5)])),
        (220.0, dict(velocity=2.5, duration=0.4, preps=[Prep(pos=0.3, K=2e4, R=2.0)])),
    ]
    for f0, kw in cases:
        kw_ref = dict(kw)
        if "preps" in kw:
            # 古いコミットの Prep の項目だけで作る(今の Prep には strings(弦の指定。None = 全弦で以前と同じ)が増えた)
            kw_ref["preps"] = [pr.Prep(**{f.name: getattr(q, f.name) for f in fields(pr.Prep)}) for q in kw["preps"]]
        x, _, sc, hf = strings.render_note(f0, return_info=True, **kw)
        y, _, sc2, hf2 = sr.render_note(f0, return_info=True, **kw_ref)
        assert np.array_equal(x, y) and np.array_equal(hf, hf2), (f0, kw, float(np.max(np.abs(x - y))))
        # params= を渡す経路(perform.py・エンジン)も同じ
        x = strings.render_note(f0, params=NoteParams(f0, voicing=0.3), **kw)
        y = sr.render_note(f0, params=pr.NoteParams(f0, voicing=0.3), **kw_ref)
        assert np.array_equal(x, y), (f0, kw, "params=")
    print(f"ok  版 1 は {commit} とビット単位で同じ(NoteParams {len(F0S)}×3 通り、render_note {len(cases)}×2 通り)")
    return pr, sr


def test_switch(pr, sr):
    x1 = strings.render_note(98.0, 3.0, 0.4)
    old = params.TONE_VERSION
    try:
        params.TONE_VERSION = 2
        assert NoteParams(98.0).tone == 2
        x2 = strings.render_note(98.0, 3.0, 0.4)
        assert not np.array_equal(x1, x2)
        # 版 2 のときでも tone=1 を指定すれば版 1(参照と同じ)
        x = strings.render_note(98.0, 3.0, 0.4, params=NoteParams(98.0, tone=1))
        assert np.array_equal(x, sr.render_note(98.0, 3.0, 0.4))
    finally:
        params.TONE_VERSION = old
    assert np.array_equal(strings.render_note(98.0, 3.0, 0.4, params=NoteParams(98.0, tone=2)), x2)
    print("ok  TONE_VERSION と NoteParams(tone=) で切り替わる")


def pitch_cents(x, f0, t0=0.3, t1=2.3):
    seg = x[int(t0 * FS):int(t1 * FS)]
    seg = seg * np.hanning(len(seg))
    nfft = 1 << 21
    X = np.abs(np.fft.rfft(seg, nfft))
    fr = np.fft.rfftfreq(nfft, 1 / FS)
    m = (fr > f0 * 0.97) & (fr < f0 * 1.03)
    i = np.nonzero(m)[0][np.argmax(X[m])]
    a, b, c = np.log(X[i - 1:i + 2] + 1e-300)
    d = 0.5 * (a - c) / (a - 2 * b + c)
    return 1200 * np.log2((fr[i] + d * (fr[1] - fr[0])) / f0)


def test_v2():
    from bass_measure import model_t60, head_levels
    print("     f0   音程 [セント](版 1 / 版 2 / 版 3 / 版 2 + ヒステリシス β = 1e-4)")
    for f0 in [27.5, 32.7, 55.0, 65.41, 98.0, 130.81, 196.0, 261.63, 523.25]:
        c = []
        for kw in (dict(tone=1), dict(tone=2), dict(tone=3), dict(tone=2, beta_H=1e-4)):
            for vel in (0.5, 6.0):   # 弱い・強いでも発散しない
                x = strings.render_note(f0, vel, 0.3, params=NoteParams(f0, **kw))
                assert np.all(np.isfinite(x)) and np.max(np.abs(x)) < 1e4, (f0, kw, vel)
            x = strings.render_note(f0, 3.0, 2.5, params=NoteParams(f0, **kw))
            assert np.all(np.isfinite(x))
            c.append(pitch_cents(x, f0))
        print(f"     {f0:8.2f}  " + " / ".join(f"{v:+.2f}" for v in c))
        for v in c[1:]:
            assert abs(v) < 1.0, (f0, c)
            assert abs(v - c[0]) < 0.3, (f0, c)
    for f0 in [27.5, 41.2, 55.0, 65.41, 98.0, 130.81, 196.0, 261.63]:
        r, S = model_t60(f0, tone=2, n_partials=24)
        for k in ("internal", "dephased", "prompt"):
            assert np.all(np.diff(r[k]) <= 1e-9), (f0, k, r[k])
        if S >= 2 and f0 < 140:
            # 低音: 位相がずれたあとの中くらいの倍音(5〜9 番目)は、基音の初期の T60 とほぼ同じか短い
            # (版 1 の G2 は 15.5〜10.8 s に対して基音の初期 11.4 s)
            assert np.all(r["dephased"][4:9] <= r["prompt"][0] * 1.08), (f0, r["dephased"][4:9], r["prompt"][0])
    print("ok  版 2: 損失のモデルの倍音ごとの T60 が単調(内部・初期・位相がずれたあと)")
    for f0 in [27.5, 55.0, 98.0, 130.81]:
        p = NoteParams(f0, tone=2)
        hi = [np.mean(head_levels(f0, v, p, n_partials=20)[7:20]) for v in (1.0, 3.0, 5.0)]
        assert hi[0] < hi[1] < hi[2], (f0, hi)
    print("ok  版 2: 強く弾くほど 8〜20 番目の倍音が増える")
    from bass_measure import attack_bands, centroid, note_audio
    f0 = 97.999
    res = {}
    for tone in (1, 3):
        y, _, _ = note_audio(f0, 3.0, NoteParams(f0, tone=tone))
        A = attack_bands(y)
        res[tone] = (10 * np.log10(np.mean(10 ** (A[:2, 2] / 10))) - A[2, 2], centroid(y, 0.5, 2.0))
    assert res[1][0] > 9 and res[3][0] < 5, res          # G2 の 5〜60 ms の 2〜5 kHz の山: +11 dB → +2 dB 前後
    assert abs(res[3][1] / res[1][1] - 1) < 0.05, res    # 持続音(0.5〜2 s)の重心はほぼ同じ
    print(f"ok  版 3: G2 のアタックの 2〜5 kHz の山 {res[1][0]:+.1f} → {res[3][0]:+.1f} dB、"
          f"持続音の重心 {res[1][1]:.0f} → {res[3][1]:.0f} Hz")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="3fe7ce3", help="版を足す前のコミット")
    a = ap.parse_args()
    pr, sr = test_bitexact(a.ref)
    test_switch(pr, sr)
    test_v2()
    print("all ok")
