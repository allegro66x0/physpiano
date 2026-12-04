// 保存していない変更の印(store.dirty)。閉じる・新規・開くの前の確認と、タイトルの「*」がこれを見る
import { beforeAll, describe, expect, it } from "vitest";
import { newProject, upsertNotes } from "./model/project";
import { setTempoAt } from "./model/timeline";
import type { Note } from "./model/types";

// テストは node で動くので、store が読み書きする localStorage を中身だけの物で置く
beforeAll(() => {
  const m = new Map<string, string>();
  (globalThis as { localStorage?: unknown }).localStorage = {
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, v),
    removeItem: (k: string) => void m.delete(k),
  };
});

const note = (id: string, beat: number): Note => ({ id, beat, len: 1, key: 60, cents: 0, vel: 80 });

async function makeStore() {
  const { EditorStore } = await import("./store");
  // start() を呼ばないので、エンジンにもモックにもつながない
  return new EditorStore({ forceMock: true, port: null, token: null });
}

describe("保存していない変更", () => {
  it("作った直後は変更なし。音符を足すと変更あり", async () => {
    const s = await makeStore();
    expect(s.dirty).toBe(false);
    s.apply(upsertNotes(s.project, [note("a", 0)]));
    expect(s.dirty).toBe(true);
  });

  it("元に戻して保存した時点まで戻れば変更なし。やり直すとまた変更あり", async () => {
    const s = await makeStore();
    s.apply(upsertNotes(s.project, [note("a", 0)]));
    s.undo();
    expect(s.dirty).toBe(false);
    s.redo();
    expect(s.dirty).toBe(true);
  });

  it("保存したら変更なし。そのあと編集すれば変更あり、保存した版まで戻せば変更なし", async () => {
    const s = await makeStore();
    s.apply(upsertNotes(s.project, [note("a", 0)]));
    s.markSaved();
    expect(s.dirty).toBe(false);
    s.apply(upsertNotes(s.project, [note("b", 2)]));
    expect(s.dirty).toBe(true);
    s.undo();
    expect(s.dirty).toBe(false);
    s.undo(); // 保存した版より前(音符なし)
    expect(s.dirty).toBe(true);
  });

  it("保存を書き終わるまでの間に編集したら、その編集は保存していないまま", async () => {
    const s = await makeStore();
    s.apply(upsertNotes(s.project, [note("a", 0)]));
    const saving = s.project; // 書き始めた版
    s.apply(upsertNotes(s.project, [note("b", 2)])); // 書いている間の編集
    s.markSaved(saving);
    expect(s.dirty).toBe(true);
    s.undo();
    expect(s.dirty).toBe(false);
  });

  it("ファイルを開いて置き換えたら変更なし", async () => {
    const s = await makeStore();
    s.apply(upsertNotes(s.project, [note("a", 0)]));
    s.replaceProject({ ...newProject("opened"), notes: [note("x", 1)] }, "opened.json");
    expect(s.dirty).toBe(false);
  });
});

/** 元に戻せる段の数(全部戻して数え、また全部やり直す) */
function countUndo(s: { undo(): void; redo(): void; history: { canUndo: boolean; canRedo: boolean } }): number {
  let n = 0;
  while (s.history.canUndo) {
    s.undo();
    n++;
  }
  while (s.history.canRedo) s.redo();
  return n;
}

