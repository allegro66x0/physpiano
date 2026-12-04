import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readExample, readSchemaFile } from "../testutil";
import { newProject, parseProject, upsertNotes } from "../model/project";
import type { Project } from "../model/types";
import { EngineClient, type ClientEvent } from "./client";
import type { EditorToEngine, EngineSocket, EngineToEditor, StatusMsg } from "./messages";
import { MockEngine } from "./mock";
import { TransportClock } from "./transportClock";
import { TempoMap } from "../model/time";

/** 手で動かすつなぎ口 */
class FakeSocket implements EngineSocket {
  onopen: (() => void) | null = null;
  onmessage: ((msg: EngineToEditor) => void) | null = null;
  onclose: (() => void) | null = null;
  sent: EditorToEngine[] = [];
  closed = false;
  send(msg: EditorToEngine) {
    this.sent.push(msg);
  }
  close() {
    this.closed = true;
    this.onclose?.();
  }
  recv(msg: EngineToEditor) {
    this.onmessage?.(msg);
  }
}

function setup(opts: { fallback?: () => EngineSocket; probe?: () => Promise<boolean> } = {}) {
  const sockets: FakeSocket[] = [];
  let project: Project = newProject("p1");
  const events: ClientEvent[] = [];
  const client = new EngineClient({
    connect: () => {
      const s = new FakeSocket();
      sockets.push(s);
      return s;
    },
    mock: false,
    fallback: opts.fallback,
    probe: opts.probe,
    getProject: () => project,
    onEvent: (e) => events.push(e),
  });
  return {
    client,
    sockets,
    events,
    get project() {
      return project;
    },
    set project(p: Project) {
      project = p;
      client.projectChanged();
    },
  };
}

const helloOk: EngineToEditor = { type: "hello.ok", engine_version: "0.1.0", protocol: 1, project_id: "p1", sample_rate: 48000 };
const addNote = (p: Project, id: string, beat = 0) => upsertNotes(p, [{ id, beat, len: 1, key: 60 + beat, cents: 0, vel: 80 }]);

