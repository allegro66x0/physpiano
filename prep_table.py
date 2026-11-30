"""プリペアドピアノの仕込み表(preparation table)を読んで、鍵 → Prep の tuple を決める。

    tab = load_prep_table("preps/cage_mid.toml")
    tab.preps(62)          # → (Prep(...), ...)。何も仕込んでいない鍵は ()
    tab.mapping            # {MIDI 番号: (Prep, ...)}
    python prep_table.py preps/cage_mid.toml      # 表の中身を鍵ごとに一覧する(書いた表の確認用)
    python prep_table.py --objects-json           # 物体のプリセットの一覧を preps/objects.json に書き出す(画面が読む)
    python render_midi.py song.mid out.wav --prep preps/cage_mid.toml

実物のプリペアドピアノ(ケージなど)と同じく、物体は「鍵」に付く。周波数ではない。
--scl / --kbm で音律を変えても、同じ鍵には同じ物体が同じ x/L に挟まる(弦が張り替わるのではなく、
調律が変わるだけ)。

■ 書式: TOML(Python 3.11 の tomllib で読める)
  JSON ではなく TOML にした理由:
    - コメント(#)が書ける。仕込み表は「なぜここに挟むか」のメモと一緒に手で書くもの
    - 1行1仕込みの表が書きやすい(`[[prep]]` か、インラインの表 `{ keys = "C4", object = "bolt" }`)
    - 末尾のカンマ・キーの引用符で手書きの間違いが起きにくく、1e-4 のような数もそのまま書ける
    - 標準ライブラリだけで読める(追加の依存なし)

  例:
    name = "ケージ風(中音域)"          # 表の名前(省略可)
    category = "piece"                  # 種類(省略可): "basic"(一般的)/ "piece"(有名曲風)/ "sample"(音のサンプル)
    summary = "..."                     # 一覧に出す短い説明(省略可)
    description = "..."                 # 説明(省略可)

    # 自分のプリセット(省略可)。base の値を元に、書いたものだけ変える
    [presets.loose_bolt]
    base = "bolt"
    gap = 8e-5

    [[prep]]
    keys = "D4"                # 鍵(下の「鍵の指定」)
    object = "bolt"            # プリセットの名前(下の一覧か、[presets] で作ったもの)
    pos = 0.17                 # 弦の上の位置 x/L(省くとプリセットの位置)
    # mass = 3e-3              # パラメータを書けばプリセットの値を上書き(省くとプリセットの値)

    prep = [ ... ] とインラインの表の配列で書いてもよい(TOML では同じもの)。

  [[prep]] の項目:
    keys    (必須)鍵。MIDI 番号(60)、音名("C4", "F#3", "Bb2", "C-1")、範囲("C2-B2", "36-47")、
            それらのリスト(["C4", "E4", 67, "A2-C3"])。C4 = 60(中央のド)、A0 = 21、C8 = 108。
            範囲は両端を含む。# / ♯ はシャープ、b / ♭ はフラット(重ねてもよい: "Ebb4")
    object  (必須)プリセットの名前
    pos     位置 x/L(0 = 鍵盤側の端(アグラフ・カポ)、1 = 駒の端)。0 < pos < 1。ハンマーは約 0.12
    strings どの弦に挟むか。"all"(既定)か、1 から数えた弦の番号のリスト([1, 2])。下の「複弦」
    パラメータ 物体の種類で書けるものが決まる(下の表)。書かなければプリセットの値

  1つの鍵に複数の行が当たれば、物体は全部付く(ゴム + ボルトのように重ねられる)。

■ 物体の種類とパラメータ(params.Prep の意味と単位そのまま)
    rubber(ゴム・フェルト)  弦の1点を地面へのばね・ダンパーで押さえる
        K [N/m] 地面へのばね(≥ 0)/ R [N·s/m] 地面へのダンパー(≥ 0)
    weight(重り・固定したネジ) 弦に質量がくっつく(遊びなし)。倍音が整数倍からずれて金属的に
        mass [kg](> 0)/ Kc [N/m^alpha] 接触の硬さ(> 0)/ Rc [N·s/m] 接触の減衰(≥ 0)/ alpha 非線形性(1〜4)
    bolt(ボルト・ワッシャー)  遊びのある質量。当たったり離れたりしてビビる
        weight の4つ + gap [m] 遊び(> 0)

■ 複弦(1音 2〜3 本)
  実物では弦ごとに違うもの(1本だけにボルト、2本にゴム、など)を挟むので、strings で弦を指定できる。
  番号は 1 から、低くずらした弦から順(strings.unison_layout の並び)。Prep.strings に入り、
  strings.render_note がその弦にだけ置く。弦の本数は鍵の周波数で決まる(params.n_strings_for。
  12 平均律で A0〜D#1 は 1 本、E1〜F2 は 2 本、F#2 から上は 3 本)。本数より大きい番号は無視される(12 平均律で数えて、そうなる鍵があれば notices に注意を入れる。
  音律を変えると本数が変わることもあるので、エラーにはしない)。

書式の間違い(知らない項目・種類・プリセット、範囲外の位置や値、読めない音名)は PrepTableError
(ValueError)にして、ファイル名・何行目の仕込みか・どう直せばよいかを書く。
"""
from __future__ import annotations

