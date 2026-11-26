"""Scala の音律(.scl)と鍵盤の割り当て(.kbm)を読んで、MIDI ノート番号 → 周波数 [Hz] を決める。

    tu = load_tuning("19edo.scl")                     # .kbm なし: MIDI 60 = 261.6256 Hz から1鍵1段ずつ
    tu = load_tuning("meantone.scl", "a440.kbm")      # .kbm で基準音・割り当てを決める
    tu.hz(69)              # → 周波数 [Hz]。割り当てのない鍵('x')は None
    ms, f0s = tu.keys()    # 88 鍵(21〜108)のうち鳴る鍵と、その周波数(共鳴弦の並びに使う)
    tu = equal_temperament(19)                        # ファイルなしで n 平均律

書式は Scala の仕様(https://www.huygens-fokker.org/scala/scl_format.html)どおり:
  .scl  ! で始まる行はコメント。1行目 = 説明(空でもよい)、2行目 = 音の数 N、続く N 行が各段の音高。
        '.' を含めばセント、含まなければ比(3/2 や 2)。最後の段が周期(ふつうはオクターブ 2/1)。
        1段目(0 セント = 1/1)は書かない。
  .kbm  割り当ての大きさ m / 最初の鍵 / 最後の鍵 / 中央の鍵(音律の 0 段目を置く鍵)/
        基準の鍵 / 基準の周波数 / 周期にあたる段の番号 / 続く m 行が割り当て(段の番号か 'x')。
        m = 0 なら「1鍵 = 1段」の素直な割り当て。

.kbm がないときは Surge などと同じく、中央の鍵 = 基準の鍵 = MIDI 60、261.6256 Hz(12 平均律の C4)。
12 平均律の .scl ならどの鍵も 440·2^((n−69)/12) とぴったり一致する。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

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

    def __post_init__(self):
        d = self.kbm.degree(self.kbm.ref_key, self.scale.size)
        if d is None:
            raise ValueError(f"基準の鍵 {self.kbm.ref_key} に段が割り当てられていない('x')")
        self._ref_cents = self.scale.degree_cents(d)

    @property
    def name(self) -> str:
        return self.scale.description or f"{self.scale.size} 音の音律"

    def hz(self, key: int) -> float | None:
        if not (self.kbm.first <= key <= self.kbm.last):
            return None
        d = self.kbm.degree(key, self.scale.size)
        if d is None:
            return None
        return self.kbm.ref_hz * 2 ** ((self.scale.degree_cents(d) - self._ref_cents) / 1200)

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
