"""書き出し(docs/app_design.md §3)。第1段階: 変更のたびに全体を順に計算し直す(共鳴弦の差分計算 §3.3 はしない)。

流れ(perform.render_performance と同じ3段。弦の段だけ音ごとのキャッシュに置き換える):

    音ごとの弦(strings.render_note → F_raw、StringCache)──┬─ F_raw の合計 → 共鳴弦(perform.sympathetic_part)→ F_sym ─┐
                                                          └─ bridge_coupling の合計 F_audio ──────────────────────────┴→ 響板・部屋(perform.body_part)

■ 音ごとの弦のキャッシュ(§3.2)
  鍵 = (f0 を相対 1e-6 で丸めたもの, vel(MIDI), hold のサンプル数(None = ダンパーが降りない), 長さのサンプル数,
        仕込みを数の tuple にしたもの, その鍵で評価した整音, una_corda(1/64 に量子化), fs, エンジンの版)
  音の位置(beat)は入らないので、音を前後に動かしただけ(ペダルとの関係が変わらなければ)・つまみを変えただけでは
  弦を計算し直さない。持つのは F_raw だけ(float32)。メモリの LRU(既定 1 GiB)。ディスクは後回し。
  - hold は「打鍵のサンプル i0 = floor(t·fs)」から「ダンパーが降りるサンプル」までの整数。鍵を離すサンプルは
    i0 + round(dur·fs)(音を動かしても丸めで 1 サンプルずれないように。§2.1 の floor は打鍵の位置に使う)
  - 長さ: ダンパーが降りてから 1 秒か、ダンパーの T60(instrument.tone.damper_t60)の 1.5 倍(−90 dB)の長いほう
    (release_len_s。既定の 0.25 s なら 1 秒)。降りなければ −90 dB まで(1.5 × 余韻の T60。tone の sustain・prompt 込み、
    上限 MAX_FREE_S 秒。free_len_s)で、最後の 0.5 秒をフェードする。ダンパーが降りるのが、その長さの 1 秒前より後なら
    「降りない」として扱う(もうほとんど消えている。ペダルを長く踏んでいる区間で音を動かしても当たりやすい)
  - render_note には hold・長さを (サンプル数 + 0.5) / fs で渡す(中で int(…·fs) してちょうどその数になる)

■ 音量の較正(§3.4): normalize しない。出力 = body_part(...) × CAL_GAIN × 10^(gain_db / 20)。
  CAL_GAIN は「gain_db = 0・既定の楽器(warmth 3 dB、wet 0.3、room 1、lid 1、width 1、brightness 0、resonance 1)・
  44.1 kHz で、C4(12 平均律)・vel 100・1 秒押さえた単音(ペダルなし)のステレオのピークが −12 dBFS」になる定数。
  エンジンの版 0.4.0(音色の版 6・響板 v8)で測り直した値(0.3.0 は 0.008093、0.1.0 では 0.02255。v4 は響板の高域を下げて
  単位エネルギーに正規化するので、中低音が約 9 dB 大きくなる分を戻している。アクションのノイズ・鍵の底の音のピークも含む。
  tests_engine.py の test_calibration が確かめる)。

■ 段のキャッシュ: 音符・ペダル・音律・共鳴が前の版と同じ(部屋・蓋・明るさ・warmth・gain・響板の版だけ変えた)なら、
  F_sym をそのまま使い、響板・部屋の段だけ計算し直す。そのときはつまみの操作が止まるのを 0.3 秒待つ。F_audio も前の版のまま
  使うが、響板の版(instrument.tone.board)を変えたときは、駒の結合・アクションの音・1 音ずつの補正が響板の版で変わるので、
  キャッシュの弦から F_audio・N だけ作り直す(弦・共鳴弦は計算し直さない)。

■ 版(instrument.tone の version・nonlinear・board): 省けば鳴らすときのエンジンの既定。音色の版・弦の非線形は弦にかかる
  (CNote.tone。弦・共鳴弦・下書き・ストレッチ調律)、響板の版は響板の段にかかる(Compiled.board。駒の結合・アクションの音・
  鍵の底と離鍵の音・1 音ずつの補正・響板の IR・先触れの長さ)。

■ 再生用のバッファ(compose): 2 秒の区間ごとに、今の版の本番 > 前の版の本番のうち変更より前の部分(final)>
  下書き(draft)> 前の版の本番(stale)> 無音(empty)の順で選び、切り替わるところは 10 ms のクロスフェード。
  変更より前の部分は、全部の段が因果的なので今の版の本番と同じ音になる(final として使う)。
"""
from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np

from . import ENGINE_VERSION, threads
from .draft import LEVELS, DraftBank, bracket, round_f0
from .project import Compiled, prep_numbers, sample_of, tone_kwargs, tone_nonlinear, tone_release, tone_version

# gain_db = 0 のとき C4・vel 100 の単音のピークが −12 dBFS になる定数(上の docstring)
# 0.01849 は音色の版 1・響板 v1・非線形なし(エンジン 0.1)の値。0.2 の既定の音は 1.7 dB 小さいので合わせ直した
CAL_GAIN = 0.006343   # エンジン 0.4.0(音色の版 6・中音のフェルト 0.6・響板 v8 と整音・physical3)で測り直した。0.3.0 は 0.008093
CAL_PEAK_DBFS = -12.0

MAX_FREE_S = 30.0    # ダンパーが降りないときの弦の長さの上限 [s]
RELEASE_S = 1.0      # ダンパーが降りてから計算する長さ [s](の最小。release_len_s)
RELEASE_T60 = 1.5    # ダンパーが降りてから、ダンパーの T60 のこの倍(−90 dB)までは計算する
FADE_S = 0.5
SEG_S = 2.0          # 区間(coverage・再生のバッファの切り替え)の長さの目安 [s]
XFADE_S = 0.010
KNOB_SETTLE_S = 0.3  # つまみだけの変更は、操作が止まるまでこれだけ待つ
IR_CACHE_MAX = 48    # body._CACHE(響板・筐体・部屋の IR。1 つ 2 MB ほど)の項目の上限(長く使っていないものから捨てる)


def seg_frames(fs):
    return 1024 * max(1, round(SEG_S * fs / 1024))


def free_len_s(f0: float, tone: tuple = ()) -> float:
    """ダンパーが降りないときに弦を計算する長さ: 余韻の T60 の 1.5 倍(−90 dB)、上限 MAX_FREE_S。
    tone: instrument.tone(project.read_tone)。余韻の長さ(sustain)・二段減衰(prompt)も入れる(以前は既定の弦で決めていて、
    sustain を大きくすると −90 dB より前で切れた。既定の tone なら以前と同じ長さ)"""
    from params import NoteParams
    from strings import two_stage_ratios
    p = NoteParams(float(f0), **tone_kwargs(tone))
    return float(min(MAX_FREE_S, max(2.0, 1.5 * two_stage_ratios(p)[1] * p.T60_low)))


