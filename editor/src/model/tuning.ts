// 音律(docs/app_design.md §2.2・§8.9)。譜面のツールバーで選べる音律の一覧と、プロジェクトへの入れ方。
// - 12 音の音律(12 平均律・純正律・ミーントーン・12 音の .scl): ピアノの鍵ごとの調律を変える(tuning。主音を選び A4 = 440 Hz)。
//   音符は鍵の上(cents 0)に置き、譜面ではその鍵の調律のぶんずらして描く。共鳴弦も同じ音律になる。
// - それ以外(24・19 平均律など): ピアノは 12 平均律のまま(tuning: null)、pitch_grid に .scl を入れて「置ける高さ」にする。
//   音符は近い鍵 + cents で鳴らす(pitchGrid.ts)。
// 鍵 → 周波数は、ふだんはエンジンの tuning.keys を使う。ここの tuningHz・tuningKeys は、譜面の名目の高さ(ストレッチなし)と
// モック(偽のエンジン)用。.scl・.kbm の読み方は tuning.py と同じ(Scala の仕様)。

import scl19 from "../../../scales/19edo.scl?raw";
import scl24 from "../../../scales/24edo.scl?raw";
import sclJi from "../../../scales/ji_5limit.scl?raw";
import sclMeantone from "../../../scales/meantone_quarter.scl?raw";
import scl12 from "../../../scales/12edo.scl?raw";
import type { PitchGrid, Project, Tuning } from "./types";

export const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];

export interface TuningPreset {
  id: string;
  name: string;
  /** 短い説明(選ぶところの title) */
  hint: string;
  /** null = 12 平均律 */
  scl: string | null;
  file: string | null;
  /** "keys" = 鍵ごとに調律する(12 音。主音を選ぶ)、"grid" = ピアノは 12 平均律のまま高さの格子にする */
  kind: "keys" | "grid";
}

export const TUNING_PRESETS: TuningPreset[] = [
  { id: "12edo", name: "12-EDO", hint: "ふつうのピアノ。A4 = 440 Hz", scl: null, file: null, kind: "keys" },
  {
    id: "24edo", name: "24-EDO", hint: "鍵の上と、鍵と鍵の間の線の上(±50 ¢)に置ける。ピアノは 12 平均律のまま、間の音は近い鍵を 50 ¢ ずらして鳴らす",
    scl: scl24, file: "24edo.scl", kind: "grid",
  },
  {
    id: "19edo", name: "19-EDO", hint: "1 段 ≒ 63 ¢ の格子に置ける(C4 を基準)。ピアノは 12 平均律のまま、近い鍵をずらして鳴らす",
    scl: scl19, file: "19edo.scl", kind: "grid",
  },
  { id: "ji", name: "Just 5-limit", hint: "主音から純正の比(5/4・3/2 など)で鍵ごとに調律する。A4 = 440 Hz に合わせる", scl: sclJi, file: "ji_5limit.scl", kind: "keys" },
  { id: "meantone", name: "Meantone ¼", hint: "長三度が純正。主音から鍵ごとに調律し、A4 = 440 Hz に合わせる", scl: sclMeantone, file: "meantone_quarter.scl", kind: "keys" },
];

const SCL_12 = scl12;

/** 12 音の音律の主音を root(0 = C 〜 11 = B)にし、A4(鍵 69)を 440 Hz にする .kbm */
export function rootedKbm(root: number): string {
  const r = ((Math.round(root) % 12) + 12) % 12;
  const mapping = Array.from({ length: 12 }, (_, i) => String(i)).join("\n");
  return [
    `! 主音 ${NOTE_NAMES[r]}(鍵 ${60 + r} を 0 段目)、A4(鍵 69)= 440 Hz。physpiano のエディタが作った`,
    "! 割り当ての大きさ",
    "12",
    "! 最初の鍵 / 最後の鍵",
    "0",
    "127",
    "! 中央の鍵(0 段目)",
    String(60 + r),
    "! 基準の鍵と周波数",
    "69",
    "440.0",
    "! 周期にあたる段",
    "12",
    "! 割り当て",
    mapping,
    "",
  ].join("\n");
}

/** 音律の設定(プロジェクトの tuning と pitch_grid の組) */
export interface TuningSetting {
  tuning: Tuning | null;
  pitch_grid: PitchGrid | null;
}

/** 1 オクターブ(1200 ¢)ちょうどに 12 音の .scl か(鍵ごとに調律できる) */
export function isTwelveTone(scl: string): boolean {
  try {
    const s = parseScl(scl);
    return s.cents.length === 12 && Math.abs(s.cents[11] - 1200) < 0.01;
  } catch {
    return false;
  }
}

