"""演奏(音の並び + サスティンペダル)を書き出す。

    notes = [Note(t=0.0, f0=261.63, vel=2.5, dur=0.4), ...]
    pedal = [(0.0, 1.0), (3.0, 0.0)]          # (時刻 [s], 値 0〜1)。MIDI の CC64 を 127 で割ったもの
    y = render_performance(notes, pedal)       # ステレオ
    save_wav("out.wav", y)

- ダンパー: 鍵を離した時刻のあとで、ペダルが上がっている最初の時刻に降りる(ペダル 0.5 未満で「上がっている」)。
- 共鳴弦: 弾いていない弦(既定は 88 鍵の 12 平均律)が駒を通じて鳴る。ペダルを踏むと全部のダンパーが上がり、
  押さえている鍵の弦も上がる。強さは resonance で調整(物理どおり = 1)。
- ソフトペダル(una corda): soft=[(時刻, 0〜1)] か Note.una_corda。打つ弦が減り、フェルトの柔らかい面で打つ。
- ソステヌートペダル: sostenuto=[(時刻, 0〜1)](0.5 以上で踏んでいる。MIDI の CC66)。踏んだ瞬間に押さえている鍵の
  ダンパーだけを上げたまま保持する(くわしくは _sostenuto_holds)。
- 微分音: Note.f0 は自由。共鳴弦の並び(string_f0s)も自由に渡せる(例: 19 平均律のピアノ)。
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np
from scipy.signal import fftconvolve

from body import action_audio, add_action_force, add_action_noise, add_release_force, bridge_coupling, to_audio
from params import FS, NoteParams
from strings import render_note
from sympathetic import BLOCK, build_bank, piano_keys, render_sympathetic


@dataclass
class Note:
    t: float            # 打鍵の時刻 [s]
    f0: float           # 音高 [Hz]
    vel: float = 2.5    # ハンマーの速さ [m/s]
    dur: float = 0.5    # 鍵を押さえている長さ [s]
    preps: tuple = field(default_factory=tuple)
    una_corda: float | None = None  # ソフトペダル 0〜1(None なら soft の値を打鍵した瞬間に読む)
    voicing: float | None = None    # 整音(None なら render_performance の voicing)
    nonlinear: object = None        # 張力の揺れ・縦振動(None なら render_performance の nonlinear)


def _pedal_array(pedal, n, fs):
    """[(時刻 [s], 値), ...] → サンプルごとの値(階段状。最初の点より前は 0)。
    時刻だけで安定ソートするので、同じ時刻の2点は並びの後のほうが勝つ(docs/app_design.md §2.4)。"""
    P = np.zeros(n)
    for t, v in sorted(pedal, key=lambda e: e[0]):
        P[int(t * fs):] = float(np.clip(v, 0.0, 1.0))
    return P


def _damper_sample(i, P, n, holds=()):
    """サンプル i(鍵を離した位置)から先で、ペダルが上がっている最初のサンプル(なければ None)。
    holds: ソステヌートペダルがこの鍵のダンパーを保持している区間 [(開始, 終わり) [サンプル], ...]。
           その間はペダルが上がっていても降りない(区間の終わりから先を探し直す)。"""
    while i < n:
        up = np.nonzero(P[i:] < 0.5)[0]
        if len(up) == 0:
            return None
        j = i + up[0]
        for a, b in holds:
            if a <= j < b:
                i = b
                break
        else:
            return int(j)
    return None


def _damper_time(t_off, P, fs, n, holds=()):
    """鍵を離したあと、ペダルが上がっている最初の時刻 [s](なければ None)。_damper_sample を秒で。"""
    j = _damper_sample(int(t_off * fs), P, n, holds)
    return None if j is None else j / fs


def _key_of(f0, string_f0s):
    """音 → 鍵。いちばん近い共鳴弦(5 セント以内)の番号 g、なければ f0 そのもの(微分音で弦の並びにない音)。"""
    cents = 1200 * np.abs(np.log2(string_f0s / f0))
    g = int(np.argmin(cents))
    return ("g", g) if cents[g] < 5.0 else ("f", round(float(f0), 6))


def _sostenuto_holds(notes, S, fs, n, string_f0s, keys=None):
    """ソステヌートペダルが保持する鍵と区間 {鍵: [(開始, 終わり) [サンプル], ...]}。

    実物のグランドピアノのとおり、ペダルを踏んだ瞬間(値が 0.5 以上になった瞬間)に押さえている鍵
    (打鍵の時刻 <= 踏んだ時刻 < 離した時刻)のダンパーだけをつかみ、ペダルを離すまで上げたままにする。
    - 踏んだあとに弾いた別の鍵はつかまない(ふつうどおり、離せばダンパーが降りる)。
    - つかんだ鍵を、踏んでいる間に弾き直しても、ダンパーはつかまれたまま(機構は鍵ごとなので)。
    - 踏んだ瞬間にサスティンペダルでだけダンパーが上がっていて、鍵は押さえていない弦は、実物では
      つかまる場合とつかまらない場合がある(ダンパーの上がり方と踏む速さによる)。ここでは「鍵を
      押さえているものだけつかむ」と決める。
    - ペダルを離すと、つかんでいた鍵のうち、もう押さえていない(かつサスティンも上がっている)ものは
      ダンパーが降りる(_damper_time が区間の終わりから先を探し直す)。
    keys: 音符ごとのつかむ単位(省けば _key_of(f0)。エンジンの微分音の弦(docs/app_design.md §8.13)は弦ごとに渡す)
    """
    if len(S) == 0:
        return {}
    down = (S >= 0.5).astype(np.int8)
    edges = np.diff(np.concatenate(([0], down, [0])))
    starts = np.nonzero(edges == 1)[0]
    ends = np.nonzero(edges == -1)[0]
    holds: dict = {}
    for a, b in zip(starts, ends):
        caught = set()
        for i, nt in enumerate(notes):
            if int(nt.t * fs) <= a < int((nt.t + nt.dur) * fs):
                caught.add(_key_of(nt.f0, string_f0s) if keys is None else keys[i])
        for key in caught:
            holds.setdefault(key, []).append((int(a), int(b)))
    return holds


_BANK_CACHE: dict = {}

WORKERS = None  # 弦の計算に使うスレッドの数(None なら CPU の数、1 なら1つずつ)


def _workers(n_notes):
    w = WORKERS if WORKERS is not None else (os.cpu_count() or 1)
    return max(1, min(int(w), n_notes))


def string_index(f0, string_f0s):
    """いちばん近い共鳴弦(5 セント以内)の番号。なければ None(その音の弦は共鳴弦の並びにない)。"""
    cents = 1200 * np.abs(np.log2(string_f0s / f0))
    g = int(np.argmin(cents))
    return g if cents[g] < 5.0 else None


def mark_held(held, active, nt, td, string_f0s, fs, nb):
    """弾いた音 nt(ダンパーが降りる時刻 td [s]、None なら降りない)の弦を、
    held(押さえている = ダンパーが上がっている)と active(差分法で鳴らしている = 共鳴弦の入力を止める)に書く。"""
    g = string_index(nt.f0, string_f0s)
    if g is not None:
        b0 = int(nt.t * fs) // BLOCK
        b_off = int((nt.t + nt.dur) * fs) // BLOCK
        b_damp = nb if td is None else int((td + 0.5) * fs) // BLOCK  # ダンパーが効き切るまで
        held[g, b0:b_off] = 1.0
        active[g, b0:b_damp] = 1.0


def damper_engage(P, held, sos, nb):
    """共鳴弦のダンパーのかかり具合 engage [弦, ブロック](0 = 上がっている、1 = 降りている)。
    held は書き換える(ソステヌートペダルがつかんでいる鍵の弦も、ダンパーが上がっている)。"""
    for (kind, g), iv in sos.items():
        if kind == "g":
            for a, b in iv:
                held[g, a // BLOCK:(b + BLOCK - 1) // BLOCK] = 1.0
    Pb = P[::BLOCK][:nb]
    return (1.0 - np.maximum(Pb[None, :], held)).clip(0.0, 1.0)


def sympathetic_part(F_raw, bank, engage, gate, fs, resonance):
    """共鳴弦の段: 弾いた弦の力の合計 F_raw → 共鳴弦がペダルで増えた分の力 F_sym。"""
    n = len(F_raw)
    return render_sympathetic(F_raw, bank, engage, gate, fs, resonance) if resonance > 0 else np.zeros(n)


def body_part(F_audio, F_sym, fs=FS, N=None, **audio_kw):
    """響板・部屋の段: 音にする力 F_audio と共鳴弦の力 F_sym → ステレオ(正規化しない)。
    N: アクションのノイズ(ステレオ。響板を通さず、部屋の響きだけかけて足す。body.action_audio)。
    audio_kw は body.to_audio に渡す(normalize は渡さないこと)。"""
    # 共鳴弦は駒の別の位置(別の鍵)につながっているので、響板の応答も違う(モードの振幅・符号が違う)。
    # 同じ1点に足すと、弾いた弦と一致する倍音で逆位相に打ち消し合ってしまうため、
    # 別の駆動点の響板(同じ目標特性で、モードの細かい並びが違う)に通してから足す。
    # 響板の版(audio_kw の board。省けば body.BOARD)は弾いた弦と共鳴弦で同じものを使う。
    y = to_audio(F_audio, fs=fs, normalize=False, **audio_kw)
    if np.any(F_sym):
        kw2 = dict(audio_kw)
        kw2["seed"] = audio_kw.get("seed", 7) + SYM_SEED_OFFSET
        Fd = fftconvolve(F_sym, _decorrelator(fs))[: len(F_sym)]
        y = y + to_audio(Fd, fs=fs, normalize=False, **kw2)
    a = action_audio(N, fs, wet=audio_kw.get("wet", 0.3), room_size=audio_kw.get("room_size", 1.0))
    if a is not None:
        m = min(len(a), len(y))
        y = y.copy()
        y[:m] += a[:m]
    return y


def render_performance(notes, pedal=(), length=None, fs=FS, voicing=0.0, resonance=1.0,
                       string_f0s=None, tail=3.0, return_parts=False, soft=(), sostenuto=(), tone=None,
                       nonlinear="default",
                       **audio_kw):
    """notes と pedal から音を書き出す(ステレオ)。audio_kw は body.to_audio にそのまま渡す。
    tone: 弾いた音の NoteParams に渡す音色の値の dict(None = すべて既定)。例:
          {"sustain": 1.6, "detune": 0.0, "prompt": 0.4, "strike": 0.7, "inharm": 3.0,
           "hammer_mass": 1.4, "T60_release": 0.6}(意味は params.NoteParams)。
          共鳴弦(sympathetic.build_bank)は弾いた弦と同じ音色の版で作る(tone の "tone"。版で決まる B・二段減衰・
          loss2・sym_tune2 など)。ほかに効くのは voicing と調律の狂い(mistune・mistune_seed)だけ。
    soft: ソフトペダル [(時刻 [s], 値 0〜1), ...](MIDI の CC67)。打鍵した瞬間の値で効く。
    sostenuto: ソステヌートペダル [(時刻 [s], 値 0〜1), ...](MIDI の CC66。0.5 以上で踏んでいる)。
               踏んだ瞬間に押さえている鍵だけダンパーを上げたまま保持する(_sostenuto_holds)。
               弾いた音のダンパーの時刻と、共鳴弦のダンパー(engage)の両方に効く。
    nonlinear: 弦の幾何学的な非線形(張力の揺れ・縦振動・ファントム倍音。strings.Nonlinear)。
               "default"(既定)なら strings.NONLINEAR(= "soft")。False なら以前とビット単位で同じ。
               True / "both"(両方)、"soft"(両方、縦の重み 0.1)、"long"(縦振動だけ、ピッチグライドなし)、
               "tension"(張力の揺れだけ)、strings.Nonlinear(...)。Note.nonlinear で音ごとにも変えられる。
    中身は「弦(render_note)」「共鳴弦(sympathetic_part)」「響板・部屋(body_part)」の3段。
    エディタのエンジン(engine/render.py)は、弦の段を音ごとのキャッシュに置き換えて同じ段を呼ぶ。"""
    if length is None:
        length = max(n.t + n.dur for n in notes) + tail
    n = int(length * fs)
    P = _pedal_array(pedal, n, fs)
    U = _pedal_array(soft, n, fs)

    if string_f0s is None:
        _, string_f0s = piano_keys()
    string_f0s = np.asarray(string_f0s, float)
    # 共鳴弦は弾いた弦の版で作る(tone で版 4 を選べば、共鳴弦も版 4 の B・減衰の直し loss2 などになる)。
    # 版 1 なら loss2 は False で、以前とビット単位で同じ
    # 倍音の周波数を弾いた弦の格子にそろえる直し(sym_tune2)も同じ
    p_t = NoteParams(440.0, **(tone or {}))
    loss2, tune2 = bool(p_t.loss2), bool(p_t.sym_tune2)
    # 調律の狂い(tone の mistune)も弾いた弦と同じずれにする
    mis = (float(p_t.mistune), int(p_t.mistune_seed))
    # 鍵には音色の版と、既定の値の指紋(params.defaults_sig)も入れる。以前は入っておらず、params.TONE_VERSION などを
    # 書き換えても(版 4〜6 は loss2・sym_tune2 が同じなので)前の版の共鳴弦を使い回した
    from params import defaults_sig
    key = (tuple(np.round(string_f0s, 4)), fs, voicing, int(p_t.tone), loss2, tune2, mis, defaults_sig())
    if key not in _BANK_CACHE:
        _BANK_CACHE[key] = build_bank(string_f0s, fs, voicing, loss2=loss2, tune2=tune2,
                                      mistune=mis[0], mistune_seed=mis[1], tone=int(p_t.tone))
    bank = _BANK_CACHE[key]
    G = len(string_f0s)
    nb = (n + BLOCK - 1) // BLOCK
    sos = _sostenuto_holds(notes, _pedal_array(sostenuto, n, fs), fs, n, string_f0s) if len(sostenuto) else {}

    # 押さえている鍵(ダンパーが上がっている)と、差分法で鳴らしている鍵(共鳴弦の入力を止める)
    held = np.zeros((G, nb))
    active = np.zeros((G, nb))

    F_raw = np.zeros(n)     # 駒を揺する力(弾いた弦の合計)
    F_audio = np.zeros(n)   # 音にする力(1音ずつ駒の位置の結合をかけたもの)
    N = np.zeros((n, 2))    # アクションのノイズ(響板を通さない)
    # 音ごとの弦の計算は互いに独立なので、スレッドで並べて回す(_simulate は nogil)。
    # 足し込むのはあとで notes の順に行うので、結果は1つずつ計算したときとビット単位で同じ
    pool = ThreadPoolExecutor(_workers(len(notes)))
    pending = []
    for nt in notes:
        i0 = int(nt.t * fs)
        if i0 >= n:
            continue
        td = _damper_time(nt.t + nt.dur, P, fs, n, sos.get(_key_of(nt.f0, string_f0s), ()))
        hold = None if td is None else td - nt.t
        p = NoteParams(nt.f0, voicing=voicing if nt.voicing is None else nt.voicing, **(tone or {}))
        # ダンパーが降りたら 1 秒で十分消える(T60_release 0.25 s)ので、そこで計算を打ち切る
        # (T60_release を長くしたときは 4 × T60_release まで。既定では 1 秒のまま)
        dur = (n - i0) / fs if td is None else min((n - i0) / fs, td - nt.t + max(1.0, 4.0 * p.T60_release))
        uc = nt.una_corda if nt.una_corda is not None else float(U[i0])
        pending.append((i0, nt.f0, nt.vel, int((nt.t + nt.dur) * fs), pool.submit(render_note, nt.f0, nt.vel, dur, hold=hold, preps=nt.preps,
                                                fs=fs, params=p, una_corda=uc,
                                                nonlinear=nonlinear if nt.nonlinear is None else nt.nonlinear)))
        mark_held(held, active, nt, td, string_f0s, fs, nb)
    for i0, f0, speed, i_off, fut in pending:
        x = fut.result()
        F_raw[i0:i0 + len(x)] += x
        F_audio[i0:i0 + len(x)] += bridge_coupling(x, f0, fs=fs, board=audio_kw.get("board"), speed=speed)
        add_action_force(F_audio, i0, f0, speed, fs, audio_kw.get("board"))
        add_action_noise(N, i0, f0, speed, fs, audio_kw.get("board"))
        add_release_force(F_audio, i_off, f0, fs, audio_kw.get("board"))
    pool.shutdown()

    engage = damper_engage(P, held, sos, nb)
    gate = 1.0 - active
    F_sym = sympathetic_part(F_raw, bank, engage, gate, fs, resonance)

    normalize = audio_kw.pop("normalize", True)
    y = body_part(F_audio, F_sym, fs, N=N, **audio_kw)
    if normalize:
        y = y * (0.9 / (np.max(np.abs(y)) + 1e-12))
    if return_parts:
        return y, F_audio, F_sym
    return y


SYM_SEED_OFFSET = 1000  # 共鳴弦用の響板(別の駆動点)を作る乱数のずらし
_DECOR: dict = {}


def _decorrelator(fs, length=0.046, seed=11):
    """振幅が平らで位相がランダムな短い FIR(駆動点が違うと、周波数ごとに位相がばらばらに変わる)。
    低域では響板の細かい山谷を小さく絞ってあるので、別の乱数の響板だけでは位相がほぼそろってしまい、
    弾いた弦と打ち消し合う。これを通すと、平均して音色を変えずに打ち消しだけを消せる。"""
    key = (fs, length, seed)
    if key not in _DECOR:
        n = int(length * fs)
        nfft = 1 << int(np.ceil(np.log2(n)))
        rng = np.random.default_rng(seed)
        ph = rng.uniform(-np.pi, np.pi, nfft // 2 + 1)
        ph[0] = 0.0
        ph[-1] = 0.0
        h = np.fft.irfft(np.exp(1j * ph), nfft)[:n] * np.hanning(2 * n)[n:]
        _DECOR[key] = h / np.sqrt(np.sum(h**2))
    return _DECOR[key]