def release_len_s(tone: tuple = ()) -> float:
    """ダンパーが降りてから弦を計算する長さ [s]: 1 秒(RELEASE_S)か、ダンパーの T60 の 1.5 倍(−90 dB)の長いほう。
    以前は 1 秒に固定で、damper_t60 を 5 秒にすると −12 dB のところで切れてプツッと鳴った。既定(0.25 s)なら 1 秒のまま"""
    return max(RELEASE_S, RELEASE_T60 * tone_release(tone))


# ----------------------------------------------------------------------------
# 音ごとの弦のキャッシュ
# ----------------------------------------------------------------------------
class StringCache:
    """鍵 → F_raw(float32)。バイト数で LRU。undo で戻ったときに当たるよう、古い項目もすぐには消さない。"""

    def __init__(self, max_bytes: int = 1 << 30):
        self.max_bytes = max_bytes
        self._d: OrderedDict = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.renders = 0      # render_note を呼んだ回数

    def get(self, k):
        with self._lock:
            x = self._d.get(k)
            if x is not None:
                self._d.move_to_end(k)
            return x

    def __contains__(self, k):
        with self._lock:
            return k in self._d

    def put(self, k, x):
        with self._lock:
            if k in self._d:
                return
            self._d[k] = x
            self._bytes += x.nbytes
            while self._bytes > self.max_bytes and len(self._d) > 1:
                _, old = self._d.popitem(last=False)
                self._bytes -= old.nbytes

    @property
    def nbytes(self):
        return self._bytes

    def __len__(self):
        return len(self._d)


@dataclass
class Job:
    cn: object            # project.CNote
    i0: int
    hold_n: int | None    # 打鍵からダンパーが降りるまで(None = 降りない)
    dur_n: int            # 弦を計算する長さ
    td: float | None      # ダンパーが降りる時刻 [s](共鳴弦のゲート用。None = 降りない)
    f0r: float            # 丸めた f0(render_note に渡す値)
    key: tuple


def tone_sig():
    """弦の音を決める全体の既定。キャッシュ(弦・共鳴弦の並び・共鳴弦と響板の段・下書き)の鍵に入れる。
    読める形の 3 つ(音色の版・弦の非線形・響板の版)と、params・strings・body・sympathetic に置いた既定の値
    すべての指紋(params.defaults_sig。LONG_FADE_PHYS3 の中身・DETUNE_FLOOR_HZ・EVEN_DB なども入る)。"""
    import body
    import params
    import strings
    return (params.TONE_VERSION, repr(strings.NONLINEAR), body.BOARD, params.defaults_sig())


def string_key(f0r, vel, hold_n, dur_n, preps, voicing, una_corda, fs, mistune=(1.0, 0), tone=(), sig=None):
    """sig: tone_sig() の値(たくさんの音の鍵を作るときは、先に 1 回だけ求めて渡す)"""
    return (f0r, int(vel), hold_n, int(dur_n), prep_numbers(preps), round(float(voicing), 9),
            float(una_corda), int(fs), ENGINE_VERSION, tone_sig() if sig is None else sig,
            (float(mistune[0]), int(mistune[1])), tuple(tone))


def render_string(job: Job, fs: int) -> np.ndarray:
    """1 音の弦 → F_raw(float32)。"""
    from params import NoteParams
    from strings import render_note
    cn = job.cn
    hold = None if job.hold_n is None else (job.hold_n + 0.5) / fs
    x = render_note(job.f0r, cn.speed, (job.dur_n + 0.5) / fs, hold=hold, preps=cn.preps, fs=fs,
                    params=NoteParams(job.f0r, voicing=cn.voicing, mistune=cn.mistune[0], mistune_seed=cn.mistune[1],
                                      **tone_kwargs(cn.tone)), nonlinear=tone_nonlinear(cn.tone),
                    una_corda=cn.una_corda)
    if not np.all(np.isfinite(x)):
        raise FloatingPointError(f"弦の計算が発散した(鍵 {cn.key})")
    if job.hold_n is None:
        nf = min(len(x), int(FADE_S * fs))
        x[-nf:] *= 0.5 * (1 + np.cos(np.linspace(0, np.pi, nf)))
    return x.astype(np.float32)


def _next_up(P):
    """next_up[i] = i 以降でペダルが上がっている(< 0.5)最初のサンプル(なければ len(P))。"""
    n = len(P)
    idx = np.where(P < 0.5, np.arange(n), n)
    return np.minimum.accumulate(idx[::-1])[::-1]


def _damper_sample(i, nup, holds):
    """perform._damper_sample と同じ規則を、先に作った next_up で速く。"""
    n = len(nup)
    while i < n:
        j = int(nup[i])
        if j >= n:
            return None
        for a, b in holds:
            if a <= j < b:
                i = b
                break
        else:
            return j
    return None


# ----------------------------------------------------------------------------
# ピッチベンド(§8.10): 音ごとの弦の信号を、ベンドの曲線どおりの速さで読む(varispeed)
# ----------------------------------------------------------------------------
def bend_min_ratio(bend) -> float:
    """ベンドで一番遅く読むときの速さ(下げたときに音が伸びる分。なしなら 1)。"""
    if not bend:
        return 1.0
    return min(1.0, 2 ** (min(c for _, c in bend) / 1200))


def bend_warp(x: np.ndarray, i0: int, bend, fs: int) -> np.ndarray:
    """音の頭 i0(サンプル)から鳴る弦の信号 x を、ベンドの曲線 bend((秒, セント)、np.interp で補間)で曲げる。
    出力の k サンプル目は、元の信号の τ_k = Σ_{j<k} 2^(c(i0+j)/1200) の位置を線形補間で読む。
    その音の区間でベンドがずっと 0 なら x をそのまま返す(ベンドなしとビット単位で同じ)。"""
    if not bend or len(x) < 2:
        return x
    secs = np.fromiter((t for t, _ in bend), float)
    cents = np.fromiter((c for _, c in bend), float)
    L = len(x)
    n_out = int(math.ceil((L - 1) / bend_min_ratio(bend))) + 2
    t = (i0 + np.arange(n_out)) / fs
    c = np.interp(t, secs, cents)
    if not np.any(c):
        return x
    r = np.exp2(c / 1200.0)
    tau = np.empty(n_out)
    tau[0] = 0.0
    np.cumsum(r[:-1], out=tau[1:])
    m = int(np.searchsorted(tau, L - 1, side="right"))
    return np.interp(tau[:m], np.arange(L, dtype=float), x.astype(np.float64)).astype(x.dtype, copy=False)


