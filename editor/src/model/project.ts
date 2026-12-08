// プロジェクトの読み書きと編集(docs/app_design.md §2)。
// 読み込みは「形を確かめるだけ」で、中身は書き換えない(知らない項目もそのまま持つ → 保存で消えない)。
// 編集の関数はどれも新しいオブジェクトを返す(undo / redo のため、もとの値は変えない)。

import { MeterMap, MeterError } from "./meter";
import { setPedalRange } from "./pedal";
import { trimOverlaps } from "./notes";
import { contextOfProject, stringIdOf } from "./pitchGrid";
import { TempoError, normalizeTempo } from "./time";
import { setRoot, setTuningSetting, type TuningSetting } from "./tuning";
import {
  FORMAT,
  KEY_MAX,
  KEY_MIN,
  VEL_MAX,
  VEL_MIN,
  type Note,
  type PedalName,
  type Project,
} from "./types";

export class ProjectError extends Error {
  constructor(
    readonly code: "bad_request" | "unsupported_format" | "invalid_project",
    message: string,
    /** JSON Pointer(例 /notes/3/key) */
    readonly path?: string,
  ) {
    super(path ? `${message}(${path})` : message);
  }
}

export function randomUuid(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  // 予備(randomUUID のない古い環境)
  const h = Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16));
  h[12] = "4";
  h[16] = ((parseInt(h[16], 16) & 3) | 8).toString(16);
  const s = h.join("");
  return `${s.slice(0, 8)}-${s.slice(8, 12)}-${s.slice(12, 16)}-${s.slice(16, 20)}-${s.slice(20)}`;
}

/** 新しいプロジェクト(docs/schema/examples/project_min.json と同じ既定値) */
export function newProject(id: string = randomUuid()): Project {
  return {
    format: FORMAT,
    id,
    engine_version: null,
    tempo: [{ beat: 0, bpm: 120 }],
    meter: [{ bar: 1, num: 4, den: 4 }],
    tuning: null,
    instrument: {
      voicing: [
        [21, 0.0],
        [108, 0.0],
      ],
      warmth_db: 3.0,
      resonance: 1.0,
      room: { wet: 0.3, room_size: 1.0, lid: 1.0, width: 1.0, brightness: 0.0 },
      gain_db: 0.0,
    },
    preparations: null,
    notes: [],
    pedals: { sustain: [], soft: [], sostenuto: [] },
  };
}

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

function fail(message: string, path: string): never {
  throw new ProjectError("invalid_project", message, path);
}

