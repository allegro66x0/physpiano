// 画面の状態。プロジェクト(undo / redo つき)・選択・エンジンから来た状態をここに集める。
// React は useSyncExternalStore で、ピアノロールの Canvas は描くたびにここを読む。

import { EngineClient, REJECTED_TEXT, type ConnState, type StatusView } from "./engine/client";
import type { EngineSocket, HostMsg, KeyInfo, PrepsKeysMsg, TakeInfo } from "./engine/messages";
import { MockEngine } from "./engine/mock";
import { TransportClock } from "./engine/transportClock";
import { WsSocket, engineUrl } from "./engine/wsSocket";
import { History } from "./model/history";
import { applySlot, PHRASE, slotOf, type InstrumentSlot } from "./model/instrument";
import { MeterMap } from "./model/meter";
import { emptyDoc, parsePrepDoc, serializePrepDoc, type PrepDoc } from "./model/prepDoc";
import { notePitch, pitchContext, placePitch, rowStringOf, snapPitch, stepPitch, type PitchContext } from "./model/pitchGrid";
import { clampVel, nextNoteId } from "./model/notes";
import { deleteNotes, newProject, projectEndBeat, upsertNotes } from "./model/project";
import { TempoMap } from "./model/time";
import type { Note, Project } from "./model/types";

/** 吸着の刻み(拍)。1/3 = 8 分音符の三連、1/6 = 16 分音符の三連。null = オフ */
export type Snap = number | null;

/** 吸着の刻みの選び方(Studio One のクオンタイズと同じ): 音符の長さ × 連符 */
export type Tuplet = 1 | 3 | 5 | 7;
/** 音符の長さ(拍。4 分音符 = 1): 全・2 分・4 分・8 分・16 分・32 分・64 分 */
export const SNAP_NOTES = [4, 2, 1, 0.5, 0.25, 0.125, 0.0625] as const;
/** 連符の刻み = 音符の長さ × この倍率(3 連符は 3 つで 2 つ分、5・7 連符は 4 つ分) */
export const TUPLET_FACTOR: Record<Tuplet, number> = { 1: 1, 3: 2 / 3, 5: 4 / 5, 7: 4 / 7 };

const SNAP_KEY = "physpiano.snap";

function loadSnapChoice(): { note: number; tuplet: Tuplet } {
  try {
    const j = JSON.parse(localStorage.getItem(SNAP_KEY) ?? "null") as { note?: number; tuplet?: number } | null;
    const note = (SNAP_NOTES as readonly number[]).includes(j?.note ?? NaN) ? (j!.note as number) : 0.5;
    const tuplet = ([1, 3, 5, 7] as number[]).includes(j?.tuplet ?? NaN) ? (j!.tuplet as Tuplet) : 1;
    return { note, tuplet };
  } catch {
    return { note: 0.5, tuplet: 1 };
  }
}

/** 画面のタブ: 譜面(ピアノロール)/ 楽器 */
export type Tab = "roll" | "instrument" | "prep";
export type SlotName = "A" | "B";

/**
 * 元に戻す・やり直すで行き来する中身。プロジェクトに、楽器の A / B(どちらを出しているか・もう片方の設定)を添える。
 * A / B はプロジェクトの instrument・preparations を入れ替えるので、いっしょに戻さないと、戻したあとの表示と設定が食い違い、
 * 次に切り替えたときにもう片方の設定が消える
 */
export interface EditorDoc {
  project: Project;
  /** いまプロジェクトに入っているのはどちらか */
  slot: SlotName;
  /** もう片方の設定(画面の中だけに持つ。保存しない)。null = まだ B を作っていない */
  otherSlot: InstrumentSlot | null;
}

/** 譜面の下のレーン(Studio One のように + / − とプルダウンで出し入れ・重ねる) */
export type LaneKind = "velocity" | "sustain" | "soft" | "sostenuto" | "bend";

export const LANE_KINDS: { kind: LaneKind; label: string; hint: string }[] = [
  { kind: "velocity", label: "Velocity", hint: "音符ごとの強さ(棒の先をドラッグ)" },
  { kind: "sustain", label: "Sustain", hint: "サスティンペダル(0.5 以上でダンパーが上がる。共鳴弦には値がそのまま効く)" },
  { kind: "soft", label: "Soft", hint: "ソフトペダル(una corda)。打鍵した瞬間の値だけが効く" },
  { kind: "sostenuto", label: "Sostenuto", hint: "ソステヌートペダル。踏んだ瞬間に押さえている鍵だけダンパーを上げたまま" },
  { kind: "bend", label: "Bend", hint: "ピッチベンド。全部の音の高さを曲げる(弦の音高だけ。響板・部屋は動かない)" },
];

const LANES_KEY = "physpiano.lanes";

interface LaneState {
  lanes: LaneKind[];
  open: boolean;
  bendRange: number;
  /** レーンごとの高さ [px](上の縁をドラッグで変える) */
  heights: Partial<Record<LaneKind, number>>;
}

export const LANE_H_DEFAULT = 62;
export const LANE_H_MIN = 36;
export const LANE_H_MAX = 480;

