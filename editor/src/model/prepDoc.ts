// プリペアドの仕込み表(project.preparations.toml)を画面で扱う形(docs/app_design.md §8.12)。
// 書式は prep_table.py(エンジン)が正。画面は TOML を読んで「1 鍵 1 行」の形にし、編集したら TOML に書き戻す。
// 物体のプリセット(rubber・bolt など)の値は preps/objects.json(prep_table.py --objects-json で書き出す)を読む。

import objectsJson from "../../../preps/objects.json";
import { TomlError, parseToml, tomlNumber, tomlString, type TomlTable } from "./toml";
import { KEY_MAX, KEY_MIN } from "./types";

export type PrepKind = "rubber" | "weight" | "bolt";
export const PARAMS = ["K", "R", "mass", "Kc", "Rc", "alpha", "gap"] as const;
export type ParamName = (typeof PARAMS)[number];

export interface ObjectPreset {
  name: string;
  kind: PrepKind;
  pos: number;
  params: Partial<Record<ParamName, number>>;
  note: string;
  label?: string;
}

interface ObjectsFile {
  kinds: Record<PrepKind, { label: string; params: ParamName[] }>;
  limits: Record<ParamName, [number, boolean, number]>;
  units: Record<ParamName, string>;
  objects: ObjectPreset[];
}

export const OBJECTS = objectsJson as unknown as ObjectsFile;
export const KIND_PARAMS: Record<PrepKind, ParamName[]> = Object.fromEntries(
  Object.entries(OBJECTS.kinds).map(([k, v]) => [k, v.params]),
) as Record<PrepKind, ParamName[]>;

/** 自分のプリセット(表の presets.x = { base = "bolt", gap = 6e-5 }) */
export interface CustomPreset {
  base: string;
  note?: string;
  pos?: number;
  params: Partial<Record<ParamName, number>>;
}

export type StringSel = "all" | number[];

/** 1 つの弦の 1 つの物体(弦 = 鍵 + cents。§8.13) */
export interface PrepItem {
  id: string;
  key: number;
  /** 鍵からのずれ(格子の音律で鍵の間の弦に付けるとき。12 音の音律では 0) */
  cents: number;
  /** プリセットの名前(OBJECTS か doc.presets) */
  object: string;
  /** 弦の上の位置 x/L。undefined ならプリセットの位置 */
  pos?: number;
  strings: StringSel;
  /** プリセットの値を上書きするもの */
  params: Partial<Record<ParamName, number>>;
}

export interface PrepDoc {
  name: string;
  description: string;
  category: string;
  summary: string;
  presets: Record<string, CustomPreset>;
  items: PrepItem[];
  /** 読めなかったとき(エンジンには元の TOML のまま送る) */
  error?: string;
}

export const emptyDoc = (): PrepDoc => ({ name: "", description: "", category: "", summary: "", presets: {}, items: [] });

// ---------------------------------------------------------------- 鍵の名前

const LETTER: Record<string, number> = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
const NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];

export function keyLabel(k: number, cents = 0): string {
  const name = `${NAMES[k % 12]}${Math.floor(k / 12) - 1}`;
  if (Math.abs(cents) < 1e-6) return name;
  const c = Math.round(cents * 1000) / 1000;
  return `${name}${c > 0 ? "+" : "-"}${Math.abs(c)}`;
}

