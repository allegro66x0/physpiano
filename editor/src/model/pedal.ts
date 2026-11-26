// ペダル(docs/app_design.md §2.4)。
// - [拍, 値] の並び(拍の昇順)。値は 0〜1。階段状(次の点まで同じ値。補間しない)。
// - 最初の点より前は 0。同じ拍に2点あれば、並びの後のほうが勝つ。

import type { PedalPoint } from "./types";

/** 安定に並べ替え、同じ拍は後の点だけ残す */
export function normalizePedal(pedal: readonly PedalPoint[]): PedalPoint[] {
  const sorted = pedal.map((p, i) => ({ p, i })).sort((a, b) => a.p[0] - b.p[0] || a.i - b.i);
  const out: PedalPoint[] = [];
  for (const { p } of sorted) {
    const last = out[out.length - 1];
    if (last && last[0] === p[0]) out[out.length - 1] = p;
    else out.push(p);
  }
  return out;
}

/** その拍でのペダルの値 */
export function pedalValueAt(pedal: readonly PedalPoint[], beat: number): number {
  let v = 0;
  for (const [b, val] of normalizePedal(pedal)) {
    if (b <= beat) v = val;
    else break;
  }
  return v;
}

/** 前と同じ値の点(最初の 0 も)を除く */
export function simplifyPedal(pedal: readonly PedalPoint[]): PedalPoint[] {
  const out: PedalPoint[] = [];
  let cur = 0;
  for (const p of normalizePedal(pedal)) {
    if (p[1] === cur) continue;
    out.push([p[0], p[1]]);
    cur = p[1];
  }
  return out;
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

/** [b0, b1) を値 v にする(b1 から先はもとの値のまま) */
export function setPedalRange(pedal: readonly PedalPoint[], b0: number, b1: number, v: number): PedalPoint[] {
  if (b1 < b0) [b0, b1] = [b1, b0];
  b0 = Math.max(0, b0);
  if (b1 <= b0) return simplifyPedal(pedal);
  const norm = normalizePedal(pedal);
  const after = pedalValueAt(norm, b1);
  const kept = norm.filter(([b]) => b < b0 || b > b1);
  kept.push([b0, clamp01(v)], [b1, after]);
  return simplifyPedal(kept);
}

/** b0 から次の点の手前までを値 v にする(次の点がなければ、その先ずっと) */
export function setPedalFrom(pedal: readonly PedalPoint[], b0: number, v: number): PedalPoint[] {
  b0 = Math.max(0, b0);
  const norm = normalizePedal(pedal);
  const next = norm.find(([b]) => b > b0);
  if (next) return setPedalRange(norm, b0, next[0], v);
  const kept = norm.filter(([b]) => b < b0);
  kept.push([b0, clamp01(v)]);
  return simplifyPedal(kept);
}

/** 拍の範囲 [start, end] の階段(描画用): [始まり, 終わり, 値] */
export function pedalSteps(pedal: readonly PedalPoint[], start: number, end: number): [number, number, number][] {
  const norm = normalizePedal(pedal);
  const out: [number, number, number][] = [];
  let curB = start;
  let curV = pedalValueAt(norm, start);
  for (const [b, v] of norm) {
    if (b <= start) continue;
    if (b >= end) break;
    out.push([curB, b, curV]);
    curB = b;
    curV = v;
  }
  out.push([curB, end, curV]);
  return out;
}