@dataclass
class Plan:
    fs: int
    n: int                 # 力の段の長さ(サンプル)
    jobs: list
    engage: np.ndarray
    gate: np.ndarray
    sym_sig: tuple         # 共鳴弦の段までの入力(同じなら F_sym も同じ)
    strings_end: int = 0   # 弦の音が終わるサンプル(いちばん遅い音の i0 + 弦を計算した長さ。ベンドで伸びる分も)。TAKE の余韻に使う


def hold_keys(cp: Compiled, sf) -> list:
    """微分音の弦(docs/app_design.md §8.13)のソステヌートのつかむ単位(cp.notes の順)。
    弦が鍵の高さにある(12 平均律の鍵の弦と同じ)ものは、その共鳴弦と同じ単位(共鳴弦のダンパーもつかむ)、
    鍵の間の弦は格子の番号 ("s", 番号)。"""
    import perform
    out = []
    for cn in cp.notes:
        s = cp.string_of(cn.key, cn.cents)
        p = cp.grid[s]
        k = int(round(p))
        if abs(p - k) < 0.05 and k in cp.key_f0:
            out.append(perform._key_of(cp.key_f0[k], sf))
        else:
            out.append(("s", int(s)))
    return out


def make_plan(cp: Compiled, fs: int) -> Plan:
    import perform
    sf = cp.string_f0s
    notes = cp.notes
    last_pedal = max([t for t, _ in cp.sustain + cp.sostenuto] + [0.0])
    n_plan = int((max(cp.end_sec(), last_pedal) + MAX_FREE_S + 2.0) * fs)
    P = perform._pedal_array(cp.sustain, n_plan, fs)
    nup = _next_up(P)
    pn = cp.perform_notes()
    hk = hold_keys(cp, sf) if cp.grid else None   # 微分音の弦(§8.13)は弦ごとにつかむ
    sos = (perform._sostenuto_holds(pn, perform._pedal_array(cp.sostenuto, n_plan, fs), fs, n_plan, sf, hk)
           if cp.sostenuto and len(sf) else {})
    sig = tone_sig()
    jobs = []
    for ni, cn in enumerate(notes):
        i0 = sample_of(cn.t, fs)
        r = i0 + max(1, int(round(cn.dur * fs)))
        holds = sos.get(perform._key_of(cn.f0, sf) if hk is None else hk[ni], ()) if sos else ()
        j = _damper_sample(r, nup, holds)
        f0r = round_f0(cn.f0)
        free = int(free_len_s(f0r, cn.tone) * fs)
        rel = int(release_len_s(cn.tone) * fs)
        # 「降りない」として扱うかは、以前どおり 1 秒(RELEASE_S)で決める(ダンパーの T60 を長くしたときに、ダンパーを
        # 無視する範囲が広がらないように)
        if j is None or (j - i0) + int(RELEASE_S * fs) >= free:
            hold_n, dur_n = None, free
        else:
            hold_n, dur_n = j - i0, j - i0 + rel
        td = None if j is None else j / fs
        key = string_key(f0r, cn.vel, hold_n, dur_n, cn.preps, cn.voicing, cn.una_corda, fs, cn.mistune, cn.tone, sig)
        jobs.append(Job(cn, i0, hold_n, dur_n, td, f0r, key))
    # ベンドで下げると音が伸びる(bend_warp)。その分だけ長く取る
    stretch = 1.0 / bend_min_ratio(cp.bend)
    ends = [jb.i0 + int(math.ceil(jb.dur_n * stretch)) for jb in jobs]
    n = max([e + 2 for e in ends] + [0]) + int(1.0 * fs)
    G = len(sf)
    nb = (n + perform.BLOCK - 1) // perform.BLOCK
    held = np.zeros((G, nb))
    active = np.zeros((G, nb))
    if G:
        for jb, nt in zip(jobs, pn):
            perform.mark_held(held, active, nt, jb.td, sf, fs, nb)
    if n > len(P):
        # ベンドで下げてダンパーが降りない音が伸びると、力の段がペダルの列(曲の終わり + MAX_FREE_S + 2 秒)より長くなる
        # (以前はここで形が合わずに落ちた)。その先のペダルは最後の値のまま(_pedal_array と同じ)
        P = np.concatenate([P, np.full(n - len(P), P[-1] if len(P) else 0.0)])
    engage = perform.damper_engage(P[:n], held, sos, nb)
    gate = 1.0 - active
    # 離鍵のサンプル(mix_and_finish が離鍵の音を足す位置)も入れる。ペダルを踏んでいるとダンパーの時刻はペダルで決まり、
    # 弦の鍵(key)が変わらないので、以前は音符の長さを変えても前の F_audio(古い位置の離鍵の音)を使っていた
    sym_sig = (fs, n, tuple((jb.key, jb.i0, jb.i0 + max(1, int(round(jb.cn.dur * fs)))) for jb in jobs),
               engage.tobytes(), gate.tobytes(),
               tuple(np.round(sf, 6)), tuple(np.round(cp.string_voicing, 6)), cp.resonance, cp.mistune, cp.bend)
    return Plan(fs, n, jobs, engage, gate, sym_sig, max(ends + [0]))


# ----------------------------------------------------------------------------
# 共鳴弦の並び(鍵ごとの整音)
# ----------------------------------------------------------------------------
_BANKS: OrderedDict = OrderedDict()


def string_bank(f0s, voicings, fs, mistune=(1.0, 0), tone=None):
    """共鳴弦の並び。整音が鍵ごとに違うときは、1 本ずつ作ってつなぐ(sympathetic.build_bank はスカラーの整音)。
    mistune: 調律の狂い (強さ, 種)。弾いた弦と同じずれ
    tone: 音色の版(instrument.tone.version。None なら params.TONE_VERSION)。弾いた弦と同じ版にする(弦の硬さ B・
          二段減衰・駒・loss2・sym_tune2 など、版で決まる値がそろう。perform.render_performance と同じ)"""
    from sympathetic import StringBank, build_bank
    mk = dict(mistune=float(mistune[0]), mistune_seed=int(mistune[1]), tone=None if tone is None else int(tone))
    k = (tuple(np.round(f0s, 6)), tuple(np.round(voicings, 6)), fs, tone_sig(), tuple(mk.values()))
    if k in _BANKS:
        _BANKS.move_to_end(k)
        return _BANKS[k]
    if len(set(np.round(voicings, 9))) <= 1:
        bank = build_bank(np.asarray(f0s, float), fs, float(voicings[0]) if len(voicings) else 0.0, **mk)
    else:
        parts = [build_bank([float(f)], fs, float(v), **mk) for f, v in zip(f0s, voicings)]
        bank = StringBank(np.asarray(f0s, float),
                          np.concatenate([p.group + g for g, p in enumerate(parts)]).astype(np.int64),
                          np.concatenate([p.cos_th for p in parts]), np.concatenate([p.r_free for p in parts]),
                          np.concatenate([p.sig_damp for p in parts]), np.concatenate([p.gain for p in parts]))
    _BANKS[k] = bank
    while len(_BANKS) > 8:
        _BANKS.popitem(last=False)
    return bank


