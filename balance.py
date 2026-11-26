"""音色のバランス(腰高・ドンシャリ)の切り分けと、新しい版(TONE_VERSION 4 + 響板 v3)の聴き比べ。

    python balance.py            # 切り分けの表 + 書き出し + out/balance/report.md(十数分)
    python balance.py measure    # 切り分けの表だけ(書き出さない)
    python balance.py render     # 書き出しと帯域の表だけ

測り方(切り分けの表と帯域の表で共通): 単音 mf(ハンマー 2 m/s)、render_note → bridge_coupling → to_audio
(wet = 0、正規化なし)、L/R の平均の 0.05〜1.5 s のパワーを帯域ごとに足して dB。値は「今」(版 1・v1)との差。
「ドン」は 0〜0.3 s の 30 Hz〜0.6·f0(倍音のない帯域 = ノックと響板の低いモード)の、「今」との差。

書き出し(out/balance/): bass_compare.py と同じ規則 all_<組み合わせ>_<試し弾き>.wav(CAL_GAIN 固定、正規化しない)。
out/tone_lab/bass/ にそのままコピーすれば、聴き比べページの all_${v}_${key}.wav の列に足せる。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
from scipy.io import wavfile

import body
import params
from body import bridge_coupling, to_audio
from engine.render import CAL_GAIN
from params import FS, NoteParams
from perform import Note, render_performance
from strings import Nonlinear, render_note

OUT = Path(__file__).resolve().parent / "out" / "balance"
MF, F = 2.0, 3.5
BANDS = [(40, 150), (150, 400), (400, 1000), (1000, 2500), (2500, 6000)]
BAND_NAMES = ["40-150", "150-400", "400-1k", "1k-2.5k", "2.5k-6k"]


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


NOTES = [("A1", 33), ("C2", 36), ("G2", 43), ("C3", 48), ("C4", 60)]


# ----------------------------------------------------------------------------
# 測り方
# ----------------------------------------------------------------------------
def band_db(y, t0=0.05, t1=1.5, bands=BANDS):
    s = np.asarray(y).mean(axis=1)[int(t0 * FS):int(t1 * FS)]
    X = np.abs(np.fft.rfft(s)) ** 2
    fr = np.fft.rfftfreq(len(s), 1 / FS)
    return np.array([10 * np.log10(X[(fr >= a) & (fr < b)].sum() + 1e-30) for a, b in bands])


def thump_db(y, f0):
    return float(band_db(y, 0.0, 0.3, [(30.0, 0.6 * f0)])[0])


_X: dict = {}


def string_force(f0, vel=MF, nl=False, **kw):
    key = (round(f0, 4), vel, repr(nl), tuple(sorted(kw.items())))
    if key not in _X:
        _X[key] = render_note(f0, vel, 1.6, params=NoteParams(f0, **kw), nonlinear=nl)
    return _X[key]


def measure(f0, board="v1", vel=MF, nl=False, **kw):
    """(帯域 [dB] × 5, ドン [dB])。kw は NoteParams に渡す(tone= など)。"""
    x = string_force(f0, vel, nl, **kw)
    y = to_audio(bridge_coupling(x, f0, board=board), wet=0.0, normalize=False, board=board)
    return np.concatenate([band_db(y), [thump_db(y, f0)]])


# ----------------------------------------------------------------------------
# 切り分け
# ----------------------------------------------------------------------------
def hammer_variants(f0):
    """ハンマーの部品を1つずつ版 2 の値にした NoteParams の上書き(ほかは版 1)。"""
    p1 = NoteParams(f0, tone=1)
    n = max(int(p1.n_strings), 1)
    a1, a2 = params._ALPHA(f0), params._ALPHA2(f0)
    return [
        ("hammer2 全部", dict(tone=1, hammer2=True)),
        ("質量だけ(全体 / 本数)", dict(tone=1, M_H=params._MH_TOTAL2(f0) / n)),
        ("フェルトの硬さだけ(F1MM2)", dict(tone=1, K_H=params._F1MM2(f0) / 1e-3 ** a1)),
        ("指数 α だけ(F1MM は版 1)", dict(tone=1, alpha_H=a2, K_H=params._F1MM(f0) / 1e-3 ** a2)),
        ("硬さ + α", dict(tone=1, alpha_H=a2, K_H=params._F1MM2(f0) / 1e-3 ** a2)),
        ("打弦位置だけ(1/8.6)", dict(tone=1, hammer_pos2=True)),
        ("loss2 だけ", dict(tone=1, loss2=True)),
        ("strike_spread だけ", dict(tone=1, strike_spread=0.15e-3)),
    ]


def board_variants():
    """v2 から部品を1つずつ外した響板(BOARD_SPECS に一時的に足す)。寄与 = v2 − (外したもの)。"""
    v2 = body.BOARD_SPECS["v2"]
    parts = [
        ("Q(η 2.3 %)", "x_noQ", dict(eta=None)),
        ("山谷(山 +12 / 谷 −5 dB)", "x_noshape", dict(peak=1.5, dip=1.5)),
        ("なめらかな成分 0.8 → 0.2", "x_smooth", dict(smooth_mix=0.8)),
        ("放射効率(+2 dB/oct)", "x_norad", dict(rad=(0.0, body.V2_RAD_F))),
        ("ノック(低音 1.4、440 Hz まで)", "x_noknock", dict(knock=None)),
        ("音量合わせ +4 dB", "x_nogain", dict(gain_db=0.0)),
    ]
    for _, name, d in parts:
        body.BOARD_SPECS[name] = {**v2, **d}
    return parts


def fmt(v):
    return " ".join(f"{x:+5.1f}" for x in v)


def md_row(label, v):
    return f"| {label} | " + " | ".join(f"{x:+.1f}" for x in v) + " |"


def ablation():
    """切り分けの表(markdown の行のリスト)。"""
    lines = []
    head = "| | " + " | ".join(BAND_NAMES) + " | ドン |\n|---|" + "---:|" * 6
    base = {nm: measure(hz(m), tone=1) for nm, m in NOTES}
    lines += ["### 「今」の帯域の高さ(いちばん大きい帯域を 0 dB。ドンは同じ基準)", "",
              "| | " + " | ".join(BAND_NAMES) + " | ドン |", "|---|" + "---:|" * 6]
    for nm, _ in NOTES:
        b = base[nm]
        lines.append(md_row(nm, b - b[:5].max()))
    lines += ["", "### ① ハンマーの部品(版 1 に1つずつ足す。「今」との差 [dB])", ""]
    for nm, m in NOTES:
        if nm == "C4":
            continue
        lines += [f"**{nm}**", "", head]
        for label, kw in hammer_variants(hz(m)):
            d = measure(hz(m), **kw) - base[nm]
            lines.append(md_row(label, d))
            print(f"{nm} {label:28} {fmt(d)}")
        lines.append("")
    parts = board_variants()
    lines += ["### ② 響板 v2 の部品(寄与 = v2 − v2 からその部品だけ外したもの [dB])", ""]
    for nm, m in NOTES:
        v2 = measure(hz(m), board="v2", tone=1)
        lines += [f"**{nm}**", "", head, md_row("v2 全部(今との差)", v2 - base[nm])]
        print(f"{nm} v2 全部 {fmt(v2 - base[nm])}")
        for label, name, _ in parts:
            d = v2 - measure(hz(m), board=name, tone=1)
            lines.append(md_row(label, d))
            print(f"{nm} {label:28} {fmt(d)}")
        lines.append("")
    for _, name, _ in parts:
        body.BOARD_SPECS.pop(name, None)
    return lines


# ----------------------------------------------------------------------------
# 聴き比べの組み合わせ
# ----------------------------------------------------------------------------
def nl_cfg(long_gain):
    return Nonlinear(tension=True, longitudinal=True, long_gain=long_gain)


# (名前, 説明, tone の版, 響板, nonlinear)
CONFIGS = [
    ("now", "今(版 1・響板 v1・非線形なし)", 1, "v1", False),
    ("s_b_both", "前回の全部入り(版 3・響板 v2・both、long_gain 1)", 3, "v2", "both"),
    ("v4_b3", "新しい版(版 4・響板 v3。共鳴弦にも loss2・倍音の周波数の直し)、非線形なし", 4, "v3", False),
    ("v4_b3_t", "新しい版 + tension だけ", 4, "v3", "tension"),
    ("v4_b3_tl010", "新しい版 + tension + long(long_gain 0.1)", 4, "v3", nl_cfg(0.10)),
    ("v4_b3_tl020", "新しい版 + tension + long(long_gain 0.2 = nonlinear \"soft\")", 4, "v3", "soft"),
    ("v4_b3_tl035", "新しい版 + tension + long(long_gain 0.35)", 4, "v3", nl_cfg(0.35)),
]


def pieces():
    arp = [Note(t=0.45 * i, f0=hz(m), vel=MF, dur=3.0) for i, m in enumerate([24, 31, 36, 43, 48])]
    prog = []
    for i, (bass, chord) in enumerate([(36, [55, 60, 64]), (41, [57, 60, 65]), (43, [55, 59, 62, 65]), (36, [52, 55, 60])]):
        t = 1.6 * i
        prog += [Note(t=t, f0=hz(bass - 12), vel=F, dur=1.5), Note(t=t, f0=hz(bass), vel=F, dur=1.5)]
        prog += [Note(t=t + 0.02, f0=hz(m), vel=MF, dur=1.5) for m in chord]
    prog_pedal = []
    for i in range(4):
        prog_pedal += [(max(0.0, 1.6 * i - 0.05), 0.0), (1.6 * i + 0.05, 1.0)]
    mid = [Note(t=0.0, f0=hz(m), vel=MF, dur=3.0) for m in (60, 64, 67, 72)]
    return {
        "G2_mf": ([Note(t=0, f0=hz(43), vel=MF, dur=3.0)], [], 4.0),
        "C2_mf": ([Note(t=0, f0=hz(36), vel=MF, dur=3.0)], [], 4.0),
        "C3_mf": ([Note(t=0, f0=hz(48), vel=MF, dur=3.0)], [], 4.0),
        "C4_mf": ([Note(t=0, f0=hz(60), vel=MF, dur=3.0)], [], 4.0),
        "prog": (prog, prog_pedal, None),
        "arp": (arp, [(0.0, 1.0)], None),
        "mid_chord": (mid, [(0.0, 1.0)], 5.0),
    }


def render_all():
    OUT.mkdir(parents=True, exist_ok=True)
    peak = {}
    for name, _, tone, board, nl in CONFIGS:
        t0 = time.time()
        for key, (notes, pedal, length) in pieces().items():
            y = render_performance(notes, pedal, length=length, tone={"tone": tone}, nonlinear=nl,
                                   board=board, normalize=False, tail=2.5) * CAL_GAIN
            wavfile.write(OUT / f"all_{name}_{key}.wav", FS, y.astype(np.float32))
            peak[(name, key)] = 20 * np.log10(np.max(np.abs(y)) + 1e-12)
        print(f"{name}: {time.time() - t0:.1f} s")
    return peak


def band_table():
    """組み合わせごとの単音の帯域(「今」との差)。{(組み合わせ, 音): 値}"""
    res = {}
    for nm, m in NOTES:
        for name, _, tone, board, nl in CONFIGS:
            res[(name, nm)] = measure(hz(m), board=board, nl=nl, tone=tone)
    return res


SUMMARY = """## まとめ

