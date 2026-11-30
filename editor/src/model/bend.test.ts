import { describe, expect, it } from "vitest";
import { bendAt, cleanBend, eraseBend, paintBend, setBend } from "./bend";
import { newProject, validateProject } from "./project";

describe("ピッチベンド(§8.10)", () => {
  it("なし・空は 0。点の間は直線、前は最初の値、後は最後の値", () => {
    expect(bendAt(undefined, 3)).toBe(0);
    expect(bendAt([], 3)).toBe(0);
    const p: [number, number][] = [[2, 0], [4, 200], [6, -100]];
    expect(bendAt(p, 0)).toBe(0);
    expect(bendAt(p, 3)).toBeCloseTo(100, 9);
    expect(bendAt(p, 5)).toBeCloseTo(50, 9);
    expect(bendAt(p, 10)).toBe(-100);
    expect(bendAt([[1, 50]], 0)).toBe(50);
  });

  it("同じ拍は後の点が勝ち、昇順に並ぶ", () => {
    expect(cleanBend([[4, 1], [2, 2], [4, 3]])).toEqual([[2, 2], [4, 3]]);
  });

  it("塗ると範囲の中だけ置き換わり、直線の上の点は省く", () => {
    const base: [number, number][] = [[0, 0], [2, 100], [8, 0]];
    const painted = new Map([[3, 0], [3.5, 50], [4, 100], [4.5, 150]]);
    const out = paintBend(base, painted, 3, 4.5);
    // 3.5・4 は 3 → 4.5 の直線の上なので省かれる
    expect(out).toEqual([[0, 0], [2, 100], [3, 0], [4.5, 150], [8, 0]]);
    expect(eraseBend(out, 2.5, 5)).toEqual([[0, 0], [2, 100], [8, 0]]);
  });

  it("プロジェクトに入れても検査を通り、全部消すと項目ごとなくなる", () => {
    let p = setBend(newProject("b"), [[0, 0], [4, 1200]]);
    expect(() => validateProject(p)).not.toThrow();
    expect(() => validateProject({ ...p, bend: [[0, 1300]] })).toThrow();
    p = setBend(p, []);
    expect("bend" in p).toBe(false);
  });
});
