// 画面 ⇄ エンジンのメッセージ(docs/app_design.md §4、例は docs/schema/examples/messages.json)。

import type { Project } from "../model/types";

export const PROTOCOL = 1;

// ---------------------------------------------------------------- 画面 → エンジン

export interface HelloMsg {
  type: "hello";
  client: "editor" | "link";
  protocol: number;
  project_id: string | null;
}
export interface ProjectSetMsg {
  type: "project.set";
  rev: number;
  project: Project;
}
export interface ViewMsg {
  type: "view";
  start_beat: number;
  end_beat: number;
}
export interface TransportPlayMsg {
  type: "transport.play";
  beat: number;
}
export interface TransportStopMsg {
  type: "transport.stop";
}
export interface AuditionMsg {
  type: "audition";
  key: number;
  cents: number;
  vel: number;
  len_s: number;
  /** true なら下書きではなく、その鍵の本物の弦(仕込み込み)をその場で計算して鳴らす(PREP の画面) */
  final?: boolean;
}
export interface AuditionStopMsg {
  type: "audition.stop";
}
export interface ExportMsg {
  type: "export";
  req: string;
  start_beat: number;
  /** take のときは省ける(曲の終わり + 余韻まで。§6.2) */
  end_beat?: number;
  /** "take": DAW のトラックに置く用(BWF の位置つき。Link の窓の上からドラッグで渡す。§6.2)。省くとふつうの wav */
  kind?: "take";
}

export type EditorToEngine =
  | HelloMsg
  | ProjectSetMsg
  | ViewMsg
  | TransportPlayMsg
  | TransportStopMsg
  | AuditionMsg
  | AuditionStopMsg
  | ExportMsg;

// ---------------------------------------------------------------- エンジン → 画面

export interface HelloOkMsg {
  type: "hello.ok";
  engine_version: string;
  protocol: number;
  project_id: string | null;
  sample_rate: number;
}
export interface ProjectLoadMsg {
  type: "project.load";
  rev: number;
  project: Project;
}
export interface KeyInfo {
  key: number;
  f0: number;
  cents_from_12tet: number;
}
export interface TuningKeysMsg {
  type: "tuning.keys";
  rev: number;
  keys: KeyInfo[];
}

/** §4.3 音符の状態 */
export type NoteState = "silent" | "waiting" | "draft" | "rendering" | "strings_done";
export const NOTE_STATES: NoteState[] = ["silent", "waiting", "draft", "rendering", "strings_done"];

/** §4.3 時間の帯の状態 */
export type CoverageState = "empty" | "draft" | "stale" | "final";
export type CoverageSpan = [number, number, CoverageState];

export interface StatusMsg {
  type: "status";
  rev: number;
  full: boolean;
  notes: Record<string, NoteState>;
  coverage: CoverageSpan[];
  pending: number;
  eta_s: number | null;
}
export interface TransportMsg {
  type: "transport";
  beat: number;
  playing: boolean;
  engine_time: number;
  latency_s: number;
}
export interface HostMsg {
  type: "host";
  bpm: number;
  ppq: number;
  playing: boolean;
  sample_rate: number;
}
export interface BufferMsg {
  type: "buffer";
  path: string;
  generation: number;
  sample_rate: number;
  frames: number;
}
export interface ExportProgressMsg {
  type: "export.progress";
  req: string;
  fraction: number;
}
/** 最後の TAKE(§6.2)。エンジンが持ち、kind: "take" の export.done と Link の /link/status に付く */
export interface TakeInfo {
  state: "idle" | "rendering" | "done" | "error";
  fraction?: number;
  path?: string | null;
  /** 書いた音のプロジェクトの版 */
  rev?: number | null;
  start_beat?: number | null;
  start_s?: number | null;
  frames?: number | null;
  sample_rate?: number | null;
  error?: string | null;
}

export interface ExportDoneMsg {
  type: "export.done";
  req: string;
  path: string;
  take?: TakeInfo;
}
export interface ExportErrorMsg {
  type: "export.error";
  req: string;
  code: ErrorCode;
  message: string;
}

/** §4.4 */
export type ErrorCode =
  | "bad_request"
  | "invalid_project"
  | "unsupported_format"
  | "tuning_error"
  | "prep_error"
  | "render_error"
  | "auth"
  | "replaced"
  | "host_playing"
  | "internal";

export interface ErrorMsg {
  type: "error";
  code: ErrorCode;
  message: string;
  rev?: number;
  req?: string;
  path?: string;
}

/** 仕込み表を読んだ結果(鍵ごとの物体)。kind: rubber / weight / bolt */
export interface PrepItem {
  object: string;
  kind: string;
  /** 弦の上の位置 x/L(0 = 鍵盤側、1 = 駒) */
  pos: number;
  K?: number;
  R?: number;
  mass?: number;
  gap?: number;
  Kc?: number;
  Rc?: number;
  alpha?: number;
  /** どの弦に挟むか("all" か 1 から数えた番号) */
  strings?: "all" | number[];
}
export interface PrepsKeysMsg {
  type: "preps.keys";
  rev: number;
  name: string | null;
  description: string;
  notices: string[];
  /** 弦ごとの行(弦 = key + cents/100。12 音の音律では cents は 0 か省略。§8.13) */
  keys: { key: number; cents?: number; items: PrepItem[] }[];
}

export type EngineToEditor =
  | HelloOkMsg
  | PrepsKeysMsg
  | ProjectLoadMsg
  | TuningKeysMsg
  | StatusMsg
  | TransportMsg
  | HostMsg
  | BufferMsg
  | ExportProgressMsg
  | ExportDoneMsg
  | ExportErrorMsg
  | ErrorMsg;

/** WebSocket とモックで共通の「つなぎ口」 */
export interface EngineSocket {
  send(msg: EditorToEngine): void;
  close(): void;
  onopen: (() => void) | null;
  onmessage: ((msg: EngineToEditor) => void) | null;
  onclose: (() => void) | null;
}
