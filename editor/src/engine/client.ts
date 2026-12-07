// エンジンとの接続(docs/app_design.md §4)。WebSocket でもモックでも同じ動き。
// - つながったら hello → (hello.ok を受けて)project.set(全体)。
// - 変更は 100 ms まとめて丸ごと送る。rev は送るたびに 1 ずつ増やす。
// - status は自分の今の rev と違えば捨てる。full: false は前回に差分として当てる。
// - 切れたら 1 秒おきにつなぎ直し、hello と project.set を送り直す(rev は続きから)。
// - project.load を受けたら置き換え、rev をその値から続ける。
// - 最初の接続が一度も開かずに切れたら(エンジンがいない)、モックに切り替える。

import type { Project } from "../model/types";
import type {
  CoverageSpan,
  EditorToEngine,
  EngineSocket,
  EngineToEditor,
  ErrorMsg,
  ExportDoneMsg,
  ExportErrorMsg,
  ExportProgressMsg,
  HelloOkMsg,
  HostMsg,
  KeyInfo,
  NoteState,
  PrepsKeysMsg,
  TransportMsg,
} from "./messages";
import { PROTOCOL } from "./messages";

export type ConnState = "connecting" | "connected" | "disconnected" | "mock";

export interface StatusView {
  rev: number;
  notes: Record<string, NoteState>;
  coverage: CoverageSpan[];
  pending: number;
  eta_s: number | null;
}

export type ClientEvent =
  | { type: "conn"; state: ConnState; detail?: string }
  | { type: "hello"; msg: HelloOkMsg }
  | { type: "status"; status: StatusView }
  | { type: "keys"; keys: KeyInfo[] }
  | { type: "preps"; msg: PrepsKeysMsg }
  | { type: "load"; project: Project; rev: number }
  | { type: "transport"; msg: TransportMsg }
  | { type: "host"; msg: HostMsg }
  | { type: "export"; msg: ExportProgressMsg | ExportDoneMsg | ExportErrorMsg }
  | { type: "error"; msg: ErrorMsg }
  | { type: "sent"; rev: number };

export interface ClientOptions {
  /** つなぎ口を作る(呼ぶたびに新しい接続) */
  connect: () => EngineSocket;
  /** connect がモックか */
  mock: boolean;
  /** 最初の接続が開かなかったときに使うモック */
  fallback?: () => EngineSocket;
  getProject: () => Project;
  onEvent: (e: ClientEvent) => void;
  sendDelayMs?: number;
  reconnectMs?: number;
}

export class EngineClient {
  /** 最後に送った(または project.load で受けた)rev */
  rev = 0;
  state: ConnState = "connecting";
  mock: boolean;
  status: StatusView = { rev: -1, notes: {}, coverage: [], pending: 0, eta_s: null };
  engineVersion: string | null = null;

  private sock: EngineSocket | null = null;
  private ready = false;
  private everOpened = false;
  private stopped = false;
  private lastSent: Project | null = null;
  private sendTimer: ReturnType<typeof setTimeout> | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private exportCount = 0;
  private connectFn: () => EngineSocket;
  private readonly sendDelayMs: number;
  private readonly reconnectMs: number;

  constructor(private readonly opts: ClientOptions) {
    this.mock = opts.mock;
    this.connectFn = opts.connect;
    this.sendDelayMs = opts.sendDelayMs ?? 100;
    this.reconnectMs = opts.reconnectMs ?? 1000;
  }

  get isReady(): boolean {
    return this.ready;
  }

  start(): void {
    this.stopped = false;
    this.open();
  }

  dispose(): void {
    this.stopped = true;
    if (this.sendTimer) clearTimeout(this.sendTimer);
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.sendTimer = this.reconnectTimer = null;
    const s = this.sock;
    this.sock = null;
    s?.close();
  }

  private setState(state: ConnState, detail?: string): void {
    this.state = state;
    this.opts.onEvent({ type: "conn", state, detail });
  }

  private open(): void {
    this.reconnectTimer = null;
    if (this.stopped) return;
    this.setState(this.mock ? "mock" : "connecting");
    const s = this.connectFn();
    this.sock = s;
    s.onopen = () => {
      if (this.sock !== s) return;
      this.everOpened = true;
      s.send({ type: "hello", client: "editor", protocol: PROTOCOL, project_id: this.opts.getProject().id });
    };
    s.onmessage = (msg) => {
      if (this.sock === s) this.handle(msg);
    };
    s.onclose = () => {
      if (this.sock !== s) return;
      this.sock = null;
      this.ready = false;
      if (this.sendTimer) clearTimeout(this.sendTimer);
      this.sendTimer = null;
      if (this.stopped) return;
      if (!this.everOpened && !this.mock && this.opts.fallback) {
        this.connectFn = this.opts.fallback;
        this.mock = true;
        this.opts.onEvent({ type: "conn", state: "mock", detail: "エンジンにつながらないのでモックを使います" });
        this.open();
        return;
      }
      this.setState("disconnected", "1 秒おきにつなぎ直します");
      this.reconnectTimer = setTimeout(() => this.open(), this.reconnectMs);
    };
  }