/** 形を確かめる(中身は変えない)。だめなら ProjectError */
export function validateProject(data: unknown): Project {
  if (!isObj(data)) throw new ProjectError("bad_request", "プロジェクトがオブジェクトではない");
  if (data.format !== FORMAT) {
    throw new ProjectError("unsupported_format", `format が ${FORMAT} ではない(${String(data.format)})`, "/format");
  }
  if (typeof data.id !== "string" || data.id.length === 0) fail("id は空でない文字列", "/id");
  if (data.engine_version !== undefined && data.engine_version !== null && typeof data.engine_version !== "string") {
    fail("engine_version は文字列か null", "/engine_version");
  }

  // tempo
  if (!Array.isArray(data.tempo) || data.tempo.length === 0) fail("tempo は 1 点以上の配列", "/tempo");
  data.tempo.forEach((p, i) => {
    if (!isObj(p)) fail("tempo の点はオブジェクト", `/tempo/${i}`);
    if (!isNum(p.beat) || p.beat < 0) fail("beat は 0 以上の数", `/tempo/${i}/beat`);
    if (!isNum(p.bpm) || p.bpm <= 0 || p.bpm > 1000) fail("bpm は 0 より大きく 1000 以下", `/tempo/${i}/bpm`);
  });
  try {
    normalizeTempo(data.tempo as Project["tempo"]);
  } catch (e) {
    if (e instanceof TempoError) fail(e.message, "/tempo");
    throw e;
  }

  // meter
  if (!Array.isArray(data.meter) || data.meter.length === 0) fail("meter は 1 点以上の配列", "/meter");
  data.meter.forEach((p, i) => {
    if (!isObj(p)) fail("meter の点はオブジェクト", `/meter/${i}`);
    if (!Number.isInteger(p.bar) || (p.bar as number) < 1) fail("bar は 1 以上の整数", `/meter/${i}/bar`);
    if (!Number.isInteger(p.num) || (p.num as number) < 1 || (p.num as number) > 64) fail("num は 1〜64", `/meter/${i}/num`);
    if (!Number.isInteger(p.den) || (p.den as number) < 1 || (p.den as number) > 64) fail("den は 1〜64 の整数", `/meter/${i}/den`);
  });
  try {
    new MeterMap(data.meter as Project["meter"]);
  } catch (e) {
    if (e instanceof MeterError) fail(e.message, "/meter");
    throw e;
  }

  // tuning
  if (!("tuning" in data)) fail("tuning がない(12 平均律なら null)", "/tuning");
  if (data.tuning !== null) {
    if (!isObj(data.tuning)) fail("tuning は null か {scl, kbm}", "/tuning");
    if (typeof data.tuning.scl !== "string" || data.tuning.scl.length === 0) fail("scl は空でない文字列", "/tuning/scl");
    if (data.tuning.kbm !== null && typeof data.tuning.kbm !== "string") fail("kbm は文字列か null", "/tuning/kbm");
  }

  // bend(省略可)
  if (data.bend !== undefined) {
    if (!Array.isArray(data.bend)) fail("bend は配列", "/bend");
    data.bend.forEach((pt, i) => {
      if (!Array.isArray(pt) || pt.length !== 2 || !isNum(pt[0]) || !isNum(pt[1]) || pt[0] < 0 || Math.abs(pt[1]) > 1200) {
        fail("[拍 ≥ 0, セント −1200〜+1200]", `/bend/${i}`);
      }
    });
  }

  // pitch_grid(省略可)
  if (data.pitch_grid !== undefined && data.pitch_grid !== null) {
    if (!isObj(data.pitch_grid) || typeof data.pitch_grid.scl !== "string" || data.pitch_grid.scl.length === 0) {
      fail("pitch_grid は null か {scl}", "/pitch_grid");
    }
  }

  // instrument(この画面では編集しないので、形だけ)
  if (!isObj(data.instrument)) fail("instrument はオブジェクト", "/instrument");
  if (!Array.isArray(data.instrument.voicing) || data.instrument.voicing.length === 0) {
    fail("voicing は 1 点以上の配列", "/instrument/voicing");
  }
  for (const k of ["warmth_db", "resonance", "gain_db"]) {
    if (!isNum(data.instrument[k])) fail(`${k} は数`, `/instrument/${k}`);
  }
  if (!isObj(data.instrument.room)) fail("room はオブジェクト", "/instrument/room");

  // preparations
  if (!("preparations" in data)) fail("preparations がない(なしなら null)", "/preparations");
  if (data.preparations !== null) {
    if (!isObj(data.preparations) || typeof data.preparations.toml !== "string") {
      fail("preparations は null か {toml}", "/preparations");
    }
  }

  // notes
  if (!Array.isArray(data.notes)) fail("notes は配列", "/notes");
  const ids = new Set<string>();
  data.notes.forEach((n, i) => {
    const p = `/notes/${i}`;
    if (!isObj(n)) fail("音符はオブジェクト", p);
    if (typeof n.id !== "string" || n.id.length === 0) fail("id は空でない文字列", `${p}/id`);
    if (ids.has(n.id)) fail(`id が重なっている(${n.id})`, `${p}/id`);
    ids.add(n.id);
    if (!isNum(n.beat) || n.beat < 0) fail("beat は 0 以上", `${p}/beat`);
    if (!isNum(n.len) || n.len <= 0) fail("len は 0 より大きい", `${p}/len`);
    if (!Number.isInteger(n.key) || (n.key as number) < KEY_MIN || (n.key as number) > KEY_MAX) {
      fail(`key は ${KEY_MIN}〜${KEY_MAX} の整数`, `${p}/key`);
    }
    if (!isNum(n.cents) || n.cents < -100 || n.cents > 100) fail("cents は −100〜+100", `${p}/cents`);
    if (!Number.isInteger(n.vel) || (n.vel as number) < VEL_MIN || (n.vel as number) > VEL_MAX) {
      fail(`vel は ${VEL_MIN}〜${VEL_MAX} の整数`, `${p}/vel`);
    }
  });

  // pedals
  if (!isObj(data.pedals)) fail("pedals はオブジェクト", "/pedals");
  for (const name of ["sustain", "soft", "sostenuto"]) {
    const ped = data.pedals[name];
    if (!Array.isArray(ped)) fail(`${name} は配列`, `/pedals/${name}`);
    ped.forEach((pt, i) => {
      if (!Array.isArray(pt) || pt.length !== 2 || !isNum(pt[0]) || !isNum(pt[1]) || pt[0] < 0 || pt[1] < 0 || pt[1] > 1) {
        fail("[拍 ≥ 0, 値 0〜1]", `/pedals/${name}/${i}`);
      }
    });
  }
  return data as Project;
}