describe("ドラッグの途中の元に戻す・数値欄の確定", () => {
  it("ドラッグの途中で元に戻すと、ドラッグはそこで終わる(そのあとの動きで履歴を積まない・上書きしない)", async () => {
    const s = await makeStore();
    s.apply(upsertNotes(s.project, [note("a", 0)]));
    const base = s.project;
    s.beginGesture(); // 音符をつかんだ
    s.apply(upsertNotes(base, [{ ...note("a", 0), beat: 1 }]));
    s.undo(); // ドラッグの途中で Ctrl+Z
    expect(s.project).toBe(base);
    // まだ離していない: ドラッグはつかんだときの版から計算し続ける
    for (let i = 2; i < 30; i++) s.apply(upsertNotes(base, [{ ...note("a", 0), beat: i }]));
    s.endGesture();
    expect(s.project).toBe(base);
    expect(countUndo(s)).toBe(1); // 音符を足した 1 段だけ
    s.redo(); // 戻したドラッグ(途中まで)はやり直せる
    expect(s.project.notes[0].beat).toBe(1);
  });

  it("ドラッグの途中でやり直すを押しても、残りの動きで履歴を積まない", async () => {
    const s = await makeStore();
    const base = s.project;
    s.beginGesture();
    s.apply(upsertNotes(base, [note("a", 0)]));
    s.redo();
    for (let i = 1; i < 10; i++) s.apply(upsertNotes(base, [{ ...note("a", 0), len: i }]));
    s.endGesture();
    expect(s.project.notes).toEqual([note("a", 0)]);
    expect(countUndo(s)).toBe(1);
  });

  it("ドラッグの途中で数値欄を確定しても、ドラッグに上書きされない(ドラッグの前の 1 段として積む)", async () => {
    const s = await makeStore();
    const base = s.project;
    s.beginGesture(); // 何もないところを押して音符を置いた(押したときに入力欄の確定が来る)
    s.apply(upsertNotes(base, [note("a", 0)]));
    s.commit((p) => setTempoAt(p, 0, 90));
    // ドラッグはつかんだときの版(テンポを変える前)から長さを計算する
    s.apply(upsertNotes(base, [{ ...note("a", 0), len: 3 }]));
    s.endGesture();
    expect(s.tempo.bpmAt(0)).toBe(90);
    expect(s.project.notes).toEqual([{ ...note("a", 0), len: 3 }]);
    s.undo(); // ドラッグ(音符)だけ戻る
    expect(s.project.notes).toEqual([]);
    expect(s.tempo.bpmAt(0)).toBe(90);
    s.undo(); // テンポが戻る
    expect(s.tempo.bpmAt(0)).toBe(120);
    expect(s.history.canUndo).toBe(false);
  });

  it("数値欄の確定はドラッグの外なら 1 段。同じ値をもう一度確定しても積まない", async () => {
    const s = await makeStore();
    s.commit((p) => setTempoAt(p, 0, 100));
    s.commit((p) => setTempoAt(p, 0, 100));
    expect(s.tempo.bpmAt(0)).toBe(100);
    expect(countUndo(s)).toBe(1);
  });

  it("選んだ音符の強さ・セントの欄は、同じ値なら積まない", async () => {
    const s = await makeStore();
    s.apply(upsertNotes(s.project, [note("a", 0)]));
    s.setSelection(["a"]);
    s.setSelectedVelocity(80); // 今と同じ
    s.setSelectedCents(0);
    expect(countUndo(s)).toBe(1);
    s.setSelectedVelocity(90, ["a"]); // 欄に出していた音符(数え直しで選択は外れている)
    expect(s.project.notes[0].vel).toBe(90);
    expect(countUndo(s)).toBe(2);
  });

  it("ドラッグの途中でプロジェクトが置き換わったら(エンジンからの読み込みなど)、ドラッグの残りは捨てる", async () => {
    const s = await makeStore();
    const base = s.project;
    s.beginGesture();
    s.apply(upsertNotes(base, [note("a", 0)]));
    const loaded = { ...newProject("daw"), notes: [note("x", 4)] };
    s.replaceProject(loaded, "daw.json");
    for (let i = 1; i < 10; i++) s.apply(upsertNotes(base, [{ ...note("a", 0), len: i }]));
    s.endGesture();
    expect(s.project).toBe(loaded);
    expect(s.history.canUndo).toBe(false);
    // 離したあとの編集はふつうに積む
    s.beginGesture();
    s.apply(upsertNotes(s.project, [note("b", 8)]));
    s.endGesture();
    expect(s.project.notes.map((n) => n.id)).toEqual(["x", "b"]);
    expect(countUndo(s)).toBe(1);
  });
});
