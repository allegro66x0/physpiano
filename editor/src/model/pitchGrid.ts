// 譜面の高さの軸(docs/app_design.md §8.9)。
// 譜面の縦は「名目の高さ」(12 平均律の鍵の番号を小数にしたもの。60.5 = C4 + 50 ¢)。ストレッチ調律は入れない。
// - 鍵の名目の高さ = 鍵の番号 + 音律でのずれ(tuning を鍵ごとに調律しているとき。純正律の E なら −13.7 ¢)
// - 音符の名目の高さ = その鍵の名目の高さ + note.cents
// - 置ける高さ(格子) = pitch_grid があればその .scl の段(0 段目 = C4)、なければ各鍵の名目の高さ
// 置くときは、高さ → 一番近い鍵 + cents。同じ時刻にその鍵がふさがっていれば、±100 ¢ 以内の隣の鍵を使う
// (同じ仕込みの鍵だけ。物体は鍵に付くので、別の仕込みの鍵に移ると音色まで変わるため)。

import { KEY_MAX, KEY_MIN, type Note, type Project } from "./types";
import { parseScl, tuningHz } from "./tuning";

export interface PitchContext {
  /** 鍵 → 音律でのずれ(セント、名目。12 平均律なら 0) */
  offsets: Map<number, number>;
  /** 置ける高さ(名目の高さ、昇順) */
  grid: number[];
  /** pitch_grid を使っている(ピアノは 12 平均律のまま、近い鍵 + cents で鳴らす) */
  gridMode: boolean;
  /** 鍵の仕込みの印(同じ文字列 = 同じ仕込み)。なければ全部同じ扱い */
  prepSig: (key: number) => string;
}

const noPrep = () => "";

export function pitchContext(p: Pick<Project, "tuning" | "pitch_grid">, prepSig: (key: number) => string = noPrep): PitchContext {
  const offsets = new Map<number, number>();
  try {
    const hz = tuningHz(p.tuning);
    let ok = true;
    for (let k = KEY_MIN; k <= KEY_MAX; k++) {
      const f = hz(k);
      const off = f === null ? 0 : 1200 * Math.log2(f / (440 * 2 ** ((k - 69) / 12)));
      // 1 鍵 1 段で並べた古い音律(19 平均律を tuning に入れたもの)などは、鍵の上に描けないのでずれなしで描く
      if (Math.abs(off) > 100) ok = false;
      offsets.set(k, off);
    }
    if (!ok) for (let k = KEY_MIN; k <= KEY_MAX; k++) offsets.set(k, 0);
  } catch {
    for (let k = KEY_MIN; k <= KEY_MAX; k++) offsets.set(k, 0);
  }
  let grid: number[] = [];
  let gridMode = false;
  if (p.pitch_grid) {
    try {
      grid = sclGrid(p.pitch_grid.scl);
      gridMode = true;
    } catch {
      grid = [];
    }
  }
  if (!gridMode) {
    for (let k = KEY_MIN; k <= KEY_MAX; k++) grid.push(k + (offsets.get(k) ?? 0) / 100);
    grid.sort((a, b) => a - b);
  }
  return { offsets, grid, gridMode, prepSig };
}

/** .scl の段の高さ(0 段目 = C4 = 60)。88 鍵の範囲 ±0.5 の中だけ */
export function sclGrid(scl: string): number[] {
  const s = parseScl(scl);
  const n = s.cents.length;
  const period = s.cents[n - 1];
  const degreeCents = (d: number) => {
    const o = Math.floor(d / n);
    const r = d - o * n;
    return o * period + (r ? s.cents[r - 1] : 0);
  };
  const lo = KEY_MIN - 0.5;
  const hi = KEY_MAX + 0.5;
  const out: number[] = [];
  // 下へ
  for (let d = 0; ; d--) {
    const p = 60 + degreeCents(d) / 100;
    if (p < lo) break;
    out.push(p);
    if (out.length > 5000) break;
  }
  for (let d = 1; ; d++) {
    const p = 60 + degreeCents(d) / 100;
    if (p > hi) break;
    out.push(p);
    if (out.length > 10000) break;
  }
  return [...new Set(out.map((x) => Math.round(x * 1e6) / 1e6))].sort((a, b) => a - b);
}