export function parseProject(text: string): Project {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch (e) {
    throw new ProjectError("bad_request", `JSON として読めない: ${(e as Error).message}`);
  }
  return validateProject(data);
}

/** 保存用の文字列(知らない項目もそのまま出る) */
export function serializeProject(p: Project): string {
  return JSON.stringify(p, null, 2) + "\n";
}

// ---------------------------------------------------------------- 編集

/** 音符を足す・変える(同じ id は置き換え)。そのあと同じ鍵の重なりを切る(edited の音符が勝つ) */
export function upsertNotes(p: Project, changed: readonly Note[]): Project {
  const byId = new Map(changed.map((n) => [n.id, n]));
  const notes: Note[] = p.notes.map((n) => byId.get(n.id) ?? n);
  const existing = new Set(p.notes.map((n) => n.id));
  for (const n of changed) if (!existing.has(n.id)) notes.push(n);
  const ctx = contextOfProject(p);
  return { ...p, notes: trimOverlaps(notes, new Set(byId.keys()), (n) => stringIdOf(n, ctx)) };
}

/**
 * 同じ弦に重なった音符を切る(§2.3。並びの後の音が勝つ)。変わらなければ同じ版を返す。
 * 弦は音律で決まる(格子の音律では高さごと、ほかは鍵ごと。§8.13)ので、音律を替えると、別の弦だった音符が同じ弦に重なる
 */
export function trimNoteOverlaps(p: Project): Project {
  const ctx = contextOfProject(p);
  const notes = trimOverlaps(p.notes, new Set(), (n) => stringIdOf(n, ctx));
  if (notes.length === p.notes.length && notes.every((n, i) => n === p.notes[i])) return p;
  return { ...p, notes };
}

/** 音律を替える(譜面のツールバー)。替えて同じ弦に重なった音符は、音符を動かしたときと同じ規則で切る */
export function withTuning(p: Project, s: TuningSetting): Project {
  const next = setTuningSetting(p, s);
  return next === p ? p : trimNoteOverlaps(next);
}

/** 主音を替える(鍵ごとに調律する音律)。withTuning と同じく重なりを切る */
export function withRoot(p: Project, root: number): Project {
  const next = setRoot(p, root);
  return next === p ? p : trimNoteOverlaps(next);
}

export function deleteNotes(p: Project, ids: ReadonlySet<string>): Project {
  if (ids.size === 0) return p;
  const notes = p.notes.filter((n) => !ids.has(n.id));
  if (notes.length === p.notes.length) return p;
  return { ...p, notes };
}

/** 最初のテンポの点の bpm を変える(ほかの点は残す。この画面のテンポは一定の想定) */
export function setFirstBpm(p: Project, bpm: number): Project {
  const tempo = p.tempo.slice();
  const i = tempo.findIndex((t) => t.beat === 0);
  if (i < 0) return p;
  // 同じ beat 0 が複数あれば後の点が勝つので、最後の beat 0 を変える
  let last = i;
  tempo.forEach((t, j) => {
    if (t.beat === 0) last = j;
  });
  if (tempo[last].bpm === bpm) return p;
  tempo[last] = { ...tempo[last], bpm };
  return { ...p, tempo };
}

/** 最初の拍子(bar 1)を変える(ほかの点は残す) */
export function setFirstMeter(p: Project, num: number, den: number): Project {
  const meter = p.meter.slice();
  let last = -1;
  meter.forEach((m, j) => {
    if (m.bar === 1) last = j;
  });
  if (last < 0) return p;
  if (meter[last].num === num && meter[last].den === den) return p;
  meter[last] = { ...meter[last], num, den };
  return { ...p, meter };
}

export function setPedal(p: Project, name: PedalName, b0: number, b1: number, value: number): Project {
  const next = setPedalRange(p.pedals[name], b0, b1, value);
  return { ...p, pedals: { ...p.pedals, [name]: next } };
}

export function setPedalPoints(p: Project, name: PedalName, points: Project["pedals"]["sustain"]): Project {
  return { ...p, pedals: { ...p.pedals, [name]: points } };
}

/** 最後の音の終わり(拍) */
export function projectEndBeat(p: Project): number {
  let end = 0;
  for (const n of p.notes) end = Math.max(end, n.beat + n.len);
  for (const name of ["sustain", "soft", "sostenuto"] as const) {
    for (const [b] of p.pedals[name]) end = Math.max(end, b);
  }
  return end;
}
