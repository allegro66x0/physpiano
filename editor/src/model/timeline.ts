// テンポと拍子の編集(docs/app_design.md §2.1)。テンポのトラック・拍子のトラックとツールバーが使う。
// - tempo: beat の昇順・最初の点は beat 0・同じ beat は1点(後の点が勝つ)に整えて返す。テンポは階段状(次の点まで一定)。
// - meter: bar の昇順・最初の点は bar 1・同じ bar は1点に整えて返す。拍子は小節の頭でしか変わらない。
// どれも新しい配列を返し、点の知らない項目は残す(§2.5)。何も変わらなければ元の Project をそのまま返す。

import type { MeterPoint, Project, TempoPoint } from "./types";

export const BPM_MIN = 1;
export const BPM_MAX = 1000;
export const METER_NUM_MAX = 64;
export const METER_DEN_MAX = 64;

const EPS = 1e-9;

/** 並べ替え(安定)・同じ beat は後の点を残す */
export function cleanTempo(tempo: readonly TempoPoint[]): TempoPoint[] {
  const sorted = tempo.map((p, i) => ({ p, i })).sort((a, b) => a.p.beat - b.p.beat || a.i - b.i);
  const out: TempoPoint[] = [];
  for (const { p } of sorted) {
    const last = out[out.length - 1];
    if (last && Math.abs(last.beat - p.beat) < EPS) out[out.length - 1] = p;
    else out.push(p);
  }
  return out;
}

/** 並べ替え(安定)・同じ bar は後の点を残す */
export function cleanMeter(meter: readonly MeterPoint[]): MeterPoint[] {
  const sorted = meter.map((p, i) => ({ p, i })).sort((a, b) => a.p.bar - b.p.bar || a.i - b.i);
  const out: MeterPoint[] = [];
  for (const { p } of sorted) {
    const last = out[out.length - 1];
    if (last && last.bar === p.bar) out[out.length - 1] = p;
    else out.push(p);
  }
  return out;
}

const sameJson = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

function withTempo(p: Project, tempo: TempoPoint[]): Project {
  const t = cleanTempo(tempo);
  return sameJson(t, p.tempo) ? p : { ...p, tempo: t };
}

function withMeter(p: Project, meter: MeterPoint[]): Project {
  const m = cleanMeter(meter);
  return sameJson(m, p.meter) ? p : { ...p, meter: m };
}

export const clampBpm = (bpm: number) => Math.min(BPM_MAX, Math.max(BPM_MIN, Math.round(bpm * 100) / 100));

/** その拍で効いているテンポの点(整えたあとの並びでの位置) */
export function tempoIndexAt(tempo: readonly TempoPoint[], beat: number): number {
  const t = cleanTempo(tempo);
  let idx = 0;
  t.forEach((q, i) => {
    if (q.beat <= beat + EPS) idx = i;
  });
  return idx;
}

/** beat にテンポの点を置く(同じ拍に点があれば bpm を変える) */
export function setTempoPoint(p: Project, beat: number, bpm: number): Project {
  const b = Math.max(0, beat);
  const t = cleanTempo(p.tempo);
  const i = t.findIndex((q) => Math.abs(q.beat - b) < EPS);
  if (i >= 0) t[i] = { ...t[i], bpm: clampBpm(bpm) };
  else t.push({ beat: b, bpm: clampBpm(bpm) });
  return withTempo(p, t);
}

/** その拍で効いているテンポを変える(点は増やさない。ツールバーの入力) */
export function setTempoAt(p: Project, beat: number, bpm: number): Project {
  const t = cleanTempo(p.tempo);
  const i = tempoIndexAt(t, beat);
  t[i] = { ...t[i], bpm: clampBpm(bpm) };
  return withTempo(p, t);
}

/** 点を動かす。beat 0 の点は動かさない(bpm だけ変える)。行き先に点があれば、動かした点が勝つ */
export function moveTempoPoint(p: Project, fromBeat: number, toBeat: number, bpm: number): Project {
  const t = cleanTempo(p.tempo);
  const i = t.findIndex((q) => Math.abs(q.beat - fromBeat) < EPS);
  if (i < 0) return p;
  // 最初の点(beat 0)は動かせない。ほかの点は beat 0 に重ねない
  if (i !== 0 && toBeat < EPS * 10) return p;
  const moved = { ...t[i], beat: i === 0 ? 0 : toBeat, bpm: clampBpm(bpm) };
  const rest = t.filter((_, j) => j !== i).filter((q) => Math.abs(q.beat - moved.beat) >= EPS);
  return withTempo(p, [...rest, moved]);
}

/** テンポの点を消す(beat 0 の点は消せない) */
export function deleteTempoPoint(p: Project, beat: number): Project {
  if (Math.abs(beat) < EPS) return p;
  const t = cleanTempo(p.tempo).filter((q) => Math.abs(q.beat - beat) >= EPS);
  return withTempo(p, t);
}

/** bar で拍子を変える(同じ bar に点があれば置き換える) */
export function setMeterPoint(p: Project, bar: number, num: number, den: number): Project {
  const b = Math.max(1, Math.round(bar));
  const m = cleanMeter(p.meter);
  const i = m.findIndex((q) => q.bar === b);
  if (i >= 0) m[i] = { ...m[i], num, den };
  else m.push({ bar: b, num, den });
  return withMeter(p, m);
}

/** その小節で効いている拍子の点の位置 */
export function meterIndexAt(meter: readonly MeterPoint[], bar: number): number {
  const m = cleanMeter(meter);
  let idx = 0;
  m.forEach((q, i) => {
    if (q.bar <= bar) idx = i;
  });
  return idx;
}

/** その小節で効いている拍子を変える(点は増やさない。ツールバーの入力) */
export function setMeterAt(p: Project, bar: number, num: number, den: number): Project {
  const m = cleanMeter(p.meter);
  const i = meterIndexAt(m, bar);
  m[i] = { ...m[i], num, den };
  return withMeter(p, m);
}

/** 拍子の点を別の小節へ動かす(bar 1 の点は動かさない) */
export function moveMeterPoint(p: Project, fromBar: number, toBar: number): Project {
  if (fromBar === 1) return p;
  const to = Math.max(2, Math.round(toBar));
  const m = cleanMeter(p.meter);
  const i = m.findIndex((q) => q.bar === fromBar);
  if (i < 0 || fromBar === to) return p;
  const moved = { ...m[i], bar: to };
  const rest = m.filter((_, j) => j !== i).filter((q) => q.bar !== to);
  return withMeter(p, [...rest, moved]);
}

/** 拍子の点を消す(bar 1 の点は消せない) */
export function deleteMeterPoint(p: Project, bar: number): Project {
  if (bar === 1) return p;
  return withMeter(p, cleanMeter(p.meter).filter((q) => q.bar !== bar));
}

/**
 * 「7/8」「7 / 8」「7」のような入力を読む。分子・分母は 1〜64 の整数。
 * 分母を省けば fallbackDen。読めなければ null。
 */
export function parseMeter(text: string, fallbackDen: number): { num: number; den: number } | null {
  const m = text.trim().replace(/[／]/g, "/").match(/^(\d+)\s*(?:\/\s*(\d+))?$/);
  if (!m) return null;
  const num = Number(m[1]);
  const den = m[2] === undefined ? fallbackDen : Number(m[2]);
  if (!validMeterPart(num, METER_NUM_MAX) || !validMeterPart(den, METER_DEN_MAX)) return null;
  return { num, den };
}

export function validMeterPart(v: number, max: number): boolean {
  return Number.isInteger(v) && v >= 1 && v <= max;
}
