import type { CoverageState, NoteState } from "../engine/messages";

/** 音符の色 = status の状態(§4.3) */
export const NOTE_COLORS: Record<NoteState | "unknown", string> = {
  silent: "#8b3a48",
  waiting: "#6b7280",
  draft: "#d6a632",
  rendering: "#4b8fe8",
  strings_done: "#3db37c",
  unknown: "#9aa3b2",
};

export const NOTE_LABELS: Record<NoteState | "unknown", string> = {
  silent: "鳴らせない",
  waiting: "順番待ち(まだ鳴らない)",
  draft: "下書きで鳴る",
  rendering: "弦を計算中",
  strings_done: "弦の計算済み",
  unknown: "未報告",
};

export const COVERAGE_COLORS: Record<CoverageState, string> = {
  empty: "#252a35",
  draft: "#b88a22",
  stale: "#7d64c4",
  final: "#2f9e6a",
};

export const COVERAGE_LABELS: Record<CoverageState, string> = {
  empty: "無音",
  draft: "下書き",
  stale: "前の版の本番",
  final: "本番",
};

export const UI = {
  bg: "#15181e",
  gridBg: "#1b1f27",
  gridBgBlack: "#171a21",
  rowLine: "#232834",
  octaveLine: "#323a4a",
  barLine: "#4a5468",
  beatLine: "#2e3544",
  subLine: "#232a36",
  ruler: "#1f242e",
  text: "#c9d1de",
  textDim: "#7d8799",
  whiteKey: "#d8dde6",
  blackKey: "#2b303b",
  playhead: "#ff6b5a",
  cursor: "#f0c050",
  select: "rgba(120, 170, 255, 0.18)",
  selectLine: "rgba(140, 185, 255, 0.9)",
  pedal: "#5b8def",
  pedalBg: "#181c24",
};
