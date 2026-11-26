// 画面の状態。プロジェクト(undo / redo つき)・選択・エンジンから来た状態をここに集める。
// React は useSyncExternalStore で、ピアノロールの Canvas は描くたびにここを読む。

import { EngineClient, type ConnState, type StatusView } from "./engine/client";
import type { EngineSocket, HostMsg, KeyInfo } from "./engine/messages";
import { MockEngine } from "./engine/mock";
import { TransportClock } from "./engine/transportClock";
import { WsSocket, engineUrl } from "./engine/wsSocket";
import { History } from "./model/history";
import { MeterMap } from "./model/meter";
import { clampVel } from "./model/notes";
import { deleteNotes, newProject, projectEndBeat, upsertNotes } from "./model/project";
import { TempoMap } from "./model/time";
import type { Note, Project } from "./model/types";

export type Snap = 1 | 0.5 | 0.25 | null;

export interface LogEntry {
  id: number;
  time: string;
  level: "info" | "error";
  text: string;
}

export interface ExportState {
  req: string | null;
  fraction: number;
  path?: string;
  error?: string;
}

export interface Connection {
  /** ?mock=1 か、port がない */
  forceMock: boolean;
  port: string | null;
  token: string | null;
}

export function readConnectionFromUrl(search: string): Connection {
  const q = new URLSearchParams(search);
  const port = q.get("port");
  return { forceMock: q.get("mock") === "1" || !port, port, token: q.get("token") };
}

export class EditorStore {
  readonly history: History<Project>;
  selection: ReadonlySet<string> = new Set();
  snap: Snap = 0.5;
  defaultLen = 1;
  defaultVel = 80;
  keys: KeyInfo[] = [];
  status: StatusView = { rev: -1, notes: {}, coverage: [], pending: 0, eta_s: null };
  conn: ConnState = "connecting";
  connDetail = "";
  engineVersion: string | null = null;
  host: HostMsg | null = null;
  readonly clock = new TransportClock();
  /** 止まっているときの再生の開始位置(拍) */
  cursorBeat = 0;
  log: LogEntry[] = [];
  exportState: ExportState | null = null;
  /** 開いているファイル(保存先)の名前 */
  fileName = "project.json";

  readonly client: EngineClient;
  private mockEngine: MockEngine | null = null;
  private version = 0;
  private listeners = new Set<() => void>();
  private logCount = 0;
  private tempoCache: { src: Project["tempo"]; map: TempoMap } | null = null;
  private meterCache: { src: Project["meter"]; map: MeterMap } | null = null;
  private lastGoodTempo = new TempoMap([{ beat: 0, bpm: 120 }]);
  private lastGoodMeter = new MeterMap([{ bar: 1, num: 4, den: 4 }]);

  constructor(conn: Connection, initial: Project = newProject()) {
    this.history = new History(initial);
    const mock = () => this.getMock().createSocket();
    const real = (): EngineSocket => new WsSocket(engineUrl(conn.port ?? "47110", conn.token));
    this.client = new EngineClient({
      connect: conn.forceMock ? mock : real,
      mock: conn.forceMock,
      fallback: conn.forceMock ? undefined : mock,
      getProject: () => this.project,
      onEvent: (e) => {
        switch (e.type) {
          case "conn":
            this.conn = e.state;
            this.connDetail = e.detail ?? "";
            if (e.detail) this.addLog("info", e.detail);
            break;
          case "hello":
            this.engineVersion = e.msg.engine_version;
            break;
          case "status":
            this.status = e.status;
            break;
          case "keys":
            this.keys = e.keys.slice().sort((a, b) => a.key - b.key);
            break;
          case "load":
            this.history.reset(e.project);
            this.pruneSelection();
            this.addLog("info", `エンジンからプロジェクトを読み込みました(rev ${e.rev})`);
            break;
          case "transport":
            this.clock.update(e.msg, performance.now() / 1000);
            // 止まっても開始位置(cursorBeat)は動かさない(Space で同じところから聴き直せる)
            break;
          case "host":
            this.host = e.msg;
            break;
          case "export": {
            const m = e.msg;
            if (m.type === "export.progress") this.exportState = { req: m.req, fraction: m.fraction };
            else if (m.type === "export.done") {
              this.exportState = { req: m.req, fraction: 1, path: m.path };
              this.addLog("info", `wav を書き出しました: ${m.path}`);
            } else {
              this.exportState = { req: m.req, fraction: 0, error: m.message };
              this.addLog("error", `書き出しの失敗: ${m.message}`);
            }
            break;
          }
          case "error":
            this.addLog("error", `エンジン: ${e.msg.message}${e.msg.path ? `(${e.msg.path})` : ""}`);
            break;
          case "sent":
            break;
        }
        this.emit();
      },
    });
  }

  private getMock(): MockEngine {
    if (!this.mockEngine) this.mockEngine = new MockEngine();
    return this.mockEngine;
  }

  start(): void {
    this.client.start();
  }

  dispose(): void {
    this.client.dispose();
  }

  /** ユーザーの操作の中で呼ぶ(モックの WebAudio を鳴らせるようにする) */
  unlockAudio(): void {
    if (this.client.mock) this.mockEngine?.unlockAudio();
  }

  // ------------------------------------------------------------ 購読

  subscribe = (fn: () => void): (() => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };

  getVersion = (): number => this.version;

  emit(): void {
    this.version++;
    for (const fn of this.listeners) fn();
  }

  addLog(level: LogEntry["level"], text: string): void {
    const t = new Date();
    const time = `${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}:${String(t.getSeconds()).padStart(2, "0")}`;
    this.log = [...this.log.slice(-49), { id: ++this.logCount, time, level, text }];
  }

