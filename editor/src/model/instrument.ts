// 楽器の設定(docs/app_design.md §2・§8.6・§8.7)。楽器のタブのつまみ・整音・詳細・個体・仕込みの読み書き。
// 値の置き場所は project.instrument と project.preparations。省いてある項目は既定値として読む。
// 書くときは `{ ...old, 変える項目 }` で作り直す(知らない項目は残す。§2.5)。

import type { Instrument, Preparations, Project, Tone } from "./types";

export const K0 = 21;
export const K1 = 108;

const clamp = (x: number, a: number, b: number) => Math.max(a, Math.min(b, x));
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

// ---------------------------------------------------------------- 項目

/** どこに書くか: instrument の直下 / room / tone */
type Where = "inst" | "room" | "tone";

export interface NumberItem {
  id: string;
  where: Where;
  /** instrument / room / tone の中の名前 */
  key: string;
  def: number;
}

export interface DetailRow {
  g: string;
  id: string;
  name: string;
  min?: number;
  max?: number;
  step?: number;
  fmt?: (v: number) => string;
  options?: string[];
  title?: string;
}

/** 数の項目(つまみ・詳細)。id は画面の中の名前 */
export const ITEMS: Record<string, NumberItem> = {
  stretch: { id: "stretch", where: "inst", key: "stretch", def: 1 },
  warmth_db: { id: "warmth_db", where: "inst", key: "warmth_db", def: 3 },
  resonance: { id: "resonance", where: "inst", key: "resonance", def: 1 },
  mistune: { id: "mistune", where: "inst", key: "mistune", def: 1 },
  seed: { id: "seed", where: "inst", key: "mistune_seed", def: 0 },
  wet: { id: "wet", where: "room", key: "wet", def: 0.3 },
  room_size: { id: "room_size", where: "room", key: "room_size", def: 1 },
  lid: { id: "lid", where: "room", key: "lid", def: 1 },
  width: { id: "width", where: "room", key: "width", def: 1 },
  brightness: { id: "brightness", where: "room", key: "brightness", def: 0 },
  mass: { id: "mass", where: "tone", key: "hammer_mass", def: 1 },
  damper: { id: "damper", where: "tone", key: "damper_t60", def: 0.25 },
  sustain: { id: "sustain", where: "tone", key: "sustain", def: 1 },
  prompt: { id: "prompt", where: "tone", key: "prompt", def: 0.6 },
  strike: { id: "strike", where: "tone", key: "strike", def: 1 },
  inharm: { id: "inharm", where: "tone", key: "inharm", def: 1 },
  long: { id: "long", where: "tone", key: "long", def: 1 },
  felt: { id: "felt", where: "tone", key: "mid_felt", def: 0.6 },
};

/**
 * 選ぶ項目(tone の中。§8.7「データ」)。選択肢は docs/schema/project.schema.json の enum と同じ(エンジンが鳴らせるもの)。
 * def はエンジンの既定(エンジン 0.5.0。defaults.py とスキーマの default と同じ。instrument.test.ts が確かめる)で、
 * 選ぶと tone から消す(省けばエンジンの既定)
 */
export const CHOICES: Record<string, { key: string; def: string; options: string[]; toData: (s: string) => unknown }> = {
  nonlinear: { key: "nonlinear", def: "physical3", options: ["physical3", "physical", "soft", "off", "tension", "long", "both"], toData: (s) => s },
  tone_version: { key: "version", def: "7", options: ["7", "6", "5", "4", "3", "2", "1"], toData: (s) => Number(s) },
  board: { key: "board", def: "v10", options: ["v10", "v8", "v4", "v3", "v2", "v1"], toData: (s) => s },
};

