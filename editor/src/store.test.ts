// 保存していない変更の印(store.dirty)。閉じる・新規・開くの前の確認と、タイトルの「*」がこれを見る
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { EditorToEngine, EngineSocket, EngineToEditor } from "./engine/messages";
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

describe("A / B と元に戻す", () => {
  const withGain = (p: ReturnType<typeof newProject>, gain_db: number) => ({ ...p, instrument: { ...p.instrument, gain_db } });

  it("A / B の切り替えは元に戻せ、戻すと表示(A / B)と設定がそろう", async () => {
    const s = await makeStore();
    const a = s.project.instrument;
    s.switchSlot("B");
    s.apply(withGain(s.project, -6)); // B を変える
    const b = s.project.instrument;
    s.switchSlot("A");
    expect(s.slot).toBe("A");
    expect(s.project.instrument).toBe(a);
    s.undo(); // A へ切り替えたのを戻す
    expect(s.slot).toBe("B");
    expect(s.project.instrument).toBe(b);
    s.undo(); // B の変更
    s.undo(); // B へ切り替えたの
    expect(s.slot).toBe("A");
    expect(s.project.instrument).toBe(a);
    // もう一度 B へ: 最初に B にしたときと同じく A の写しから(戻した B の変更は混ざらない)
    s.switchSlot("B");
    expect(s.project.instrument).toBe(a);
    s.switchSlot("A");
    expect(s.project.instrument).toBe(a);
  });

  it("やり直すと、切り替えたあとの A / B に戻る", async () => {
    const s = await makeStore();
    s.switchSlot("B");
    s.apply(withGain(s.project, -6));
    s.switchSlot("A");
    s.undo();
    s.undo();
    s.redo();
    s.redo();
    expect(s.slot).toBe("A");
    s.switchSlot("B");
    expect(s.project.instrument.gain_db).toBe(-6);
  });

  it("もう片方に写したのは元に戻せる", async () => {
    const s = await makeStore();
    s.switchSlot("B");
    s.apply(withGain(s.project, -6));
    s.switchSlot("A");
    s.copySlot(); // A を B に写す(B の -6 dB は消える)
    s.undo(); // 写したのを戻す
    expect(s.slot).toBe("A");
    s.switchSlot("B");
    expect(s.project.instrument.gain_db).toBe(-6);
  });

  it("写すのはプロジェクトを変えないので、保存していない変更にはしない", async () => {
    const s = await makeStore();
    s.copySlot();
    expect(s.dirty).toBe(false);
  });
});

describe("下の帯の読み出し(マウスの下のもの)", () => {
  it("変わっても画面全体には知らせず(全部を描き直さない)、読み出しの欄にだけ知らせる", async () => {
    const s = await makeStore();
    let all = 0;
    let read = 0;
    s.subscribe(() => all++);
    s.subscribeReadout(() => read++);
    const v0 = s.getReadoutVersion();
    s.setReadout("C4 · 261.63 Hz");
    s.setReadout("C4 · 261.63 Hz"); // 同じなら知らせない
    s.setReadout("D4 · 293.66 Hz");
    expect(all).toBe(0);
    expect(read).toBe(2);
    expect(s.getReadoutVersion()).toBe(v0 + 2);
    expect(s.readout).toBe("D4 · 293.66 Hz");
  });
});

describe("DAW の窓の中(host=link)の New・Open・Save", () => {
  async function makeLinkStore() {
    const { EditorStore } = await import("./store");
    return new EditorStore({ forceMock: true, port: null, token: null, inLink: true }, { ...newProject("track-1"), notes: [note("a", 0)] });
  }

  it("Open: このトラック(プロジェクトの id はそのまま)に読み込み、元に戻せる", async () => {
    const s = await makeLinkStore();
    const before = s.project;
    s.switchSlot("B");
    s.openDocument({ ...newProject("other-id"), notes: [note("x", 2)] }, "song.json");
    expect(s.project.id).toBe("track-1"); // DAW のトラックとエンジンのプロジェクトの対応を崩さない
    expect(s.project.notes.map((n) => n.id)).toEqual(["x"]);
    expect(s.slot).toBe("A");
    s.undo();
    expect(s.slot).toBe("B");
    s.undo();
    expect(s.project).toBe(before);
  });

  it("New: このトラックを新しくし(id はそのまま)、元に戻せる", async () => {
    const s = await makeLinkStore();
    const before = s.project;
    s.newDocument();
    expect(s.project.id).toBe("track-1");
    expect(s.project.notes).toEqual([]);
    s.undo();
    expect(s.project).toBe(before);
  });

  it("Open のあと New したら、写しの名前の候補を前の曲の名前のままにしない", async () => {
    const s = await makeLinkStore();
    s.openDocument({ ...newProject("other-id"), notes: [note("x", 2)] }, "song.json");
    expect(s.fileName).toBe("song.json");
    s.newDocument();
    expect(s.fileName).toBe("project.json");
  });

  it("Save(Ctrl+S)はファイルに書かず、DAW のソングに保存されると知らせる", async () => {
    const s = await makeLinkStore();
    const { saveProjectFile } = await import("./ui/files");
    await saveProjectFile(s); // ブラウザのファイルの読み書きには触らない(node では window がないので、触ると落ちる)
    expect(s.log[s.log.length - 1].text).toMatch(/DAW のソング/);
  });

  it("ブラウザでは今までどおり: Open は置き換えて履歴を消し、ファイルの id を使う", async () => {
    const s = await makeStore();
    s.apply(upsertNotes(s.project, [note("a", 0)]));
    s.openDocument({ ...newProject("opened"), notes: [note("x", 1)] }, "opened.json");
    expect(s.project.id).toBe("opened");
    expect(s.history.canUndo).toBe(false);
    expect(s.fileName).toBe("opened.json");
    s.newDocument();
    expect(s.project.id).not.toBe("opened");
    expect(s.history.canUndo).toBe(false);
  });
});