function loadLanes(): LaneState {
  const def: LaneState = { lanes: ["velocity", "sustain"], open: true, bendRange: 200, heights: {} };
  try {
    const j = JSON.parse(localStorage.getItem(LANES_KEY) ?? "null") as Partial<LaneState> | null;
    if (!j) return def;
    const kinds = new Set(LANE_KINDS.map((k) => k.kind));
    const lanes = Array.isArray(j.lanes) ? [...new Set(j.lanes.filter((k): k is LaneKind => kinds.has(k as LaneKind)))] : def.lanes;
    const heights: Partial<Record<LaneKind, number>> = {};
    for (const [k, v] of Object.entries(j.heights ?? {})) {
      if (kinds.has(k as LaneKind) && typeof v === "number" && Number.isFinite(v)) {
        heights[k as LaneKind] = Math.min(LANE_H_MAX, Math.max(LANE_H_MIN, Math.round(v)));
      }
    }
    return { lanes, open: j.open !== false, bendRange: j.bendRange === 1200 ? 1200 : 200, heights };
  } catch {
    return def;
  }
}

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
  /** TAKE のとき(§6.2) */
  take?: TakeInfo;
}

/** TAKE を書き終えたときの知らせ。Link の中なら、窓の上からドラッグすることを伝える */
export function takeDoneText(t: TakeInfo, path: string, inLink: boolean, meter: MeterMap): string {
  const parts: string[] = [];
  if (t.rev != null) parts.push(`r${t.rev}`);
  if (t.start_beat != null) parts.push(`${meter.barAt(t.start_beat).bar} 小節目から`);
  if (t.frames != null && t.sample_rate) {
    const s = Math.round(t.frames / t.sample_rate);
    parts.push(`${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`);
  }
  const what = `TAKE を書き出しました(${parts.join("・")})`;
  return inLink ? `${what}。Link の窓の上の TAKE を、DAW のトラックへドラッグしてください` : `${what}: ${path}`;
}

export interface Connection {
  /** ?mock=1 か、port がない */
  forceMock: boolean;
  port: string | null;
  token: string | null;
  /** ?host=link: DAW のプラグイン(physpiano Link)の窓の中。保存は DAW のソングがする */
  inLink?: boolean;
}

export function readConnectionFromUrl(search: string): Connection {
  const q = new URLSearchParams(search);
  const port = q.get("port");
  return { forceMock: q.get("mock") === "1" || !port, port, token: q.get("token"), inLink: q.get("host") === "link" };
}

/**
 * DAW の窓の中で断られたとき。Link は新しいエンジンにつなぐと、その URL(新しい token)で窓を開き直す
 * (link/Source/PluginEditor.cpp の updateWeb: URL が変わったら読み直す)。そのとき、つながっていなかった間の編集は
 * エンジンに届いていないので残らない(DAW のソングに保存されるのは、Link がエンジンから受け取った版)
 */
const REJECTED_IN_LINK =
  "エンジンに接続を断られました(エンジンが起動し直して token が変わったなど)。Link が新しいエンジンにつなぐと、" +
  "この窓は自動で開き直します(つながっていなかった間の編集は残りません)";

/**
 * エンジンの HTTP が答えるか(つなぎ直しが続けて失敗するときに見る)。token なしの /ws はすぐ 403 を返すので軽い。
 * 画面が別のオリジン(開発サーバー)から開いていても読めるように no-cors にする(中身は見ない。答えたかどうかだけ)
 */
async function engineAnswers(port: string): Promise<boolean> {
  try {
    await fetch(`http://127.0.0.1:${port}/ws`, { mode: "no-cors", cache: "no-store" });
    return true;
  } catch {
    return false;
  }
}

/** ids の音符の強さかセントを v にする関数(変わる音符がなければ同じ版を返す。同じ値の確定で 1 段積まない) */
function setNotesField(ids: ReadonlySet<string>, field: "vel" | "cents", v: number): (p: Project) => Project {
  return (p) => {
    const changed = p.notes.filter((n) => ids.has(n.id) && n[field] !== v).map((n) => ({ ...n, [field]: v }));
    return changed.length ? upsertNotes(p, changed) : p;
  };
}

export class EditorStore {
  readonly history: History<EditorDoc>;
  selection: ReadonlySet<string> = new Set();
  /** 吸着の音符の長さと連符(覚えておく) */
  snapNote: number = loadSnapChoice().note;
  tuplet: Tuplet = loadSnapChoice().tuplet;
  snap: Snap = this.snapNote * TUPLET_FACTOR[this.tuplet];
  /** 吸着をオフにする前の刻み(E でオンに戻すとき使う) */
  lastSnap: Exclude<Snap, null> = this.snapNote * TUPLET_FACTOR[this.tuplet];
  /** クリックで置く音符の強さ(前に触った音符からは引き継がない) */
  readonly defaultVel = 80;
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
  tab: Tab = "roll";
  /** エンジンが読んだ仕込み表(preps.keys)。null = まだ来ていない */
  preps: PrepsKeysMsg | null = null;
  /** 試し弾きで鳴っている鍵 */
  readonly lit = new Set<number>();
  trialPlaying = false;
  private trialTimers: ReturnType<typeof setTimeout>[] = [];

  readonly client: EngineClient;
  private mockEngine: MockEngine | null = null;
  private version = 0;
  private listeners = new Set<() => void>();
  private logCount = 0;
  private tempoCache: { src: Project["tempo"]; map: TempoMap } | null = null;
  private meterCache: { src: Project["meter"]; map: MeterMap } | null = null;
  private lastGoodTempo = new TempoMap([{ beat: 0, bpm: 120 }]);
  private lastGoodMeter = new MeterMap([{ bar: 1, num: 4, den: 4 }]);