/** 詳細(右から出る仕様書)の並び。試作 docs/mockups/instrument.html と同じ */
export const DETAIL: DetailRow[] = [
  { g: "調律", id: "stretch", name: "ストレッチ", min: 0, max: 2, step: 0.05, fmt: (v) => v.toFixed(2) },
  { g: "響き", id: "warmth_db", name: "低音のふくらみ", min: 0, max: 6, step: 0.5, fmt: (v) => v.toFixed(1) + " dB" },
  { g: "響き", id: "resonance", name: "共鳴の強さ", min: 0, max: 2, step: 0.05, fmt: (v) => v.toFixed(2) },
  { g: "部屋", id: "wet", name: "残響の量", min: 0, max: 1, step: 0.01, fmt: (v) => v.toFixed(2) },
  { g: "部屋", id: "room_size", name: "部屋の大きさ", min: 0.3, max: 3, step: 0.05, fmt: (v) => v.toFixed(2) },
  { g: "部屋", id: "lid", name: "蓋", min: 0, max: 1, step: 0.05, fmt: (v) => (v < 0.05 ? "閉" : v > 0.95 ? "全開" : v.toFixed(2)) },
  { g: "部屋", id: "width", name: "ステレオ幅", min: 0, max: 1.5, step: 0.05, fmt: (v) => v.toFixed(2) },
  { g: "部屋", id: "brightness", name: "高域の傾き", min: -1, max: 1, step: 0.05, fmt: (v) => (v >= 0 ? "+" : "") + v.toFixed(2) },
  { g: "弦", id: "sustain", name: "余韻の長さ", min: 0.5, max: 2, step: 0.05, fmt: (v) => "×" + v.toFixed(2) },
  { g: "弦", id: "prompt", name: "二段減衰の初め", min: 0.2, max: 1.4, step: 0.05, fmt: (v) => v.toFixed(2) },
  { g: "弦", id: "strike", name: "打弦位置", min: 0.7, max: 1.4, step: 0.02, fmt: (v) => "×" + v.toFixed(2) },
  { g: "弦", id: "inharm", name: "弦の硬さ", min: 0, max: 3, step: 0.05, fmt: (v) => "×" + v.toFixed(2) },
  {
    g: "弦", id: "felt", name: "中音のフェルト", min: 0.2, max: 1.5, step: 0.05, fmt: (v) => "×" + v.toFixed(2),
    title: "中音域(A3〜D#5)のハンマーのフェルトの硬さ。小さいほどやわらかく、上の倍音が減る(1 でやわらかくしない)",
  },
  {
    g: "弦", id: "long", name: "縦振動", min: 0, max: 3, step: 0.05, fmt: (v) => (v === 0 ? "なし" : "×" + v.toFixed(2)),
    title: "縦振動(ファントム倍音)の強さ。弦の非線形の縦の重みにかける。physical3・physical・soft では A4 より下だけに効く(上は C5 あたりのノイズを避けるため、いつもなし)",
  },
  { g: "弦", id: "nonlinear", name: "弦の非線形", options: CHOICES.nonlinear.options },
  { g: "版", id: "tone_version", name: "音色の版", options: CHOICES.tone_version.options },
  { g: "版", id: "board", name: "響板の版", options: CHOICES.board.options },
];

/** 響板・部屋の段だけ計算し直す項目 */
export const ROOM_ONLY = new Set(["warmth_db", "wet", "room_size", "lid", "width", "brightness", "board"]);

// ---------------------------------------------------------------- 読む

function part(inst: Instrument, where: Where): Record<string, unknown> {
  if (where === "inst") return inst as Record<string, unknown>;
  if (where === "room") return (inst.room ?? {}) as Record<string, unknown>;
  return (inst.tone ?? {}) as Record<string, unknown>;
}

export function numValue(inst: Instrument, id: string): number {
  const it = ITEMS[id];
  const v = part(inst, it.where)[it.key];
  return typeof v === "number" && Number.isFinite(v) ? v : it.def;
}

export function choiceValue(inst: Instrument, id: string): string {
  const c = CHOICES[id];
  const v = (inst.tone ?? {})[c.key];
  return v === undefined || v === null ? c.def : String(v);
}

/** 詳細の行の値(数か選択肢) */
export function detailValue(inst: Instrument, id: string): number | string {
  return id in CHOICES ? choiceValue(inst, id) : numValue(inst, id);
}

export function isDefault(inst: Instrument, id: string): boolean {
  if (id in CHOICES) return choiceValue(inst, id) === CHOICES[id].def;
  return Math.abs(numValue(inst, id) - ITEMS[id].def) < 1e-9;
}

export function voicingAt(pts: readonly [number, number][], k: number): number {
  if (!pts.length) return 0;
  if (k <= pts[0][0]) return pts[0][1];
  for (let i = 1; i < pts.length; i++) {
    if (k <= pts[i][0]) {
      const [k0, v0] = pts[i - 1];
      const [k1, v1] = pts[i];
      return k1 === k0 ? v1 : lerp(v0, v1, (k - k0) / (k1 - k0));
    }
  }
  return pts[pts.length - 1][1];
}

// ---------------------------------------------------------------- 書く

const round = (v: number, d = 4) => Math.round(v * 10 ** d) / 10 ** d;

function withInstrument(p: Project, inst: Instrument): Project {
  return inst === p.instrument ? p : { ...p, instrument: inst };
}

/** 数の項目を書く。tone の項目は既定と同じなら消す(省けばエンジンの既定) */
export function setNum(p: Project, id: string, v: number): Project {
  const it = ITEMS[id];
  const inst = p.instrument;
  const value = id === "seed" ? Math.max(0, Math.round(v)) : round(v);
  if (it.where === "tone") {
    const tone: Tone = { ...(inst.tone ?? {}) };
    if (Math.abs(value - it.def) < 1e-9) delete tone[it.key];
    else tone[it.key] = value;
    if (JSON.stringify(tone) === JSON.stringify(inst.tone ?? {})) return p;
    return withInstrument(p, { ...inst, tone });
  }
  const cur = part(inst, it.where)[it.key];
  if (cur === value) return p;
  if (it.where === "inst") return withInstrument(p, { ...inst, [it.key]: value });
  return withInstrument(p, { ...inst, room: { ...inst.room, [it.key]: value } });
}