describe("仕込み表(TOML)が読めないとき", () => {
  // "61-50" はセントではなく範囲の書き方で、下端が上端より大きいので読めない(§8.13)
  const bad = 'name = "mine"\nprep = [\n  { keys = "C4", object = "rubber" },\n  { keys = "61-50", object = "bolt" },\n]\n';
  const good = 'prep = [\n  { keys = "D4", object = "felt" },\n]\n';

  it("編集しても元のテキストを上書きしない(編集を止めて知らせる)", async () => {
    const s = await makeStore();
    s.apply({ ...s.project, preparations: { toml: bad, file: "bad.toml" } });
    const doc = s.prepDoc;
    expect(doc.error).toBeTruthy();
    s.applyPrepDoc({ ...doc, items: [...doc.items, { id: "x", key: 62, cents: 0, object: "rubber", strings: "all", params: {} }] });
    expect(s.project.preparations).toEqual({ toml: bad, file: "bad.toml" });
    s.applyPrepDoc({ ...doc, name: "renamed" });
    expect(s.project.preparations?.toml).toBe(bad);
    expect(s.log[s.log.length - 1].level).toBe("error");
  });

  it("読めない表を読み込んだら、元のテキストのまま入れる(エンジンが読めないところを知らせる)", async () => {
    const s = await makeStore();
    s.loadPrepToml(bad, "bad.toml");
    expect(s.project.preparations).toEqual({ toml: bad, file: "bad.toml" });
    expect(s.prepDoc.error).toBeTruthy();
  });

  it("読めないときも、別の表の読み込みと None はできる", async () => {
    const s = await makeStore();
    s.loadPrepToml(bad, "bad.toml");
    s.loadPrepToml(good, "good.toml");
    expect(s.prepDoc.error).toBeUndefined();
    expect(s.prepDoc.items.map((it) => it.key)).toEqual([62]);
    expect(s.project.preparations?.file).toBe("good.toml");
    s.loadPrepToml(bad, "bad.toml");
    s.loadPrepToml(null);
    expect(s.project.preparations).toBeNull();
  });

  it("読み込みは前の表の項目・ファイル名を引き継がない(編集はファイル名を残す)", async () => {
    const s = await makeStore();
    const old = { toml: good, file: "old.toml", note: "前の表だけのもの" };
    s.apply({ ...s.project, preparations: old });
    s.loadPrepToml(good.replace("D4", "E4"));
    expect(s.project.preparations?.file).toBe("preparation.toml");
    expect(s.project.preparations).not.toHaveProperty("note");
    s.apply({ ...s.project, preparations: old });
    s.loadPrepToml(bad);
    expect(s.project.preparations).toEqual({ toml: bad, file: "preparation.toml" });
    // 編集は今までどおりファイル名を残す
    s.loadPrepToml(good, "mine.toml");
    const doc = s.prepDoc;
    s.applyPrepDoc({ ...doc, items: [...doc.items, { id: "x", key: 64, cents: 0, object: "rubber", strings: "all", params: {} }] });
    expect(s.project.preparations?.file).toBe("mine.toml");
  });

  it("読める表は今までどおり編集できる", async () => {
    const s = await makeStore();
    s.loadPrepToml(good, "good.toml");
    const doc = s.prepDoc;
    s.applyPrepDoc({ ...doc, items: [...doc.items, { id: "x", key: 64, cents: 0, object: "rubber", strings: "all", params: {} }] });
    expect(s.prepDoc.items.map((it) => it.key).sort()).toEqual([62, 64]);
  });
});