describe("EngineClient(§4)", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("hello → hello.ok → project.set(rev 1)", () => {
    const t = setup();
    t.client.start();
    const s = t.sockets[0];
    s.onopen!();
    expect(s.sent).toEqual([{ type: "hello", client: "editor", protocol: 1, project_id: "p1" }]);
    s.recv(helloOk);
    expect(s.sent[1]).toMatchObject({ type: "project.set", rev: 1 });
    expect(t.client.state).toBe("connected");
  });

  it("変更は 100 ms まとめて丸ごと送り、rev を 1 ずつ増やす", () => {
    const t = setup();
    t.client.start();
    const s = t.sockets[0];
    s.onopen!();
    s.recv(helloOk);
    t.project = addNote(t.project, "n1", 0);
    t.project = addNote(t.project, "n2", 1);
    vi.advanceTimersByTime(50);
    expect(s.sent.filter((m) => m.type === "project.set")).toHaveLength(1);
    t.project = addNote(t.project, "n3", 2);
    vi.advanceTimersByTime(60);
    const sets = s.sent.filter((m) => m.type === "project.set");
    expect(sets).toHaveLength(2);
    expect(sets[1]).toMatchObject({ rev: 2 });
    expect((sets[1] as { project: Project }).project.notes.map((n) => n.id)).toEqual(["n1", "n2", "n3"]);
    vi.advanceTimersByTime(500);
    expect(s.sent.filter((m) => m.type === "project.set")).toHaveLength(2); // 変わっていなければ送らない
  });

  it("本番の音の試聴(final)は、まとめて待っている変更を先に送ってから頼む(前の仕込みの音が鳴らない)", () => {
    const t = setup();
    t.client.start();
    const s = t.sockets[0];
    s.onopen!();
    s.recv(helloOk);
    t.project = addNote(t.project, "n1", 0); // 仕込みを置いた直後のように、100 ms まとめて送るのを待っている変更
    t.client.audition(60, 0, 80, 1.0, true);
    const kinds = s.sent.map((m) => m.type);
    const iSet = kinds.lastIndexOf("project.set");
    const iAud = kinds.indexOf("audition");
    expect(iSet).toBeGreaterThan(-1);
    expect(iAud).toBeGreaterThan(iSet);
    expect((s.sent[iSet] as { project: Project }).project.notes.map((n) => n.id)).toEqual(["n1"]);
    // 下書きの試聴は今までどおり待たない(押すたびに送らない)
    t.project = addNote(t.project, "n2", 1);
    const before = s.sent.filter((m) => m.type === "project.set").length;
    t.client.audition(62, 0, 80, 0.5);
    expect(s.sent.filter((m) => m.type === "project.set")).toHaveLength(before);
  });

  it("status は自分の rev と違えば捨て、full: false は差分として当てる", () => {
    const t = setup();
    t.client.start();
    const s = t.sockets[0];
    s.onopen!();
    s.recv(helloOk); // rev 1
    const st = (rev: number, full: boolean, notes: StatusMsg["notes"]): StatusMsg => ({
      type: "status", rev, full, notes, coverage: [[0, 4, "draft"]], pending: 1, eta_s: 1,
    });
    s.recv(st(0, true, { old: "draft" }));
    expect(t.client.status.notes).toEqual({});
    s.recv(st(1, true, { n1: "draft", n2: "waiting" }));
    s.recv(st(1, false, { n2: "rendering" }));
    expect(t.client.status.notes).toEqual({ n1: "draft", n2: "rendering" });
    s.recv(st(1, true, { n1: "strings_done" })); // full は置き換え
    expect(t.client.status.notes).toEqual({ n1: "strings_done" });
  });

  it("切れたら 1 秒おきにつなぎ直し、hello と project.set を送り直す(rev は続き)", () => {
    const t = setup();
    t.client.start();
    const s0 = t.sockets[0];
    s0.onopen!();
    s0.recv(helloOk); // rev 1
    s0.close();
    expect(t.client.state).toBe("disconnected");
    vi.advanceTimersByTime(999);
    expect(t.sockets).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(t.sockets).toHaveLength(2);
    t.sockets[1].close(); // つながらない → また 1 秒後
    vi.advanceTimersByTime(1000);
    expect(t.sockets).toHaveLength(3);
    const s2 = t.sockets[2];
    s2.onopen!();
    expect(s2.sent[0].type).toBe("hello");
    s2.recv(helloOk);
    expect(s2.sent[1]).toMatchObject({ type: "project.set", rev: 2 });
  });

  it("つなぎ直しが続けて失敗し、エンジンの HTTP は答える(token を断られている)なら、つなぎ直すのをやめて読み込み直しを促す", async () => {
    let probes = 0;
    const t = setup({ probe: async () => (probes++, true) });
    t.client.start();
    t.sockets[0].onopen!();
    t.sockets[0].recv(helloOk);
    t.sockets[0].close(); // エンジンが落ちた
    // 起動し直したエンジンは新しい token なので、つなぎ口は開かずに切れる
    for (let i = 0; i < 10; i++) {
      await vi.advanceTimersByTimeAsync(1000);
      t.sockets[t.sockets.length - 1].close();
    }
    await vi.advanceTimersByTimeAsync(0);
    expect(probes).toBeGreaterThan(0);
    expect(t.client.rejected).toBe(true);
    expect(t.client.state).toBe("disconnected");
    const n = t.sockets.length;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(t.sockets).toHaveLength(n); // 同じ失敗を繰り返さない
    const last = t.events.filter((e) => e.type === "conn").pop();
    expect(last && last.type === "conn" && last.detail).toMatch(/読み込み直/);
  });

  it("エンジンが答えないあいだは、つなぎ直しを続ける(続けて失敗したら間をあける)", async () => {
    const t = setup({ probe: async () => false });
    t.client.start();
    t.sockets[0].onopen!();
    t.sockets[0].recv(helloOk);
    t.sockets[0].close();
    for (let i = 0; i < 10; i++) {
      await vi.advanceTimersByTimeAsync(1000);
      t.sockets[t.sockets.length - 1].close();
    }
    await vi.advanceTimersByTimeAsync(0);
    expect(t.client.rejected).toBe(false);
    expect(t.sockets).toHaveLength(11);
    // 10 回続けて失敗したら 5 秒おき
    const n = t.sockets.length;
    await vi.advanceTimersByTimeAsync(4000);
    expect(t.sockets).toHaveLength(n);
    await vi.advanceTimersByTimeAsync(1000);
    expect(t.sockets).toHaveLength(n + 1);
    // エンジンが戻れば、ふつうにつながる
    const s = t.sockets[n];
    s.onopen!();
    s.recv(helloOk);
    expect(t.client.state).toBe("connected");
  });

  it("project.load で置き換え、rev をそこから続ける", () => {
    const t = setup();
    const loads: Project[] = [];
    t.client.start();
    const s = t.sockets[0];
    s.onopen!();
    s.recv(helloOk);
    const linkVersion = addNote(newProject("p1"), "x1");
    s.recv({ type: "project.load", rev: 12, project: linkVersion });
    for (const e of t.events) if (e.type === "load") loads.push(e.project);
    expect(loads).toEqual([linkVersion]);
    // 画面が置き換えた(同じオブジェクト)→ 送り返さない
    t.project = linkVersion;
    vi.advanceTimersByTime(200);
    expect(s.sent.filter((m) => m.type === "project.set")).toHaveLength(1);
    // 次の編集は rev 13
    t.project = addNote(linkVersion, "x2", 3);
    vi.advanceTimersByTime(200);
    expect(s.sent[s.sent.length - 1]).toMatchObject({ type: "project.set", rev: 13 });
  });

  it("最初の接続が開かなければモックに切り替える", () => {
    const mockSock = new FakeSocket();
    const t = setup({ fallback: () => mockSock });
    t.client.start();
    t.sockets[0].close();
    expect(t.client.mock).toBe(true);
    expect(t.client.state).toBe("mock");
    mockSock.onopen!();
    expect(mockSock.sent[0].type).toBe("hello");
  });

  it("モックに替えたあとも裏で本物のエンジンを探し、つながったら切り替える", async () => {
    const mockSock = new FakeSocket();
    const t = setup({ fallback: () => mockSock });
    t.client.start();
    t.sockets[0].close(); // エンジンがまだいない
    mockSock.onopen!();
    mockSock.recv(helloOk);
    expect(t.client.state).toBe("mock");
    const revMock = t.client.rev;
    await vi.advanceTimersByTimeAsync(2000);
    expect(t.sockets).toHaveLength(2); // 本物を探す
    t.sockets[1].close(); // まだいない
    expect(t.client.mock).toBe(true);
    await vi.advanceTimersByTimeAsync(3000); // 探す間は少しずつあける
    expect(t.sockets).toHaveLength(3);
    const real = t.sockets[2];
    real.onopen!(); // エンジンが起動した
    expect(mockSock.closed).toBe(true);
    expect(t.client.mock).toBe(false);
    expect(real.sent[0].type).toBe("hello");
    real.recv(helloOk);
    expect(t.client.state).toBe("connected");
    expect(real.sent[1]).toMatchObject({ type: "project.set", rev: revMock + 1 });
    // 切り替えたあとは本物として扱う(切れたら本物につなぎ直す。モックには戻らない)
    real.close();
    expect(t.client.state).toBe("disconnected");
    await vi.advanceTimersByTimeAsync(1000);
    expect(t.sockets).toHaveLength(4);
  });

  it("はじめからモック(?mock=1)なら本物を探さない", async () => {
    let made = 0;
    const client = new EngineClient({
      connect: () => (made++, new FakeSocket()),
      mock: true,
      getProject: () => newProject("m"),
      onEvent: () => {},
    });
    client.start();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(made).toBe(1);
    client.dispose();
  });

  it("モックの間、本物に断られる(エンジンは動いている)なら探すのをやめ、読み込み直しを促す", async () => {
    const mockSock = new FakeSocket();
    const t = setup({ fallback: () => mockSock, probe: async () => true });
    t.client.start();
    t.sockets[0].close();
    mockSock.onopen!();
    mockSock.recv(helloOk);
    for (let i = 0; i < 6; i++) {
      await vi.advanceTimersByTimeAsync(10_000);
      t.sockets[t.sockets.length - 1].close();
    }
    await vi.advanceTimersByTimeAsync(0);
    expect(t.client.rejected).toBe(true);
    expect(t.client.mock).toBe(true); // モックはそのまま使える
    const n = t.sockets.length;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(t.sockets).toHaveLength(n);
    expect(mockSock.closed).toBe(false);
  });

  it("dispose したら探すのもやめる", async () => {
    const mockSock = new FakeSocket();
    const t = setup({ fallback: () => mockSock });
    t.client.start();
    t.sockets[0].close();
    t.client.dispose();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(t.sockets).toHaveLength(1);
  });

  it("error: replaced のあとはつなぎ直さない", () => {
    const t = setup();
    t.client.start();
    const s = t.sockets[0];
    s.onopen!();
    s.recv(helloOk);
    s.recv({ type: "error", code: "replaced", message: "別の画面が接続した" });
    s.close();
    vi.advanceTimersByTime(5000);
    expect(t.sockets).toHaveLength(1);
  });

  it("messages.json の画面 → エンジンの例と同じ形を送る", () => {
    const ex = readExample<{ editor_to_engine: Record<string, unknown>[] }>("messages.json");
    const t = setup();
    t.client.start();
    const s = t.sockets[0];
    s.onopen!();
    s.recv(helloOk);
    t.client.view(0, 32);
    t.client.play(8);
    t.client.stop();
    t.client.audition(60, 0, 80, 0.8);
    t.client.auditionStop();
    t.client.exportWav(0, 64);
    const keysOf = (m: object) => Object.keys(m).sort();
    for (const m of s.sent) {
      const e = ex.editor_to_engine.find((x) => x.type === m.type)!;
      expect(e, m.type).toBeTruthy();
      expect(keysOf(m)).toEqual(keysOf(e));
    }
  });
});