import difflib
import math
import re
import sys
import tomllib
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from params import Prep

# ----------------------------------------------------------------------------
# 物体の種類とプリセット
# ----------------------------------------------------------------------------
KINDS = {
    "rubber": ("ゴム", ("K", "R")),
    "weight": ("重り", ("mass", "Kc", "Rc", "alpha")),
    "bolt": ("ボルト", ("mass", "Kc", "Rc", "alpha", "gap")),
}
_ALL_PARAMS = ("K", "R", "mass", "Kc", "Rc", "alpha", "gap")

# 値の検査: (下限, 下限を含むか, 上限)。上限は「物理的にありえない・桁の書き間違い」を弾くための目安
_LIMITS = {
    "K": (0.0, True, 1e8),
    "R": (0.0, True, 1e3),
    "mass": (0.0, False, 0.1),
    "Kc": (0.0, False, 1e9),
    "Rc": (0.0, True, 1e3),
    "alpha": (1.0, True, 4.0),
    "gap": (0.0, False, 1e-2),
}
_UNITS = {"K": "N/m", "R": "N·s/m", "mass": "kg", "Kc": "N/m^alpha", "Rc": "N·s/m", "alpha": "", "gap": "m"}


@dataclass(frozen=True)
class Preset:
    """名前付きの既定値。kind = 物体の種類、pos = 既定の位置、params = その種類のパラメータ。"""
    kind: str
    pos: float
    params: dict = field(default_factory=dict)
    note: str = ""

    def to_prep(self, pos=None, **over) -> Prep:
        return Prep(pos=self.pos if pos is None else pos, **{**self.params, **over})


