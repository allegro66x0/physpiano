// エンジンとの接続(docs/app_design.md §4)。WebSocket でもモックでも同じ動き。
// - つながったら hello → (hello.ok を受けて)project.set(全体)。
// - 変更は 100 ms まとめて丸ごと送る。rev は送るたびに 1 ずつ増やす。
// - status は自分の今の rev と違えば捨てる。full: false は前回に差分として当てる。
// - 切れたら 1 秒おきにつなぎ直し、hello と project.set を送り直す(rev は続きから)。10 回続けて失敗したら 5 秒おき。
// - つなぎ直しが続けて失敗するときは、エンジンの HTTP が答えるかを見る(probe)。答えるのにつながらないのは、
//   エンジンが起動し直して token が変わった(画面の URL の token では断られる)ので、同じ失敗を繰り返さずに止め、
//   新しい URL で開き直すよう知らせる(エンジンは古い token の / に token を渡さないので、読み込み直しでは戻れない。
//   DAW の窓の中は、Link が新しいエンジンの URL で開き直す)。
// - project.load を受けたら置き換え、rev をその値から続ける。
// - 最初の接続が一度も開かずに切れたら(エンジンがいない)、モックに切り替える。そのあとも裏で本物を探し、
//   つながったら本物に切り替える(はじめからモック(?mock=1)なら探さない)。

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
  /** エンジンの HTTP が答えるか(つなぎ直しが続けて失敗するとき、断られているのか、エンジンがいないのかを見分ける) */
  probe?: () => Promise<boolean>;
  /** 断られたときの知らせ(省くと REJECTED_TEXT) */
  rejectedText?: string;
  getProject: () => Project;
  onEvent: (e: ClientEvent) => void;
  sendDelayMs?: number;
  reconnectMs?: number;
}

/** 続けて何回失敗したら、エンジンの HTTP が答えるかを見るか */
const PROBE_AFTER = 3;
/** 続けて何回失敗したら、つなぎ直しの間をあけるか */
const SLOW_AFTER = 10;

/**
 * 断られたときの知らせ(画面が ClientOptions.rejectedText で置き換える)。
 * 読み込み直しは勧めない: エンジンは古い token の / に 403 の使い方のページを返し、新しい token は渡さない
 * (token が漏れないように)ので、このページを読み込み直しても戻れない
 */
export const REJECTED_TEXT =
  "エンジンに接続を断られました(エンジンが起動し直して token が変わったなど)。このページを読み込み直してもつながりません。" +
  "エンジンが起動したときに表示した URL か、DAW の physpiano Link の BROWSER から開き直してください";

export class EngineClient {
  /** 最後に送った(または project.load で受けた)rev */
  rev = 0;
  state: ConnState = "connecting";
  mock: boolean;
  status: StatusView = { rev: -1, notes: {}, coverage: [], pending: 0, eta_s: null };
  engineVersion: string | null = null;
  /** エンジンに断られている(token が古い)。つなぎ直さない。ページを読み込み直せばつながる */
  rejected = false;