  private handle(msg: EngineToEditor): void {
    switch (msg.type) {
      case "hello.ok":
        this.ready = true;
        this.engineVersion = msg.engine_version;
        this.setState(this.mock ? "mock" : "connected");
        this.opts.onEvent({ type: "hello", msg });
        this.sendProjectNow();
        break;
      case "project.load":
        if (this.sendTimer) clearTimeout(this.sendTimer);
        this.sendTimer = null;
        this.rev = msg.rev;
        this.lastSent = msg.project;
        this.opts.onEvent({ type: "load", project: msg.project, rev: msg.rev });
        break;
      case "tuning.keys":
        this.opts.onEvent({ type: "keys", keys: msg.keys });
        break;
      case "preps.keys":
        // rev が違っても捨てない(次の preps.keys が来るまで有効。tuning.keys と同じ扱い)
        this.opts.onEvent({ type: "preps", msg });
        break;
      case "status": {
        if (msg.rev !== this.rev) return; // 古い版の報告は捨てる
        const notes = msg.full ? { ...msg.notes } : { ...this.status.notes, ...msg.notes };
        this.status = { rev: msg.rev, notes, coverage: msg.coverage, pending: msg.pending, eta_s: msg.eta_s };
        this.opts.onEvent({ type: "status", status: this.status });
        break;
      }
      case "transport":
        this.opts.onEvent({ type: "transport", msg });
        break;
      case "host":
        this.opts.onEvent({ type: "host", msg });
        break;
      case "export.progress":
      case "export.done":
      case "export.error":
        this.opts.onEvent({ type: "export", msg });
        break;
      case "error":
        if (msg.code === "replaced") {
          // 別の画面が後からつないだ。こちらはつなぎ直さない(取り合いにしない)
          this.stopped = true;
          this.setState("disconnected", "別の画面がエンジンにつないだので切りました");
        }
        this.opts.onEvent({ type: "error", msg });
        break;
      default:
        // buffer など、画面では使わないもの
        break;
    }
  }

  /** プロジェクトが変わった(100 ms まとめて送る) */
  projectChanged(): void {
    if (!this.ready || this.sendTimer) return;
    this.sendTimer = setTimeout(() => {
      this.sendTimer = null;
      this.flush();
    }, this.sendDelayMs);
  }

  /** まとめ待ちの変更があれば今すぐ送る */
  flush(): void {
    if (this.sendTimer) clearTimeout(this.sendTimer);
    this.sendTimer = null;
    if (!this.ready) return;
    const p = this.opts.getProject();
    if (p !== this.lastSent) this.sendProject(p);
  }

  private sendProjectNow(): void {
    if (this.sendTimer) clearTimeout(this.sendTimer);
    this.sendTimer = null;
    this.sendProject(this.opts.getProject());
  }

  private sendProject(project: Project): void {
    if (!this.sock) return;
    this.rev += 1;
    this.lastSent = project;
    this.sock.send({ type: "project.set", rev: this.rev, project });
    this.opts.onEvent({ type: "sent", rev: this.rev });
  }

  private send(msg: EditorToEngine): boolean {
    if (!this.ready || !this.sock) return false;
    this.sock.send(msg);
    return true;
  }

  view(start_beat: number, end_beat: number): void {
    this.send({ type: "view", start_beat, end_beat });
  }

  play(beat: number): boolean {
    this.flush(); // 再生は最新の版で
    return this.send({ type: "transport.play", beat });
  }

  stop(): boolean {
    return this.send({ type: "transport.stop" });
  }

  audition(key: number, cents: number, vel: number, len_s: number, final = false): void {
    // 本番の音の試聴はエンジンが今のプロジェクト(仕込み)で計算するので、待っている変更を先に送る。
    // 以前は送る前に頼んでいて、仕込みを置いた・外した直後の試聴で、毎回前の仕込みの音が鳴った
    if (final) this.flush();
    this.send(final ? { type: "audition", key, cents, vel, len_s, final } : { type: "audition", key, cents, vel, len_s });
  }

  auditionStop(): void {
    this.send({ type: "audition.stop" });
  }

  /** wav の書き出し。送れたら req を返す */
  exportWav(start_beat: number, end_beat: number): string | null {
    this.flush();
    const req = `exp-${++this.exportCount}`;
    return this.send({ type: "export", req, start_beat, end_beat }) ? req : null;
  }
}