function noteNumber(t: string): number | null {
  const s = t.trim();
  if (/^-?\d+$/.test(s)) return Number(s);
  const m = /^([A-Ga-g])([#♯b♭]*)(-?\d+)$/.exec(s);
  if (!m) return null;
  let k = LETTER[m[1].toUpperCase()] + (Number(m[3]) + 1) * 12;
  for (const c of m[2]) k += c === "#" || c === "♯" ? 1 : -1;
  return k;
}

/** 1 つの鍵(セント付きも): 音名 + 任意のセント("C4+50"・"C4-50¢")、番号 + ¢/c 付きのセント("61-50¢")、番号だけ */
function onePitch(t: string): { key: number; cents: number } | null {
  const s = t.trim();
  const named = /^([A-Ga-g][#♯b♭]*-?\d+)(?:([+-]\d+(?:\.\d+)?)\s*(?:¢|c)?)?$/.exec(s);
  if (named) {
    const k = noteNumber(named[1]);
    return k === null ? null : { key: k, cents: named[2] ? Number(named[2]) : 0 };
  }
  const num = /^(-?\d+)(?:([+-]\d+(?:\.\d+)?)\s*(?:¢|c))?$/.exec(s);
  if (num) return { key: Number(num[1]), cents: num[2] ? Number(num[2]) : 0 };
  return null;
}

/** keys の値(60、"C4"、"C4+50"、"61-50¢"、"C2-B2"、それらのリスト)→ 鍵 + セントのリスト */
export function parsePitches(v: unknown): { key: number; cents: number }[] {
  const one = (x: unknown): { key: number; cents: number }[] => {
    if (typeof x === "number" && Number.isInteger(x)) return [{ key: x, cents: 0 }];
    if (typeof x !== "string") throw new TomlError(`鍵が読めない: ${JSON.stringify(x)}`);
    const p = onePitch(x);
    if (p) return [p];
    // 範囲: どこで切っても両側が鍵として読めるところ("C-1-C0" のような負のオクターブも)。両端にセントは付けない
    for (let i = 1; i < x.length; i++) {
      if (x[i] !== "-") continue;
      const a = noteNumber(x.slice(0, i));
      const b = noteNumber(x.slice(i + 1));
      if (a !== null && b !== null) {
        // 下端が上端より大きい範囲はエラー(エンジンの prep_table と同じ。"61-50" のようにセントのつもりで書いた間違いも拾う)
        if (a > b) throw new TomlError(`範囲の下端が上端より大きい: ${x}(セントなら番号のあとに ¢ を付ける: "61-50¢")`);
        const out: { key: number; cents: number }[] = [];
        for (let k = a; k <= b; k++) out.push({ key: k, cents: 0 });
        return out;
      }
    }
    throw new TomlError(`鍵が読めない: ${x}`);
  };
  return (Array.isArray(v) ? v.flatMap(one) : one(v)).filter((p) => p.key >= KEY_MIN && p.key <= KEY_MAX && Math.abs(p.cents) <= 1200);
}

/** keys の値 → 鍵の番号のリスト(セントは見ない) */
export function parseKeys(v: unknown): number[] {
  return parsePitches(v).map((p) => p.key);
}

// ---------------------------------------------------------------- 読む・書く

let nextId = 1;
export const newItemId = () => `p${nextId++}`;

function num(v: unknown): number | undefined {
  return typeof v === "number" && Number.isFinite(v) ? v : undefined;
}

/** TOML → 画面の形(範囲の鍵は 1 鍵ずつに分ける) */
export function parsePrepDoc(toml: string): PrepDoc {
  let t: TomlTable;
  try {
    t = parseToml(toml);
  } catch (e) {
    return { ...emptyDoc(), error: (e as Error).message };
  }
  const doc = emptyDoc();
  doc.name = typeof t.name === "string" ? t.name : "";
  doc.description = typeof t.description === "string" ? t.description : "";
  doc.category = typeof t.category === "string" ? t.category : "";
  doc.summary = typeof t.summary === "string" ? t.summary : "";
  const presets = t.presets;
  if (presets && typeof presets === "object" && !Array.isArray(presets)) {
    for (const [name, raw] of Object.entries(presets)) {
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
      const r = raw as Record<string, unknown>;
      const params: CustomPreset["params"] = {};
      for (const p of PARAMS) if (num(r[p]) !== undefined) params[p] = num(r[p]);
      doc.presets[name] = { base: typeof r.base === "string" ? r.base : "rubber", note: typeof r.note === "string" ? r.note : undefined, pos: num(r.pos), params };
    }
  }
  const rows = Array.isArray(t.prep) ? t.prep : [];
  try {
    rows.forEach((raw) => {
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) return;
      const r = raw as Record<string, unknown>;
      const pitches = parsePitches(r.keys);
      const params: PrepItem["params"] = {};
      for (const p of PARAMS) if (num(r[p]) !== undefined) params[p] = num(r[p]);
      const strings: StringSel = Array.isArray(r.strings) ? (r.strings.filter((x) => typeof x === "number") as number[]) : "all";
      for (const { key, cents } of pitches) {
        doc.items.push({ id: newItemId(), key, cents, object: typeof r.object === "string" ? r.object : "rubber", pos: num(r.pos), strings, params: { ...params } });
      }
    });
  } catch (e) {
    return { ...doc, error: (e as Error).message };
  }
  return doc;
}

/** 画面の形 → TOML(1 行 1 物体。鍵の昇順) */
export function serializePrepDoc(doc: PrepDoc): string {
  const out: string[] = ["# physpiano のエディタ(PREP)で書いた仕込み表。書式は prep_table.py"];
  if (doc.name) out.push(`name = ${tomlString(doc.name)}`);
  if (doc.category) out.push(`category = ${tomlString(doc.category)}`);
  if (doc.summary) out.push(`summary = ${tomlString(doc.summary)}`);
  if (doc.description) out.push(`description = ${tomlString(doc.description)}`);
  for (const [name, p] of Object.entries(doc.presets)) {
    const f = [`base = ${tomlString(p.base)}`];
    if (p.pos !== undefined) f.push(`pos = ${tomlNumber(p.pos)}`);
    for (const k of PARAMS) if (p.params[k] !== undefined) f.push(`${k} = ${tomlNumber(p.params[k]!)}`);
    if (p.note) f.push(`note = ${tomlString(p.note)}`);
    out.push(`presets.${/^[A-Za-z0-9_-]+$/.test(name) ? name : tomlString(name)} = { ${f.join(", ")} }`);
  }
  out.push("prep = [");
  const items = doc.items.slice().sort((a, b) => a.key + a.cents / 100 - (b.key + b.cents / 100));
  for (const it of items) {
    const f = [`keys = ${tomlString(keyLabel(it.key, it.cents))}`, `object = ${tomlString(it.object)}`];
    if (it.pos !== undefined) f.push(`pos = ${tomlNumber(Math.round(it.pos * 10000) / 10000)}`);
    if (it.strings !== "all") f.push(`strings = [${it.strings.join(", ")}]`);
    for (const k of PARAMS) if (it.params[k] !== undefined) f.push(`${k} = ${tomlNumber(it.params[k]!)}`);
    out.push(`  { ${f.join(", ")} },`);
  }
  out.push("]");
  return out.join("\n") + "\n";
}

// ---------------------------------------------------------------- プリセットを引く

export interface Resolved {
  kind: PrepKind;
  pos: number;
  params: Record<ParamName, number>;
  note: string;
}

const DEFAULTS: Record<ParamName, number> = { K: 0, R: 0, mass: 0, Kc: 0, Rc: 0, alpha: 1, gap: 0 };

/** プリセットの名前 → 種類・既定の位置・値(自分のプリセットは base をたどる) */
export function resolvePreset(name: string, doc: Pick<PrepDoc, "presets">, depth = 0): Resolved | null {
  const own = doc.presets[name];
  if (own && depth < 8) {
    const base = resolvePreset(own.base, doc, depth + 1);
    if (!base) return null;
    return { kind: base.kind, pos: own.pos ?? base.pos, params: { ...base.params, ...own.params } as Record<ParamName, number>, note: own.note ?? base.note };
  }
  const o = OBJECTS.objects.find((x) => x.name === name);
  if (!o) return null;
  return { kind: o.kind, pos: o.pos, params: { ...DEFAULTS, ...o.params } as Record<ParamName, number>, note: o.note };
}

/** 1 つの物体の実際の値 */
export function resolveItem(it: PrepItem, doc: Pick<PrepDoc, "presets">): Resolved | null {
  const p = resolvePreset(it.object, doc);
  if (!p) return null;
  return { ...p, pos: it.pos ?? p.pos, params: { ...p.params, ...it.params } };
}

/** 選べる物体のプリセットの名前(物体の一覧 + 表の中の自分のプリセット) */
export function objectNames(doc: Pick<PrepDoc, "presets">): string[] {
  const names = OBJECTS.objects.map((o) => o.name).filter((n) => n !== "screw"); // screw は weight の別名
  return [...names, ...Object.keys(doc.presets).filter((n) => !names.includes(n))];
}

/** 鍵の弦の本数(params.n_strings_for と同じ境目: 40 Hz 未満 1 本、90 Hz 未満 2 本。12 平均律で A0〜D#1 = 1、E1〜F2 = 2) */
export function stringCount(f0: number): number {
  return f0 < 40 ? 1 : f0 < 90 ? 2 : 3;
}

type PrepKeyRow = { key: number; cents: number; items: { object: string; kind: string; pos: number; strings: StringSel; [k: string]: unknown }[] };

/**
 * モック用: エンジンの preps.keys と同じ形(弦ごとの行。弦 = key + cents)。
 * toString: 表の行の高さ(鍵 + セント)→ その行が付く弦の鍵 + セント(§8.13 の「一番近い弦」)。省くとそのまま
 */
export function prepKeysOf(doc: PrepDoc, toString: (key: number, cents: number) => { key: number; cents: number } = (key, cents) => ({ key, cents })): PrepKeyRow[] {
  const rows = new Map<string, PrepKeyRow>();
  for (const it of doc.items) {
    const r = resolveItem(it, doc);
    if (!r) continue;
    const s = toString(it.key, it.cents);
    const id = `${s.key}|${Math.round(s.cents * 1000)}`;
    const row = rows.get(id) ?? { key: s.key, cents: s.cents, items: [] };
    const params: Record<string, number> = {};
    for (const p of KIND_PARAMS[r.kind]) params[p] = r.params[p];
    row.items.push({ object: it.object, kind: r.kind, pos: r.pos, strings: it.strings, ...params });
    rows.set(id, row);
  }
  return [...rows.values()].sort((a, b) => a.key + a.cents / 100 - (b.key + b.cents / 100));
}