def body_kw(cp: Compiled) -> dict:
    """響板・部屋のつまみ(IR のキャッシュに当たるよう量子化する)と響板の版(None = body.BOARD)。"""
    q = lambda v, s=1e-3: round(round(v / s) * s, 6)
    r = cp.room
    return dict(wet=q(r["wet"]), room_size=q(r["room_size"]), lid=q(r["lid"]), width=q(r["width"]),
                brightness=q(r["brightness"], 0.01), warmth_db=q(cp.warmth_db, 0.01), board=cp.board)


def ir_len(cp: Compiled, fs: int) -> int:
    """響板・部屋の IR の長さ [サンプル](残響の尾。export で範囲の後ろに足す)。"""
    import body
    kw = body_kw(cp)
    return len(body._total_ir(fs, kw["wet"], kw["room_size"], kw["lid"], kw["width"], kw["brightness"], 7,
                              kw["warmth_db"], kw["board"]))


def _trim_ir_cache():
    """IR の表を IR_CACHE_MAX 件まで減らす。body._CACHE は取り出すたびに後ろへ回すので、前から捨てると長く使っていない順
    (LRU)。1 音ずつの補正の FIR は別の表(body._NOTE_FIX_CACHE。body の中で数を抑える)なので、ここでは数えない
    (以前は同じ表で先に入れたものから捨てていて、24 平均律の曲で FIR が 48 件を超えると、響板の IR を毎回作り直した)。"""
    import body
    while len(body._CACHE) > IR_CACHE_MAX:
        try:
            body._CACHE.popitem(last=False)
        except KeyError:
            break


class Mixed(NamedTuple):
    """mix_and_finish の戻り値(名前でも、4 つに分けても受けられる)。F_audio・N は響板の版(cp.board)で作ったもの。"""
    y: np.ndarray        # 本番の音(ステレオ float32。CAL_GAIN・gain_db をかけたもの)
    F_audio: np.ndarray  # 音にする力(弦の bridge_coupling の合計 + アクション・鍵の底・離鍵の音)
    F_sym: np.ndarray    # 共鳴弦の力
    N: np.ndarray        # アクションのノイズ(ステレオ。響板を通さない。body.action_noise)


def _audio_forces(cp: Compiled, plan: Plan, cache: StringCache, raw=True):
    """キャッシュの弦 → (F_raw(raw=False なら None), F_audio, N)。F_audio・N は響板の版(cp.board)で作る。"""
    from body import add_action_force, add_action_noise, add_release_force, bridge_coupling
    fs, n, board = plan.fs, plan.n, cp.board
    F_raw = np.zeros(n) if raw else None
    F_audio = np.zeros(n)
    N = np.zeros((n, 2))
    for jb in plan.jobs:
        x = cache.get(jb.key)
        if x is None:
            raise KeyError(f"弦がキャッシュにない(鍵 {jb.cn.key})")
        x = bend_warp(x.astype(np.float64), jb.i0, cp.bend, fs)
        m = min(len(x), n - jb.i0)
        if raw:
            F_raw[jb.i0:jb.i0 + m] += x[:m]
        F_audio[jb.i0:jb.i0 + m] += bridge_coupling(x, jb.f0r, fs=fs, board=board)[:m]
        add_action_force(F_audio, jb.i0, jb.f0r, jb.cn.speed, fs, board)   # 響板 v4: アクションの音(響板を通す分)
        add_action_noise(N, jb.i0, jb.f0r, jb.cn.speed, fs, board)   # 〃(響板を通さず左右に広がる分)
        add_release_force(F_audio, jb.i0 + max(1, int(round(jb.cn.dur * fs))), jb.f0r, fs, board)   # 離鍵の音
    return F_raw, F_audio, N


def mix_and_finish(cp: Compiled, plan: Plan, cache: StringCache, sym_cache=None) -> Mixed:
    """キャッシュにそろった弦から、共鳴弦・響板・部屋まで。→ Mixed(y, F_audio, F_sym, N)。
    以前は 3 つ(y, F_audio, F_sym)を返していて、N を足したときに 3 つで受けていたところ(tests_bend.py)が落ちた。
    sym_cache: 前の版の (sym_sig, F_audio, F_sym, N, 響板の版)。sym_sig が同じなら共鳴弦の段(F_sym)を使い回し、
    響板の版も同じなら F_audio・N も使い回す(響板の版だけ違えば、弦のキャッシュから F_audio・N だけ作り直す)。"""
    import perform
    fs, n = plan.fs, plan.n
    if sym_cache is not None and sym_cache[0] == plan.sym_sig:
        F_sym = sym_cache[2]
        if len(sym_cache) > 4 and sym_cache[4] == cp.board:
            F_audio, N = sym_cache[1], sym_cache[3]
        else:
            _, F_audio, N = _audio_forces(cp, plan, cache, raw=False)
    else:
        F_raw, F_audio, N = _audio_forces(cp, plan, cache)
        if len(cp.string_f0s) and plan.jobs:
            bank = string_bank(cp.string_f0s, cp.string_voicing, fs, cp.mistune, tone_version(cp.tone))
            threads.apply_numba()
            F_sym = perform.sympathetic_part(F_raw, bank, plan.engage, plan.gate, fs, cp.resonance)
        else:
            F_sym = np.zeros(n)
    y = finish_body(cp, F_audio, F_sym, fs, N)
    return Mixed(y, F_audio, F_sym, N)


def finish_body(cp: Compiled, F_audio, F_sym, fs, N=None):
    import perform
    y = perform.body_part(F_audio, F_sym, fs, N=N, tail=True, **body_kw(cp))
    _trim_ir_cache()
    return (y * (CAL_GAIN * 10 ** (cp.gain_db / 20))).astype(np.float32)


def render_offline(cp: Compiled, fs: int, cache: StringCache | None = None, pool=None):
    """1 回で全部(テスト・較正用)。→ (ステレオ float32, Plan)"""
    cache = cache if cache is not None else StringCache()
    plan = make_plan(cp, fs)
    own = pool is None
    pool = pool or ThreadPoolExecutor(threads.count())
    todo = {}
    for jb in plan.jobs:
        if jb.key not in cache and jb.key not in todo:
            todo[jb.key] = pool.submit(render_string, jb, fs)
            cache.misses += 1
        else:
            cache.hits += 1
    for k, f in todo.items():
        cache.put(k, f.result())
        cache.renders += 1
    if own:
        pool.shutdown()
    return mix_and_finish(cp, plan, cache).y, plan