# demo.py の 04 番の値を基準に、軽い・重い・ゆるいなどの段を付けた
PRESETS: dict[str, Preset] = {
    # ゴム・フェルト(地面へのばね・ダンパー)
    "rubber": Preset("rubber", 0.31, {"K": 3e4, "R": 0.8}, "ゴムを挟む。こもった短い音、倍音の一部が消える"),
    "rubber_soft": Preset("rubber", 0.31, {"K": 8e3, "R": 0.5}, "柔らかいゴム。こもり方が弱い"),
    "rubber_hard": Preset("rubber", 0.31, {"K": 1.5e5, "R": 1.0}, "硬く押さえる。その点が節になる倍音が残る"),
    "felt": Preset("rubber", 0.31, {"K": 2e3, "R": 2.0}, "フェルト・布。主に減衰(消音)"),
    # 重り(遊びのない質量)
    "weight": Preset("weight", 0.23, {"mass": 4e-3, "Kc": 3e5, "Rc": 0.05},
                     "ネジ・重りを固定。倍音がずれてガムランのような金属音"),
    "screw": Preset("weight", 0.23, {"mass": 4e-3, "Kc": 3e5, "Rc": 0.05}, "weight と同じ(名前の別名)"),
    "screw_light": Preset("weight", 0.23, {"mass": 1.5e-3, "Kc": 2e5, "Rc": 0.05}, "小さいネジ"),
    "screw_heavy": Preset("weight", 0.23, {"mass": 1e-2, "Kc": 5e5, "Rc": 0.08}, "大きいネジ・ボルトを固定"),
    # ボルト(遊びのある質量 = ビビる)
    "bolt": Preset("bolt", 0.17, {"mass": 2e-3, "Kc": 2e5, "Rc": 0.02, "gap": 3e-5},
                   "ボルトのビビり。ジャリッとした雑音"),
    "bolt_loose": Preset("bolt", 0.17, {"mass": 3e-3, "Kc": 2e5, "Rc": 0.02, "gap": 1e-4}, "遊びの大きいボルト"),
    "washer": Preset("bolt", 0.17, {"mass": 5e-4, "Kc": 1e5, "Rc": 0.01, "gap": 2e-5}, "軽いワッシャー。細かいビビり"),
    # 2026-11-30 に足したもの(音を聴く前の、物理として妥当な目安の値)
    "nut": Preset("bolt", 0.17, {"mass": 5e-3, "Kc": 3e5, "Rc": 0.03, "gap": 4e-5},
                  "ナット。ボルトより重く、低めのビビり"),
    "paper_clip": Preset("bolt", 0.15, {"mass": 4e-4, "Kc": 8e4, "Rc": 0.01, "gap": 1.5e-4},
                         "クリップ。軽くて遊びが大きい。チリチリした雑音"),
    "eraser": Preset("rubber", 0.3, {"K": 1.2e4, "R": 1.4}, "消しゴム。ゴムとフェルトの間。こもって短い"),
    "weather_strip": Preset("rubber", 0.3, {"K": 5e3, "R": 0.9}, "すき間テープ(スポンジ)。柔らかく、こもり方が弱い"),
    "coin": Preset("weight", 0.2, {"mass": 7e-3, "Kc": 6e5, "Rc": 0.06}, "硬貨を挟む。重く固定した金属。音程が下がり鐘のよう"),
    "harmonic": Preset("rubber", 0.5, {"K": 600.0, "R": 3.0},
                       "指で軽く触れる。その点に節のある倍音だけが残る(1/2 でオクターブ上、1/3 で 12 度上のハーモニクス)"),
}

# 物体の短い名前(画面の一覧)
LABELS = {
    "rubber": "ゴム", "rubber_soft": "柔らかいゴム", "rubber_hard": "硬いゴム", "felt": "フェルト",
    "weight": "重り", "screw": "ネジ", "screw_light": "小さいネジ", "screw_heavy": "大きいネジ",
    "bolt": "ボルト", "bolt_loose": "ゆるいボルト", "washer": "ワッシャー",
    "nut": "ナット", "paper_clip": "クリップ", "eraser": "消しゴム", "weather_strip": "すき間テープ",
    "coin": "硬貨", "harmonic": "ハーモニクス",
}
# 種類の名前(rubber / weight / bolt)はそのままプリセットの名前でもある


class PrepTableError(ValueError):
    pass