/** .scl の中身 → 設定。12 音なら鍵ごとに調律(主音 root)、それ以外は高さの格子 */
export function settingFromScl(scl: string, file: string | null, root = 0): TuningSetting {
  if (isTwelveTone(scl)) return { tuning: { scl, kbm: rootedKbm(root), file }, pitch_grid: null };
  return { tuning: null, pitch_grid: { scl, file } };
}

/** 一覧から選んだもの → 設定 */
export function presetSetting(id: string, root = 0): TuningSetting {
  const p = TUNING_PRESETS.find((x) => x.id === id);
  if (!p || p.scl === null) return { tuning: null, pitch_grid: null };
  if (p.kind === "grid") return { tuning: null, pitch_grid: { scl: p.scl, file: p.file } };
  return { tuning: { scl: p.scl, kbm: rootedKbm(root), file: p.file }, pitch_grid: null };
}

export function setTuningSetting(p: Project, s: TuningSetting): Project {
  if (JSON.stringify(s.tuning) === JSON.stringify(p.tuning) && JSON.stringify(s.pitch_grid) === JSON.stringify(p.pitch_grid ?? null)) return p;
  const next: Project = { ...p, tuning: s.tuning };
  if (s.pitch_grid) next.pitch_grid = s.pitch_grid;
  else delete next.pitch_grid;
  return next;
}

const norm = (s: string) => s.replace(/\r\n?/g, "\n").trim();

export interface TuningIdentity {
  /** 一覧の id か、"file"(自分の .scl) */
  id: string;
  /** 主音(鍵ごとに調律するときだけ意味がある) */
  root: number;
  name: string;
  kind: "keys" | "grid";
}

/** 今のプロジェクトの音律が一覧のどれか(主音つき) */
export function identifyTuning(p: Pick<Project, "tuning"> & { pitch_grid?: PitchGrid | null }): TuningIdentity {
  const g = p.pitch_grid ?? null;
  if (g) {
    const s = norm(g.scl);
    const pre = TUNING_PRESETS.find((x) => x.kind === "grid" && x.scl !== null && norm(x.scl) === s);
    if (pre) return { id: pre.id, root: 0, name: pre.name, kind: "grid" };
    return { id: "file", root: 0, name: sclName(g.scl, g.file), kind: "grid" };
  }
  const t = p.tuning;
  if (t === null) return { id: "12edo", root: 0, name: "12-EDO", kind: "keys" };
  const s = norm(t.scl);
  let root = 0;
  let rooted = false;
  if (t.kbm) {
    try {
      const k = parseKbm(t.kbm);
      if (norm(t.kbm) === norm(rootedKbm(k.middle - 60))) {
        root = k.middle - 60;
        rooted = true;
      }
    } catch {
      /* 一覧のものではない */
    }
  }
  if (s === norm(SCL_12) && (rooted || !t.kbm)) return { id: "12edo", root: 0, name: "12-EDO", kind: "keys" };
  if (rooted) {
    const pre = TUNING_PRESETS.find((x) => x.kind === "keys" && x.scl !== null && norm(x.scl) === s);
    if (pre) return { id: pre.id, root, name: pre.name, kind: "keys" };
  }
  return { id: "file", root, name: sclName(t.scl, t.file), kind: "keys" };
}

function sclName(scl: string, file: unknown): string {
  let desc = "";
  try {
    desc = parseScl(scl).description;
  } catch {
    /* 名前だけ出せればよい */
  }
  return desc || (typeof file === "string" ? file : "") || "自分の .scl";
}

/** 鍵ごとに調律していて、主音を選べるか(一覧の 12 音の音律か、主音つきの自分の .scl) */
export function canPickRoot(p: Project): boolean {
  if (p.pitch_grid || p.tuning === null) return false;
  const id = identifyTuning(p);
  return id.id !== "12edo" && !!p.tuning.kbm && norm(p.tuning.kbm) === norm(rootedKbm(id.root));
}

/** 主音を変える(鍵ごとに調律しているときだけ) */
export function setRoot(p: Project, root: number): Project {
  if (!canPickRoot(p) || !p.tuning) return p;
  return setTuningSetting(p, { tuning: { ...p.tuning, kbm: rootedKbm(root) }, pitch_grid: null });
}

// ---------------------------------------------------------------- Scala(tuning.py と同じ)

export interface Scale {
  description: string;
  /** 1 段目〜N 段目(最後が周期)のセント */
  cents: number[];
}