/** 手で動かすエンジンへのつなぎ口 */
class FakeSocket implements EngineSocket {
  onopen: (() => void) | null = null;
  onmessage: ((msg: EngineToEditor) => void) | null = null;
  onclose: (() => void) | null = null;
  sent: EditorToEngine[] = [];
  send(msg: EditorToEngine) {
    this.sent.push(msg);
  }
  close() {
    this.onclose?.();
  }
}

async function makeConnectedStore(opts: { probe?: () => Promise<boolean>; inLink?: boolean } = {}) {
  const { EditorStore } = await import("./store");
  const sockets: FakeSocket[] = [];
  const s = new EditorStore({ forceMock: false, port: "47110", token: "t", inLink: opts.inLink }, newProject("p1"), {
    connect: () => {
      const k = new FakeSocket();
      sockets.push(k);
      return k;
    },
    probe: opts.probe,
  });
  s.client.start();
  const k = sockets[0];
  k.onopen!();
  k.onmessage!({ type: "hello.ok", engine_version: "0.4.0", protocol: 1, project_id: "p1", sample_rate: 48000 });
  return { s, sockets, k };
}

describe("エンジンとの接続が切れたとき", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("再生中に切れたら、再生中の表示をやめる", async () => {
    const { s, k } = await makeConnectedStore();
    k.onmessage!({ type: "transport", beat: 4, playing: true, engine_time: 10, latency_s: 0.05 });
    expect(s.playing).toBe(true);
    k.close();
    expect(s.conn).toBe("disconnected");
    expect(s.playing).toBe(false);
    s.dispose();
  });

  it("DAW の再生位置も、切れたら消す", async () => {
    const { s, k } = await makeConnectedStore();
    k.onmessage!({ type: "host", playing: true, ppq: 8, bpm: 120, sample_rate: 48000 });
    expect(s.hostPlaying).toBe(true);
    k.close();
    expect(s.hostPlaying).toBe(false);
    expect(s.playing).toBe(false);
    s.dispose();
  });

  it("書き出しの途中で切れたら、書き出しは失敗にする", async () => {
    const { s, k } = await makeConnectedStore();
    s.exportWav();
    expect(s.exportState?.error).toBeUndefined();
    k.close();
    expect(s.exportState?.error).toBeTruthy();
    s.dispose();
  });

  it("つなぎ直しの失敗を 1 秒ごとにログに積まない(同じ知らせは 1 回)", async () => {
    const { s, sockets, k } = await makeConnectedStore();
    k.close();
    for (let i = 0; i < 5; i++) {
      await vi.advanceTimersByTimeAsync(1000);
      sockets[sockets.length - 1].close();
    }
    const same = s.log.filter((l) => l.text === s.log[s.log.length - 1].text);
    expect(same).toHaveLength(1);
    s.dispose();
  });

  it("エンジンがいないかを確かめながらつなぎ直すときも、失敗のたびにログを積まない", async () => {
    const { s, sockets, k } = await makeConnectedStore({ probe: async () => false });
    k.close();
    for (let i = 0; i < 20; i++) {
      await vi.advanceTimersByTimeAsync(5000);
      sockets[sockets.length - 1].close();
    }
    await vi.advanceTimersByTimeAsync(0);
    expect(sockets.length).toBeGreaterThan(15); // つなぎ直しは続けている
    // 「1 秒おき」→「見つかりません(1 秒おき)」→「見つかりません(5 秒おき)」の 3 つまで
    expect(s.log.length).toBeLessThanOrEqual(3);
    s.dispose();
  });

  /** 切れて、起動し直したエンジン(新しい token)に断られ続ける */
  async function restartedEngine(sockets: FakeSocket[], k: FakeSocket) {
    k.close();
    for (let i = 0; i < 6; i++) {
      await vi.advanceTimersByTimeAsync(1000);
      sockets[sockets.length - 1].close();
    }
    await vi.advanceTimersByTimeAsync(0);
  }

  it("エンジンが起動し直して断られたら、読み込み直しではなく、新しい URL で開き直すよう案内する", async () => {
    // エンジンは古い token の / に 403 の使い方のページを返す(token を渡さない)ので、読み込み直しても戻れない
    const { s, sockets, k } = await makeConnectedStore({ probe: async () => true });
    await restartedEngine(sockets, k);
    expect(s.client.rejected).toBe(true);
    const last = s.log[s.log.length - 1];
    expect(last.level).toBe("error");
    expect(last.text).toMatch(/BROWSER/);
    expect(last.text).toMatch(/File → Save/);
    expect(last.text).not.toMatch(/読み込み直してください/);
    s.dispose();
  });

  it("DAW の窓の中では、Link が新しい URL で開き直すと知らせる", async () => {
    const { s, sockets, k } = await makeConnectedStore({ probe: async () => true, inLink: true });
    await restartedEngine(sockets, k);
    const last = s.log[s.log.length - 1];
    expect(last.level).toBe("error");
    expect(last.text).toMatch(/自動で開き直します/);
    expect(last.text).not.toMatch(/読み込み直してください/);
    s.dispose();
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

  it("数値欄を確定してからドラッグを始めれば(画面は押した瞬間に欄を出て確定する)、ドラッグに上書きされない", async () => {
    const s = await makeStore();
    s.commit((p) => setTempoAt(p, 0, 90)); // 押した瞬間(ドラッグの前)に欄を出て確定
    const base = s.project;
    s.beginGesture();
    s.apply(upsertNotes(base, [note("a", 0)]));
    s.apply(upsertNotes(base, [{ ...note("a", 0), len: 3 }]));
    s.endGesture();
    expect(s.tempo.bpmAt(0)).toBe(90);
    expect(s.project.notes).toEqual([{ ...note("a", 0), len: 3 }]);
    s.undo(); // ドラッグ(音符)だけ戻る
    expect(s.project.notes).toEqual([]);
    expect(s.tempo.bpmAt(0)).toBe(90);
    s.undo();
    expect(s.tempo.bpmAt(0)).toBe(120);
  });

  it("ドラッグの途中に確定が入り、ドラッグがあとから同じものを変えたら、ドラッグ(あとの操作)が勝つ", async () => {
    const s = await makeStore();
    s.apply(upsertNotes(s.project, [note("a", 0)]));
    s.setSelection(["a"]);
    const base = s.project;
    s.beginGesture(); // 強さのレーンで a の棒をつかんだ
    s.apply(upsertNotes(base, [{ ...note("a", 0), vel: 100 }]));
    s.setSelectedVelocity(50, ["a"]); // 欄の確定が遅れて来た
    s.apply(upsertNotes(base, [{ ...note("a", 0), vel: 110 }])); // ドラッグを続ける
    expect(s.project.notes[0].vel).toBe(110);
    s.endGesture();
    expect(s.project.notes[0].vel).toBe(110);
    s.undo(); // ドラッグが戻り、確定はドラッグの前の 1 段として残る
    expect(s.project.notes[0].vel).toBe(50);
    s.undo();
    expect(s.project.notes[0].vel).toBe(80);
  });

  it("ドラッグの途中で数値欄を確定しても、今の版から計算する操作(ホイール・つまみ)には上書きされない(ドラッグの前の 1 段として積む)", async () => {
    const s = await makeStore();
    s.beginGesture();
    s.apply(upsertNotes(s.project, [note("a", 0)]));
    s.commit((p) => setTempoAt(p, 0, 90));
    s.apply(upsertNotes(s.project, [{ ...note("a", 0), len: 3 }]));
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

describe("TAKE(DAW のトラックへ書き出す。§6.2)", () => {
  it("ループがオフなら頭から、end_beat を省いて(曲の終わり + 余韻はエンジンが決める)kind: take で頼む", async () => {
    const { s, k } = await makeConnectedStore();
    s.exportTake();
    const m = k.sent.filter((x) => x.type === "export");
    expect(m).toHaveLength(1);
    expect(m[0]).toMatchObject({ type: "export", start_beat: 0, kind: "take" });
    expect("end_beat" in m[0]).toBe(false);
    s.dispose();
  });

  it("ループがオンならその範囲で頼む", async () => {
    const { s, k } = await makeConnectedStore();
    s.setLoop(8, 24, true);
    s.exportTake();
    expect(k.sent.filter((x) => x.type === "export")[0]).toMatchObject({ start_beat: 8, end_beat: 24, kind: "take" });
    s.dispose();
  });

  it("書き終えたら、Link の中ではドラッグを、ブラウザでは場所を知らせる", async () => {
    const take = { state: "done" as const, path: "C:/x/physpiano_bar1_r7.wav", rev: 7, start_beat: 0, start_s: 0, frames: 48000 * 75, sample_rate: 48000 };
    for (const inLink of [true, false]) {
      const { s, k } = await makeConnectedStore({ inLink });
      s.exportTake();
      const req = (k.sent.find((x) => x.type === "export") as { req: string }).req;
      k.onmessage!({ type: "export.done", req, path: take.path, take });
      const text = s.log[s.log.length - 1].text;
      expect(text).toMatch(/r7・1 小節目から・1:15/);
      expect(text).toMatch(inLink ? /ドラッグ/ : /physpiano_bar1_r7\.wav/);
      expect(s.exportState?.take?.rev).toBe(7);
      s.dispose();
    }
  });

  it("エンジンがなければ知らせる(モック)", async () => {
    const s = await makeStore();
    s.exportTake();
    expect(s.exportState?.error).toBeTruthy();
  });
});