**原因(切り分けの表から)**
- ① hammer2 の高域の持ち上げ(2.5〜6 kHz +2〜4 dB)は、ほぼ全部が**フェルトの硬さ(_F1MM2)**。質量(全体 / 本数)は
  G2 の 40〜150 Hz を −1.3 dB 下げるだけ、指数 α はほぼ 0、打弦位置 1/8.6 はむしろ高域を 1〜1.7 dB 下げる。
  loss2 は全帯域を 0〜1 dB 下げるだけ。strike_spread は持続音の 1〜6 kHz を +1〜3 dB 上げる(C3 で大きい)。
- ② v2 の高域 +3〜4 dB は**音量合わせ +4 dB(全帯域)**そのもの。山谷を鋭くして単位エネルギーにそろえると、
  300 Hz〜1.25 kHz は v1 より 2〜4.6 dB 下がる一方、1.6 kHz より上は v1 と同じ高さなので、全帯域に +4 dB を
  かけると高域だけが持ち上がる。
- ② v2 の C2・C3 の 40〜150 Hz(+5〜7 dB)と「ドン」(G2 +6、C3 +9 dB)は、**131.0 Hz にある Q 67 のモード**に
  C3 の基音・C2 の2倍音が乗ったもの + 低いモードの響き(Q・山谷・なめらかな成分 0.2 の3つが同じくらいずつ)。
  ノックの倍率(1.4)の寄与は +1 dB 前後で小さい。放射効率は G2・A1 の基音を 2.7〜4.5 dB 下げていた。