export interface KeyMap {
  size: number;
  first: number;
  last: number;
  middle: number;
  refKey: number;
  refHz: number;
  octaveDegree: number;
  mapping: (number | null)[];
}

const C4_HZ = 261.6255653005986;

function lines(text: string): string[] {
  return text.split(/\r\n?|\n/).filter((l) => !l.trimStart().startsWith("!")).map((l) => l.trim());
}

function parsePitch(tok: string): number {
  if (tok.includes(".")) {
    const v = Number(tok);
    if (!Number.isFinite(v)) throw new Error(`音高が読めない: ${tok}`);
    return v;
  }
  const [a, b] = tok.split("/");
  const r = Number(a) / (b === undefined ? 1 : Number(b));
  if (!(r > 0)) throw new Error(`比は正の数: ${tok}`);
  return 1200 * Math.log2(r);
}

export function parseScl(text: string): Scale {
  const ls = lines(text);
  if (ls.length < 2) throw new Error(".scl が短すぎる");
  const count = parseInt(ls[1].split(/\s+/)[0], 10);
  const body = ls.slice(2).filter((l) => l);
  if (!(count >= 1) || body.length < count) throw new Error(`.scl の音の数 ${count} に対して音高の行が ${body.length} 行`);
  const cents = body.slice(0, count).map((l) => parsePitch(l.split(/\s+/)[0]));
  if (!(cents[cents.length - 1] > 0)) throw new Error("最後の段(周期)は 0 セントより大きい");
  return { description: ls[0], cents };
}

export function parseKbm(text: string): KeyMap {
  const ls = lines(text).filter((l) => l);
  if (ls.length < 7) throw new Error(".kbm が短すぎる");
  const tok = ls.map((l) => l.split(/\s+/)[0]);
  const [size, first, last, middle, refKey] = tok.slice(0, 5).map((t) => parseInt(t, 10));
  return {
    size, first, last, middle, refKey,
    refHz: Number(tok[5]),
    octaveDegree: parseInt(tok[6], 10),
    mapping: tok.slice(7, 7 + size).map((t) => (t.toLowerCase() === "x" ? null : parseInt(t, 10))),
  };
}

const DEFAULT_KBM: KeyMap = { size: 0, first: 0, last: 127, middle: 60, refKey: 60, refHz: C4_HZ, octaveDegree: 0, mapping: [] };

function degreeCents(s: Scale, d: number): number {
  const n = Math.floor(d / s.cents.length);
  const r = d - n * s.cents.length;
  return n * s.cents[s.cents.length - 1] + (r ? s.cents[r - 1] : 0);
}

function degree(k: KeyMap, key: number, scaleSize: number): number | null {
  const off = key - k.middle;
  if (k.size === 0) return off;
  const n = Math.floor(off / k.size);
  const r = off - n * k.size;
  const d = r < k.mapping.length ? k.mapping[r] : null;
  if (d === null || d === undefined) return null;
  return d + n * (k.octaveDegree || scaleSize);
}

/** 鍵 → 周波数の関数(鳴らない鍵は null)。ストレッチは入れない */
export function tuningHz(t: Tuning | null): (key: number) => number | null {
  if (t === null) return (key) => 440 * 2 ** ((key - 69) / 12);
  const s = parseScl(t.scl);
  const k = t.kbm ? parseKbm(t.kbm) : DEFAULT_KBM;
  const dRef = degree(k, k.refKey, s.cents.length);
  if (dRef === null) throw new Error(`基準の鍵 ${k.refKey} に段がない`);
  const refCents = degreeCents(s, dRef);
  return (key) => {
    if (key < k.first || key > k.last) return null;
    const d = degree(k, key, s.cents.length);
    if (d === null) return null;
    return k.refHz * 2 ** ((degreeCents(s, d) - refCents) / 1200);
  };
}

/** tuning.keys と同じ形の表(21〜108 のうち 16〜5000 Hz の中) */
export function tuningKeys(t: Tuning | null): { key: number; f0: number; cents_from_12tet: number }[] {
  const hz = tuningHz(t);
  const out = [];
  for (let m = 21; m <= 108; m++) {
    const f = hz(m);
    if (f === null || f < 16 || f > 5000) continue;
    const et = 440 * 2 ** ((m - 69) / 12);
    out.push({ key: m, f0: Math.round(f * 1e6) / 1e6, cents_from_12tet: Math.round(1200 * Math.log2(f / et) * 1e6) / 1e6 });
  }
  return out;
}
