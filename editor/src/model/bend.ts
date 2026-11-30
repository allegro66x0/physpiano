// ピッチベンド(project.bend。docs/app_design.md §8.10)。[拍, セント] の並び。
// 点と点の間は直線、最初の点より前は最初の点の値、最後の点より後は最後の点の値。なし・空は 0。全部の音にかかる。

import type { BendPoint, Project } from "./types";

export const BEND_MAX = 1200;
const EPS = 1e-9;

export const clampCents = (c: number) => Math.max(-BEND_MAX, Math.min(BEND_MAX, Math.round(c * 100) / 100));

/** 拍の昇順(安定)。同じ拍は後の点が勝つ */
export function cleanBend(pts: readonly BendPoint[]): BendPoint[] {
  const sorted = pts.map((p, i) => ({ p, i })).sort((a, b) => a.p[0] - b.p[0] || a.i - b.i);
  const out: BendPoint[] = [];
  for (const { p } of sorted) {
    const last = out[out.length - 1];
    if (last && Math.abs(last[0] - p[0]) < EPS) out[out.length - 1] = [p[0], p[1]];
    else out.push([p[0], p[1]]);
  }
  return out;
}

/** その拍のベンド(セント) */
export function bendAt(pts: readonly BendPoint[] | undefined, beat: number): number {
  if (!pts || pts.length === 0) return 0;
  const p = cleanBend(pts);
  if (beat <= p[0][0]) return p[0][1];
  for (let i = 1; i < p.length; i++) {
    if (beat <= p[i][0]) {
      const [b0, v0] = p[i - 1];
      const [b1, v1] = p[i];
      return b1 - b0 < EPS ? v1 : v0 + ((v1 - v0) * (beat - b0)) / (b1 - b0);
    }
  }
  return p[p.length - 1][1];
}

/**
 * 塗る: [lo, hi] の中の点を painted(拍 → セント)で置き換える。範囲の外の点はそのまま。
 * 同じ値が 3 つ以上まっすぐ並んだら、真ん中は省く(点を増やしすぎない)。
 */
export function paintBend(base: readonly BendPoint[], painted: ReadonlyMap<number, number>, lo: number, hi: number): BendPoint[] {
  const keep = cleanBend(base).filter(([b]) => b < lo - EPS || b > hi + EPS);
  const add: BendPoint[] = [...painted.entries()].map(([b, v]) => [b, clampCents(v)]);
  return simplify(cleanBend([...keep, ...add]));
}

/** 消す: [lo, hi] の中の点を消す */
export function eraseBend(base: readonly BendPoint[], lo: number, hi: number): BendPoint[] {
  return cleanBend(base).filter(([b]) => b < lo - EPS || b > hi + EPS);
}

/** 直線の上にある真ん中の点を省く(形は変わらない) */
export function simplify(p: BendPoint[]): BendPoint[] {
  if (p.length < 3) return p;
  const out: BendPoint[] = [p[0]];
  for (let i = 1; i < p.length - 1; i++) {
    const a = out[out.length - 1];
    const b = p[i];
    const c = p[i + 1];
    const t = (b[0] - a[0]) / (c[0] - a[0] || 1);
    const onLine = Math.abs(a[1] + (c[1] - a[1]) * t - b[1]) < 0.01;
    if (!onLine) out.push(b);
  }
  out.push(p[p.length - 1]);
  return out;
}

export function setBend(p: Project, pts: BendPoint[]): Project {
  const clean = cleanBend(pts);
  if (JSON.stringify(clean) === JSON.stringify(p.bend ?? [])) return p;
  const next: Project = { ...p };
  if (clean.length) next.bend = clean;
  else delete next.bend;
  return next;
}
