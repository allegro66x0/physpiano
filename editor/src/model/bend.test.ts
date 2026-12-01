import { describe, expect, it } from "vitest";
import { addBendPoint, bendAt, cleanBend, deleteBendPoint, eraseBend, moveBendPoint, setBend } from "./bend";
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

  it("同じ拍の 2 点はその拍で飛ぶ。3 点以上は最初と最後", () => {
    expect(cleanBend([[4, 1], [2, 2], [4, 3]])).toEqual([[2, 2], [4, 1], [4, 3]]);
    expect(cleanBend([[4, 1], [4, 2], [4, 3]])).toEqual([[4, 1], [4, 3]]);
    const p: [number, number][] = [[0, 0], [2, 0], [2, 100], [4, 100]];
    expect(bendAt(p, 1.999)).toBeCloseTo(0, 9);
    expect(bendAt(p, 2)).toBe(100);
    expect(bendAt(p, 3)).toBe(100);
  });

  it("点を足す: 空いた拍は並びに入り、点が 1 つある拍は 2 点になり、2 点ある拍には足さない", () => {
    const a = addBendPoint([[0, 0], [4, 0]], 2, 100)!;
    expect(a.pts).toEqual([[0, 0], [2, 100], [4, 0]]);
    expect(a.index).toBe(1);
    const b = addBendPoint(a.pts, 2, -50)!;
    expect(b.pts).toEqual([[0, 0], [2, 100], [2, -50], [4, 0]]);
    expect(b.index).toBe(2);
    expect(addBendPoint(b.pts, 2, 10)).toBeNull();
  });

  it("点を動かす: 隣を追い越さず、隣が 1 点なら重ねて 2 点にでき、2 点なら重ならない", () => {
    const p: [number, number][] = [[0, 0], [2, 100], [4, 0]];
    expect(moveBendPoint(p, 1, 9, 50)).toEqual([[0, 0], [4, 50], [4, 0]]);
    expect(moveBendPoint(p, 1, -3, 50)).toEqual([[0, 0], [0, 50], [4, 0]]);
    const q: [number, number][] = [[0, 0], [2, 0], [2, 100], [4, 0]];
    // 3 番目(4 拍)を左へ: 2 拍は 2 点なので、その少し右で止まる
    expect(moveBendPoint(q, 3, 1, 0, 0.25)).toEqual([[0, 0], [2, 0], [2, 100], [2.25, 0]]);
    expect(deleteBendPoint(q, 1)).toEqual([[0, 0], [2, 100], [4, 0]]);
  });

  it("範囲を消す", () => {
    expect(eraseBend([[0, 0], [2, 100], [3, 0], [8, 0]], 2.5, 5)).toEqual([[0, 0], [2, 100], [8, 0]]);
  });

  it("プロジェクトに入れても検査を通り、全部消すと項目ごとなくなる", () => {
    let p = setBend(newProject("b"), [[0, 0], [4, 1200], [4, 0]]);
    expect(() => validateProject(p)).not.toThrow();
    expect(() => validateProject({ ...p, bend: [[0, 1300]] })).toThrow();
    p = setBend(p, []);
    expect("bend" in p).toBe(false);
  });
});