- 依頼の測り方の表にあった「C4 ②だけ 40〜150 Hz +28.7 dB」は、この測り方では再現しない(+0.6 dB。C4 の 40〜150 Hz は
  主な帯域より 34 dB 低い)。中音域のドンは v3 では −2 dB(「今」より小さい)。
- 前回の全部入りの「スピーカー感」のいちばん大きい原因は **③ の縦振動 long_gain = 1**: 2.5〜6 kHz が +13〜25 dB。
  tension だけなら高域はほぼ変わらない。

**新しい版**
- 版 4(params.TONE_PRESETS[4]): loss2 + 打弦位置だけ 1/8.6(hammer_pos2)+ strike_spread 0.15 ms。質量・フェルト・α は版 1。
- 響板 v3(body.BOARD_SPECS["v3"]): v2 のモードの Q(η 2.3 %)・300 Hz より上の山谷・なめらかな成分 0.2 はそのまま。
  放射効率の傾きを外す、ノックは低音 1 → 110〜220 Hz で 0.25(v1 に近い)、全帯域 +4 dB をやめて周波数ごとの
  音量合わせ(V3_MAKEUP: 150 Hz 以下 +1.5、160〜800 Hz +3.5〜4、1.6 kHz で 0、2.5 kHz より上 −1.5 dB)、
  いちばん低いモードだけ山を +2.5 dB まで(V3_PEAK_LOW、150〜300 Hz で戻す)・損失を 4 %(V3_ETA_LOW、80〜180 Hz で戻す)。