  private sock: EngineSocket | null = null;
  private ready = false;
  private everOpened = false;
  private stopped = false;
  /** つなぎ口が開かずに切れた回数(続けて) */
  private fails = 0;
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
    this.stopLooking();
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
    this.attach(this.connectFn());
  }

  /** つなぎ口を今の接続にする。isOpen = もう開いている(裏で探していた本物に切り替えるとき) */
  private attach(s: EngineSocket, isOpen = false): void {
    this.sock = s;
    let opened = false;
    const hello = () => {
      opened = true;
      this.everOpened = true;
      this.fails = 0;
      s.send({ type: "hello", client: "editor", protocol: PROTOCOL, project_id: this.opts.getProject().id });
    };
    s.onopen = () => {
      if (this.sock === s) hello();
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
        this.realConnect = this.connectFn;
        this.connectFn = this.opts.fallback;
        this.mock = true;
        this.opts.onEvent({ type: "conn", state: "mock", detail: "エンジンにつながらないのでモックを使います(エンジンが起動したら切り替えます)" });
        this.open();
        this.lookLater();
        return;
      }
      if (!opened) this.fails++;
      this.retryLater();
    };
    if (isOpen) hello();
  }

  // ------------------------------------------------------------ モックの間に本物を探す

  /** モックに替える前の本物のつなぎ口(モックに替えたときだけ。はじめからモックなら null で、探さない) */
  private realConnect: (() => EngineSocket) | null = null;
  private lookTimer: ReturnType<typeof setTimeout> | null = null;
  private lookSock: EngineSocket | null = null;
  private lookFails = 0;

  /**
   * 最初の接続でエンジンがいなくてモックに替えたあと、本物を裏で探す(以前はモックのまま固定で、エンジンを後から
   * 起動してもつながらなかった)。間は 2 秒から少しずつあけて 10 秒まで
   */
  private lookLater(): void {
    if (this.stopped || !this.realConnect) return;
    const delay = Math.min(this.reconnectMs * 10, this.reconnectMs * 2 * 1.5 ** this.lookFails);
    this.lookTimer = setTimeout(() => this.look(), delay);
  }

  private look(): void {
    this.lookTimer = null;
    const real = this.realConnect;
    if (this.stopped || !real || !this.mock) return;
    const s = real();
    this.lookSock = s;
    s.onopen = () => {
      if (this.lookSock !== s) return;
      this.lookSock = null;
      this.switchToReal(s);
    };
    s.onmessage = () => {};
    s.onclose = () => {
      if (this.lookSock !== s) return;
      this.lookSock = null;
      this.lookFails++;
      if (this.lookFails >= PROBE_AFTER && this.opts.probe) {
        // エンジンが動いているのに断られる(URL の token が古い)なら、探し続けても同じなのでやめる
        void this.opts.probe().then(
          (up) => this.afterLookProbe(up),
          () => this.afterLookProbe(false),
        );
        return;
      }
      this.lookLater();
    };
  }

  private afterLookProbe(up: boolean): void {
    if (this.stopped || !this.mock || this.lookTimer || this.lookSock) return;
    if (!up) {
      this.lookLater();
      return;
    }
    this.rejected = true;
    this.realConnect = null;
    // 状態はモックのまま(モックは使い続けられる)。知らせだけ出す
    this.setState(this.state, this.opts.rejectedText ?? REJECTED_TEXT);
  }

  /** 見つけた本物に切り替える(モックの接続は閉じ、本物に hello から送り直す。rev は続きから) */
  private switchToReal(s: EngineSocket): void {
    const old = this.sock;
    this.sock = null; // モックが閉じた知らせでつなぎ直さないように、先に外す
    old?.close();
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    if (this.sendTimer) clearTimeout(this.sendTimer);
    this.reconnectTimer = this.sendTimer = null;
    this.connectFn = this.realConnect!;
    this.realConnect = null;
    this.mock = false;
    this.ready = false;
    this.lastSent = null;
    this.setState("connecting", "エンジンが見つかったので、モックから切り替えます");
    this.attach(s, true);
  }

  private stopLooking(): void {
    if (this.lookTimer) clearTimeout(this.lookTimer);
    this.lookTimer = null;
    const s = this.lookSock;
    this.lookSock = null;
    s?.close();
  }

  /** つなぎ直しを予約する。続けて失敗していれば、断られているのか(止める)、エンジンがいないのか(続ける)を見る */
  private retryLater(): void {
    const slow = this.fails >= SLOW_AFTER;
    const delay = slow ? this.reconnectMs * 5 : this.reconnectMs;
    const every = `${Math.round(delay / 1000)} 秒おきにつなぎ直します`;
    const schedule = (detail: string) => {
      this.setState("disconnected", detail);
      this.reconnectTimer = setTimeout(() => this.open(), delay);
    };
    if (this.mock || !this.opts.probe || this.fails < PROBE_AFTER) {
      schedule(every);
      return;
    }
    // 見ている間につなぎ直さない(結果を待ってから決める)。知らせは出さない(結果の知らせと交互になって、
    // 失敗のたびに 2 行ずつログに積まれていた。結果の知らせは毎回同じなので、画面が 1 回だけ出す)
    this.setState("disconnected");
    void this.opts.probe().then(
      (up) => this.afterProbe(up, schedule, every),
      () => this.afterProbe(false, schedule, every),
    );
  }

  private afterProbe(up: boolean, schedule: (detail: string) => void, every: string): void {
    if (this.stopped || this.sock || this.reconnectTimer) return;
    if (up) {
      this.rejected = true;
      this.stopped = true;
      this.setState("disconnected", this.opts.rejectedText ?? REJECTED_TEXT);
      return;
    }
    schedule(`エンジンが見つかりません。${every}(エンジンを起動し直したときは、ページを読み込み直してください)`);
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

  /** TAKE(DAW のトラックへ書き出す。§6.2)。end_beat を省くと、エンジンが曲の終わり + 余韻までにする */
  exportTake(start_beat: number, end_beat?: number): string | null {
    this.flush();
    const req = `take-${++this.exportCount}`;
    const msg: EditorToEngine =
      end_beat === undefined ? { type: "export", req, start_beat, kind: "take" } : { type: "export", req, start_beat, end_beat, kind: "take" };
    return this.send(msg) ? req : null;
  }
}
