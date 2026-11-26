// 拍子(docs/app_design.md §2.1)。bar は 1 始まり。1 小節の拍の数 = num × 4 / den。
// 拍子は表示と吸着だけに使い、音には効かない。最初の点は bar 1。
// 並べ替えと「同じ bar は後の点が勝つ」は tempo と同じ扱いにした(設計には tempo についてだけ書いてある)。

import type { MeterPoint } from "./types";

export interface MeterSegment {
  bar: number;
  /** その小節の頭の拍 */
  beat: number;
  num: number;
  den: number;
  /** 1 小節の拍の数 */
  barBeats: number;
}

export class MeterError extends Error {}

const EPS = 1e-9;

export function barBeats(num: number, den: number): number {
  return (num * 4) / den;
}

export function normalizeMeter(meter: readonly MeterPoint[]): MeterSegment[] {
  if (meter.length === 0) throw new MeterError("meter が空");
  const sorted = meter.map((p, i) => ({ p, i })).sort((a, b) => a.p.bar - b.p.bar || a.i - b.i);
  const pts: MeterPoint[] = [];
  for (const { p } of sorted) {
    if (!Number.isInteger(p.bar) || p.bar < 1) throw new MeterError(`bar は 1 以上の整数(${p.bar})`);
    if (!(p.num >= 1) || !(p.den >= 1)) throw new MeterError("num・den は 1 以上");
    const last = pts[pts.length - 1];
    if (last && last.bar === p.bar) pts[pts.length - 1] = p;
    else pts.push(p);
  }
  if (pts[0].bar !== 1) throw new MeterError("meter の最初の点は bar 1");
  const segs: MeterSegment[] = [];
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i];
    const bb = barBeats(p.num, p.den);
    let beat = 0;
    if (i > 0) {
      const prev = segs[i - 1];
      beat = prev.beat + (p.bar - prev.bar) * prev.barBeats;
    }
    segs.push({ bar: p.bar, beat, num: p.num, den: p.den, barBeats: bb });
  }
  return segs;
}

export interface BarInfo {
  bar: number;
  /** 小節の頭の拍 */
  start: number;
  barBeats: number;
  num: number;
  den: number;
}

export class MeterMap {
  readonly segments: MeterSegment[];
  constructor(meter: readonly MeterPoint[]) {
    this.segments = normalizeMeter(meter);
  }

  private segAtBar(bar: number): MeterSegment {
    let g = this.segments[0];
    for (const s of this.segments) if (s.bar <= bar) g = s;
    return g;
  }

  private segAtBeat(beat: number): MeterSegment {
    let g = this.segments[0];
    for (const s of this.segments) if (s.beat <= beat + EPS) g = s;
    return g;
  }

  /** 小節の頭の拍 */
  barStartBeat(bar: number): number {
    const g = this.segAtBar(bar);
    return g.beat + (bar - g.bar) * g.barBeats;
  }

  /** その拍を含む小節 */
  barAt(beat: number): BarInfo {
    const g = this.segAtBeat(beat);
    const k = Math.max(0, Math.floor((beat - g.beat) / g.barBeats + EPS));
    return { bar: g.bar + k, start: g.beat + k * g.barBeats, barBeats: g.barBeats, num: g.num, den: g.den };
  }

  /**
   * 吸着: 小節の頭からの step 刻みに合わせる。step が null なら何もしない。
   * mode: round(近いほう)・floor(左)・ceil(右)
   */
  snap(beat: number, step: number | null, mode: "round" | "floor" | "ceil" = "round"): number {
    if (step === null || step <= 0) return beat;
    const b = this.barAt(beat);
    const x = (beat - b.start) / step;
    const k = mode === "round" ? Math.round(x) : mode === "floor" ? Math.floor(x + EPS) : Math.ceil(x - EPS);
    return b.start + k * step;
  }

  /**
   * [start, end] の線: 小節線(bar)と拍線(拍子の分母の音符ごと。6/8 なら 8 分音符ごと)、
   * sub が与えられればさらに細かい線(吸着の刻み)。
   */
  gridLines(start: number, end: number, sub: number | null): GridLine[] {
    const out: GridLine[] = [];
    let info = this.barAt(Math.max(0, start));
    let guard = 0;
    while (info.start <= end && guard++ < 100000) {
      const beatStep = 4 / info.den;
      out.push({ beat: info.start, kind: "bar", bar: info.bar });
      for (let i = 1; i < info.num; i++) {
        const b = info.start + i * beatStep;
        if (b >= start - beatStep && b <= end) out.push({ beat: b, kind: "beat" });
      }
      if (sub !== null && sub > 0 && sub < beatStep - EPS) {
        const n = Math.round(info.barBeats / sub);
        for (let i = 1; i < n; i++) {
          const b = info.start + i * sub;
          const r = (i * sub) / beatStep;
          const onBeat = Math.abs(r - Math.round(r)) < 1e-6;
          if (!onBeat && b >= start && b <= end) out.push({ beat: b, kind: "sub" });
        }
      }
      const next = info.start + info.barBeats;
      info = this.barAt(next + EPS);
      if (info.start < next - EPS) break;
    }
    return out;
  }
}

export interface GridLine {
  beat: number;
  kind: "bar" | "beat" | "sub";
  bar?: number;
}
