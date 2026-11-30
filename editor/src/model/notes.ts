// 音符の規則(docs/app_design.md §2.3)。
// 同じ弦の音符は重ねない(弦 = 鍵。pitch_grid があれば格子の高さ。§8.13)。あとの音の beat で前の音の len を切る。
// 同じ鍵・同じ beat の音符が2つある場合は設計に書いていないので、ここでは
//   「prefer(いま編集した音符)に入っているほうが勝つ。どちらも同じなら並びの後のほうが勝つ」
// として、負けたほうを消す(len が 0 になるので)。

import { KEY_MAX, KEY_MIN, VEL_MAX, VEL_MIN, type Note } from "./types";

const EPS = 1e-9;

export function trimOverlaps(
  notes: readonly Note[],
  prefer: ReadonlySet<string> = new Set(),
  stringOf: (n: Note) => number = (n) => n.key,
): Note[] {
  const byKey = new Map<number, number[]>();
  notes.forEach((n, i) => {
    const s = stringOf(n);
    const g = byKey.get(s);
    if (g) g.push(i);
    else byKey.set(s, [i]);
  });
  const newLen = new Map<number, number>(); // 添字 → 切った len
  const removed = new Set<number>();
  for (const idx of byKey.values()) {
    if (idx.length < 2) continue;
    const rank = (i: number) => (prefer.has(notes[i].id) ? 1 : 0);
    idx.sort((a, b) => notes[a].beat - notes[b].beat || rank(a) - rank(b) || a - b);
    const kept: number[] = [];
    for (const i of idx) {
      const b = notes[i];
      while (kept.length) {
        const j = kept[kept.length - 1];
        const a = notes[j];
        const aLen = newLen.get(j) ?? a.len;
        if (a.beat + aLen <= b.beat + EPS) break;
        if (b.beat - a.beat <= EPS) {
          removed.add(j);
          kept.pop();
          continue;
        }
        newLen.set(j, b.beat - a.beat);
        break;
      }
      kept.push(i);
    }
  }
  if (newLen.size === 0 && removed.size === 0) return notes.slice();
  const out: Note[] = [];
  notes.forEach((n, i) => {
    if (removed.has(i)) return;
    const l = newLen.get(i);
    out.push(l === undefined ? n : { ...n, len: l });
  });
  return out;
}

/** 使われていない id(n1, n2, …) */
export function nextNoteId(notes: readonly Note[], taken: ReadonlySet<string> = new Set()): string {
  let max = 0;
  const ids = new Set<string>(taken);
  for (const n of notes) {
    ids.add(n.id);
    const m = /^n(\d+)$/.exec(n.id);
    if (m) max = Math.max(max, Number(m[1]));
  }
  let k = max + 1;
  while (ids.has(`n${k}`)) k++;
  return `n${k}`;
}

export const clampKey = (k: number) => Math.min(KEY_MAX, Math.max(KEY_MIN, Math.round(k)));
export const clampVel = (v: number) => Math.min(VEL_MAX, Math.max(VEL_MIN, Math.round(v)));

/** 音名(鍵 60 = C4) */
export function keyName(key: number): string {
  const names = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
  return `${names[((key % 12) + 12) % 12]}${Math.floor(key / 12) - 1}`;
}

export function isBlackKey(key: number): boolean {
  return [1, 3, 6, 8, 10].includes(((key % 12) + 12) % 12);
}
