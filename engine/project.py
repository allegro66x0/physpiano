"""プロジェクト(physpiano/1、docs/app_design.md §2)の検査と、エンジンが使う形への読み替え。

    doc = json.loads(text)
    validate(doc)                       # 形が違えば ProjectError(code, message, path)
    cp = compile_project(doc, fs=44100) # → Compiled(perform.Note の並び・ペダルの列 [s]・音律・仕込み・整音)

検査は docs/schema/project.schema.json をそのまま読んで、使っている範囲の JSON Schema(type・required・
properties・items・prefixItems・min/max・enum・const・oneOf・$ref)を自前で解釈する(jsonschema は使わない)。
スキーマで書けない規則(テンポの最初の点が拍 0、音符の id が一意)はそのあとで確かめる。
エラーは §4.4 の `invalid_project`(形が違う。`path` は JSON Pointer。例 `/notes/3/key`)、
`unsupported_format`(format が physpiano/1 でない)、`tuning_error`、`prep_error`。

読み替えの規則(§2):
  - 拍 → 秒: 区間ごとに一定のテンポで足し合わせる。テンポは拍で安定ソートし、同じ拍の点は並びの後が勝つ。
    秒 → サンプルは floor(t × fs)(TempoMap)
  - ペダル: [拍, 値] の階段。最初の点より前は 0。同じ拍の2点は並びの後が勝つ(pedal_value / pedal_seconds)
  - 同じ鍵・同じ beat の音符が2つ届いたら、並びの後のほうが勝ち、前のほうは捨てる(§8.5。status は "silent"、
    error は送らない)。そのあと、同じ鍵の音符は重ねない: 後の音の beat で前の音の len を切る(cut_overlaps)
  - 拍子: 同じ bar の点が2つあれば後の点が勝つ(§8.5)
  - tuning: null は 12 平均律 A4 = 440 Hz。{scl, kbm} は tuning.py。鳴る鍵は 21〜108 のうち 16〜5000 Hz の中
    (render_midi.py と同じ)。音律にない鍵の音符は "silent"
  - preparations: null か {toml}(prep_table.py。TOML の文字列をそのまま読む)
  - instrument.voicing: [鍵, 値] の折れ線を鍵ごとに評価(間は直線、端より外は端の値)
  - instrument.tone: 弦のつまみと、音色の版(version)・弦の非線形(nonlinear)は read_tone(CNote.tone)、響板の版(board)は
    read_board(Compiled.board)。版の 3 つは省けば None で、鳴らすときのエンジンの既定(params.TONE_VERSION・strings.NONLINEAR・
    body.BOARD)になる(既定の版を上げると、版を書いていないプロジェクトの音・ストレッチ調律も変わる)
  - soft(ソフトペダル)は打鍵した瞬間の値を 1/64 に量子化して Note.una_corda に入れる(キャッシュの鍵と同じ値)
"""
from __future__ import annotations

import bisect
import json
import math
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

from . import ROOT

SCHEMA_PATH = ROOT / "docs" / "schema" / "project.schema.json"
F_MIN = 16.0     # render_midi.py と同じ(弦のパラメータの範囲の外は鳴らさない)
F_MAX = 5000.0
UNA_CORDA_STEPS = 64


class ProjectError(ValueError):
    def __init__(self, code: str, message: str, path: str | None = None):
        super().__init__(message if path is None else f"{path}: {message}")
        self.code = code
        self.message = message
        self.path = path

    def to_msg(self, **extra) -> dict:
        m = {"type": "error", "code": self.code, "message": self.message}
        if self.path is not None:
            m["path"] = self.path
        m.update(extra)
        return m


# ----------------------------------------------------------------------------
# 検査(JSON Schema の使っている範囲を自前で解釈する)
# ----------------------------------------------------------------------------
@lru_cache(maxsize=1)
def schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _ptr(path, key) -> str:
    k = str(key).replace("~", "~0").replace("/", "~1")
    return f"{path}/{k}"


_TYPE_NAMES = {"object": "オブジェクト", "array": "配列", "string": "文字列", "number": "数",
               "integer": "整数", "null": "null", "boolean": "真偽値"}