  /**
   * deps.connect: 本物のエンジンへのつなぎ口、deps.probe: エンジンの HTTP が答えるか(テストで差し替える)。
   * connect を省くと WebSocket、probe を省くと connect も省いたときだけ HTTP で見る
   */
  constructor(
    readonly connection: Connection,
    initial: Project = newProject(),
    deps: { connect?: () => EngineSocket; probe?: () => Promise<boolean> } = {},
  ) {
    const conn = connection;
    this.history = new History<EditorDoc>({ project: initial, slot: "A", otherSlot: null });
    this.savedRef = this.project;
    const mock = () => this.getMock().createSocket();
    const port = conn.port ?? "47110";
    const real = deps.connect ?? ((): EngineSocket => new WsSocket(engineUrl(port, conn.token)));
    this.client = new EngineClient({
      connect: conn.forceMock ? mock : real,
      mock: conn.forceMock,
      fallback: conn.forceMock ? undefined : mock,
      probe: deps.probe ?? (deps.connect ? undefined : () => engineAnswers(port)),
      rejectedText: conn.inLink ? REJECTED_IN_LINK : `${REJECTED_TEXT}(保存していない変更は、先に File → Save で保存しておいてください)`,
      getProject: () => this.project,
      onEvent: (e) => {
        switch (e.type) {
          case "conn":
            this.conn = e.state;
            this.connDetail = e.detail ?? "";
            // つなぎ直しのたびに同じ知らせを積まない
            if (e.detail && e.detail !== this.lastConnLog) this.addLog(this.client.rejected ? "error" : "info", e.detail);
            if (e.detail) this.lastConnLog = e.detail;
            if (e.state === "connected") this.lastConnLog = "";
            // 切れた・つなぎ直す(モックから本物に切り替えるときも)。モックの知らせ(つなぎ直しの断りなど)では止めない
            if (e.state === "disconnected" || e.state === "connecting") this.connectionLost();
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
          case "preps":
            this.preps = e.msg;
            if (e.msg.notices.length) this.addLog("info", `仕込み: ${e.msg.notices.join(" / ")}`);
            break;
          case "load":
            // A / B はそのまま(DAW のソングの版に置き換わっても、画面の中の B は残す。以前から同じ)
            this.resetTo({ ...this.history.present, project: e.project });
            this.markSaved(); // DAW のソングの版(DAW から見れば保存してある)
            this.pruneSelection();
            this.addLog("info", `エンジンからプロジェクトを読み込みました(rev ${e.rev})`);
            break;
          case "transport":
            this.clock.update(e.msg, performance.now() / 1000);
            // 止まっても開始位置(cursorBeat)は動かさない(Space で同じところから聴き直せる)
            break;
          case "host":
            // DAW(Link)の再生位置(§6.1)。受け取った時刻を覚えて、次が来るまでテンポで進める
            this.host = e.msg;
            this.hostAt = performance.now() / 1000;
            break;
          case "export": {
            const m = e.msg;
            if (m.type === "export.progress") this.exportState = { req: m.req, fraction: m.fraction };
            else if (m.type === "export.done") {
              this.exportState = { req: m.req, fraction: 1, path: m.path, take: m.take };
              this.addLog("info", m.take ? takeDoneText(m.take, m.path, !!this.connection.inLink, this.meter) : `wav を書き出しました: ${m.path}`);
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

  /** 最後にログに出した接続の知らせ */
  private lastConnLog = "";

  /**
   * 接続が切れた・つなぎ直している。再生の知らせ(transport・host)はもう来ないので、
   * 再生中の表示をやめ、DAW の位置を消し、書き出しの途中なら失敗にする(以前は再生中のまま残った)
   */
  private connectionLost(): void {
    this.clock.reset();
    this.host = null;
    const ex = this.exportState;
    if (ex && ex.req !== null && !ex.path && !ex.error) {
      this.exportState = { ...ex, error: "エンジンとの接続が切れました" };
      this.addLog("error", "書き出しの途中でエンジンとの接続が切れました");
    }
  }

  private getMock(): MockEngine {
    if (!this.mockEngine) this.mockEngine = new MockEngine();
    return this.mockEngine;
  }

  start(): void {
    this.client.start();
    // ループ: 終わりまで来たら頭から鳴らし直す(エンジンにループはないので、画面から送る)
    if (!this.loopTimer) this.loopTimer = setInterval(() => this.checkLoop(), 30);
  }

  dispose(): void {
    this.client.dispose();
    if (this.loopTimer) clearInterval(this.loopTimer);
    this.loopTimer = null;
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
    return this.history.present.project;
  }

  /** A / B: いまプロジェクトに入っているのはどちらか */
  get slot(): SlotName {
    return this.history.present.slot;
  }

  /** もう片方の設定(画面の中だけに持つ。保存しない) */
  get otherSlot(): InstrumentSlot | null {
    return this.history.present.otherSlot;
  }

  /** 最後に保存した・開いた・新しく作った・エンジン(DAW のソング)から読み込んだ時点のプロジェクト */
  private savedRef: Project;

  /** 保存していない変更があるか(履歴は版を丸ごと持つので、元に戻して保存した時点に戻れば false) */
  get dirty(): boolean {
    return this.project !== this.savedRef;
  }

  /** その版を「保存した」とする(保存・開く・新規・読み込みのあと)。
   * 保存はファイルに書き終わるのを待つので、書き始めたときの版を渡す(待つ間の編集まで保存したことにしない) */
  markSaved(p: Project = this.project): void {
    this.savedRef = p;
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

  private pitchCache: { tuning: unknown; grid: unknown; preps: unknown; ctx: PitchContext } | null = null;

  /** 譜面の高さの軸(音律のずれ・置ける高さ・仕込み)。音律・仕込みが変わったときだけ作り直す */
  get pitchCtx(): PitchContext {
    const p = this.project;
    const c = this.pitchCache;
    if (c && c.tuning === p.tuning && c.grid === p.pitch_grid && c.preps === this.preps) return c.ctx;
    const sigs = new Map<number, string>();
    for (const k of this.preps?.keys ?? []) sigs.set(k.key, JSON.stringify(k.items));
    const ctx = pitchContext(p, (key) => sigs.get(key) ?? "");
    this.pitchCache = { tuning: p.tuning, grid: p.pitch_grid, preps: this.preps, ctx };
    return ctx;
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

  /**
   * ドラッグの途中で元に戻す・やり直す・プロジェクトの置き換えが入ったら、ドラッグはそこで終え、離すまでの残りの変更は捨てる。
   * ドラッグはつかんだときの版から計算し直して apply し続けるので、捨てないと動かすたびに 1 段ずつ積まれ(古い履歴を押し出す)、
   * 戻した・読み込んだものも上書きしてしまう
   */
  private gestureCut = false;

  /** 変更を積む(操作の途中なら置き換えるだけ) */
  apply(next: Project): void {
    if (this.gestureCut) return;
    this.applyNow(next);
  }

  private applyNow(next: Project): void {
    if (next === this.project) return;
    this.setDoc({ ...this.history.present, project: next });
  }

  /** 履歴に積む(操作の途中なら置き換えるだけ)。プロジェクトか A / B が変わったとき */
  private setDoc(doc: EditorDoc): void {
    const before = this.project;
    this.history.set(doc);
    if (this.project !== before) {
      this.pruneSelection();
      this.client.projectChanged();
    }
    this.emit();
  }

  /**
   * 1 回きりの変更(ツールバー・下の帯の数値欄の確定)。f は今の版から次の版を作る(同じ値なら同じ版を返す)。
   * ふつうは押した瞬間(ドラッグが始まる前)に欄を出て確定する(App の leaveFieldBeforePress)ので、ドラッグはこれを含む版から
   * 計算する。それでもドラッグの途中に来たら(ホイールの途中に Enter など)、ドラッグの前に入れた 1 段として積む。
   * ドラッグがそのあと同じものを変えたら、ドラッグ(あとの操作)が勝つ(以前は確定をドラッグのたびに当て直していて、
   * 同じ音符の強さ・同じテンポをドラッグで変えられず、離すまで欄の値に張り付いた)
   */
  commit(f: (p: Project) => Project): void {
    if (!this.history.inGesture) {
      this.applyNow(f(this.project));
      return;
    }
    const before = this.project;
    this.history.setOutside((d) => {
      const p = f(d.project);
      return p === d.project ? d : { ...d, project: p };
    });
    if (this.project !== before) {
      this.pruneSelection();
      this.client.projectChanged();
    }
    this.emit();
  }

  beginGesture(): void {
    this.gestureCut = false;
    this.history.begin();
  }

  endGesture(): void {
    this.history.end();
    this.gestureCut = false;
    this.emit();
  }

  /** ドラッグの途中なら、そこまでを 1 段にして終え、離すまでの残りの変更は捨てる */
  private cutGesture(): void {
    if (!this.history.inGesture) return;
    this.history.end();
    this.gestureCut = true;
  }

  /** ボタンを離した(画面のどこでも)。ドラッグを終え損ねていても、捨てる状態を次の操作まで残さない */
  pointerReleased(): void {
    if (!this.history.inGesture) this.gestureCut = false;
  }

  undo(): void {
    this.cutGesture();
    if (this.history.undo()) this.afterJump();
    else this.emit();
  }

  redo(): void {
    this.cutGesture();
    if (this.history.redo()) this.afterJump();
    else this.emit();
  }

  private afterJump(): void {
    this.pruneSelection();
    this.client.projectChanged();
    this.emit();
  }

  /** 置き換えて履歴を消す(ドラッグの途中なら、ドラッグの残りは捨てる) */
  private resetTo(doc: EditorDoc): void {
    this.cutGesture();
    this.history.reset(doc);
  }

  /** ファイルを開いた: 置き換えて履歴を消す */
  replaceProject(p: Project, fileName?: string): void {
    // B は画面の中だけに持つ設定なので、別のプロジェクトにしたら捨てる
    this.resetTo({ project: p, slot: "A", otherSlot: null });
    this.markSaved();
    this.selection = new Set();
    if (fileName) this.fileName = fileName;
    this.cursorBeat = 0;
    this.client.projectChanged();
    this.emit();
  }

  // ------------------------------------------------------------ 新規・開く(DAW の窓の中では、このトラックの中身を置き換える)
  //
  // DAW の窓の中(?host=link)では、プロジェクトは DAW のソングのこのトラックのもので、保存も DAW のソングがする。
  // そこで新規・開くは、ファイルの切り替えではなく「このトラックの中身を置き換える」にする:
  // - プロジェクトの id はそのまま(Link・エンジンはトラックのプロジェクトを id で見ている。別の id にすると
  //   エンジンは DAW から来た版を守るためにしばらく捨て、共有バッファも作り直しになる)
  // - 元に戻せる 1 段にする(DAW のソングは保存するまで変わらないが、窓の中で取り返せるように)

  /** File → New */
  newDocument(): void {
    if (this.connection.inLink) {
      this.replaceInPlace(newProject(this.project.id));
      this.fileName = "project.json"; // 写し(Save Copy)の名前の候補に、前に開いた曲の名前を残さない
      this.addLog("info", "このトラックを新しくしました(Ctrl+Z で戻せます。DAW のソングを保存すると残ります)");
      this.emit();
      return;
    }
    this.replaceProject(newProject(), "project.json");
  }

  /** File → Open(読めたプロジェクト) */
  openDocument(p: Project, fileName: string): void {
    if (this.connection.inLink) {
      this.replaceInPlace({ ...p, id: this.project.id });
      this.fileName = fileName;
      this.addLog("info", `このトラックに読み込みました: ${fileName}(音符 ${p.notes.length} 個。Ctrl+Z で戻せます)`);
      this.emit();
      return;
    }
    this.replaceProject(p, fileName);
    this.addLog("info", `開きました: ${fileName}(音符 ${p.notes.length} 個)`);
  }

  /** 中身を置き換える(元に戻せる 1 段。A / B も A に戻す) */
  private replaceInPlace(p: Project): void {
    this.cutGesture();
    this.selection = new Set();
    this.cursorBeat = 0;
    this.setDoc({ project: p, slot: "A", otherSlot: null });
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

  /**
   * 選んだ音符の強さを v にする(下の帯の数値欄)。ids = 欄を出したときに選んでいた音符
   * (譜面を押した瞬間に入力欄の確定が来るので、そのとき選び直した音符ではなく、欄に出ていた音符に当てる)
   */
  setSelectedVelocity(v: number, ids: Iterable<string> = this.selection): void {
    const vel = clampVel(v);
    this.commit(setNotesField(new Set(ids), "vel", vel));
  }

  /** 選んだ音符の強さを d だけ変える */
  nudgeSelectedVelocity(d: number): void {
    const sel = this.selectedNotes();
    if (sel.length === 0) return;
    this.apply(upsertNotes(this.project, sel.map((n) => ({ ...n, vel: clampVel(n.vel + d) }))));
  }

  // ------------------------------------------------------------ 下のレーン(画面の中の設定。覚えておく)

  private laneState: LaneState = loadLanes();

  get lanes(): readonly LaneKind[] {
    return this.laneState.lanes;
  }
  get lanesOpen(): boolean {
    return this.laneState.open;
  }
  /** ピッチベンドのレーンの縦の範囲(±セント) */
  get bendRange(): number {
    return this.laneState.bendRange;
  }

  private setLanes(next: Partial<LaneState>): void {
    this.laneState = { ...this.laneState, ...next };
    try {
      localStorage.setItem(LANES_KEY, JSON.stringify(this.laneState));
    } catch {
      /* 覚えられなくても動く */
    }
    this.emit();
  }

  /** + : まだ出ていないレーンを 1 つ足す(閉じていれば開く) */
  addLane(): void {
    const free = LANE_KINDS.find((k) => !this.lanes.includes(k.kind));
    if (!free) return this.setLanes({ open: true });
    this.setLanes({ lanes: [...this.lanes, free.kind], open: true });
  }

  /** − : そのレーンを引っ込める */
  removeLane(i: number): void {
    this.setLanes({ lanes: this.lanes.filter((_, j) => j !== i) });
  }

  /** プルダウン: そのレーンに出すものを変える(ほかのレーンに出ていれば入れ替える) */
  setLaneKind(i: number, kind: LaneKind): void {
    const lanes = this.lanes.slice();
    const j = lanes.indexOf(kind);
    if (j >= 0) lanes[j] = lanes[i];
    lanes[i] = kind;
    this.setLanes({ lanes });
  }

  /** レーン全体を出す・しまう */
  toggleLanes(): void {
    this.setLanes({ open: !this.lanesOpen });
  }

  setBendRange(r: number): void {
    this.setLanes({ bendRange: r === 1200 ? 1200 : 200 });
  }

  /** そのレーンの高さ [px] */
  laneHeight(kind: LaneKind): number {
    return this.laneState.heights[kind] ?? LANE_H_DEFAULT;
  }

  setLaneHeight(kind: LaneKind, h: number): void {
    const v = Math.min(LANE_H_MAX, Math.max(LANE_H_MIN, Math.round(h)));
    if (v === this.laneHeight(kind)) return;
    this.setLanes({ heights: { ...this.laneState.heights, [kind]: v } });
  }

  /** 下の帯の読み出し(ピアノロールでマウスの下にあるもの) */
  readout = "";
  private readoutVersion = 0;
  private readoutListeners = new Set<() => void>();

  /**
   * 読み出しはマウスを動かすたびに変わるので、画面全体(emit)には知らせず、読み出しの欄にだけ知らせる。
   * 以前は emit していて、動かすたびにアプリ全体を描き直し、Canvas も全部描き直していた
   * (音符 3000 個で 1 回 約 2 ms + 次のコマで譜面を全部描き直し。測った値は 2026-12-05)
   */
  setReadout(text: string): void {
    if (text === this.readout) return;
    this.readout = text;
    this.readoutVersion++;
    for (const fn of this.readoutListeners) fn();
  }

  subscribeReadout = (fn: () => void): (() => void) => {
    this.readoutListeners.add(fn);
    return () => this.readoutListeners.delete(fn);
  };

  getReadoutVersion = (): number => this.readoutVersion;

  /** 選んだ音符のセントを数で決める(数値の欄)。−100〜+100。ids は setSelectedVelocity と同じ */
  setSelectedCents(c: number, ids: Iterable<string> = this.selection): void {
    const set = new Set(ids);
    const first = this.project.notes.find((n) => set.has(n.id));
    if (!first) return;
    const cents = Math.max(-100, Math.min(100, Math.round(c * 1000) / 1000));
    this.commit(setNotesField(set, "cents", cents));
    this.audition({ ...first, cents, len: Math.min(first.len, 0.5) });
  }

  setSnap(s: Snap): void {
    this.snap = s;
    if (s !== null) this.lastSnap = s;
    this.emit();
  }

  /** 吸着のオン・オフ(E)。オンに戻すときは最後に使った刻み */
  /** 音符の長さを選ぶ(吸着はオンになる) */
  setSnapNote(note: number): void {
    this.snapNote = note;
    this.applySnapChoice();
  }

  /** 連符を選ぶ(1 = ストレート。吸着はオンになる) */
  setTuplet(t: Tuplet): void {
    this.tuplet = t;
    this.applySnapChoice();
  }

  private applySnapChoice(): void {
    try {
      localStorage.setItem(SNAP_KEY, JSON.stringify({ note: this.snapNote, tuplet: this.tuplet }));
    } catch {
      /* 覚えられなくても動く */
    }
    this.setSnap(this.snapNote * TUPLET_FACTOR[this.tuplet]);
  }

  toggleSnap(): void {
    this.setSnap(this.snap === null ? this.lastSnap : null);
  }

  /** 鳴る鍵か(tuning.keys にあるか) */
  keyInfo(key: number): KeyInfo | undefined {
    return this.keys.find((k) => k.key === key);
  }

  // ------------------------------------------------------------ 音

  // ------------------------------------------------------------ プリペアド(PREP のタブ。§8.12)

  /** 選んでいる物体(PrepItem.id) */
  prepSel: string | null = null;
  /** 何もないところを押したときに置く物体のプリセット */
  brush = "rubber";
  private prepCache: { toml: string | null; doc: PrepDoc } | null = null;

  /** いまの仕込み表(project.preparations.toml を読んだもの)。書き換えるまで同じもの(id も同じ)を返す */
  get prepDoc(): PrepDoc {
    const toml = this.project.preparations?.toml ?? null;
    if (this.prepCache?.toml !== toml) this.prepCache = { toml, doc: toml ? parsePrepDoc(toml) : emptyDoc() };
    return this.prepCache.doc;
  }

  /**
   * 仕込み表を書き換える(TOML に書き戻して project.preparations に。元に戻せる)。
   * いまの表が読めないとき(prepDoc.error)は書き換えない: 画面が読めたところだけ(読めなければ空の表)を書き戻すと、
   * 元のテキストが消えてしまう。直した表を読み込むか、None にしてから置いてもらう
   */
  applyPrepDoc(doc: PrepDoc, file?: string): void {
    const cur = this.prepDoc;
    if (cur.error) {
      const text = `仕込み表が読めないので編集できません(元の表を残します): ${cur.error}。直した表を読み込むか、None にしてから置いてください`;
      // ドラッグでは動かすたびに来るので、続けて同じ知らせは積まない
      if (this.log[this.log.length - 1]?.text !== text) this.addLog("error", text);
      this.emit();
      return;
    }
    this.writePrepDoc(doc, file);
  }

  /**
   * 仕込み表を読み込む(PREP の表の一覧・Load・None)。null = 仕込みなし。
   * 読めれば 1 鍵 1 行の形に整えて入れ、読めなければ元のテキストのまま入れる(エンジンが読めないところを知らせ、画面は編集を止める)
   */
  loadPrepToml(toml: string | null, file?: string): void {
    const p = this.project;
    if (toml === null) {
      this.prepSel = null;
      if (p.preparations) this.apply({ ...p, preparations: null });
      else this.emit();
      return;
    }
    // 別の表に置き換えるので、前の表の項目・ファイル名は引き継がない(引き継ぐのは編集のときだけ)
    const doc = parsePrepDoc(toml);
    if (!doc.error) {
      this.writePrepDoc(doc, file, true);
      return;
    }
    this.addLog("error", `仕込み表が読めません${file ? `(${file})` : ""}: ${doc.error}`);
    this.apply({ ...p, preparations: { toml, file: file ?? "preparation.toml" } });
  }

  /** 表を TOML に書き戻す。fresh = 読み込み(前の表の項目・ファイル名を引き継がない)。そうでなければ編集 */
  private writePrepDoc(doc: PrepDoc, file?: string, fresh = false): void {
    const p = this.project;
    const empty = doc.items.length === 0 && !doc.name;
    const toml = serializePrepDoc(doc);
    const fileName = file ?? (fresh ? undefined : p.preparations?.file) ?? "preparation.toml";
    const cur = p.preparations?.toml ?? null;
    this.prepCache = { toml: empty ? null : toml, doc };
    // 中身が同じなら積まない(ドラッグで動かなかったときなど)
    if ((empty ? null : toml) === cur && fileName === (p.preparations?.file ?? "preparation.toml")) {
      this.emit();
      return;
    }
    const keep = fresh ? {} : (p.preparations ?? {});
    this.apply({ ...p, preparations: empty ? null : { ...keep, toml, file: fileName } });
  }

  /** PREP のタブで真ん中に出す鍵(PrepPanel が見て、出したら null に戻す) */
  prepFocusKey: number | null = null;
  /** その高さ(名目)を真ん中に出す(弦が鍵の間にあるとき) */
  prepFocusPitch: number | null = null;

  /** その鍵の仕込みを PREP のタブで開く(ピアノロールの鍵盤を Ctrl + クリック)。仕込みがあれば最初の物体を選ぶ */
  openPrepFor(key: number, cents = 0): void {
    const pc = this.pitchCtx;
    const target = rowStringOf(key, cents, pc);
    const it = this.prepDoc.items.find((x) => Math.abs(rowStringOf(x.key, x.cents, pc).pitch - target.pitch) < 1e-6);
    this.prepSel = it ? it.id : null;
    this.prepFocusKey = key;
    this.prepFocusPitch = target.pitch;
    this.tab = "prep";
    this.emit();
  }

  /** ピアノロールの鍵盤の右に開いている弦(Ctrl + 鍵盤のクリック)。null = 閉じている */
  peekKey: number | null = null;
  /** 開いている弦の鍵からのずれ(格子の音律で鍵の間の弦。§8.13) */
  peekCents = 0;

  /** その弦(鍵 + cents)を鍵盤の右に開いて、仕込んだ音を鳴らす */
  openPeek(key: number, cents = 0): void {
    this.peekKey = key;
    this.peekCents = cents;
    const pc = this.pitchCtx;
    const target = rowStringOf(key, cents, pc).pitch;
    const it = this.prepDoc.items.find((x) => Math.abs(rowStringOf(x.key, x.cents, pc).pitch - target) < 1e-6);
    this.prepSel = it ? it.id : null;
    this.auditionFinal(key, cents);
    this.emit();
  }

  closePeek(): void {
    if (this.peekKey === null) return;
    this.peekKey = null;
    this.emit();
  }

  setPrepSel(id: string | null): void {
    this.prepSel = id;
    this.emit();
  }

  setBrush(name: string): void {
    this.brush = name;
    this.emit();
  }

  /** 仕込んだ音の試聴(エンジンがその鍵の本物の弦を計算して鳴らす。モックは下書きの音) */
  auditionFinal(key: number, cents = 0, vel = 90, lenS = 1.5): void {
    this.unlockAudio();
    this.client.audition(key, Math.round(cents * 1000) / 1000, vel, lenS, true);
  }

  audition(n: Pick<Note, "key" | "cents" | "vel" | "len" | "beat">): void {
    this.unlockAudio();
    const t = this.tempo;
    const lenS = Math.min(2, Math.max(0.15, t.beatToSec(n.beat + n.len) - t.beatToSec(n.beat)));
    this.client.audition(n.key, n.cents, n.vel, Math.round(lenS * 1000) / 1000);
  }

  /** DAW の状態を受け取った時刻(秒) */
  hostAt = 0;
  /** DAW(Link)が再生中か。止まった知らせが来なくても 1 秒来なければ止まったとみなす */
  get hostPlaying(): boolean {
    return !!this.host?.playing && performance.now() / 1000 - this.hostAt < 1;
  }

  get playing(): boolean {
    return this.clock.playing || this.hostPlaying;
  }

  /** いま表示する再生位置(DAW が再生中なら DAW の位置) */
  playheadBeat(): number {
    if (this.hostPlaying && this.host) {
      const dt = performance.now() / 1000 - this.hostAt;
      return this.host.ppq + (dt * (this.host.bpm || this.tempo.bpmAt(this.host.ppq))) / 60;
    }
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
    // DAW が再生している間は、再生・停止は DAW でする(エンジンは host_playing を返す)
    if (this.hostPlaying) {
      this.addLog("info", "DAW で再生中(再生・停止は DAW で)");
      this.emit();
      return;
    }
    if (this.playing) this.stop();
    else this.play();
  }

  /** 再生位置を決める(再生中ならそこから鳴らし直す) */
  seek(beat: number): void {
    this.cursorBeat = Math.max(0, beat);
    if (this.playing) this.play(this.cursorBeat);
    this.emit();
  }

  // ------------------------------------------------------------ ループ(画面の中だけ。プロジェクトには入れない)

  loop = { a: 0, b: 16, on: false };
  private loopTimer: ReturnType<typeof setInterval> | null = null;
  private loopJumpAt = 0;

  setLoop(a: number, b: number, on: boolean): void {
    this.loop = { a: Math.max(0, a), b: Math.max(0, b), on: on && b > a };
    this.emit();
  }

  /** / : ループの入り切り */
  toggleLoop(): void {
    this.setLoop(this.loop.a, this.loop.b, !this.loop.on);
  }

  /** R: ループの頭へ(ループの範囲がなければ曲の頭へ)。再生中ならそこから鳴らし直す */
  toLoopStart(): void {
    this.seek(this.loop.b > this.loop.a ? this.loop.a : 0);
  }

  private checkLoop(): void {
    const lp = this.loop;
    if (!this.playing || !lp.on || lp.b <= lp.a) return;
    const now = performance.now();
    if (now - this.loopJumpAt < 200) return;
    if (this.playheadBeat() >= lp.b) {
      this.loopJumpAt = now;
      this.play(lp.a);
    }
  }

  // ------------------------------------------------------------ 編集のキー操作(試作 docs/mockups/roll.html と同じ。Studio One に合わせた)

  /** コピーした音符。先頭からの拍と高さで持ち、置くときに鍵を選び直す */
  private clip: { span: number; notes: { db: number; len: number; key: number; cents: number; pitch: number; vel: number; extra: Note }[] } | null = null;

  private selectedClip(): { b0: number; span: number; notes: { db: number; len: number; key: number; cents: number; pitch: number; vel: number; extra: Note }[] } | null {
    const ns = this.selectedNotes().sort((a, b) => a.beat - b.beat);
    if (!ns.length) return null;
    const ctx = this.pitchCtx;
    const b0 = ns[0].beat;
    const end = Math.max(...ns.map((n) => n.beat + n.len));
    return {
      b0, span: end - b0,
      notes: ns.map((n) => ({ db: n.beat - b0, len: n.len, key: n.key, cents: n.cents, pitch: notePitch(n, ctx), vel: n.vel, extra: n })),
    };
  }

  /** at の拍に置く。同じ鍵が空いていればそのまま、ふさがっていれば高さを保って別の鍵へ。置いたものを選ぶ */
  private placeClip(clip: NonNullable<EditorStore["clip"]>, at: number): void {
    const ctx = this.pitchCtx;
    const notes: Note[] = this.project.notes.slice();
    const added: Note[] = [];
    const taken = new Set<string>();
    for (const q of clip.notes) {
      const beat = Math.max(0, at + q.db);
      const busy = notes.some((n) => n.key === q.key && n.beat < beat + q.len - 1e-9 && beat < n.beat + n.len - 1e-9);
      const pos = busy ? placePitch(q.pitch, { beat, len: q.len }, notes, ctx) : { key: q.key, cents: q.cents };
      const id = nextNoteId(notes, taken);
      taken.add(id);
      // 音符の知らない項目は残す(§2.5)
      const n: Note = { ...q.extra, id, beat, len: q.len, key: pos.key, cents: pos.cents, vel: q.vel };
      notes.push(n);
      added.push(n);
    }
    this.apply(upsertNotes(this.project, added));
    this.setSelection(added.map((n) => n.id));
  }

  /** D: 選んだ範囲のすぐ後ろに複製(範囲の長さを吸着の刻みで切り上げた分ずらす)。複製したほうを選ぶ */
  duplicateSelected(): void {
    const cl = this.selectedClip();
    if (!cl) return;
    const step = this.snap ?? 1 / 16;
    this.placeClip(cl, cl.b0 + Math.max(step, Math.ceil(cl.span / step - 1e-9) * step));
  }

  /** Ctrl+C / Ctrl+X */
  copySelected(cut: boolean): void {
    const cl = this.selectedClip();
    if (!cl) return;
    this.clip = { span: cl.span, notes: cl.notes };
    if (cut) this.deleteSelected();
  }

  /** Ctrl+V: 再生位置(止まっていれば開始位置)に貼る */
  paste(): void {
    if (this.clip) this.placeClip(this.clip, this.playheadBeat());
  }

  /**
   * Z・X / ↑↓: 選んだ音符の高さを動かす。steps = 置ける高さの段の数、octave = オクターブ、fine = 1 ¢ ずつ(Shift+↑↓)。
   * 鍵 + cents は動かした高さから選び直す
   */
  transposeSelected(steps: number, octave = 0, fine = false): void {
    const sel = this.selectedNotes();
    if (!sel.length) return;
    const ctx = this.pitchCtx;
    const ids = new Set(sel.map((n) => n.id));
    const others: Note[] = this.project.notes.filter((n) => !ids.has(n.id));
    const moved = sel.map((n) => {
      const p = notePitch(n, ctx);
      const np = octave ? snapPitch(p + 12 * octave, ctx) : fine ? Math.round((p + steps / 100) * 100) / 100 : stepPitch(p, steps, ctx);
      const clamped = Math.min(108.5, Math.max(20.5, np));
      const pos = placePitch(clamped, { beat: n.beat, len: n.len }, others, ctx);
      const m = { ...n, key: pos.key, cents: pos.cents };
      others.push(m);
      return m;
    });
    this.apply(upsertNotes(this.project, moved));
    this.audition({ ...moved[0], len: Math.min(moved[0].len, 0.5) });
  }

  // ------------------------------------------------------------ 楽器のタブ

  setTab(t: Tab): void {
    if (this.tab === t) return;
    this.tab = t;
    this.emit();
  }

  /** A / B を切り替える(今の設定をしまい、もう片方をプロジェクトに入れる。どちらを出しているかも含めて 1 段で元に戻せる) */
  switchSlot(s: SlotName): void {
    if (s === this.slot) return;
    const mine = slotOf(this.project);
    const other = this.otherSlot ?? mine; // 初めて B にしたときは今の設定と同じところから
    this.setDoc({ project: applySlot(this.project, other), slot: s, otherSlot: mine });
  }

  /** 今の設定をもう片方に写す(元に戻せる。プロジェクトは変えないので、保存していない変更にはしない) */
  copySlot(): void {
    const mine = slotOf(this.project);
    const o = this.otherSlot;
    this.addLog("info", `設定 ${this.slot} を ${this.slot === "A" ? "B" : "A"} に写しました`);
    if (o && o.instrument === mine.instrument && o.preparations === mine.preparations) {
      this.emit(); // もう同じ
      return;
    }
    this.setDoc({ ...this.history.present, otherSlot: mine });
  }

  /** 試し弾き(決まったフレーズを audition で時刻どおりに鳴らす)。鳴っていれば止める */
  toggleTrial(): void {
    if (this.trialPlaying) {
      this.stopTrial();
      return;
    }
    this.unlockAudio();
    this.trialPlaying = true;
    const t0 = 80;
    let end = 0;
    for (const [t, ks, vel, dur] of PHRASE) {
      end = Math.max(end, t + dur);
      this.trialTimers.push(
        setTimeout(() => {
          for (const k of ks) {
            this.client.audition(k, 0, vel, dur);
            this.lit.add(k);
          }
          this.emit();
        }, t0 + t * 1000),
        setTimeout(() => {
          for (const k of ks) this.lit.delete(k);
          this.emit();
        }, t0 + (t + dur) * 1000),
      );
    }
    this.trialTimers.push(setTimeout(() => this.stopTrial(false), t0 + end * 1000 + 50));
    this.emit();
  }

  stopTrial(silence = true): void {
    this.trialTimers.forEach(clearTimeout);
    this.trialTimers = [];
    if (silence) this.client.auditionStop();
    this.trialPlaying = false;
    this.lit.clear();
    this.emit();
  }

  /** TAKE(DAW のトラックへ書き出す。§6.2)。ループがオンならその範囲、オフなら頭から曲の終わり + 余韻まで(エンジンが決める) */
  exportTake(): void {
    const lp = this.loop;
    const req = lp.on ? this.client.exportTake(lp.a, lp.b) : this.client.exportTake(0);
    if (req === null) {
      this.addLog("error", "TAKE の書き出しにはエンジンが必要です(つながっていません)");
      this.exportState = { req: null, fraction: 0, error: "エンジンが必要" };
    } else {
      this.exportState = { req, fraction: 0 };
      this.addLog("info", lp.on ? "TAKE の書き出しを頼みました(ループの範囲)" : "TAKE の書き出しを頼みました");
    }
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
