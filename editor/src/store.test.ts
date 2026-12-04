// 保存していない変更の印(store.dirty)。閉じる・新規・開くの前の確認と、タイトルの「*」がこれを見る
import { beforeAll, describe, expect, it } from "vitest";
import { newProject, upsertNotes } from "./model/project";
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