# ----------------------------------------------------------------------------
# 版ごとの差分(変更より前は音が同じ)
# ----------------------------------------------------------------------------
def _pedal_diff(a, b):
    """階段 a, b([(秒, 値)])が最初に違う時刻(同じなら None)。"""
    ts = sorted({t for t, _ in a} | {t for t, _ in b})

    def val(pts, t):
        v = 0.0
        for tt, vv in pts:
            if tt <= t:
                v = vv
            else:
                break
        return v
    for t in ts:
        if val(a, t) != val(b, t):
            return t
    return None


def _bend_diff(a, b):
    """ベンドの曲線 a, b((秒, セント)。間は直線、端より外は端の値)が最初に違いはじめる時刻(同じなら None)。
    折れ線どうしなので、両方の折れ点で値が同じなら全部同じ。最初に違う折れ点の1つ前の折れ点から違いうる。"""
    if tuple(a) == tuple(b):
        return None
    ts = sorted({t for t, _ in a} | {t for t, _ in b})

    def val(pts, t):
        if not pts:
            return 0.0
        return float(np.interp(t, [p[0] for p in pts], [p[1] for p in pts]))
    prev = None
    for t in ts:
        if val(a, t) != val(b, t):
            return 0.0 if prev is None else prev   # 最初の折れ点から違えば、それより前(端の値)も違う
        prev = t
    return None


def change_time(old: Compiled | None, new: Compiled):
    """old → new で音が変わる最初の時刻 [s](0 = 全部、None = 変わらない)と、響板・部屋のつまみだけの変更か。
    これより前は前の版の本番をそのまま使う(_render_rev の valid_n)ので、早めに言うぶんには音は変わらない。
    - 音符: 変わった音符の打鍵の時刻から、先触れ(鍵の底の音・アクションのノイズ。打鍵より前から鳴る。body.max_pre_s、
      今の既定で最大 53 ms)の分だけ前。以前は打鍵の時刻そのままで、先触れの分だけ前の版の音が残った
    - 置ける高さの格子(pitch_grid)が変わったら全部: 音符の弦(同じ弦の重なりの切り方・仕込み)とソステヌートのつかみ方
      (hold_keys)が変わりうる。以前は比べていなかった
    - 音色の版・弦の非線形(CNote.tone)が変わったら全部(弦を全部計算し直す)。響板の版(Compiled.board)はつまみと同じ
      (響板・部屋の段だけ。body_kw に入る)
    - つまみ(響板・部屋・響板の版・gain)が変わったら全部。音符も変わっていれば、つまみだけの扱い(前の本番を鳴らして
      操作が止まるのを待つ)にはしない。以前は音符の時刻を返していて、それより前を前の版(古い部屋・響板)の本番のまま
      final として出していた
    残っている例外: アクションのノイズの部屋の響きの量は曲全体のエネルギーで決める(body.action_audio)ので、後ろの音符を
    変えると前の響きの量もごくわずかに変わる(ここでは数えない)"""
    import body
    if old is None:
        return 0.0, False
    if (old.tuning_sig != new.tuning_sig or old.resonance != new.resonance or old.mistune != new.mistune
            or old.tone != new.tone or not np.array_equal(old.string_voicing, new.string_voicing)
            or old.grid != new.grid or old.offsets != new.offsets):
        return 0.0, False
    ts = []
    from collections import Counter
    ca = Counter(n.sig() for n in old.notes)
    cb = Counter(n.sig() for n in new.notes)
    pre = body.max_pre_s(new.board)   # 響板の版が違えば、下の knobs で全部になる
    for s in (ca - cb) + (cb - ca):
        ts.append(max(0.0, s[1] - pre))
    for a, b in ((old.sustain, new.sustain), (old.soft, new.soft), (old.sostenuto, new.sostenuto)):
        t = _pedal_diff(a, b)
        if t is not None:
            ts.append(t)
    # ベンド: 出力の時刻 t までの音は t までのベンドだけで決まる(τ は積分)ので、変わりはじめる時刻から先だけ変わる
    t = _bend_diff(old.bend, new.bend)
    if t is not None:
        ts.append(t)
    knobs = body_kw(old) != body_kw(new) or old.gain_db != new.gain_db
    if knobs:
        return 0.0, not ts
    if ts:
        return min(ts), False
    return None, False


# ----------------------------------------------------------------------------
# 状態(status の中身)
# ----------------------------------------------------------------------------
@dataclass
class Status:
    rev: int | None = None
    notes: dict = field(default_factory=dict)
    coverage: list = field(default_factory=list)
    pending: int = 0
    eta_s: float | None = None
    version: int = 0