# ----------------------------------------------------------------------------
# 鍵の指定
# ----------------------------------------------------------------------------
_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_NOTE = r"[A-Ga-g](?:#|b|♯|♭)*-?\d+"
_NOTE_RE = re.compile(rf"^({_NOTE})$")
_RANGE_RE = re.compile(rf"^({_NOTE}|\d+)\s*(?:-|–|\.\.)\s*({_NOTE}|\d+)$")
# 1 つの鍵 + セント(docs/app_design.md §8.13): 音名のあとは単位を省いてよい("C4+50")、番号のあとは ¢ か c が要る("61-50¢")。
# 単位のない "61-50" は今までどおり範囲(鍵 50〜61)
_CENTS = r"[+-]\d+(?:\.\d+)?"
_NOTE_CENTS_RE = re.compile(rf"^({_NOTE})\s*(?:({_CENTS})\s*(?:¢|c)?)?$")
_NUM_CENTS_RE = re.compile(rf"^(\d+)\s*({_CENTS})\s*(?:¢|c)$")
_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_number(name: str) -> int:
    """音名 → MIDI 番号。C4 = 60(中央のド)、A0 = 21、C-1 = 0。"""
    s = str(name).strip()
    if not _NOTE_RE.match(s):
        raise PrepTableError(f"音名として読めない: {name!r}(例: C4, F#3, Bb2, C-1)")
    pc = _PC[s[0].upper()]
    i = 1
    while s[i] in "#b♯♭":
        pc += 1 if s[i] in "#♯" else -1
        i += 1
    m = pc + 12 * (int(s[i:]) + 1)
    if not 0 <= m <= 127:
        raise PrepTableError(f"音名 {name!r} は MIDI 番号 {m} になり、0〜127 の外")
    return m


def note_name(m: int) -> str:
    """MIDI 番号 → 音名(シャープで書く)。"""
    return f"{_NAMES[m % 12]}{m // 12 - 1}"


def _one_key(tok) -> int:
    if isinstance(tok, bool):
        raise PrepTableError(f"鍵に true/false は使えない: {tok!r}")
    if isinstance(tok, int):
        m = tok
    elif isinstance(tok, str) and tok.strip().isdigit():
        m = int(tok.strip())
    elif isinstance(tok, str):
        return note_number(tok)
    else:
        raise PrepTableError(f"鍵は MIDI 番号か音名で書く: {tok!r}")
    if not 0 <= m <= 127:
        raise PrepTableError(f"MIDI 番号 {m} は 0〜127 の外")
    return m


def _one_pitch(tok) -> tuple[int, float] | None:
    """1 つの鍵(+ セント)として読めれば (鍵, セント)、読めなければ None(範囲かもしれない)。"""
    if not isinstance(tok, str):
        return (_one_key(tok), 0.0)
    t = tok.strip()
    if t.isdigit():
        return (_one_key(t), 0.0)
    m = _NOTE_CENTS_RE.match(t)
    if m:
        return (note_number(m.group(1)), float(m.group(2)) if m.group(2) else 0.0)
    m = _NUM_CENTS_RE.match(t)
    if m:
        return (_one_key(m.group(1)), float(m.group(2)))
    return None


def parse_key_pitches(spec) -> list[tuple[int, float]]:
    """鍵の指定 → (MIDI 番号, セント) のリスト(書いた順、同じものは 1 つに)。
    60 / "C4" / "F#3" / "C4+50" / "D#4+31.6¢" / "61-50¢" / "C2-B2" / "36-47" / それらのリスト。
    まず 1 つの鍵(+ セント)として読み、読めなければ範囲として読む。範囲の両端にセントは付けない。"""
    items = spec if isinstance(spec, list) else [spec]
    if not items:
        raise PrepTableError("keys が空のリスト")
    out: list[tuple[int, float]] = []
    for it in items:
        one = _one_pitch(it)
        if one is None:
            r = _RANGE_RE.match(it.strip())
            if not r:
                for sep in ("..", "–", "-"):
                    for i in [j for j in range(len(it)) if it.startswith(sep, j)]:
                        a, b = it[:i].strip(), it[i + len(sep):].strip()
                        if a and b and _one_pitch(a) is not None and _one_pitch(b) is not None:
                            raise PrepTableError(f"範囲の両端にセントは付けない: {it!r}(範囲は C4-D4、セントは 1 つの鍵に C4+50)")
                raise PrepTableError(f"鍵(音名か MIDI 番号)として読めない: {it!r}(例: C4, F#3, C4+50, 61+50¢, C2-B2, 36-47)")
            lo, hi = _one_key(r.group(1)), _one_key(r.group(2))
            if lo > hi:
                raise PrepTableError(f"範囲 {it!r} の下端({note_name(lo)} = {lo})が上端"
                                     f"({note_name(hi)} = {hi})より上")
            out.extend((k, 0.0) for k in range(lo, hi + 1))
        else:
            out.append(one)
    seen, uniq = set(), []
    for k in out:
        if k not in seen:
            seen.add(k)
            uniq.append(k)
    return uniq