export function setChoice(p: Project, id: string, s: string): Project {
  const c = CHOICES[id];
  const inst = p.instrument;
  if (choiceValue(inst, id) === s) return p;
  const tone: Tone = { ...(inst.tone ?? {}) };
  if (s === c.def) delete tone[c.key];
  else tone[c.key] = c.toData(s);
  return withInstrument(p, { ...inst, tone });
}

export function setDetail(p: Project, id: string, v: number | string): Project {
  return id in CHOICES ? setChoice(p, id, String(v)) : setNum(p, id, Number(v));
}

export function resetItem(p: Project, id: string): Project {
  return id in CHOICES ? setChoice(p, id, CHOICES[id].def) : setNum(p, id, ITEMS[id].def);
}

export function setVoicing(p: Project, pts: [number, number][]): Project {
  const v = pts.map(([k, x]) => [k, round(clamp(x, -1.5, 1.5), 3)] as [number, number]);
  if (JSON.stringify(v) === JSON.stringify(p.instrument.voicing)) return p;
  return withInstrument(p, { ...p.instrument, voicing: v });
}

export function setPreparations(p: Project, prep: Preparations | null): Project {
  if (JSON.stringify(prep) === JSON.stringify(p.preparations)) return p;
  return { ...p, preparations: prep };
}

/** 既定の楽器(newProject と同じ値)。gain_db と知らない項目は残す */
export function defaultInstrument(old?: Instrument): Instrument {
  const extra: Record<string, unknown> = {};
  if (old) {
    for (const [k, v] of Object.entries(old)) {
      if (!["voicing", "warmth_db", "resonance", "room", "stretch", "mistune", "mistune_seed", "tone"].includes(k)) extra[k] = v;
    }
  }
  return {
    gain_db: 0,
    ...extra,
    voicing: [
      [21, 0],
      [108, 0],
    ],
    warmth_db: 3,
    resonance: 1,
    room: { wet: 0.3, room_size: 1, lid: 1, width: 1, brightness: 0 },
  } as Instrument;
}

/** A / B の片方(プロジェクトに入るのは今の設定だけ) */
export interface InstrumentSlot {
  instrument: Instrument;
  preparations: Preparations | null;
}

export function slotOf(p: Project): InstrumentSlot {
  return { instrument: p.instrument, preparations: p.preparations };
}

export function applySlot(p: Project, s: InstrumentSlot): Project {
  if (s.instrument === p.instrument && s.preparations === p.preparations) return p;
  return { ...p, instrument: s.instrument, preparations: s.preparations };
}

// ---------------------------------------------------------------- 鍵(描き方の目安)

export const freq12 = (k: number) => 440 * 2 ** ((k - 69) / 12);
/**
 * 弦の本数(エンジンが実際に使う params.n_strings_for と同じ境目: 40 Hz 未満 1 本、90 Hz 未満 2 本、それより上 3 本。
 * PREP の stringCount とも同じ)。以前は strings.unison_layout の既定(41・100 Hz)に合わせていて、F#2・G2 を 2 本で描いた
 * (エンジンは NoteParams.n_strings を渡すので、unison_layout の既定の境目は使われない)
 */
export const nStrings = (k: number) => (freq12(k) < 40 ? 1 : freq12(k) < 90 ? 2 : 3);

function rnd(k: number, i: number, seed: number): number {
  let h = (k * 374761393 + i * 668265263 + seed * 2147483647) >>> 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177) >>> 0;
  h = (h ^ (h >>> 16)) >>> 0;
  const u1 = (h & 0xffff) / 65536 + 1e-6;
  const u2 = (h >>> 16) / 65536;
  return Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2);
}

/** 調律の狂い: 弦ごとのずれ [セント](strings.string_cents の考え方をまねた、絵のための仮のもの) */
export function stringCents(k: number, mistune: number, seed: number): number[] {
  const n = nStrings(k);
  const m = mistune;
  const d = clamp(1 + 0.3 * Math.log2(freq12(k) / 261.63), 0.5, 2);
  const base = n === 1 ? [0] : n === 2 ? [-d / 2, d / 2] : [-0.55 * d, 0.05 * d, 0.5 * d];
  const spread = m <= 1 ? 0.3 + 0.7 * m : 1 + 1.3 * (m - 1);
  const over = Math.max(0, m - 1);
  const common = over * 2.2 * rnd(k, 9, seed);
  return base.map((b, i) => b * spread + common + over * 1.4 * rnd(k, i, seed));
}

/** 試し弾き: 低音・中音・高音を一通り [秒, 鍵, 強さ, 長さ秒] */
export const PHRASE: [number, number[], number, number][] = [
  [0.0, [33, 45, 57, 60, 64], 72, 1.5],
  [0.5, [72], 84, 0.45],
  [1.0, [76], 80, 0.45],
  [1.5, [79], 82, 0.5],
  [2.0, [29, 41, 53, 57, 60, 65], 70, 1.6],
  [2.5, [77], 80, 0.4],
  [3.0, [81], 86, 0.4],
  [3.5, [84], 90, 0.9],
  [4.4, [91], 70, 0.18],
  [4.6, [96], 66, 0.18],
  [4.8, [100], 62, 0.6],
  [5.6, [21, 33], 96, 2.4],
];
