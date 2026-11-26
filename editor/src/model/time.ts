// 拍 ↔ 秒(docs/app_design.md §2.1)。
// - 拍 = 4 分音符、bpm は 4 分音符 / 分。
// - tempo は beat の昇順。最初の点は beat 0(なければエラー)。同じ beat が2つあれば後の点が勝つ。
// - sec(b) = Σ 区間の拍 × 60 / bpm。秒 → サンプルは floor(t × fs)。

import type { TempoPoint } from "./types";

export interface TempoSegment {
  beat: number;
  sec: number;
  bpm: number;
}

export class TempoError extends Error {}

/** 並べ替え(安定)・同じ beat は後の点を残す・最初が beat 0 か確かめる・各点の秒を足し合わせる */
export function normalizeTempo(tempo: readonly TempoPoint[]): TempoSegment[] {
  if (tempo.length === 0) throw new TempoError("tempo が空");
  // Array.prototype.sort は安定ソート(ES2019〜)。同じ beat は元の並びの順のまま
  const sorted = tempo.map((p, i) => ({ p, i })).sort((a, b) => a.p.beat - b.p.beat || a.i - b.i);
  const pts: TempoPoint[] = [];
  for (const { p } of sorted) {
    if (!(p.bpm > 0)) throw new TempoError(`bpm は正の数(${p.bpm})`);
    const last = pts[pts.length - 1];
    if (last && last.beat === p.beat) pts[pts.length - 1] = p; // 後の点が勝つ
    else pts.push(p);
  }
  if (pts[0].beat !== 0) throw new TempoError("tempo の最初の点は beat 0");
  const segs: TempoSegment[] = [];
  let sec = 0;
  for (let i = 0; i < pts.length; i++) {
    if (i > 0) sec += ((pts[i].beat - pts[i - 1].beat) * 60) / pts[i - 1].bpm;
    segs.push({ beat: pts[i].beat, sec, bpm: pts[i].bpm });
  }
  return segs;
}

/** テンポ表。変換を何度もするときはこれを作って使い回す */
export class TempoMap {
  readonly segments: TempoSegment[];
  constructor(tempo: readonly TempoPoint[]) {
    this.segments = normalizeTempo(tempo);
  }

  private segAtBeat(beat: number): TempoSegment {
    const s = this.segments;
    let lo = 0;
    let hi = s.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (s[mid].beat <= beat) lo = mid;
      else hi = mid - 1;
    }
    return s[lo];
  }

  private segAtSec(sec: number): TempoSegment {
    const s = this.segments;
    let lo = 0;
    let hi = s.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (s[mid].sec <= sec) lo = mid;
      else hi = mid - 1;
    }
    return s[lo];
  }

  /** 拍 → 秒(負の拍は最初のテンポで外挿) */
  beatToSec(beat: number): number {
    const g = this.segAtBeat(beat);
    return g.sec + ((beat - g.beat) * 60) / g.bpm;
  }

  /** 秒 → 拍 */
  secToBeat(sec: number): number {
    const g = this.segAtSec(sec);
    return g.beat + ((sec - g.sec) * g.bpm) / 60;
  }

  /** その拍でのテンポ */
  bpmAt(beat: number): number {
    return this.segAtBeat(beat).bpm;
  }
}

export function beatToSec(tempo: readonly TempoPoint[], beat: number): number {
  return new TempoMap(tempo).beatToSec(beat);
}

export function secToBeat(tempo: readonly TempoPoint[], sec: number): number {
  return new TempoMap(tempo).secToBeat(sec);
}

/** 秒 → サンプル: floor(t × fs) */
export function secToSample(sec: number, fs: number): number {
  return Math.floor(sec * fs);
}