def parse_keys(spec) -> list[int]:
    """鍵の指定 → MIDI 番号のリスト(重なりは1つにまとめ、昇順)。セントの付いた鍵は一番近い鍵(ちょうど真ん中なら下)。"""
    return sorted({nearest_key(k + c / 100) for k, c in parse_key_pitches(spec)})


def nearest_key(pitch: float) -> int:
    """名目の高さ(半音 = 1)→ 一番近い鍵。ちょうど真ん中なら下の鍵(画面の pitchGrid.placePitch と同じ)。"""
    return int(math.floor(pitch + 0.5 - 1e-9))


def nearest_index(grid, pitch: float) -> int:
    """昇順の格子の高さ grid の中で pitch に一番近いものの番号。同じ近さなら下(画面の snapPitch と同じ)。"""
    import bisect
    i = bisect.bisect_left(grid, pitch)
    if i <= 0:
        return 0
    if i >= len(grid):
        return len(grid) - 1
    return i - 1 if abs(grid[i - 1] - pitch) <= abs(grid[i] - pitch) else i


def pitch_label(key: int, cents: float) -> str:
    """鍵 + セント → "C4" / "C4+50" / "D4-37.5"。"""
    if abs(cents) < 1e-9:
        return note_name(key)
    c = f"{cents:+.3f}".rstrip("0").rstrip(".")
    return f"{note_name(key)}{c}"


# ----------------------------------------------------------------------------
# 表の読み込み
# ----------------------------------------------------------------------------
@dataclass(frozen=True)
class PrepSpec:
    """表の1行を1つの鍵に当てたもの。"""
    object: str                     # プリセットの名前
    kind: str                       # rubber / weight / bolt
    prep: Prep
    strings: tuple | None = None    # None = 全弦。番号の tuple ならその弦にだけ(prep.strings にも同じものが入る)
    row: int = 0                    # 表の何番目の [[prep]] か(1 から)


@dataclass
class PrepTable:
    name: str
    entries: dict[int, tuple[PrepSpec, ...]]   # 鍵 → 仕込み(12 音の音律。セントの付いた行は一番近い鍵)
    presets: dict[str, Preset]
    source: str = "<文字列>"
    description: str = ""
    notices: list = field(default_factory=list)  # 読めたが効かない指定などの注意(表示は呼び出し側で)
    category: str = "basic"         # "basic" / "piece" / "sample"(画面の一覧で分ける)
    summary_text: str = ""          # 表に書いた短い説明(summary)
    # 表の各行を鍵 1 つずつに分けたもの: (名目の高さ = 鍵 + セント/100, 鍵, セント, PrepSpec)。書いた順
    pitched: tuple = ()
    _strings_cache: dict = field(default_factory=dict, repr=False, compare=False)

    def for_strings(self, grid) -> dict[int, tuple[PrepSpec, ...]]:
        """格子の弦(docs/app_design.md §8.13。grid = 昇順の名目の高さ)→ {弦の番号: 仕込み}。
        表の 1 行は、その高さに一番近い弦に付く(同じ近さなら下)。同じ弦に何行当たっても全部付く(書いた順)。"""
        key = tuple(grid)
        got = self._strings_cache.get(key)
        if got is None:
            out: dict[int, list[PrepSpec]] = {}
            if key:
                for p, _k, _c, spec in self.pitched:
                    out.setdefault(nearest_index(key, p), []).append(spec)
            got = {i: tuple(v) for i, v in out.items()}
            self._strings_cache[key] = got
        return got

    def preps(self, key: int) -> tuple[Prep, ...]:
        """鍵(MIDI 番号)に仕込んだ物体。何もなければ ()。perform.Note(preps=...) にそのまま渡せる。"""
        return tuple(s.prep for s in self.entries.get(int(key), ()))

    @property
    def mapping(self) -> dict[int, tuple[Prep, ...]]:
        return {m: self.preps(m) for m in sorted(self.entries)}

    @property
    def n_objects(self) -> int:
        return sum(len(v) for v in self.entries.values())

    def summary(self) -> str:
        if not self.entries:
            return f"{self.name}(仕込みなし)"
        ks = sorted(self.entries)
        return (f"{self.name}({len(ks)} 鍵に {self.n_objects} 個、"
                f"{note_name(ks[0])}〜{note_name(ks[-1])})")


