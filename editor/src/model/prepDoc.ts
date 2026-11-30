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

/** 1 鍵の 1 つの物体 */
export interface PrepItem {
  id: string;
  key: number;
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

export function keyLabel(k: number): string {
  return `${NAMES[k % 12]}${Math.floor(k / 12) - 1}`;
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

/** keys の値(60、"C4"、"C2-B2"、それらのリスト)→ 鍵の番号のリスト */
export function parseKeys(v: unknown): number[] {
  const one = (x: unknown): number[] => {
    if (typeof x === "number" && Number.isInteger(x)) return [x];
    if (typeof x !== "string") throw new TomlError(`鍵が読めない: ${JSON.stringify(x)}`);
    const n = noteNumber(x);
    if (n !== null) return [n];
    // 範囲: どこで切っても両側が鍵として読めるところ("C-1-C0" のような負のオクターブも)
    for (let i = 1; i < x.length; i++) {
      if (x[i] !== "-") continue;
      const a = noteNumber(x.slice(0, i));
      const b = noteNumber(x.slice(i + 1));
      if (a !== null && b !== null) {
        const out: number[] = [];
        for (let k = Math.min(a, b); k <= Math.max(a, b); k++) out.push(k);
        return out;
      }
    }
    throw new TomlError(`鍵が読めない: ${x}`);
  };
  return (Array.isArray(v) ? v.flatMap(one) : one(v)).filter((k) => k >= KEY_MIN && k <= KEY_MAX);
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
      const keys = parseKeys(r.keys);
      const params: PrepItem["params"] = {};
      for (const p of PARAMS) if (num(r[p]) !== undefined) params[p] = num(r[p]);
      const strings: StringSel = Array.isArray(r.strings) ? (r.strings.filter((x) => typeof x === "number") as number[]) : "all";
      for (const key of keys) {
        doc.items.push({ id: newItemId(), key, object: typeof r.object === "string" ? r.object : "rubber", pos: num(r.pos), strings, params: { ...params } });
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
  const items = doc.items.slice().sort((a, b) => a.key - b.key);
  for (const it of items) {
    const f = [`keys = ${tomlString(keyLabel(it.key))}`, `object = ${tomlString(it.object)}`];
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

/** モック用: エンジンの preps.keys と同じ形 */
export function prepKeysOf(doc: PrepDoc): { key: number; items: { object: string; kind: string; pos: number; strings: StringSel; [k: string]: unknown }[] }[] {
  const byKey = new Map<number, ReturnType<typeof prepKeysOf>[number]["items"]>();
  for (const it of doc.items) {
    const r = resolveItem(it, doc);
    if (!r) continue;
    const row = byKey.get(it.key) ?? [];
    const params: Record<string, number> = {};
    for (const p of KIND_PARAMS[r.kind]) params[p] = r.params[p];
    row.push({ object: it.object, kind: r.kind, pos: r.pos, strings: it.strings, ...params });
    byKey.set(it.key, row);
  }
  return [...byKey.entries()].sort((a, b) => a[0] - b[0]).map(([key, items]) => ({ key, items }));
}