- nonlinear "soft" = tension + long(long_gain 0.2 = strings.LONG_GAIN_SOFT)。聴き比べは 0.1 / 0.2 / 0.35。
- 共鳴弦にも loss2(sympathetic.build_bank(loss2=)、strings.end_loss_modal)。演奏の tone で版 4 を選べば共鳴弦にも入る。
- 共鳴弦の倍音の周波数を弾いた弦にそろえる(sym_tune2、版 4。sympathetic.build_bank(tune2=))。版 1〜3 の共鳴弦は
  n·f0·√(1+B n²) で基音が f0·√(1+B)(C5 +0.8、C6 +1.9、C7 +4.7 セント)、格子の分散も入っていなかった。
  版 4 は弾いた弦と同じ格子の固有振動数を使い、測った倍音と 0.1 セント以内(tests_balance.py)。
"""


def bank_table():
    from sympathetic import build_bank
    from strings import unison_layout
    import math
    L = ["## 4. 共鳴弦の loss2(モードの T60 [s]、1本目の弦の倍音 1〜10)", "",
         "| 音 | | " + " | ".join(str(i) for i in range(1, 11)) + " |", "|---|---|" + "---:|" * 10]
    for nm, m in NOTES[:4]:
        f0 = hz(m)
        p = NoteParams(f0)
        ns = len(unison_layout(p.f0, p.n_strings))
        for lab, l2 in (("今", False), ("loss2", True)):
            bk = build_bank([f0], loss2=l2)
            nk = len(bk.r_free) // ns
            t = 3 * math.log(10) / (-np.log(bk.r_free[:nk]) * FS)
            L.append(f"| {nm} | {lab} | " + " | ".join(f"{x:.1f}" for x in t[:10]) + " |")
    L += ["", "基音と f_high の T60 は同じで、その間の倍音が弾いた弦の loss2 と同じ形で短くなる"
          "(弾いた弦の格子の減衰層 strings.end_loss_layer と、倍音ごとの足す損失が 0.1 % 以内で一致。tests_balance.py)。", ""]
    return L


def write_report(abl, bands, peak):
    names = [c[0] for c in CONFIGS]
    L = ["# 音色のバランス(腰高・ドンシャリ)の切り分けと新しい版", "",
         "`python balance.py` で作り直せる。音の良し悪しは聴いて決める(ここは測った値だけ)。", "",
         "## 測り方", "",
         "単音 mf(ハンマー 2 m/s)、`render_note → bridge_coupling → to_audio`(wet = 0、正規化なし)、"
         "L/R の平均の 0.05〜1.5 s のパワーを帯域ごとに足した dB。値は「今」(版 1・響板 v1・非線形なし)との差。"
         "「ドン」は 0〜0.3 s の 30 Hz〜0.6·f0(倍音のない帯域 = ノックと響板の低いモード)。", "", SUMMARY]
    if abl:
        L += ["## 1. 原因の切り分け", ""] + abl
    if bands:
        L += ["## 2. 帯域の表(今・前回の全部入り・新しい版。「今」との差 [dB])", ""]
        for nm, _ in NOTES:
            L += [f"**{nm} mf**", "", "| 組み合わせ | " + " | ".join(BAND_NAMES) + " | ドン |",
                  "|---|" + "---:|" * 6]
            for n_ in names:
                L.append(md_row(n_, bands[(n_, nm)] - bands[("now", nm)]))
            L.append("")
    if peak:
        keys = list(pieces())
        L += ["## 3. 書き出したファイルのピーク [dBFS](CAL_GAIN 固定)", "",
              "| 組み合わせ | " + " | ".join(keys) + " |", "|---|" + "---:|" * len(keys)]
        for n_ in names:
            L.append(f"| {n_} | " + " | ".join(f"{peak[(n_, k)]:.1f}" for k in keys) + " |")
        L.append("")
    L += bank_table()
    L += ["## ファイル名の規則", "",
          "`out/balance/all_<組み合わせ>_<試し弾き>.wav`(bass_compare.py と同じ規則。32 bit float、44.1 kHz、"
          "CAL_GAIN 固定で正規化しない)。`out/tone_lab/bass/` にコピーすれば、聴き比べページの "
          "`all_${v}_${key}.wav` の列として足せる(列の v に組み合わせの名前を入れる)。", "",
          "| 組み合わせ | 中身 |", "|---|---|"]
    L += [f"| `{c[0]}` | {c[1]} |" for c in CONFIGS]
    L += ["", "| 試し弾き | 中身 |", "|---|---|",
          "| `G2_mf` `C2_mf` `C3_mf` `C4_mf` | 単音 mf(3 s 押さえる) |",
          "| `prog` | 中低音の和音の進行(左手のオクターブ f + 和音 mf、ペダルを踏み替え。bass_compare.py と同じ) |",
          "| `arp` | 分散和音 C1–G1–C2–G2–C3(ペダルあり) |",
          "| `mid_chord` | 中音の和音 C4–E4–G4–C5 mf(ペダルあり) |", ""]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "report.md").write_text("\n".join(L), encoding="utf-8")
    print("wrote", OUT / "report.md")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    abl = ablation() if mode in ("all", "measure") else None
    bands = band_table() if mode in ("all", "render", "measure") else None
    if bands:
        for nm, _ in NOTES:
            for c in CONFIGS:
                print(f"{nm} {c[0]:12} {fmt(bands[(c[0], nm)] - bands[('now', nm)])}")
    peak = render_all() if mode in ("all", "render") else None
    write_report(abl, bands, peak)