def _err(where, msg):
    return PrepTableError(f"{where}: {msg}")


def _unknown(where, key, allowed, what):
    allowed = list(allowed)
    low = str(key).lower()
    hint = ([a for a in allowed if a.lower() == low]                          # 大文字・小文字の違い
            or difflib.get_close_matches(key, allowed, n=1)                   # 綴りの間違い
            or [a for a in allowed if len(a) >= 3 and low.startswith(a.lower())])  # position → pos
    tail = f"。{hint[0]!r} のことか?" if hint else ""
    return _err(where, f"知らない{what} {key!r}{tail}(使えるもの: {', '.join(allowed)})")


def _number(where, name, v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _err(where, f"{name} は数で書く: {v!r}")
    v = float(v)
    if not math.isfinite(v):
        raise _err(where, f"{name} = {v} は有限の数でなければならない")
    return v


def _check_param(where, name, v):
    v = _number(where, name, v)
    lo, incl, hi = _LIMITS[name]
    ok_lo = v >= lo if incl else v > lo
    if not ok_lo or v > hi:
        rng = f"{lo:g} {'以上' if incl else 'より大きく'} {hi:g} 以下"
        unit = f" [{_UNITS[name]}]" if _UNITS[name] else ""
        raise _err(where, f"{name} = {v:g}{unit} は範囲外({rng})")
    return v


def _check_pos(where, v):
    v = _number(where, "pos", v)
    if not 0.0 < v < 1.0:
        raise _err(where, f"位置 pos = {v:g} は 0 と 1 の間(両端を除く)でなければならない。"
                          "pos は弦の長さに対する割合 x/L(0 = 鍵盤側、1 = 駒)")
    return v


def _check_kind_params(where, kind, params):
    allowed = KINDS[kind][1]
    for k in params:
        if k not in allowed:
            other = [n for n, (_, ps) in KINDS.items() if k in ps]
            hint = f"({k} が使えるのは {', '.join(other)})" if other else ""
            raise _err(where, f"{KINDS[kind][0]}({kind})には {k} を指定できない{hint}。"
                              f"{kind} のパラメータ: {', '.join(allowed)}")


def _parse_strings(where, v):
    if v is None or v == "all":
        return None
    items = v if isinstance(v, list) else [v]
    if not items:
        raise _err(where, "strings が空のリスト(全弦なら \"all\")")
    out = []
    for s in items:
        if isinstance(s, bool) or not isinstance(s, int) or not 1 <= s <= 3:
            raise _err(where, f"strings は \"all\" か、1〜3 の弦の番号(のリスト): {v!r}")
        out.append(s)
    return tuple(sorted(set(out)))


def _parse_presets(raw, source) -> dict[str, Preset]:
    presets = dict(PRESETS)
    if not isinstance(raw, dict):
        raise _err(source, "[presets] は表(名前ごとの表)で書く")
    for name, body in raw.items():
        where = f"{source}: [presets.{name}]"
        if name in PRESETS:
            raise PrepTableError(f"{where}: 組み込みのプリセットと同じ名前は使えない(別の名前にして base = {name!r})")
        if not isinstance(body, dict):
            raise PrepTableError(f"{where}: 表で書く(base = \"bolt\" など)")
        body = dict(body)
        base_name = body.pop("base", None)
        note = str(body.pop("note", ""))
        if base_name is None:
            raise PrepTableError(f"{where}: base(元にするプリセット)が必要。例: base = \"bolt\"")
        if base_name not in presets:
            raise _unknown(where, base_name, list(presets), "プリセット")
        base = presets[base_name]
        pos = _check_pos(where, body.pop("pos")) if "pos" in body else base.pos
        for k in body:
            if k in _TOP:
                raise PrepTableError(
                    f"{where}: {k!r} がプリセットの中に入っている。TOML では [presets.{name}] のような見出しの"
                    f"あとに書いたものは全部その表に入るので、{k} = ... は見出しより前に書く"
                    f"(または presets.{name} = {{ base = ..., ... }} と1行で書く)")
            if k not in _ALL_PARAMS:
                raise _unknown(where, k, ("base", "pos", "note") + _ALL_PARAMS, "項目")
        _check_kind_params(where, base.kind, body)
        params = {**base.params, **{k: _check_param(where, k, v) for k, v in body.items()}}
        presets[name] = Preset(base.kind, pos, params, note or f"{base_name} を元にしたもの")
    return presets


_TOP = ("name", "description", "presets", "prep", "category", "summary")
CATEGORIES = ("basic", "piece", "sample")
_ROW = ("keys", "object", "pos", "strings", "note") + _ALL_PARAMS


def parse_prep_table(data, source="<文字列>") -> PrepTable:
    """TOML の文字列、または tomllib で読んだ dict から PrepTable を作る。"""
    if isinstance(data, str):
        try:
            data = tomllib.loads(data)
        except tomllib.TOMLDecodeError as e:
            raise PrepTableError(f"{source}: TOML として読めない: {e}") from None
    for k in data:
        if k not in _TOP:
            raise _unknown(source, k, _TOP, "項目")
    category = str(data.get("category", "basic"))
    if category not in CATEGORIES:
        raise _unknown(source, category, CATEGORIES, "category")
    presets = _parse_presets(data.get("presets", {}), source)
    rows = data.get("prep", [])
    if not isinstance(rows, list):
        raise _err(source, "prep は [[prep]] か prep = [ {...}, ... ] で書く")

    entries: dict[int, list[PrepSpec]] = {}
    pitched: list = []
    missing_strings: list[str] = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise _err(source, f"prep の {i} 番目が表になっていない: {row!r}")
        where = f"{source}: prep[{i}]" + (f"(keys = {row['keys']!r})" if "keys" in row else "")
        for k in row:
            if k not in _ROW:
                raise _unknown(where, k, _ROW, "項目")
        if "keys" not in row:
            raise _err(where, "keys(どの鍵に仕込むか)が必要")
        if "object" not in row:
            raise _err(where, "object(何を挟むか。プリセットの名前)が必要。例: object = \"bolt\"")
        try:
            pitches = parse_key_pitches(row["keys"])
        except PrepTableError as e:
            raise _err(where, str(e)) from None
        keys = sorted({nearest_key(k + c / 100) for k, c in pitches})
        obj = row["object"]
        if not isinstance(obj, str) or obj not in presets:
            raise _unknown(where, str(obj), list(presets), "プリセット")
        pr = presets[obj]
        over = {k: row[k] for k in _ALL_PARAMS if k in row}
        _check_kind_params(where, pr.kind, over)
        over = {k: _check_param(where, k, v) for k, v in over.items()}
        pos = _check_pos(where, row["pos"]) if "pos" in row else pr.pos
        strings = _parse_strings(where, row.get("strings"))
        prep = pr.to_prep(pos, **over)
        if strings is not None:
            prep = replace(prep, strings=strings)
            short = [m for m in keys if max(strings) > n_strings_12tet(m)]
            if short:
                missing_strings.append(f"prep[{i}] の弦 {list(strings)} は {', '.join(note_name(m) for m in short[:4])}"
                                       f"{' など' if len(short) > 4 else ''}にない(弦の本数が少ない。その番号は無視する)")
        spec = PrepSpec(obj, pr.kind, prep, strings, i)
        for k, c in pitches:
            entries.setdefault(nearest_key(k + c / 100), []).append(spec)
            pitched.append((k + c / 100, k, c, spec))

    notices = [f"{source}: {msg}" for msg in missing_strings]
    name = str(data.get("name", Path(source).stem if source != "<文字列>" else "仕込み表"))
    return PrepTable(name, {m: tuple(v) for m, v in entries.items()}, presets, source,
                     str(data.get("description", "")), notices, category, str(data.get("summary", "")),
                     tuple(pitched))


def n_strings_12tet(key: int) -> int:
    """鍵の弦の本数(12 平均律 A4 = 440 Hz で数えた目安。params.n_strings_for と同じ: A0〜D#1 は 1 本、
    E1〜F2 は 2 本、F#2 から上は 3 本)。"""
    from params import n_strings_for
    return int(n_strings_for(440.0 * 2 ** ((int(key) - 69) / 12)))


def objects_json() -> dict:
    """画面が読む物体の一覧(preps/objects.json の中身)。"""
    return {
        "kinds": {k: {"label": v[0], "params": list(v[1])} for k, v in KINDS.items()},
        "limits": {k: list(v) for k, v in _LIMITS.items()},
        "units": dict(_UNITS),
        "objects": [{"name": n, "kind": p.kind, "pos": p.pos, "params": dict(p.params), "note": p.note,
                     "label": LABELS.get(n, n)} for n, p in PRESETS.items()],
    }


OBJECTS_JSON = Path(__file__).resolve().parent / "preps" / "objects.json"


def write_objects_json(path=OBJECTS_JSON) -> None:
    import json
    Path(path).write_text(json.dumps(objects_json(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def load_prep_table(path) -> PrepTable:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise PrepTableError(f"仕込み表が見つからない: {p}") from None
    return parse_prep_table(text, str(p))


def _fmt_prep(q: Prep) -> str:
    d = {f.name: getattr(q, f.name) for f in fields(q) if f.name != "strings"}
    base = Prep(pos=q.pos)
    return ", ".join(f"{k}={v:g}" for k, v in d.items() if k == "pos" or v != getattr(base, k))


if __name__ == "__main__":
    if sys.argv[1:] == ["--objects-json"]:
        write_objects_json()
        print(f"書き出した: {OBJECTS_JSON}")
        sys.exit(0)
    if len(sys.argv) != 2:
        print("使い方: python prep_table.py 表.toml")
        print("組み込みのプリセット:")
        for n, pr in PRESETS.items():
            print(f"  {n:12s} {pr.kind:7s} {_fmt_prep(pr.to_prep())}  … {pr.note}")
        sys.exit(0)
    try:
        tab = load_prep_table(sys.argv[1])
    except PrepTableError as e:
        sys.exit(f"書き間違い: {e}")
    print(tab.summary())
    for msg in tab.notices:
        print("注意:", msg)
    if tab.description:
        print(tab.description)
    # 書いた高さ(セント付きの行は C4+50 のように)ごとに。12 音の音律では、セント付きの行は一番近い鍵の弦に付く
    for p, k, c, s in sorted(tab.pitched, key=lambda x: (x[0], x[3].row)):
        st = "" if s.strings is None else f"  弦 {list(s.strings)}"
        at = "" if abs(c) < 1e-9 else f"  (12 音の音律では {note_name(nearest_key(p))} の弦)"
        print(f"  {pitch_label(k, c):9s} ({k:3d})  {s.object:12s} {_fmt_prep(s.prep)}{st}{at}")