class Renderer:
    """計算のスレッド。submit(rev, compiled) で新しい版を渡す(古い計算は捨てる)。

    on_buffer(buf, rev): 再生用のバッファが変わったとき(計算のスレッドから呼ぶ)
    on_error(msg): render_error など(計算のスレッドから呼ぶ)
    """

    def __init__(self, fs: int, on_buffer=None, on_error=None, string_cache_bytes=1 << 30):
        self.fs = int(fs)
        self.cache = StringCache(string_cache_bytes)
        self._aud_gen = 0                  # 仕込んだ音の試聴(audition_final)の通し番号。新しいものが来たら古いものは鳴らさない
        self._aud_lock = threading.Lock()
        self.drafts = DraftBank(self.fs)
        self.pool = ThreadPoolExecutor(threads.count(), thread_name_prefix="strings")
        self.on_buffer = on_buffer or (lambda buf, rev: None)
        self.on_error = on_error or (lambda msg: None)
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._latest = None          # (rev, Compiled)
        self._stop = False
        self.status = Status()
        self.cp: Compiled | None = None      # 計算中・計算済みの版
        self.rev = None
        self.final = None                    # (rev, ステレオ float32)。今の版の本番
        self.final_end = None                # (rev, その版の Plan.strings_end)。final より先に置く(TAKE が余韻の長さに使う)
        self.buffer = None                   # 再生用のバッファ
        self.buffer_segs = []                # その区間ごとの状態 [(a, b, "final" | "draft" | "stale" | "empty")]
        self.buffer_cp = None                # その版の Compiled
        self.buffer_complete = False         # その版の本番がそろった(共有バッファで、データより後ろも本番の無音にする)
        self._prev = None                    # 前に本番ができた版 (Compiled, audio)
        self._sym_cache = None               # (sym_sig, F_audio, F_sym, N, 響板の版)
        self.focus_s = 0.0                   # 先に計算したい時刻(再生位置・画面の左端)
        self.rate = {"strings": 40.0, "sym": 0.06, "body": 0.01}  # 弦: 音の秒 / 壁時計の秒。共鳴弦・響板: 壁時計 / 音の秒
        self.timings = []                    # [(rev, 段, 秒)](測定用)
        self._final_event = threading.Event()
        self._running = set()                # 弦を計算中の鍵
        self._inflight = {}                  # 鍵 → Future(待っている・計算中の弦。版をまたいで使い回す)
        self.failed = None                   # (rev, メッセージ)。計算に失敗した版
        self._seq = 0                        # submit の通し番号(同じ rev が2回来ても計算し直す)
        self._cur_seq = 0                    # 計算中の通し番号
        self._th = threading.Thread(target=self._loop, name="render", daemon=True)
        self._th.start()

    # --- 外から ----------------------------------------------------------
    def submit(self, rev: int, cp: Compiled):
        with self._cv:
            self._seq += 1
            self._latest = (rev, cp, self._seq)
            self.final = None
            self._final_event.clear()
            self._cv.notify()

    def close(self):
        with self._cv:
            self._stop = True
            self._cv.notify()
        self._th.join(timeout=5)
        self.pool.shutdown(wait=False, cancel_futures=True)

    def latest_rev(self):
        with self._lock:
            return None if self._latest is None else self._latest[0]

    def _stale(self, rev=None):
        """今計算している版より新しいものが来たか(rev は読みやすさのためだけ。比べるのは通し番号)。"""
        with self._lock:
            return self._stop or (self._latest is not None and self._latest[2] != self._cur_seq)

    def final_for(self, rev):
        f = self.final
        return f[1] if f is not None and f[0] == rev else None

    def wait_final(self, timeout=None):
        return self._final_event.wait(timeout)

    # --- 状態 ------------------------------------------------------------
    def _set_status(self, **kw):
        with self._lock:
            for k, v in kw.items():
                setattr(self.status, k, v)
            self.status.version += 1

    def snapshot(self) -> Status:
        with self._lock:
            s = self.status
            return Status(s.rev, dict(s.notes), list(s.coverage), s.pending, s.eta_s, s.version)

    # --- 計算のループ --------------------------------------------------------
    def _loop(self):
        threads.apply_numba()
        while True:
            with self._cv:
                while not self._stop and (self._latest is None or self._latest[2] == self._cur_seq):
                    self._cv.wait()
                if self._stop:
                    return
                rev, cp, seq = self._latest
                self._cur_seq = seq
            try:
                self._render_rev(rev, cp)
            except Exception as e:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                self.failed = (rev, f"{type(e).__name__}: {e}")
                self.on_error({"type": "error", "code": "render_error", "message": self.failed[1], "rev": rev})

    def _render_rev(self, rev, cp: Compiled):
        fs = self.fs
        self.drafts.mistune, self.drafts.tone, self.drafts.board = cp.mistune, cp.tone, cp.board
        t_start = time.perf_counter()
        prev_cp, prev_audio = self._prev if self._prev is not None else (None, None)
        t_c, knobs_only = change_time(prev_cp, cp)
        if prev_audio is None:
            t_c = 0.0
        self.cp, self.rev = cp, rev
        self.final = None
        plan = make_plan(cp, fs)
        valid_n = len(prev_audio) if (prev_audio is not None and t_c is None) else (
            0 if prev_audio is None else max(0, (sample_of(t_c, fs) // 64) * 64 - 64))
        ctx = _Ctx(rev, cp, plan, prev_audio, valid_n)

        if t_c is None and prev_audio is not None and all(jb.key in self.cache for jb in plan.jobs):
            # 音の変わらない変更(拍子・知らない項目など)・つなぎ直し: 前の本番がそのまま今の版の本番
            self.final_end = (rev, plan.strings_end)
            self.final = (rev, prev_audio)
            self._prev = (cp, prev_audio)
            ctx.final = prev_audio
            self._publish(ctx)
            self._final_event.set()
            return

        # 1) 状態の初め(full)と、下書きの再生用バッファ
        if knobs_only:
            # つまみだけ: 前の本番(stale)を鳴らしながら、操作が止まるのを待つ
            ctx.use_draft = False
            self._publish(ctx)
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < KNOB_SETTLE_S:
                if self._stale(rev):
                    return
                time.sleep(0.02)
        else:
            self._publish(ctx)
            if any(self.drafts.can_play(jb.cn.f0, jb.cn.vel, jb.cn.voicing) for jb in plan.jobs):
                ctx.draft = self._draft_mix(cp, plan)
                if self._stale(rev):
                    return
                self._publish(ctx)

        # 2) 弦(近いものから)
        todo = [jb for jb in plan.jobs if jb.key not in self.cache]
        todo.sort(key=lambda jb: (jb.cn.t < self.focus_s - 0.5, abs(jb.cn.t - self.focus_s)))
        futs = {}
        seen = set()
        for jb in todo:
            if jb.key in seen:
                continue
            seen.add(jb.key)
            with self._lock:
                # 前の版のために走っている(か待っている)同じ弦があれば、それを待つ
                f = self._inflight.get(jb.key)
                if f is None or f.cancelled():
                    f = self.pool.submit(self._string_task, jb)
                    self._inflight[jb.key] = f
            futs[f] = jb.key
        self.cache.hits += len(plan.jobs) - len(todo)
        self.cache.misses += len(todo)
        t0 = time.perf_counter()
        notes_s = sum(jb.dur_n for jb in todo) / fs
        last_pub = 0.0
        while futs:
            done, _ = wait(list(futs), timeout=0.05, return_when=FIRST_COMPLETED)
            for f in done:
                futs.pop(f)
                exc = f.exception()
                if exc is not None:
                    for g in futs:
                        g.cancel()
                    raise exc
            if self._stale(rev):
                for g in futs:
                    g.cancel()   # 始まっていないものは捨てる(走っているものは終わればキャッシュに入る)
                return
            now = time.perf_counter()
            if now - last_pub > 0.1:
                last_pub = now
                self._publish(ctx, buffer=False)
        dt = time.perf_counter() - t0
        if notes_s > 0.5 and dt > 0:
            self.rate["strings"] = 0.5 * self.rate["strings"] + 0.5 * notes_s / dt
        self.timings.append((rev, "strings", dt))
        ctx.strings_done = True
        self._publish(ctx, buffer=False)
        if self._stale(rev):
            return

        # 3) 共鳴弦・響板・部屋
        t0 = time.perf_counter()
        reuse = self._sym_cache is not None and self._sym_cache[0] == plan.sym_sig
        mixed = mix_and_finish(cp, plan, self.cache, self._sym_cache)
        y = mixed.y
        dt = time.perf_counter() - t0
        secs = plan.n / fs
        if secs > 1:
            k = "body" if reuse else "sym"
            self.rate[k] = 0.5 * self.rate[k] + 0.5 * dt / secs
        self.timings.append((rev, "body" if reuse else "sym+body", dt))
        if self._stale(rev):
            return
        self._sym_cache = (plan.sym_sig, mixed.F_audio, mixed.F_sym, mixed.N, cp.board)
        self.final_end = (rev, plan.strings_end)
        self.final = (rev, y)
        self._prev = (cp, y)
        ctx.final = y
        self._publish(ctx)
        self.timings.append((rev, "total", time.perf_counter() - t_start))
        self._final_event.set()

        # 4) 手が空いたら下書き(使っている鍵 × 5 段)
        items = []
        for jb in plan.jobs:
            lo, hi, _ = bracket(jb.cn.vel)
            kf = cp.key_f0[jb.cn.key]
            items += [(kf, lo, jb.cn.voicing), (kf, hi, jb.cn.voicing)]
        for jb in plan.jobs:
            kf = cp.key_f0[jb.cn.key]
            items += [(kf, lv, jb.cn.voicing) for lv in LEVELS]
        miss = self.drafts.missing(items)
        i = 0
        while i < len(miss) and not self._stale(rev):
            batch = miss[i:i + 2 * threads.count()]
            for f in [self.pool.submit(self.drafts.render, *it) for it in batch]:
                f.result()
            i += len(batch)

    def _string_task(self, jb: Job):
        try:
            if jb.key in self.cache:
                return
            with self._lock:
                self._running.add(jb.key)
            x = render_string(jb, self.fs)
            self.cache.put(jb.key, x)
            self.cache.renders += 1
        finally:
            with self._lock:
                self._running.discard(jb.key)
                self._inflight.pop(jb.key, None)

    def _draft_mix(self, cp: Compiled, plan: Plan):
        import perform
        from body import add_action_force, add_action_noise, add_release_force
        F = np.zeros(plan.n)
        N = np.zeros((plan.n, 2))
        board = cp.board
        for jb in plan.jobs:
            x = self.drafts.note_force(jb.cn.f0, jb.cn.vel, jb.cn.voicing, jb.hold_n)
            if x is None:
                continue
            x = bend_warp(x, jb.i0, cp.bend, self.fs)
            m = min(len(x), plan.n - jb.i0)
            F[jb.i0:jb.i0 + m] += x[:m]
            add_action_force(F, jb.i0, jb.f0r, jb.cn.speed, self.fs, board)   # 本番と同じアクションの音
            add_action_noise(N, jb.i0, jb.f0r, jb.cn.speed, self.fs, board)
            add_release_force(F, jb.i0 + max(1, int(round(jb.cn.dur * self.fs))), jb.f0r, self.fs, board)
        y = perform.body_part(F, np.zeros(plan.n), self.fs, N=N, tail=True, **body_kw(cp))
        return (y * (CAL_GAIN * 10 ** (cp.gain_db / 20))).astype(np.float32)

    def audition_final(self, cp: Compiled | None, key, cents, vel, len_s):
        """仕込んだ音の試聴(audition の final: true)。下書きではなく、その鍵の本物の弦(仕込み・整音・調律の狂い・
        tone(音色の版・弦の非線形も)・音律込み。共鳴弦なし・ソフトペダルなし)をその場で計算し、響板・部屋(響板の版も)を通す。弦は self.cache に入れるので、
        同じ試聴の 2 回目からはすぐ鳴る。計算中に新しい試聴が来たら、古いほうは鳴らさない(None)。鳴らない鍵も None。"""
        import perform
        from midi_io import velocity_to_speed
        from .project import CNote, voicing_at
        fs = self.fs
        with self._aud_lock:
            self._aud_gen += 1
            gen = self._aud_gen
        kf = cp.key_f0.get(key) if cp is not None else 440.0 * 2 ** ((key - 69) / 12)
        if kf is None:
            return None
        f0 = kf * 2 ** (cents / 1200)
        voicing = voicing_at(cp.voicing, key) if cp is not None else 0.0
        preps = cp.preps_for(key, cents) if cp is not None else ()   # その鍵 + cents が鳴る弦の仕込み(§8.13)
        mis = cp.mistune if cp is not None else (1.0, 0)
        tone = cp.tone if cp is not None else ()
        cn = CNote("audition", -1, key, 0.0, 0.0, 0.0, float(len_s), f0, float(cents), int(vel),
                   velocity_to_speed(int(vel)), preps, voicing, 0.0, mis, tone)
        f0r = round_f0(f0)
        hold_n = int(max(0.02, len_s) * fs)
        free = int(free_len_s(f0r, tone) * fs)
        rel = int(release_len_s(tone) * fs)
        if hold_n + int(RELEASE_S * fs) >= free:   # make_plan と同じ決め方
            hold_n, dur_n = None, free
        else:
            dur_n = hold_n + rel
        k = string_key(f0r, cn.vel, hold_n, dur_n, preps, voicing, 0.0, fs, mis, tone)
        x = self.cache.get(k)
        if x is None:
            x = render_string(Job(cn, 0, hold_n, dur_n, None if hold_n is None else hold_n / fs, f0r, k), fs)
            self.cache.put(k, x)
            self.cache.renders += 1
        if gen != self._aud_gen:
            return None   # もっと新しい試聴が来た
        from body import (action_force, action_noise, add_action_force, add_action_noise, add_release_force,
                          bridge_coupling, key_force)
        board = cp.board if cp is not None else None   # 響板の版(None = body.BOARD)
        F = bridge_coupling(x.astype(np.float64), f0r, fs=fs, board=board)
        pres = [a[0] for a in (action_noise(f0r, cn.speed, fs, board), action_force(f0r, cn.speed, fs, board),
                               key_force(f0r, cn.speed, fs, board)) if a is not None]
        N = None
        if pres:   # 先触れのぶん前を空ける
            pre = max(pres)
            F = np.concatenate([np.zeros(pre), F])
            N = np.zeros((len(F), 2))
            add_action_force(F, pre, f0r, cn.speed, fs, board)
            add_action_noise(N, pre, f0r, cn.speed, fs, board)
            add_release_force(F, pre + int(max(0.02, len_s) * fs), f0r, fs, board)
        kw = body_kw(cp) if cp is not None else {}
        gain = CAL_GAIN * 10 ** ((cp.gain_db if cp is not None else 0.0) / 20)
        y = perform.body_part(F, np.zeros(len(F)), fs, N=N, tail=True, **kw)
        if gen != self._aud_gen:
            return None
        return (y * gain).astype(np.float32)

    def audition_audio(self, cp: Compiled | None, key, cents, vel, len_s):
        """試聴の音(下書き)。下書きがなければその場で作る(呼んだスレッドで)。→ ステレオ float32。鳴らない鍵は None"""
        import perform
        from .project import voicing_at
        fs = self.fs
        kf = cp.key_f0.get(key) if cp is not None else 440.0 * 2 ** ((key - 69) / 12)
        if kf is None:
            return None
        voicing = voicing_at(cp.voicing, key) if cp is not None else 0.0
        if cp is not None:
            self.drafts.mistune, self.drafts.tone, self.drafts.board = cp.mistune, cp.tone, cp.board
        f0 = kf * 2 ** (cents / 1200)
        lo, hi, _ = bracket(vel)
        need = [(kf, lv, voicing) for lv in {lo, hi} if not self.drafts.has(kf, lv, voicing)]
        if need:
            with ThreadPoolExecutor(len(need)) as ex:
                list(ex.map(lambda it: self.drafts.render(*it), need))
        x = self.drafts.note_force(f0, vel, voicing, hold_n=int(max(0.02, len_s) * fs))
        kw = body_kw(cp) if cp is not None else {}
        gain = CAL_GAIN * 10 ** ((cp.gain_db if cp is not None else 0.0) / 20)
        y = perform.body_part(x, np.zeros(len(x)), fs, tail=True, **kw)
        return (y * gain).astype(np.float32)

    # --- 再生用のバッファと status ---------------------------------------------
    def _publish(self, ctx: "_Ctx", buffer=True):
        """再生用のバッファ(buffer=True のとき組み立て直す)と status を出す。"""
        if self._stale(ctx.rev):
            return
        if buffer or ctx.cov is None:
            buf, ctx.cov = ctx.compose(self.fs)
            self.buffer = buf
            self.buffer_segs = ctx.segs      # [(a, b, 状態)](サンプル。共有バッファのブロックの状態に使う §6.1)
            self.buffer_complete = ctx.final is not None
            self.buffer_cp = ctx.cp
            self.on_buffer(buf, ctx.rev)
        cov = ctx.cov
        with self._lock:
            running = set(self._running)
        notes = {}
        for nid in list(ctx.cp.silent) + list(ctx.cp.dropped):
            notes[nid] = "silent"
        for jb in ctx.plan.jobs:
            nid = jb.cn.id
            if jb.key in self.cache:
                notes[nid] = "strings_done"
            elif jb.key in running:
                notes[nid] = "rendering"
            elif self.drafts.can_play(jb.cn.f0, jb.cn.vel, jb.cn.voicing):
                notes[nid] = "draft"
            else:
                notes[nid] = "waiting"
        remain_s = sum(jb.dur_n for jb in ctx.plan.jobs if jb.key not in self.cache) / self.fs
        n_left_str = sum(1 for jb in ctx.plan.jobs if jb.key not in self.cache)
        segs = 0 if ctx.final is not None else max(1, math.ceil(ctx.plan.n / seg_frames(self.fs)))
        if ctx.final is not None:
            eta = 0.0
        else:
            secs = ctx.plan.n / self.fs
            eta = remain_s / max(self.rate["strings"], 1e-3) + secs * (self.rate["sym"] + self.rate["body"])
        self._set_status(rev=ctx.rev, notes=notes, coverage=cov, pending=n_left_str + segs,
                         eta_s=round(eta, 2))


class _Ctx:
    """1 つの版の計算の途中経過(再生用のバッファの組み立て)。"""

    def __init__(self, rev, cp, plan, prev_audio, valid_n):
        self.rev, self.cp, self.plan = rev, cp, plan
        self.prev = prev_audio
        self.valid_n = valid_n        # prev のうち今の版でもそのまま使える長さ
        self.draft = None
        self.final = None
        self.use_draft = True
        self.strings_done = False
        self.cov = None
        self.segs = []

    def compose(self, fs):
        """→ (再生用のバッファ, coverage [[拍, 拍, 状態]])"""
        tm = self.cp.tempo
        if self.final is not None:
            n = len(self.final)
            # 共有バッファには、音符のない版も「本番」(無音)として書く。Link のバウンスは本番になるまで待つので、
            # empty のままだと全部のブロックで止まった。画面に送る coverage は empty のまま
            self.segs = [(0, n, "final")]
            return self.final, ([[0.0, round(tm.beat(n / fs), 6), "final"]] if self.plan.jobs else
                                [[0.0, round(tm.beat(n / fs), 6), "empty"]])
        lens = [len(a) for a in (self.draft, self.prev) if a is not None]
        n = max(lens + [self.plan.n])
        S = seg_frames(fs)
        bounds = sorted(set(list(range(0, n, S)) + ([self.valid_n] if 0 < self.valid_n < n else []) + [n]))
        jobs = self.plan.jobs
        src = []   # (a, b, 状態, 配列)
        for a, b in zip(bounds, bounds[1:]):
            sounding = [jb for jb in jobs if jb.i0 < b and jb.i0 + jb.dur_n > a]
            if self.prev is not None and b <= self.valid_n:
                src.append((a, b, "final", self.prev))
            elif self.use_draft and self.draft is not None and a < len(self.draft) and (
                    sounding or np.max(np.abs(self.draft[a:b]), initial=0.0) > 1e-6):
                src.append((a, b, "draft", self.draft))
            elif self.prev is not None and a < len(self.prev):
                src.append((a, b, "stale", self.prev))
            else:
                src.append((a, b, "empty", None))
        buf = np.zeros((n, 2), np.float32)
        xf = int(XFADE_S * fs)
        prev_arr = None
        for a, b, st, arr in src:
            if arr is not None:
                m = min(b, len(arr))
                if m > a:
                    buf[a:m] = arr[a:m]
            if prev_arr is not arr and a > 0:
                # 切り替わり: 前の音から 10 ms でつなぐ
                e = min(a + xf, n)
                w = np.linspace(0.0, 1.0, e - a, dtype=np.float32)[:, None]
                old = np.zeros((e - a, 2), np.float32)
                if prev_arr is not None:
                    mm = min(e, len(prev_arr))
                    if mm > a:
                        old[: mm - a] = prev_arr[a:mm]
                buf[a:e] = old * (1 - w) + buf[a:e] * w
            prev_arr = arr
        self.segs = [(a, b, st) for a, b, st, _ in src]
        cov = []
        for a, b, st, _ in src:
            ba, bb = round(tm.beat(a / fs), 6), round(tm.beat(b / fs), 6)
            if cov and cov[-1][2] == st:
                cov[-1][1] = bb
            else:
                cov.append([ba, bb, st])
        return buf, cov