def _is_type(v, t) -> bool:
    if t == "null":
        return v is None
    if t == "boolean":
        return isinstance(v, bool)
    if t == "object":
        return isinstance(v, dict)
    if t == "array":
        return isinstance(v, list)
    if t == "string":
        return isinstance(v, str)
    if t in ("number", "integer"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return False
        if isinstance(v, float) and not math.isfinite(v):
            return False
        return t == "number" or float(v).is_integer()
    return False


def _type_of(v) -> str:
    for t in ("null", "boolean", "integer", "number", "string", "array", "object"):
        if _is_type(v, t):
            return t
    return type(v).__name__


def _resolve(s, root):
    while "$ref" in s:
        ref = s["$ref"]
        assert ref.startswith("#/"), ref
        node = root
        for part in ref[2:].split("/"):
            node = node[part]
        s = node
    return s


def _errors(v, s, path, root):
    """v が s に合わなければ (path, message) を返すジェネレーター(最初の1つで十分)。"""
    s = _resolve(s, root)
    if "oneOf" in s:
        branches = [_resolve(b, root) for b in s["oneOf"]]
        errs = [list(_errors(v, b, path, root)) for b in branches]
        ok = [e for e in errs if not e]
        if len(ok) == 1:
            pass
        elif not ok:
            # 型が合う枝のエラーを返す(null か オブジェクト、のような使い方なので、型で枝が決まる)
            for b, e in zip(branches, errs):
                ts = b.get("type")
                ts = [ts] if isinstance(ts, str) else (ts or [])
                if any(_is_type(v, t) for t in ts):
                    yield e[0]
                    return
            names = "・".join(_TYPE_NAMES.get(b.get("type"), str(b.get("type"))) for b in branches)
            yield path, f"型が違う({names} のどれか。いまは {_TYPE_NAMES.get(_type_of(v), _type_of(v))})"
            return
        else:
            yield path, "oneOf の2つ以上に当てはまる"
            return
    if "type" in s:
        ts = s["type"]
        ts = [ts] if isinstance(ts, str) else ts
        if not any(_is_type(v, t) for t in ts):
            want = "・".join(_TYPE_NAMES.get(t, t) for t in ts)
            yield path, f"型が違う({want} のはず。いまは {_TYPE_NAMES.get(_type_of(v), _type_of(v))})"
            return
    if "const" in s and v != s["const"]:
        yield path, f"{json.dumps(s['const'], ensure_ascii=False)} でなければならない(いまは {json.dumps(v, ensure_ascii=False)})"
        return
    if "enum" in s and v not in s["enum"]:
        yield path, f"{s['enum']} のどれか(いまは {json.dumps(v, ensure_ascii=False)})"
        return
    if _is_type(v, "number"):
        if "minimum" in s and v < s["minimum"]:
            yield path, f"{s['minimum']} 以上(いまは {v})"
            return
        if "maximum" in s and v > s["maximum"]:
            yield path, f"{s['maximum']} 以下(いまは {v})"
            return
        if "exclusiveMinimum" in s and v <= s["exclusiveMinimum"]:
            yield path, f"{s['exclusiveMinimum']} より大きい(いまは {v})"
            return
    if isinstance(v, str) and "minLength" in s and len(v) < s["minLength"]:
        yield path, "空にできない"
        return
    if isinstance(v, dict):
        for k in s.get("required", []):
            if k not in v:
                yield _ptr(path, k), f"{k} が必要"
                return
        for k, sub in s.get("properties", {}).items():
            if k in v:
                yield from _errors(v[k], sub, _ptr(path, k), root)
    if isinstance(v, list):
        if "minItems" in s and len(v) < s["minItems"]:
            yield path, f"要素が {s['minItems']} 個以上必要(いまは {len(v)} 個)"
            return
        if "maxItems" in s and len(v) > s["maxItems"]:
            yield path, f"要素は {s['maxItems']} 個まで(いまは {len(v)} 個)"
            return
        pre = s.get("prefixItems", [])
        for i, sub in enumerate(pre):
            if i < len(v):
                yield from _errors(v[i], sub, _ptr(path, i), root)
        if "items" in s:
            for i in range(len(pre), len(v)):
                yield from _errors(v[i], s["items"], _ptr(path, i), root)


def validate(doc) -> None:
    """プロジェクトの形を確かめる。違えば ProjectError。"""
    if not isinstance(doc, dict):
        raise ProjectError("invalid_project", "プロジェクトは JSON のオブジェクト", "")
    if "format" in doc and doc["format"] != "physpiano/1":
        raise ProjectError("unsupported_format",
                           f"format が physpiano/1 でない({json.dumps(doc['format'], ensure_ascii=False)})", "/format")
    root = schema()
    for path, msg in _errors(doc, root, "", root):
        raise ProjectError("invalid_project", msg, path)
    # スキーマで書けない規則
    tempo = doc["tempo"]
    if min(p["beat"] for p in tempo) != 0 or tempo[0]["beat"] != 0:
        raise ProjectError("invalid_project", "テンポの最初の点は beat 0 にする", "/tempo/0/beat")
    for i in range(1, len(tempo)):
        if tempo[i]["beat"] < tempo[i - 1]["beat"]:
            raise ProjectError("invalid_project", "テンポの点は beat の昇順に並べる", f"/tempo/{i}/beat")
    meter = doc["meter"]
    if meter[0]["bar"] != 1:
        raise ProjectError("invalid_project", "拍子の最初の点は bar 1 にする", "/meter/0/bar")
    for i in range(1, len(meter)):
        if meter[i]["bar"] < meter[i - 1]["bar"]:
            raise ProjectError("invalid_project", "拍子の点は bar の昇順に並べる", f"/meter/{i}/bar")
    vo = doc["instrument"]["voicing"]
    for i in range(1, len(vo)):
        if vo[i][0] < vo[i - 1][0]:
            raise ProjectError("invalid_project", "整音の折れ線は鍵の昇順に並べる", f"/instrument/voicing/{i}/0")
    for name in ("sustain", "soft", "sostenuto"):
        pts = doc["pedals"][name]
        for i in range(1, len(pts)):
            if pts[i][0] < pts[i - 1][0]:
                raise ProjectError("invalid_project", "ペダルの点は拍の昇順に並べる", f"/pedals/{name}/{i}/0")
    bend = doc.get("bend") or []
    for i in range(1, len(bend)):
        if bend[i][0] < bend[i - 1][0]:
            raise ProjectError("invalid_project", "ピッチベンドの点は拍の昇順に並べる", f"/bend/{i}/0")
    seen = {}
    for i, nt in enumerate(doc["notes"]):
        if nt["id"] in seen:
            raise ProjectError("invalid_project", f"音符の id {nt['id']!r} が2つある(/notes/{seen[nt['id']]} と同じ)",
                               f"/notes/{i}/id")
        seen[nt["id"]] = i


# ----------------------------------------------------------------------------
# 時間(§2.1)
# ----------------------------------------------------------------------------
def _last_wins(points):
    """[(拍, 値), ...] を拍で安定ソートし、同じ拍の点は並びの最後だけ残す。"""
    pts = sorted(((float(b), v) for b, v in points), key=lambda e: e[0])
    out = []
    for b, v in pts:
        if out and out[-1][0] == b:
            out[-1] = (b, v)
        else:
            out.append((b, v))
    return out


class TempoMap:
    """拍 ↔ 秒。sec(b) = Σ 区間の拍 × 60 / bpm(区間ごとに一定のテンポ)。"""

    def __init__(self, tempo):
        pts = _last_wins((p["beat"], float(p["bpm"])) for p in tempo)
        if not pts or pts[0][0] != 0:
            raise ProjectError("invalid_project", "テンポの最初の点は beat 0 にする", "/tempo/0/beat")
        self.beats = [b for b, _ in pts]
        self.bpms = [v for _, v in pts]
        self.secs = [0.0]
        for i in range(1, len(pts)):
            self.secs.append(self.secs[-1] + (self.beats[i] - self.beats[i - 1]) * 60.0 / self.bpms[i - 1])

    def sec(self, beat: float) -> float:
        i = max(0, bisect.bisect_right(self.beats, beat) - 1)
        return self.secs[i] + (beat - self.beats[i]) * 60.0 / self.bpms[i]

    def beat(self, sec: float) -> float:
        i = max(0, bisect.bisect_right(self.secs, sec) - 1)
        return self.beats[i] + (sec - self.secs[i]) * self.bpms[i] / 60.0

    def key(self):
        return tuple(zip(self.beats, self.bpms))


def sample_of(sec: float, fs: int) -> int:
    """秒 → サンプル(§2.1: floor(t × fs))。"""
    return int(math.floor(sec * fs))


def bar_start_beats(meter, bars):
    """小節の番号(1 始まり)→ その小節の頭の拍。1 小節の拍の数 = num × 4 / den。
    同じ bar の点が2つあれば、並びの後のほうが勝つ。"""
    last = {}
    for m in meter:
        last[m["bar"]] = m
    pts = [last[b] for b in sorted(last)]
    out = []
    for bar in bars:
        beat, cur_bar = 0.0, 1
        per = pts[0]["num"] * 4 / pts[0]["den"]
        for m in pts[1:]:
            if m["bar"] > bar:
                break
            beat += (m["bar"] - cur_bar) * per
            cur_bar = m["bar"]
            per = m["num"] * 4 / m["den"]
        out.append(beat + (bar - cur_bar) * per)
    return out


def bar_of_beat(meter, beat: float) -> int:
    """拍 → その拍のある小節の番号(1 始まり。bar_start_beats の逆)。小節の頭ちょうどはその小節に数える
    (浮動小数で 1e-9 拍だけ手前になっても)。TAKE のファイル名と take の bar(§6.2)に使う。"""
    last = {}
    for m in meter:
        last[m["bar"]] = m
    pts = [last[b] for b in sorted(last)]
    start, bar = 0.0, 1
    per = pts[0]["num"] * 4 / pts[0]["den"]
    for m in pts[1:]:
        nxt = start + (m["bar"] - bar) * per    # この拍子の点の小節の頭
        if beat < nxt - 1e-9:
            break
        start, bar, per = nxt, m["bar"], m["num"] * 4 / m["den"]
    return bar + max(0, int(math.floor((beat - start) / per + 1e-9)))


# ----------------------------------------------------------------------------
# ペダル(§2.4)
# ----------------------------------------------------------------------------
def pedal_value(points, beat: float) -> float:
    """拍 beat でのペダルの値(階段状。最初の点より前は 0。同じ拍の2点は並びの後が勝つ)。"""
    pts = _last_wins(points)
    bs = [b for b, _ in pts]
    i = bisect.bisect_right(bs, beat) - 1
    return 0.0 if i < 0 else float(pts[i][1])


def _step_pairs(points):
    """ピッチベンドの点: 拍で安定ソートし、同じ拍の点は並びの最初と最後の 2 つを残す(3 つ以上なら間は捨てる)。
    同じ拍の 2 点 = その拍で値が飛ぶ(最初 = 左から来る値、最後 = 右へ出る値。§8.10)。"""
    pts = sorted(((float(b), float(v)) for b, v in points), key=lambda e: e[0])
    out = []
    for b, v in pts:
        if len(out) >= 2 and out[-1][0] == b and out[-2][0] == b:
            out[-1] = (b, v)
        else:
            out.append((b, v))
    return out


def bend_seconds(points, tm: TempoMap):
    """ピッチベンド [拍, セント] → ((秒, セント), ...)。全部 0 なら ()(ベンドなしと同じ)。
    点と点の間は直線、最初の点より前は最初の値、最後の点より後は最後の値(np.interp と同じ)。
    同じ拍の 2 点はその拍で値が飛ぶ(左の点をほんの少し(1e-7 秒)前にずらして、np.interp の x を増える並びにする)。"""
    pts = [(tm.sec(b), v) for b, v in _step_pairs(points or [])]
    for i in range(1, len(pts)):
        if pts[i][0] <= pts[i - 1][0]:
            pts[i - 1] = (pts[i][0] - 1e-7, pts[i - 1][1])
    pts = tuple(pts)
    return pts if any(v != 0.0 for _, v in pts) else ()


def pedal_seconds(points, tm: TempoMap):
    """[拍, 値] → [(秒, 値)](perform.render_performance の pedal・soft・sostenuto の形)。"""
    return [(tm.sec(b), float(v)) for b, v in _last_wins(points)]


# ----------------------------------------------------------------------------
# 音符(§2.3)
# ----------------------------------------------------------------------------
def same_beat_dropped(notes, strings=None) -> set:
    """同じ弦・同じ beat の音符が2つ以上あれば、並びの最後だけ残し、前のものは捨てる(§8.5)。→ 捨てる番号。
    strings: 音符ごとの弦(§8.13。省けば鍵 = 弦)"""
    last: dict = {}
    for i, n in enumerate(notes):
        last[(n["key"] if strings is None else strings[i], float(n["beat"]))] = i
    keep = set(last.values())
    return {i for i in range(len(notes)) if i not in keep}


def cut_overlaps(notes, strings=None):
    """同じ弦の音符は重ねない: 後の音の beat で前の音の len を切る。→ 音符ごとの長さ [拍](並びは notes と同じ)。
    その前に、同じ弦・同じ beat の音符は並びの後のほうだけ残す(捨てたものは長さ 0)。
    strings: 音符ごとの弦(§8.13。pitch_grid があれば格子の高さの番号。省けば鍵 = 弦)"""
    dropped = same_beat_dropped(notes, strings)
    lens = [0.0 if i in dropped else float(n["len"]) for i, n in enumerate(notes)]
    by_key: dict = {}
    for i, n in enumerate(notes):
        if i not in dropped:
            by_key.setdefault(n["key"] if strings is None else strings[i], []).append(i)
    for idx in by_key.values():
        idx.sort(key=lambda i: float(notes[i]["beat"]))   # 安定ソート(同じ拍は並びの順)
        for a, b in zip(idx, idx[1:]):
            gap = float(notes[b]["beat"]) - float(notes[a]["beat"])
            if lens[a] > gap:
                lens[a] = gap
    return lens


def voicing_at(polyline, key: float) -> float:
    """整音の折れ線 [[鍵, 値], ...] を鍵 key で評価(間は直線、端より外は端の値)。"""
    ks = [float(k) for k, _ in polyline]
    vs = [float(v) for _, v in polyline]
    return float(np.interp(float(key), ks, vs))


# ----------------------------------------------------------------------------
# 音律・仕込み
# ----------------------------------------------------------------------------
def make_tuning(spec, stretch=None, fs: int = 44100, tone=None):
    """tuning の項目 → tuning.Tuning。読めなければ ProjectError(tuning_error)。
    stretch: ストレッチ調律の強さ(instrument.stretch。None なら tuning.DEFAULT_STRETCH、0 でなし)
    tone: 音色の版(instrument.tone.version。None なら params.TONE_VERSION)。ストレッチの量は弦の硬さ B で決まり、B は版で変わる"""
    from tuning import DEFAULT_STRETCH, stretched
    s = DEFAULT_STRETCH if stretch is None else float(stretch)
    tu = _base_tuning(spec)
    try:
        return stretched(tu, s, fs=fs, tone=tone) if s else tu
    except ValueError as e:
        raise ProjectError("invalid_project", str(e), "/instrument/stretch") from None


def _base_tuning(spec):
    from tuning import KeyMap, Tuning, equal_temperament, parse_kbm, parse_scl
    if spec is None:
        # 12 平均律 A4(鍵 69)= 440 Hz
        return equal_temperament(12, kbm=KeyMap(ref_key=69, ref_hz=440.0))
    try:
        sc = parse_scl(spec["scl"])
    except Exception as e:  # noqa: BLE001
        raise ProjectError("tuning_error", f".scl が読めない: {e}", "/tuning/scl") from None
    try:
        km = parse_kbm(spec["kbm"]) if spec.get("kbm") else KeyMap()
    except Exception as e:  # noqa: BLE001
        raise ProjectError("tuning_error", f".kbm が読めない: {e}", "/tuning/kbm") from None
    try:
        return Tuning(sc, km)
    except Exception as e:  # noqa: BLE001
        raise ProjectError("tuning_error", str(e), "/tuning") from None


def tuning_keys(tu):
    """鳴る鍵(21〜108、16〜5000 Hz の中)の表 [{key, f0, cents_from_12tet}](§4.2 の tuning.keys)。"""
    out = []
    for m in range(21, 109):
        f = tu.hz(m)
        if f is None or not (F_MIN <= f <= F_MAX):
            continue
        et = 440.0 * 2 ** ((m - 69) / 12)
        out.append({"key": m, "f0": round(float(f), 6), "cents_from_12tet": round(1200 * math.log2(f / et), 6)})
    return out


def make_pitch_grid(spec) -> tuple:
    """pitch_grid(§8.9・§8.13)→ 格子の高さ(名目。半音 = 1 の小数、昇順)。なし = ()。
    0 段目 = C4(鍵 60 の 12 平均律の高さ)。88 鍵の範囲 ±0.5 の中だけ(画面の pitchGrid.ts の sclGrid と同じ)。"""
    if not spec:
        return ()
    from tuning import parse_scl
    try:
        sc = parse_scl(spec["scl"])
    except Exception as e:  # noqa: BLE001
        raise ProjectError("tuning_error", f"pitch_grid の .scl が読めない: {e}", "/pitch_grid/scl") from None
    lo, hi = 21 - 0.5, 108 + 0.5
    out = []
    d = 0
    while True:
        p = 60 + sc.degree_cents(d) / 100
        if p < lo or len(out) > 5000:
            break
        out.append(p)
        d -= 1
    d = 1
    while True:
        p = 60 + sc.degree_cents(d) / 100
        if p > hi or len(out) > 10000:
            break
        out.append(p)
        d += 1
    return tuple(sorted({round(x * 1e6) / 1e6 for x in out}))


def nominal_offsets(spec) -> dict:
    """鍵 → 音律でのずれ [セント](名目。ストレッチなし。§8.9)。1 鍵 1 段で並べた古い音律など、
    100 セントより大きくずれる鍵があれば全部 0(画面の pitchGrid.ts の pitchContext と同じ)。"""
    if spec is None:
        return {}
    tu = _base_tuning(spec)
    off = {}
    for k in range(21, 109):
        f = tu.hz(k)
        off[k] = 0.0 if f is None else 1200 * math.log2(f / (440.0 * 2 ** ((k - 69) / 12)))
    if any(abs(v) > 100 for v in off.values()):
        return {}
    return off


def note_strings(doc_notes, grid: tuple, offsets: dict):
    """音符ごとの弦(§8.13): 格子があれば、音符の名目の高さ(鍵 + 鍵のずれ + cents)に一番近い格子の高さの番号
    (同じ近さなら下)。なければ None(鍵 = 弦。今までどおり)。"""
    if not grid:
        return None
    from prep_table import nearest_index
    out = []
    for n in doc_notes:
        k = int(n["key"])
        out.append(nearest_index(grid, k + (offsets.get(k, 0.0) + float(n["cents"])) / 100))
    return out


def make_preps(spec):
    """preparations の項目 → prep_table.PrepTable か None。読めなければ ProjectError(prep_error)。"""
    if spec is None:
        return None
    from prep_table import parse_prep_table
    try:
        return parse_prep_table(spec["toml"], "preparations")
    except Exception as e:  # noqa: BLE001
        raise ProjectError("prep_error", str(e), "/preparations/toml") from None


def prep_keys(pt, grid: tuple = ()) -> dict:
    """仕込み表 → 画面に送る中身(preps.keys)。弦ごとの物体(名前・種類・位置 x/L と主な値)。
    各行の弦の高さ = key + cents/100(§8.13)。格子(pitch_grid)がなければ鍵ごと(cents 0)、
    あれば格子の弦ごと(同じ key で cents が違う行がありうる)。
    画面の楽器のタブ・ピアノロールは TOML を読まず、これで物体を描く(音律の tuning.keys と同じ考え方)。"""
    if pt is None:
        return {"name": None, "description": "", "notices": [], "keys": []}
    from prep_table import nearest_key
    if grid:
        rows = []
        for i, specs in sorted(pt.for_strings(grid).items()):
            p = grid[i]
            k = nearest_key(p)
            rows.append((k, round((p - k) * 100, 6), specs))
    else:
        rows = [(m, 0.0, pt.entries[m]) for m in sorted(pt.entries)]
    keys = []
    for m, cents, specs in rows:
        items = []
        for s in specs:
            q = s.prep
            it = {"object": s.object, "kind": s.kind, "pos": round(float(q.pos), 6),
                  "strings": "all" if s.strings is None else list(s.strings)}
            if s.kind == "rubber":
                it.update(K=float(q.K), R=float(q.R))
            else:
                it.update(mass=float(q.mass), Kc=float(q.Kc), Rc=float(q.Rc), alpha=float(q.alpha))
                if s.kind == "bolt":
                    it.update(gap=float(q.gap))
            items.append(it)
        keys.append({"key": int(m), "cents": cents, "items": items})
    return {"name": pt.name, "description": pt.description, "notices": [str(x) for x in pt.notices], "keys": keys}


def prep_numbers(preps) -> tuple:
    """Prep の tuple → 数の tuple(キャッシュの鍵に使う)。弦の指定(Prep.strings)があれば最後に足す
    (全弦 = None のときは以前と同じ形のまま)。"""
    out = []
    for q in preps:
        t = (q.pos, q.K, q.R, q.mass, q.Kc, q.Rc, q.gap, q.alpha)
        if getattr(q, "strings", None) is not None:
            t = t + (tuple(q.strings),)
        out.append(t)
    return tuple(out)


# ----------------------------------------------------------------------------
# 読み替え
# ----------------------------------------------------------------------------
@dataclass
class CNote:
    """エンジンの中の音符(秒になおしたもの)。"""
    id: str
    index: int          # notes の何番目か(エラーの path 用)
    key: int
    beat: float
    len_beats: float    # 重なりを切ったあとの長さ [拍]
    t: float            # 打鍵 [s]
    dur: float          # 押さえている長さ [s]
    f0: float           # 音律 + cents の周波数 [Hz]
    cents: float
    vel: int            # MIDI のベロシティ 1〜127
    speed: float        # ハンマーの速さ [m/s](midi_io.velocity_to_speed)
    preps: tuple
    voicing: float
    una_corda: float
    mistune: tuple = (1.0, 0)   # 調律の狂い (instrument.mistune, mistune_seed)
    tone: tuple = ()            # 弦の音色のつまみ(instrument.tone を TONE_KEYS の順に。tone_kwargs で NoteParams へ)

    def to_note(self):
        from perform import Note
        return Note(t=self.t, f0=self.f0, vel=self.speed, dur=self.dur, preps=self.preps,
                    una_corda=self.una_corda, voicing=self.voicing)

    def sig(self):
        """音を決める中身(id と index を除く)。差分を取るのに使う。"""
        return (self.key, self.t, self.dur, self.f0, self.vel, prep_numbers(self.preps), self.voicing, self.una_corda,
                self.mistune, self.tone)


# 弦の音色のつまみ(instrument.tone)→ params.NoteParams の引数。None は NoteParams の既定のまま。
# 引数が None の項目は NoteParams ではなく render_note(nonlinear=)に渡す(tone_nonlinear)
# version(音色の版)・nonlinear(弦の非線形)は、省けば None のまま持ち、鳴らすときのエンジンの既定(params.TONE_VERSION・
# strings.NONLINEAR)になる。弦にかかるので、ほかのつまみと同じく CNote.tone に入れる(弦・共鳴弦の並び・下書きのキャッシュの鍵、
# change_time の比べ方がそのまま効く)。響板の版(board)は弦にかからないので、ここには入れない(read_board・Compiled.board)
TONE_KEYS = (("hammer_mass", "hammer_mass", 1.0), ("damper_t60", "T60_release", 0.25), ("sustain", "sustain", 1.0),
             ("prompt", "prompt", None), ("strike", "strike", 1.0), ("inharm", "inharm", 1.0),
             ("long", None, 1.0), ("mid_felt", "mid_felt", 0.6), ("version", "tone", None), ("nonlinear", None, None))
_TONE_TYPE = {"version": int, "nonlinear": str}   # ほかの項目は float
_TONE_INDEX = {name: i for i, (name, _, _) in enumerate(TONE_KEYS)}


def read_tone(inst) -> tuple:
    """instrument.tone → TONE_KEYS の順の値の tuple(省いた項目は既定)。"""
    t = inst.get("tone") or {}
    return tuple(None if t.get(name, d) is None else _TONE_TYPE.get(name, float)(t.get(name, d))
                 for name, _, d in TONE_KEYS)


def read_board(inst):
    """instrument.tone.board(響板の版)。省けば None(鳴らすときのエンジンの既定 body.BOARD)。"""
    b = (inst.get("tone") or {}).get("board")
    return None if b is None else str(b)


def tone_value(tone: tuple, name: str):
    """read_tone の tuple から 1 つ(TONE_KEYS の名前で)。tuple が短い(省いた)ときは None。"""
    i = _TONE_INDEX[name]
    return tone[i] if tone and len(tone) > i else None


def tone_version(tone: tuple):
    """選んだ音色の版(instrument.tone.version)。省けば None(params.TONE_VERSION)。"""
    return tone_value(tone, "version")


def tone_kwargs(tone: tuple, release=True) -> dict:
    """read_tone の tuple → NoteParams の引数(既定と同じ値は入れない)。release=False ならダンパー(T60_release)を除く(下書き用)。
    音色の版(version)は選んであれば tone= で入れる(省けば入れない = params.TONE_VERSION)。"""
    kw = {}
    for (name, arg, d), v in zip(TONE_KEYS, tone or ()):
        if arg is None or v is None or v == d or (arg == "T60_release" and not release):
            continue
        kw[arg] = v
    return kw


def tone_release(tone: tuple) -> float:
    """ダンパーが降りたあとの T60 [s]。"""
    return float(tone[1]) if tone and tone[1] is not None else 0.25


def tone_long(tone: tuple) -> float:
    """縦振動(ファントム倍音)の強さの倍率(instrument.tone.long。1 = 弦の非線形の設定のまま)。"""
    return float(tone[6]) if tone and len(tone) > 6 and tone[6] is not None else 1.0


def tone_nonlinear(tone: tuple):
    """render_note(nonlinear=) に渡すもの。土台は選んだ弦の非線形(instrument.tone.nonlinear。省けば "default" =
    strings.NONLINEAR)。縦の倍率が 1 なら土台のまま。それ以外は土台の long_gain に倍率をかける(音域の弱め方 long_fade は
    そのまま。0 なら縦振動なし)。"""
    nl = tone_value(tone, "nonlinear")
    nl = "default" if nl is None else nl
    g = tone_long(tone)
    if g == 1.0:
        return nl
    from dataclasses import replace
    import strings
    base = strings.nonlinear_config(nl)
    if base is None or not base.longitudinal:
        return nl   # 縦振動を解いていなければ(off・tension など)、倍率をかけるものがない
    if g <= 0.0:
        return replace(base, longitudinal=False)
    return replace(base, long_gain=base.long_gain * g)


@dataclass
class Compiled:
    project_id: str
    tempo: TempoMap
    notes: list                     # 鳴る CNote(beat の順)
    silent: dict                    # {id: ProjectError}(鳴らさない音符と理由。error で送る)
    dropped: list                   # 同じ鍵・同じ beat の後の音符に負けて捨てた id(status は "silent"、error は送らない)
    all_ids: list                   # 全音符の id(並びは project の notes のまま)
    sustain: list                   # [(秒, 値)]
    soft: list
    sostenuto: list
    tuning: object
    keys: list                      # tuning_keys の表
    key_f0: dict                    # {鍵: f0}
    string_f0s: np.ndarray          # 共鳴弦の並び(鳴る鍵の f0)
    string_voicing: np.ndarray      # 共鳴弦ごとの整音
    voicing: list                   # 折れ線
    warmth_db: float
    resonance: float
    room: dict
    gain_db: float
    prep_table: object = None
    tuning_sig: tuple = ()
    preps_sig: str | None = None
    mistune: tuple = (1.0, 0)       # 調律の狂い (instrument.mistune, mistune_seed)
    tone: tuple = ()                # 弦の音色のつまみと音色の版・弦の非線形(read_tone)
    board: str | None = None        # 響板の版(read_board)。None = 鳴らすときのエンジンの既定(body.BOARD)
    bend: tuple = ()                # ピッチベンド ((秒, セント), ...)。() = なし(bend_seconds)
    grid: tuple = ()                # 微分音の弦(§8.13): pitch_grid の格子の高さ(名目、昇順)。() = 鍵 = 弦
    offsets: dict = field(default_factory=dict)   # 鍵 → 音律でのずれ [セント](名目。make_pitch_grid と同じ軸)
    extra: dict = field(default_factory=dict)

    def string_of(self, key: int, cents: float):
        """鍵 + cents が鳴る弦(§8.13)。格子があれば格子の番号、なければ鍵。"""
        if not self.grid:
            return int(key)
        from prep_table import nearest_index
        return nearest_index(self.grid, key + (self.offsets.get(int(key), 0.0) + float(cents)) / 100)

    def preps_for(self, key: int, cents: float) -> tuple:
        """鍵 + cents の音符の仕込み(その音符の弦に付いたもの)。"""
        pt = self.prep_table
        if pt is None:
            return ()
        if not self.grid:
            return pt.preps(key)
        return tuple(sp.prep for sp in pt.for_strings(self.grid).get(self.string_of(key, cents), ()))

    def perform_notes(self):
        return [n.to_note() for n in self.notes]

    def end_sec(self) -> float:
        return max((n.t + n.dur for n in self.notes), default=0.0)


def compile_project(doc, fs: int = 44100) -> Compiled:
    """検査して(validate)、音を作れる形に読み替える。"""
    from midi_io import velocity_to_speed
    validate(doc)
    tm = TempoMap(doc["tempo"])
    inst = doc["instrument"]
    tone = read_tone(inst)
    # ストレッチの量は弦の硬さ B で決まり、B は音色の版で変わるので、選んだ版で計算する
    tu = make_tuning(doc["tuning"], inst.get("stretch"), fs, tone_version(tone))
    keys = tuning_keys(tu)
    key_f0 = {k["key"]: float(tu.hz(k["key"])) for k in keys}
    pt = make_preps(doc["preparations"])
    poly = inst["voicing"]
    mis = (float(inst.get("mistune", 1.0)), int(inst.get("mistune_seed", 0)))
    soft_pts = doc["pedals"]["soft"]
    grid = make_pitch_grid(doc.get("pitch_grid"))
    offsets = nominal_offsets(doc["tuning"]) if grid else {}
    strs = note_strings(doc["notes"], grid, offsets)
    by_string = pt.for_strings(grid) if (pt is not None and grid) else None

    lens = cut_overlaps(doc["notes"], strs)
    dropped_idx = same_beat_dropped(doc["notes"], strs)
    notes, silent, dropped = [], {}, []
    for i, (nd, lb) in enumerate(zip(doc["notes"], lens)):
        nid, key = nd["id"], int(nd["key"])
        if i in dropped_idx:
            dropped.append(nid)   # 同じ鍵・同じ beat の後の音符が勝つ(捨てる。error は送らない)
            continue
        if key not in key_f0:
            silent[nid] = ProjectError("tuning_error", f"鍵 {key} は音律で鳴らない(割り当てがないか、16〜5000 Hz の外)",
                                       f"/notes/{i}/key")
            continue
        cents = float(nd["cents"])
        f0 = key_f0[key] * 2 ** (cents / 1200)
        if not (F_MIN <= f0 <= F_MAX):
            silent[nid] = ProjectError("tuning_error", f"cents でずらした周波数 {f0:.1f} Hz が 16〜5000 Hz の外",
                                       f"/notes/{i}/cents")
            continue
        beat = float(nd["beat"])
        t = tm.sec(beat)
        dur = tm.sec(beat + lb) - t
        uc = round(pedal_value(soft_pts, beat) * UNA_CORDA_STEPS) / UNA_CORDA_STEPS
        notes.append(CNote(nid, i, key, beat, lb, t, dur, f0, cents, int(nd["vel"]),
                           velocity_to_speed(int(nd["vel"])),
                           (tuple(sp.prep for sp in by_string.get(strs[i], ())) if by_string is not None
                            else pt.preps(key) if pt else ()),
                           voicing_at(poly, key), uc, mis, tone))
    notes.sort(key=lambda n: (n.t, n.index))
    skeys = [k["key"] for k in keys]
    return Compiled(
        project_id=doc["id"], tempo=tm, notes=notes, silent=silent, dropped=dropped, all_ids=[n["id"] for n in doc["notes"]],
        sustain=pedal_seconds(doc["pedals"]["sustain"], tm), soft=pedal_seconds(soft_pts, tm),
        sostenuto=pedal_seconds(doc["pedals"]["sostenuto"], tm),
        tuning=tu, keys=keys, key_f0=key_f0,
        string_f0s=np.array([key_f0[k] for k in skeys], float),
        string_voicing=np.array([voicing_at(poly, k) for k in skeys], float),
        voicing=[list(p) for p in poly], warmth_db=float(inst["warmth_db"]), resonance=float(inst["resonance"]),
        room={k: float(inst["room"][k]) for k in ("wet", "room_size", "lid", "width", "brightness")},
        gain_db=float(inst["gain_db"]), prep_table=pt,
        tuning_sig=tuple((k["key"], k["f0"]) for k in keys),
        preps_sig=None if doc["preparations"] is None else doc["preparations"]["toml"],
        mistune=mis, tone=tone, board=read_board(inst), bend=bend_seconds(doc.get("bend"), tm), grid=grid, offsets=offsets,
    )
