"""Scala の音律(.scl)と鍵盤の割り当て(.kbm)を読んで、MIDI ノート番号 → 周波数 [Hz] を決める。

    tu = load_tuning("19edo.scl")                     # .kbm なし: MIDI 60 = 261.6256 Hz から1鍵1段ずつ
    tu = load_tuning("meantone.scl", "a440.kbm")      # .kbm で基準音・割り当てを決める
    tu.hz(69)              # → 周波数 [Hz]。割り当てのない鍵('x')は None
    ms, f0s = tu.keys()    # 88 鍵(21〜108)のうち鳴る鍵と、その周波数(共鳴弦の並びに使う)
    tu = equal_temperament(19)                        # ファイルなしで n 平均律
    tu = stretched(load_tuning("12edo.scl", "a440.kbm"), 1.0)   # ストレッチ調律(下の「ストレッチ」)

書式は Scala の仕様(https://www.huygens-fokker.org/scala/scl_format.html)どおり:
  .scl  ! で始まる行はコメント。1行目 = 説明(空でもよい)、2行目 = 音の数 N、続く N 行が各段の音高。
        '.' を含めばセント、含まなければ比(3/2 や 2)。最後の段が周期(ふつうはオクターブ 2/1)。
        1段目(0 セント = 1/1)は書かない。
  .kbm  割り当ての大きさ m / 最初の鍵 / 最後の鍵 / 中央の鍵(音律の 0 段目を置く鍵)/
        基準の鍵 / 基準の周波数 / 周期にあたる段の番号 / 続く m 行が割り当て(段の番号か 'x')。
        m = 0 なら「1鍵 = 1段」の素直な割り当て。

.kbm がないときは Surge などと同じく、中央の鍵 = 基準の鍵 = MIDI 60、261.6256 Hz(12 平均律の C4)。
12 平均律の .scl ならどの鍵も 440·2^((n−69)/12) とぴったり一致する。

ストレッチ(Tuning(..., stretch=) / stretched(tu, 強さ)):
  弦の倍音はインハーモニシティで高めにずれる(この弦では f_n ≈ n f0 √((1+Bn²)/(1+B)))。調律師はそれに合わせて
  オクターブを 2:1 より広く取る(Railsback カーブ)。ここでは周波数 f → f·2^(c(f)/1200) のゆがみとして入れるので、
  12 平均律でも Scala の音律でも同じように効く(どの音程も、両端の c の差だけ広がる)。基準の鍵(.kbm の基準。
  12 平均律の a440.kbm なら A4 = 440 Hz)は動かさない。c(f) の決め方は Stretch の docstring。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import defaults as _defaults

C4_HZ = 440.0 * 2 ** (-9 / 12)  # 261.6256 Hz


# ----------------------------------------------------------------------------
# 読み込み
# ----------------------------------------------------------------------------
def _lines(text):
    """コメント(! で始まる行)を除いた行。前後の空白は落とす。"""
    return [ln.strip() for ln in text.splitlines() if not ln.lstrip().startswith("!")]


def parse_pitch(tok: str) -> float:
    """.scl の音高の1つ → セント。'701.955' はセント、'3/2' や '2' は比。"""
    tok = tok.strip()
    if "." in tok:
        return float(tok)
    r = Fraction(tok)
    if r <= 0:
        raise ValueError(f"比は正の数でなければならない: {tok}")
    return 1200.0 * math.log2(float(r))


@dataclass
class Scale:
    description: str
    cents: list[float]          # 1段目〜N段目(最後が周期)。0 段目の 0 セントは含めない

    @property
    def size(self) -> int:
        return len(self.cents)

    @property
    def period(self) -> float:
        return self.cents[-1]

    def degree_cents(self, d: int) -> float:
        """d 段目(負でも、周期をまたいでもよい)のセント。"""
        n, r = divmod(d, self.size)
        return n * self.period + (self.cents[r - 1] if r else 0.0)


def parse_scl(text: str) -> Scale:
    ls = _lines(text)
    if len(ls) < 2:
        raise ValueError(".scl が短すぎる(説明と音の数の行が必要)")
    desc, count = ls[0], int(ls[1].split()[0])
    body = [ln for ln in ls[2:] if ln]
    if count < 1 or len(body) < count:
        raise ValueError(f".scl の音の数 {count} に対して音高の行が {len(body)} 行しかない")
    cents = [parse_pitch(ln.split()[0]) for ln in body[:count]]
    if cents[-1] <= 0:
        raise ValueError("最後の段(周期)は 0 セントより大きくなければならない")
    return Scale(desc, cents)


@dataclass
class KeyMap:
    size: int = 0               # 割り当ての大きさ m(0 = 1鍵1段)
    first: int = 0              # 鳴らす鍵の範囲
    last: int = 127
    middle: int = 60            # 音律の 0 段目を置く鍵
    ref_key: int = 60           # 基準の鍵
    ref_hz: float = C4_HZ       # 基準の鍵の周波数
    octave_degree: int = 0      # 割り当てを1周したときに進む段の数(0 なら音律の音の数)
    mapping: list = field(default_factory=list)  # 段の番号か None('x')

    def degree(self, key: int, scale_size: int) -> int | None:
        """鍵 → 音律の段の番号(0 段目 = 中央の鍵)。割り当てのない鍵は None。"""
        off = key - self.middle
        if self.size == 0:
            return off
        n, r = divmod(off, self.size)
        d = self.mapping[r] if r < len(self.mapping) else None
        if d is None:
            return None
        return d + n * (self.octave_degree or scale_size)


def parse_kbm(text: str) -> KeyMap:
    ls = [ln for ln in _lines(text) if ln]
    if len(ls) < 7:
        raise ValueError(".kbm が短すぎる(7 個の設定値が必要)")
    tok = [ln.split()[0] for ln in ls]
    size, first, last, middle, ref_key = (int(t) for t in tok[:5])
    ref_hz, oct_deg = float(tok[5]), int(tok[6])
    mapping = [None if t.lower() == "x" else int(t) for t in tok[7:7 + size]]
    return KeyMap(size, first, last, middle, ref_key, ref_hz, oct_deg, mapping)


# ----------------------------------------------------------------------------
# 鍵 → 周波数
# ----------------------------------------------------------------------------
@dataclass
class Tuning:
    scale: Scale
    kbm: KeyMap = field(default_factory=KeyMap)
    # ストレッチ(Stretch、または強さの数 0〜1)。None か 0 ならなし(周波数は以前とビット単位で同じ)
    stretch: object = None

    def __post_init__(self):
        d = self.kbm.degree(self.kbm.ref_key, self.scale.size)
        if d is None:
            raise ValueError(f"基準の鍵 {self.kbm.ref_key} に段が割り当てられていない('x')")
        self._ref_cents = self.scale.degree_cents(d)
        if isinstance(self.stretch, (int, float)):
            self.stretch = Stretch(float(self.stretch)) if self.stretch else None
        if self.stretch is not None and self.stretch.strength == 0:
            self.stretch = None

    @property
    def name(self) -> str:
        nm = self.scale.description or f"{self.scale.size} 音の音律"
        return nm if self.stretch is None else f"{nm}(ストレッチ {self.stretch.strength:g})"

    def hz(self, key: int) -> float | None:
        if not (self.kbm.first <= key <= self.kbm.last):
            return None
        d = self.kbm.degree(key, self.scale.size)
        if d is None:
            return None
        f = self.kbm.ref_hz * 2 ** ((self.scale.degree_cents(d) - self._ref_cents) / 1200)
        if self.stretch is None:
            return f
        st = self.stretch
        return f * 2 ** ((st.cents(f) - st.cents(self.kbm.ref_hz)) / 1200)

    def keys(self, lo=21, hi=108, fmin=None, fmax=None):
        """lo〜hi の鍵のうち鳴るもの(MIDI 番号の list, 周波数の list)。fmin/fmax で周波数の範囲も絞れる。"""
        ms, fs = [], []
        for m in range(lo, hi + 1):
            f = self.hz(m)
            if f is None or (fmin is not None and f < fmin) or (fmax is not None and f > fmax):
                continue
            ms.append(m)
            fs.append(f)
        return ms, fs


def load_tuning(scl, kbm=None) -> Tuning:
    """ファイルのパスから読む。kbm を省くと MIDI 60 = 261.6256 Hz、1鍵1段。"""
    sc = parse_scl(Path(scl).read_text(encoding="utf-8", errors="replace"))
    km = parse_kbm(Path(kbm).read_text(encoding="utf-8", errors="replace")) if kbm else KeyMap()
    return Tuning(sc, km)


def equal_temperament(n=12, period_cents=1200.0, kbm: KeyMap | None = None) -> Tuning:
    """n 平均律(周期 period_cents を n 等分)。"""
    sc = Scale(f"{n} 平均律", [period_cents * (i + 1) / n for i in range(n)])
    return Tuning(sc, kbm or KeyMap())



# 既定のストレッチの強さ(render_midi の --stretch と、エディタの instrument.stretch を省いたとき)。
# 2026-11-27 の聴き比べで「ストレッチ結構いい」→ 1(計算どおり)。0 にすると以前と同じ平均律そのまま
DEFAULT_STRETCH = _defaults.STRETCH   # 既定の値は defaults.py に書く。実行中に変えて試すときはこの名前に書く


def stretched(tuning: Tuning, strength: float = 1.0, **kw) -> Tuning:
    """tuning にストレッチをかけた写し。kw は Stretch の項目(rule・inharm・fs・partials・tone)。strength 0 でなし。"""
    return replace(tuning, stretch=Stretch(float(strength), **kw) if strength else None)


# ----------------------------------------------------------------------------
# ストレッチ(インハーモニシティに合わせてオクターブを広げる)
# ----------------------------------------------------------------------------
# オクターブの合わせ方: 下の音の周波数 f [Hz] → {k: 重み}。k は「下の音の 2k 倍音 = 上の音の k 倍音」
# (k = 1 が 2:1、2 が 4:2、3 が 6:3)。間は log f で直線に混ぜ、端より外は端のまま。
# "mix" は調律師(と多くの電子調律器)のやり方に近い形:
#   低音(下の音が C2 以下)は 6:3。基音が弱く、聞こえるのは 3〜8 倍音なので、そこをそろえる
#   C3 は 4:2、C4〜C5 は 4:2 と 2:1 の折衷(中音域の和音で両方のうなりを小さく)
#   C6 から上は 2:1(4 倍音は 4 kHz を超えて弱く、基音と 2 倍音しか聞こえない)
OCTAVE_RULES = {
    "mix": [(65.41, {3: 1.0}), (130.81, {2: 1.0}), (261.63, {1: 0.5, 2: 0.5}),
            (523.25, {1: 0.5, 2: 0.5}), (1046.5, {1: 1.0})],
    "2:1": [(440.0, {1: 1.0})],
    "4:2": [(440.0, {2: 1.0})],
    "6:3": [(440.0, {3: 1.0})],
}
# 割り振りのオクターブ C4〜C5(この中は log f で一様に広げる)。A3〜A4 だと、B が A2 → C4 で急に増える分
# A2〜A3 のオクターブの広がりが割り振りのオクターブの傾きを追い越して、F3〜A3 で 0.03 セントほど下がる
TEMPERAMENT_LO = 261.63
_GRID = (3.0, 13.0, 24)  # Δ(f) を前もって計算する log2 f の範囲(8 Hz〜8 kHz)と、1 オクターブあたりの点の数
# Δ(f) をならす幅(格子の点の数。9 点 = 1/3 オクターブ)。弦の格子の細かさ(オーバーサンプリング)が切り替わる
# 音で差分法の倍音が 0.1 セントほど跳ぶので、そのままだとカーブがそこで少し下がる
_SMOOTH = 9


@dataclass(frozen=True)
class Stretch:
    """ストレッチの曲線 c(f) [セント](A4 = 440 Hz で 0)。

    strength : 強さ 0(なし)〜 1(計算どおり)。c にそのままかかる(エディタの「調律」のつまみ用)。2 まで
    rule     : オクターブの合わせ方(OCTAVE_RULES。既定 "mix")
    inharm   : インハーモニシティ B にかける倍率(params.NoteParams.inharm と同じ値にする)
    fs       : 弦を計算するサンプリング周波数(倍音の位置は差分法の格子でも少し変わるので)
    partials : "model" = 弦の差分法の格子の固有振動数(strings.tune_scheme。書き出した音と 0.1 セント以内で
               一致する)、"ideal" = 連続の硬い弦 n f0 √((1+Bn²)/(1+B))(格子の分散で、高い倍音は
               これより低く出る。C5 の 4 倍音で 3 セント、C6 の 2 倍音で 1 セント)
    tone     : 音色の版(params.NoteParams.tone。None なら params.TONE_VERSION)。版で弦の硬さ B が変わるので、
               鳴らす弦と同じ版にする(エンジンはプロジェクトの instrument.tone.version を渡す)

    決め方: 下の音 f と上の音 2f のオクターブに要る広がり Δ(f) を、合わせる倍音どうしが一致する値
    Δ_k(f) = 1200 log2[(r_2k(f) / 2k) / (r_k(2f) / k)](r_n = n 倍音 / 基音)の重み付き平均とし、
    割り振りのオクターブ C4〜C5 の中は log f で一様に、その外は1オクターブずつ順に
    c(2f) = c(f) + Δ(f) で決める(上へも下へも)。どの音でもオクターブがちょうど Δ だけ広い
    (Δ は 1/3 オクターブでならした値。ならす前とは 0.4 セント以内で、ずれが大きいのは合わせ方の重みが折れる
    C5・C6 のあたり)。最後に c(440) = 0 にずらす。
    """
    strength: float = 1.0
    rule: str = "mix"
    inharm: float = 1.0
    fs: int = 44100
    partials: str = "model"
    tone: int | None = None

    def __post_init__(self):
        if not (0.0 <= self.strength <= 2.0):
            raise ValueError(f"ストレッチの強さは 0〜2(1 = 計算どおり): {self.strength}")
        if self.rule not in OCTAVE_RULES:
            raise ValueError(f"知らないオクターブの合わせ方 {self.rule!r}(使えるのは {', '.join(OCTAVE_RULES)})")
        if self.partials not in ("model", "ideal"):
            raise ValueError(f"partials は 'model' か 'ideal': {self.partials!r}")

    def octave_cents(self, f: float) -> float:
        """下の音 f のオクターブに要る広がり Δ(f) [セント](強さ 1 のとき)。"""
        import numpy as np
        from params import defaults_sig
        # 倍音の位置は弦の既定(音色の版の B・格子)で決まるので、その指紋もキャッシュの鍵に入れる(以前は入っておらず、
        # params.TONE_VERSION を書き換えても前の版の Δ を返した)
        xs, ds = _delta_grid(self.rule, float(self.inharm), int(self.fs), self.partials,
                             defaults_sig(("params", "strings")), self.tone)
        return float(np.interp(math.log2(f), xs, ds))

    def _c(self, f: float) -> float:
        x = math.log2(f / TEMPERAMENT_LO)
        n = math.floor(x)
        t = x - n
        base = TEMPERAMENT_LO * 2 ** t                 # 割り振りのオクターブの中の、f と同じ位置の音
        c = t * self.octave_cents(TEMPERAMENT_LO)      # 割り振りのオクターブの下端で 0
        if n > 0:
            c += sum(self.octave_cents(base * 2 ** j) for j in range(n))
        elif n < 0:
            c -= sum(self.octave_cents(base * 2 ** -j) for j in range(1, -n + 1))
        return c

    def raw_cents(self, f: float) -> float:
        """強さ 1 の c(f) [セント](A4 = 440 Hz で 0)。"""
        return self._c(f) - self._c(440.0)

    def cents(self, f: float) -> float:
        """強さをかけた c(f) [セント]。"""
        return self.strength * self.raw_cents(f)


def partial_ratios(f0: float, ns, inharm: float = 1.0, fs: int = 44100, partials: str = "model", tone=None):
    """弦の n 倍音の周波数 / 基音(ns の各 n)。partials・tone(音色の版)は Stretch と同じ。"""
    from params import NoteParams
    p = NoteParams(float(f0), inharm=inharm, tone=tone)
    if partials == "ideal":
        return [n * math.sqrt((1 + p.B * n * n) / (1 + p.B)) for n in ns]
    from strings import internal_params, tune_scheme
    sc = tune_scheme(internal_params(p), fs=fs)

    def f_of(n):
        lam = (4 / sc.h ** 2) * math.sin(n * math.pi * sc.h / 2) ** 2
        arg = (sc.k / 2) * math.sqrt(sc.gamma ** 2 * lam + sc.kappa ** 2 * lam ** 2)
        return 2 * math.asin(min(arg, 1.0)) / sc.k
    f1 = f_of(1)
    return [f_of(n) / f1 for n in ns]


def _rule_weights(rule, f):
    pts = OCTAVE_RULES[rule]
    if f <= pts[0][0]:
        return pts[0][1]
    if f >= pts[-1][0]:
        return pts[-1][1]
    for (fa, wa), (fb, wb) in zip(pts, pts[1:]):
        if fa <= f <= fb:
            u = math.log(f / fa) / math.log(fb / fa)
            w = {k: (1 - u) * v for k, v in wa.items()}
            for k, v in wb.items():
                w[k] = w.get(k, 0.0) + u * v
            return {k: v for k, v in w.items() if v > 0}
    raise AssertionError(f)


@lru_cache(maxsize=32)
def _delta_grid(rule, inharm, fs, partials, sig=None, tone=None):
    """log2 f の格子と、そこでの Δ(f) [セント]。sig は弦の既定の指紋(キャッシュの鍵にするだけ。中では使わない)。
    tone: 音色の版(None なら params.TONE_VERSION)"""
    import numpy as np
    lo, hi, per = _GRID
    xs = np.linspace(lo, hi, int((hi - lo) * per) + 1)
    ds = []
    for x in xs:
        f = 2.0 ** x
        d = 0.0
        for k, w in _rule_weights(rule, f).items():
            r_lo = partial_ratios(f, [2 * k], inharm, fs, partials, tone)[0]
            r_hi = 1.0 if k == 1 else partial_ratios(2 * f, [k], inharm, fs, partials, tone)[0]
            d += w * 1200 * math.log2((r_lo / (2 * k)) / (r_hi / k))
        ds.append(d)
    ds = np.array(ds)
    if _SMOOTH > 1:
        ds = np.convolve(np.pad(ds, _SMOOTH // 2, mode="edge"), np.ones(_SMOOTH) / _SMOOTH, "valid")
    return xs, ds