/** 鍵の名目の高さ */
export function keyPitch(key: number, ctx: PitchContext): number {
  return key + (ctx.offsets.get(key) ?? 0) / 100;
}

/** 音符の名目の高さ */
export function notePitch(n: Pick<Note, "key" | "cents">, ctx: PitchContext): number {
  return keyPitch(n.key, ctx) + n.cents / 100;
}

/** 一番近い置ける高さ */
export function snapPitch(p: number, ctx: PitchContext): number {
  const g = ctx.grid;
  if (g.length === 0) return Math.round(p);
  let lo = 0;
  let hi = g.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (g[mid] < p) lo = mid + 1;
    else hi = mid;
  }
  const a = g[Math.max(0, lo - 1)];
  const b = g[lo];
  return Math.abs(a - p) <= Math.abs(b - p) ? a : b;
}

/** 格子で n 段ずらした高さ(キーボードで上下に動かすとき) */
export function stepPitch(p: number, steps: number, ctx: PitchContext): number {
  const g = ctx.grid;
  const s = snapPitch(p, ctx);
  const i = g.indexOf(s);
  if (i < 0) return p + steps;
  return g[Math.min(g.length - 1, Math.max(0, i + steps))];
}

const clampKey = (k: number) => Math.min(KEY_MAX, Math.max(KEY_MIN, k));
const roundCents = (c: number) => Math.round(c * 1000) / 1000;

/**
 * 高さ → 鍵 + cents。others は同じ時刻にあるかもしれない音符(動かしている音符は除く)。
 * 一番近い鍵がその時刻にふさがっていれば、±100 ¢ 以内で同じ仕込みの隣の鍵を使う。どれもふさがっていれば一番近い鍵
 * (同じ鍵の重なりは §2.3 の規則で前の音が切られる)。
 */
export function placePitch(
  pitch: number,
  at: { beat: number; len: number },
  others: readonly Note[],
  ctx: PitchContext,
): { key: number; cents: number } {
  // 一番近い鍵(鍵の名目の高さで比べる)
  // ちょうど真ん中(四分音)なら下の鍵
  let k0 = clampKey(Math.floor(pitch + 0.5 - 1e-9));
  for (const k of [k0 - 1, k0 + 1]) {
    if (k < KEY_MIN || k > KEY_MAX) continue;
    if (Math.abs(keyPitch(k, ctx) - pitch) < Math.abs(keyPitch(k0, ctx) - pitch) - 1e-9) k0 = k;
  }
  const sig = ctx.prepSig(k0);
  const cands = [k0 - 1, k0, k0 + 1]
    .filter((k) => k >= KEY_MIN && k <= KEY_MAX)
    .map((k) => ({ k, c: (pitch - keyPitch(k, ctx)) * 100 }))
    .filter(({ k, c }) => Math.abs(c) <= 100 + 1e-9 && (k === k0 || ctx.prepSig(k) === sig))
    // 近い順。同じ近さ(四分音のちょうど間)なら下の鍵(+50 ¢)
    .sort((a, b) => Math.abs(a.c) - Math.abs(b.c) || a.k - b.k);
  const busy = (k: number) =>
    others.some((n) => n.key === k && n.beat < at.beat + at.len - 1e-9 && at.beat < n.beat + n.len - 1e-9);
  const pick = cands.find(({ k }) => !busy(k)) ?? cands[0] ?? { k: k0, c: 0 };
  return { key: pick.k, cents: Math.max(-100, Math.min(100, roundCents(pick.c))) };
}