  // ------------------------------------------------------------ プロジェクト

  get project(): Project {
    return this.history.present;
  }

  get tempo(): TempoMap {
    const src = this.project.tempo;
    if (this.tempoCache?.src !== src) {
      try {
        this.lastGoodTempo = new TempoMap(src);
      } catch {
        /* 壊れていれば前のものを使う */
      }
      this.tempoCache = { src, map: this.lastGoodTempo };
    }
    return this.tempoCache.map;
  }

  get meter(): MeterMap {
    const src = this.project.meter;
    if (this.meterCache?.src !== src) {
      try {
        this.lastGoodMeter = new MeterMap(src);
      } catch {
        /* 同上 */
      }
      this.meterCache = { src, map: this.lastGoodMeter };
    }
    return this.meterCache.map;
  }

  /** 変更を積む(操作の途中なら置き換えるだけ) */
  apply(next: Project): void {
    if (next === this.project) return;
    this.history.set(next);
    this.pruneSelection();
    this.client.projectChanged();
    this.emit();
  }

  beginGesture(): void {
    this.history.begin();
  }

  endGesture(): void {
    this.history.end();
    this.emit();
  }

  undo(): void {
    if (this.history.undo()) this.afterJump();
  }

  redo(): void {
    if (this.history.redo()) this.afterJump();
  }

  private afterJump(): void {
    this.pruneSelection();
    this.client.projectChanged();
    this.emit();
  }

  /** ファイルを開いた: 置き換えて履歴を消す */
  replaceProject(p: Project, fileName?: string): void {
    this.history.reset(p);
    this.selection = new Set();
    if (fileName) this.fileName = fileName;
    this.cursorBeat = 0;
    this.client.projectChanged();
    this.emit();
  }

  /** 保存する中身(engine_version を本物のエンジンの版にする) */
  projectForSave(): Project {
    const p = this.project;
    if (!this.client.mock && this.engineVersion && p.engine_version !== this.engineVersion) {
      return { ...p, engine_version: this.engineVersion };
    }
    return p;
  }

  private pruneSelection(): void {
    if (this.selection.size === 0) return;
    const ids = new Set(this.project.notes.map((n) => n.id));
    const next = new Set([...this.selection].filter((id) => ids.has(id)));
    if (next.size !== this.selection.size) this.selection = next;
  }

  // ------------------------------------------------------------ 選択・音符

  setSelection(ids: Iterable<string>): void {
    this.selection = new Set(ids);
    this.emit();
  }

  selectAll(): void {
    this.setSelection(this.project.notes.map((n) => n.id));
  }

  selectedNotes(): Note[] {
    return this.project.notes.filter((n) => this.selection.has(n.id));
  }

  deleteSelected(): void {
    if (this.selection.size === 0) return;
    this.apply(deleteNotes(this.project, this.selection));
    this.selection = new Set();
    this.emit();
  }

  /** 選んだ音符の強さを v にする */
  setSelectedVelocity(v: number): void {
    const sel = this.selectedNotes();
    if (sel.length === 0) return;
    const vel = clampVel(v);
    this.defaultVel = vel;
    this.apply(upsertNotes(this.project, sel.map((n) => (n.vel === vel ? n : { ...n, vel }))));
  }

  /** 選んだ音符の強さを d だけ変える */
  nudgeSelectedVelocity(d: number): void {
    const sel = this.selectedNotes();
    if (sel.length === 0) return;
    this.apply(upsertNotes(this.project, sel.map((n) => ({ ...n, vel: clampVel(n.vel + d) }))));
    this.defaultVel = clampVel(sel[0].vel + d);
  }

  setSnap(s: Snap): void {
    this.snap = s;
    this.emit();
  }

  /** 鳴る鍵か(tuning.keys にあるか) */
  keyInfo(key: number): KeyInfo | undefined {
    return this.keys.find((k) => k.key === key);
  }

  // ------------------------------------------------------------ 音

  audition(n: Pick<Note, "key" | "cents" | "vel" | "len" | "beat">): void {
    this.unlockAudio();
    const t = this.tempo;
    const lenS = Math.min(2, Math.max(0.15, t.beatToSec(n.beat + n.len) - t.beatToSec(n.beat)));
    this.client.audition(n.key, n.cents, n.vel, Math.round(lenS * 1000) / 1000);
  }

  get playing(): boolean {
    return this.clock.playing;
  }

  /** いま表示する再生位置 */
  playheadBeat(): number {
    if (!this.clock.playing) return this.cursorBeat;
    return this.clock.beatAt(performance.now() / 1000, this.tempo) ?? this.cursorBeat;
  }

  play(from: number = this.cursorBeat): void {
    this.unlockAudio();
    if (!this.client.play(from)) this.addLog("error", "エンジンにつながっていないので再生できません");
    this.emit();
  }

  stop(): void {
    this.client.stop();
    this.client.auditionStop();
    this.emit();
  }

  togglePlay(): void {
    if (this.playing) this.stop();
    else this.play();
  }

  /** 再生位置を決める(再生中ならそこから鳴らし直す) */
  seek(beat: number): void {
    this.cursorBeat = Math.max(0, beat);
    if (this.playing) this.play(this.cursorBeat);
    this.emit();
  }

  exportWav(): void {
    const end = Math.max(projectEndBeat(this.project), 1);
    const req = this.client.exportWav(0, end + 4);
    if (req === null) {
      this.addLog("error", "wav の書き出しにはエンジンが必要です(つながっていません)");
      this.exportState = { req: null, fraction: 0, error: "エンジンが必要" };
    } else {
      this.exportState = { req, fraction: 0 };
      this.addLog("info", "wav の書き出しを頼みました");
    }
    this.emit();
  }
}
