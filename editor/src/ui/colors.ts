import type { CoverageState, NoteState } from "../engine/messages";

/**
 * 配色: モノクロ + 赤1色(docs/app_design.md §8.7 の見た目。試作 docs/mockups/ と同じ)。
 * 紙 = 白に近い灰、夜 = 黒。CSS の変数(styles.css)と同じ値を Canvas でも使う。
 */
export type Theme = "paper" | "night";

interface Palette {
  bg: string;
  case: string;
  ink: string;
  line: string;
  hair: string;
  faint: string;
  shade: string;
  /** ピアノロールの黒鍵の行(白鍵の行 = case とはっきり分ける) */
  blackRow: string;
  red: string;
  text: string;
  dim: string;
}

const PALETTES: Record<Theme, Palette> = {
  paper: {
    bg: "#efefed",
    case: "#fafaf9",
    ink: "#111111",
    line: "#8a8a88",
    hair: "#c4c4c1",
    faint: "#e0e0dd",
    shade: "#f1f1ef",
    blackRow: "#e1e1de",
    red: "#d71921",
    text: "#161616",
    dim: "#8a8a87",
  },
  night: {
    bg: "#050505",
    case: "#0e0e0e",
    ink: "#ececea",
    line: "#6e6e6c",
    hair: "#353535",
    faint: "#202020",
    shade: "#151515",
    blackRow: "#1d1d1d",
    red: "#e5232b",
    text: "#e8e8e6",
    dim: "#7c7c7a",
  },
};

/** Canvas の文字(日本語と小さい字 = DotGothic16) */
export const PIX_FONT = "'DotGothic16', 'Yu Gothic UI', monospace";

export const NOTE_LABELS: Record<NoteState | "unknown", string> = {
  silent: "Silent",
  waiting: "Queued",
  draft: "Draft",
  rendering: "Rendering",
  strings_done: "Done",
  unknown: "—",
};

export const COVERAGE_LABELS: Record<CoverageState, string> = {
  empty: "Empty",
  draft: "Draft",
  stale: "Stale",
  final: "Final",
};

/** 音符の描き方 = status の状態(§4.3)。色を増やさず、塗り・枠・点線で分ける */
export interface NoteStyle {
  fill: string | null; // null = 中を塗らない
  stroke: string | null;
  dash: boolean;
  /** 塗りの上の文字と強さの棒の色 */
  onFill: string;
}

export interface CoverageStyle {
  fill: string;
  dotted: boolean; // 点線(前の版の本番)
}

function rgba(hex: string, a: number): string {
  const h = hex.replace("#", "");
  const v = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  return `rgba(${v[0]},${v[1]},${v[2]},${a})`;
}

function build(p: Palette) {
  const ui = {
    bg: p.bg,
    case: p.case,
    gridBg: p.case,
    gridBgBlack: p.blackRow,
    rowLine: p.faint,
    octaveLine: p.hair,
    barLine: p.line,
    beatLine: p.hair,
    subLine: p.faint,
    ruler: p.bg,
    text: p.text,
    textDim: p.dim,
    whiteKey: p.case,
    blackKey: p.ink,
    whiteKeyText: p.text,
    blackKeyText: p.case,
    playhead: p.red,
    cursor: p.ink,
    cursorLine: rgba(p.ink, 0.35),
    select: rgba(p.red, 0.07),
    selectLine: p.red,
    selected: p.red,
    cents: p.red,
    pedal: p.ink,
    pedalFill: rgba(p.ink, 0.1),
    pedalMid: p.hair,
    pedalBg: p.bg,
    red: p.red,
  };
  const notes: Record<NoteState | "unknown", NoteStyle> = {
    strings_done: { fill: p.ink, stroke: null, dash: false, onFill: p.case },
    rendering: { fill: p.red, stroke: null, dash: false, onFill: "#ffffff" },
    draft: { fill: p.line, stroke: null, dash: false, onFill: p.case },
    waiting: { fill: null, stroke: p.line, dash: false, onFill: p.text },
    silent: { fill: null, stroke: p.red, dash: true, onFill: p.red },
    unknown: { fill: null, stroke: p.dim, dash: true, onFill: p.text },
  };
  const coverage: Record<CoverageState, CoverageStyle> = {
    empty: { fill: p.faint, dotted: false },
    draft: { fill: p.line, dotted: false },
    stale: { fill: p.ink, dotted: true },
    final: { fill: p.ink, dotted: false },
  };
  return { ui, notes, coverage };
}

type Built = ReturnType<typeof build>;

/** 今の配色。applyTheme で中身を入れ替える(Canvas は毎回ここから読む) */
export const UI: Built["ui"] = { ...build(PALETTES.paper).ui };
export const NOTE_STYLES: Built["notes"] = { ...build(PALETTES.paper).notes };
export const COVERAGE_STYLES: Built["coverage"] = { ...build(PALETTES.paper).coverage };

const THEME_KEY = "physpiano.theme";
let current: Theme = "paper";

export function currentTheme(): Theme {
  return current;
}

/** 配色を切り替える(CSS は <html data-theme>、Canvas は UI などの中身)。選んだ配色は覚えておく */
export function applyTheme(t: Theme): void {
  current = t;
  const b = build(PALETTES[t]);
  Object.assign(UI, b.ui);
  Object.assign(NOTE_STYLES, b.notes);
  Object.assign(COVERAGE_STYLES, b.coverage);
  if (typeof document !== "undefined") document.documentElement.dataset.theme = t;
  try {
    localStorage.setItem(THEME_KEY, t);
  } catch {
    /* 保存できなくても動く */
  }
}

/** 前に選んだ配色(なければ紙) */
export function savedTheme(): Theme {
  try {
    return localStorage.getItem(THEME_KEY) === "night" ? "night" : "paper";
  } catch {
    return "paper";
  }
}
