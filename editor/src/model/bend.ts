// ピッチベンド(project.bend。docs/app_design.md §8.10)。[拍, セント] の並び。
// 点と点の間は直線、最初の点より前は最初の点の値、最後の点より後は最後の点の値。なし・空は 0。全部の音にかかる。
// 同じ拍に 2 点 = その拍で垂直に飛ぶ(最初 = 左から来る値、後 = 右へ出る値)。3 点以上は最初と最後だけ残す。
// 画面では点を置いて直線でつなぐ(クリックで点を足す・ドラッグで動かす・右クリックで消す)。

import type { BendPoint, Project } from "./types";

export const BEND_MAX = 1200;
const EPS = 1e-9;

export const clampCents = (c: number) => Math.max(-BEND_MAX, Math.min(BEND_MAX, Math.round(c * 100) / 100));

const same = (a: number, b: number) => Math.abs(a - b) < EPS;

/** 拍の昇順(安定)。同じ拍の点は最初と最後の 2 つだけ残す */
export function cleanBend(pts: readonly BendPoint[]): BendPoint[] {
  const sorted = pts.map((p, i) => ({ p, i })).sort((a, b) => a.p[0] - b.p[0] || a.i - b.i);
  const out: BendPoint[] = [];
  for (const { p } of sorted) {
    const n = out.length;
    if (n >= 2 && same(out[n - 1][0], p[0]) && same(out[n - 2][0], p[0])) out[n - 1] = [p[0], p[1]];
    else out.push([p[0], p[1]]);
  }
  return out;
}

/** その拍のベンド(セント)。飛ぶ拍ちょうどでは右の値 */
export function bendAt(pts: readonly BendPoint[] | undefined, beat: number): number {
  if (!pts || pts.length === 0) return 0;
  const p = cleanBend(pts);
  if (beat < p[0][0]) return p[0][1];
  let j = 0;
  while (j + 1 < p.length && p[j + 1][0] <= beat + EPS) j++;
  if (j === p.length - 1) return p[j][1];
  const [b0, v0] = p[j];
  const [b1, v1] = p[j + 1];
  return b1 - b0 < EPS ? v1 : v0 + ((v1 - v0) * (beat - b0)) / (b1 - b0);
}

/** その拍にある点の数(0〜2) */
function countAt(pts: readonly BendPoint[], beat: number): number {
  return pts.filter(([b]) => same(b, beat)).length;
}

/**
 * 点を足す。その拍に点がなければ並びに入れる。1 つあれば、その後ろに入れて 2 点にする(その拍で飛ぶ。足した点 = 右へ出る値)。
 * 2 つあれば足さない(null)。→ 新しい並びと、足した点の番号
 */
export function addBendPoint(base: readonly BendPoint[], beat: number, cents: number): { pts: BendPoint[]; index: number } | null {
  const pts = cleanBend(base);
  if (countAt(pts, beat) >= 2) return null;
  let i = 0;
  while (i < pts.length && pts[i][0] <= beat + EPS) i++;
  pts.splice(i, 0, [beat, clampCents(cents)]);
  return { pts, index: i };
}

/**
 * i 番目の点を (beat, cents) へ動かす。並びの順は変えない(隣の点を追い越さない)。
 * 隣の点の拍に重ねると 2 点(その拍で飛ぶ)になる。隣がもう 2 点なら重ねられないので、重ならない一番近い位置で止まる
 * (止まる位置がなければ拍はそのまま)。
 */
export function moveBendPoint(base: readonly BendPoint[], i: number, beat: number, cents: number, step = 1 / 64): BendPoint[] {
  const pts = base.map((p) => [p[0], p[1]] as BendPoint);
  if (i < 0 || i >= pts.length) return pts;
  const prev = pts[i - 1];
  const next = pts[i + 1];
  // 隣の点の相方(同じ拍の点)が自分でなければ、その隣は 2 点 → 重ねられない
  const prevFull = prev && pts[i - 2] && same(pts[i - 2][0], prev[0]);
  const nextFull = next && pts[i + 2] && same(pts[i + 2][0], next[0]);
  let lo = prev ? prev[0] : 0;
  let hi = next ? next[0] : Infinity;
  if (prevFull) lo += step;
  if (nextFull) hi -= step;
  let b = Math.max(0, beat);
  if (lo > hi) b = pts[i][0];
  else b = Math.min(hi, Math.max(lo, b));
  pts[i] = [b, clampCents(cents)];
  return pts;
}

/** i 番目の点を消す */
export function deleteBendPoint(base: readonly BendPoint[], i: number): BendPoint[] {
  return base.filter((_, j) => j !== i).map((p) => [p[0], p[1]] as BendPoint);
}

/** 消す: [lo, hi] の中の点を消す */
export function eraseBend(base: readonly BendPoint[], lo: number, hi: number): BendPoint[] {
  return cleanBend(base).filter(([b]) => b < lo - EPS || b > hi + EPS);
}

export function setBend(p: Project, pts: BendPoint[]): Project {
  const clean = cleanBend(pts);
  if (JSON.stringify(clean) === JSON.stringify(p.bend ?? [])) return p;
  const next: Project = { ...p };
  if (clean.length) next.bend = clean;
  else delete next.bend;
  return next;
}