describe("モック", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("12 平均律の表を返し、音符を waiting → draft → rendering → strings_done と進める", () => {
    const engine = new MockEngine({ synth: null });
    let project = parseProject(readSchemaFile("examples/project_full.json"));
    const events: ClientEvent[] = [];
    const client = new EngineClient({
      connect: () => engine.createSocket(),
      mock: true,
      getProject: () => project,
      onEvent: (e) => events.push(e),
    });
    client.start();
    vi.advanceTimersByTime(100);
    expect(client.state).toBe("mock");
    const keys = events.find((e) => e.type === "keys");
    expect(keys && keys.type === "keys" && keys.keys.length).toBe(88);
    if (keys && keys.type === "keys") {
      expect(keys.keys[0]).toEqual({ key: 21, f0: 27.5, cents_from_12tet: 0 });
      expect(keys.keys.find((k) => k.key === 69)!.f0).toBe(440);
    }
    // 最初の status は full で、全部の音符がある
    const first = events.find((e) => e.type === "status");
    expect(first && first.type === "status" && Object.keys(first.status.notes).sort()).toEqual(["n1", "n2", "n3", "n4"]);
    const seen = new Set<string>();
    for (let i = 0; i < 100; i++) {
      vi.advanceTimersByTime(200);
      for (const s of Object.values(client.status.notes)) seen.add(s);
    }
    expect(seen.has("draft")).toBe(true);
    expect(seen.has("rendering")).toBe(true);
    expect(Object.values(client.status.notes).every((s) => s === "strings_done")).toBe(true);
    expect(client.status.coverage.every(([, , s]) => s === "final")).toBe(true);
    expect(client.status.pending).toBe(0);
    // coverage は隙間なく昇順
    const cov = client.status.coverage;
    for (let i = 1; i < cov.length; i++) expect(cov[i][0]).toBeCloseTo(cov[i - 1][1], 9);

    // 1 音だけ変えると、その音だけ計算し直し、前の本番は stale になる
    project = upsertNotes(project, [{ ...project.notes[0], vel: 30 }]);
    client.projectChanged();
    vi.advanceTimersByTime(120);
    expect(client.status.rev).toBe(2);
    expect(client.status.notes.n1).not.toBe("strings_done");
    expect(client.status.notes.n2).toBe("strings_done");
    expect(client.status.coverage.some(([, , s]) => s === "stale")).toBe(true);
    client.dispose();
  });

  it("export はエンジンが必要というエラーを返す", () => {
    const engine = new MockEngine({ synth: null });
    const events: ClientEvent[] = [];
    const client = new EngineClient({
      connect: () => engine.createSocket(),
      mock: true,
      getProject: () => newProject("m"),
      onEvent: (e) => events.push(e),
    });
    client.start();
    vi.advanceTimersByTime(100);
    const req = client.exportWav(0, 4);
    vi.advanceTimersByTime(200);
    const ev = events.find((e) => e.type === "export");
    expect(ev && ev.type === "export" && ev.msg).toMatchObject({ type: "export.error", req });
    client.dispose();
  });

  it("再生中は transport を 20 Hz で送る", () => {
    const engine = new MockEngine({ synth: null });
    let project = addNote(newProject("m"), "n1", 0);
    project = { ...project, notes: [{ ...project.notes[0], len: 8 }] };
    const events: ClientEvent[] = [];
    const client = new EngineClient({
      connect: () => engine.createSocket(),
      mock: true,
      getProject: () => project,
      onEvent: (e) => events.push(e),
    });
    client.start();
    vi.advanceTimersByTime(100);
    client.play(0);
    vi.advanceTimersByTime(1000);
    const tr = events.filter((e) => e.type === "transport");
    expect(tr.length).toBeGreaterThanOrEqual(19);
    expect(tr.length).toBeLessThanOrEqual(22);
    client.stop();
    vi.advanceTimersByTime(10);
    const after = () => events.filter((e) => e.type === "transport").slice(tr.length);
    // 止めたら playing: false が届き、そのあとは送らない
    // (偽のタイマーは発火中の setTimeout(0) を 1 ms 後に回すので、直前の 1 通が後ろに来ることがある)
    expect(after().some((e) => e.type === "transport" && !e.msg.playing)).toBe(true);
    const n = after().length;
    vi.advanceTimersByTime(500);
    expect(after().length).toBe(n);
    client.dispose();
  });
});

describe("再生位置の補間", () => {
  it("transport の間を時計で進め、latency_s だけ遅らせる", () => {
    const c = new TransportClock();
    const tempo = new TempoMap([{ beat: 0, bpm: 120 }]);
    c.update({ type: "transport", beat: 4, playing: true, engine_time: 100, latency_s: 0.1 }, 10);
    // 0.25 秒後: 4 拍 + 0.5 拍 − 0.2 拍(0.1 秒)
    expect(c.beatAt(10.25, tempo)).toBeCloseTo(4.3, 9);
    c.update({ type: "transport", beat: 5, playing: false, engine_time: 100.5, latency_s: 0.1 }, 10.5);
    expect(c.beatAt(11, tempo)).toBe(5);
  });
});
