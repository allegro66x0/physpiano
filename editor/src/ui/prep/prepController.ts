// PREP のタブの真ん中: 弦を拡大した図(Canvas)。docs/app_design.md §8.12・§8.13。
//   縦 = 名目の高さ(ピアノロールと同じ。高い音が上)。背景は普通の鍵盤の白黒の帯、その上に「弦」の行を実際の高さに並べる。
//   弦 = 12 音の音律では鍵、pitch_grid(24・19 平均律など)があれば格子の高さ 1 つ(24 平均律なら鍵の間に +50 の行)。
//   横 = 弦の上の位置 x/L(左 0 = 鍵盤側、右 1 = 駒)。1 本の弦の行に複弦を 1〜3 本の線で描き、物体を弦の上に描く。
//   何もないところを押す = いまの物体(brush)を全部の弦に置く(Shift なら押した弦だけ)。そのままドラッグで位置。
//   物体をドラッグ = 位置(左右)と弦(上下。Shift で固定)を動かす。右クリック・Delete・Q = 消す。左の鍵盤を押す = 仕込んだ音を試聴。
//   ホイール = 上下に送る、Ctrl + ホイール = 縦の拡大。

import { keyPitch, noteStringOf, rowStringOf, stringAt, type PitchContext } from "../../model/pitchGrid";
import { keyLabel, newItemId, resolveItem, stringCount, type PrepDoc, type PrepItem } from "../../model/prepDoc";
import { KEY_MAX, KEY_MIN } from "../../model/types";
import type { EditorStore } from "../../store";
import { PIX_FONT, UI } from "../colors";

const KEY_W = 64;
const RULER_H = 26;
const PAD_R = 18;
/** ハンマーが打つ位置(弦の長さの 1/8.6。楽器の画面と同じ) */
const STRIKE = 1 / 8.6;
/** ハーモニクスの節(目盛りに印) */
const NODES: [number, string][] = [
  [1 / 2, "1/2"],
  [1 / 3, "1/3"],
  [2 / 3, "2/3"],
  [1 / 4, "1/4"],
  [3 / 4, "3/4"],
  [1 / 5, "1/5"],
  [1 / 6, "1/6"],
  [1 / 7, "1/7"],
];

/** 弦 1 本(鍵 + cents。pitch = 名目の高さ) */
interface Str {
  key: number;
  cents: number;
  pitch: number;
}

type Drag = { kind: "move"; id: string; dx: number; y0: number; str0: Str; moved: boolean } | null;

const strId = (s: { pitch: number }) => Math.round(s.pitch * 1000);

export class PrepController {
  private ctx: CanvasRenderingContext2D;
  private w = 0;
  private h = 0;
  private dpr = 1;
  /** 1 半音の高さ [px] */
  rowH = 22;
  scrollY = 0;
  private yInit = false;
  private drag: Drag = null;
  private dirty = true;
  private raf = 0;
  private unsub: () => void;
  private ro: ResizeObserver;
  /** 試聴で光らせる弦 */
  private lit = new Map<number, number>();
  private strCache: { ctx: PitchContext; list: Str[] } | null = null;

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly store: EditorStore,
  ) {
    this.ctx = canvas.getContext("2d")!;
    this.unsub = store.subscribe(() => (this.dirty = true));
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(canvas.parentElement ?? canvas);
    this.resize();
    canvas.addEventListener("pointerdown", this.onDown);
    canvas.addEventListener("pointermove", this.onMove);
    canvas.addEventListener("pointerup", this.onUp);
    canvas.addEventListener("pointercancel", this.onUp);
    canvas.addEventListener("wheel", this.onWheel, { passive: false });
    canvas.addEventListener("contextmenu", (e) => e.preventDefault());
    const loop = () => {
      this.raf = requestAnimationFrame(loop);
      if (this.dirty) {
        this.dirty = false;
        this.draw();
      }
    };
    this.raf = requestAnimationFrame(loop);
  }

  dispose(): void {
    cancelAnimationFrame(this.raf);
    this.unsub();
    this.ro.disconnect();
    this.canvas.removeEventListener("pointerdown", this.onDown);
    this.canvas.removeEventListener("pointermove", this.onMove);
    this.canvas.removeEventListener("pointerup", this.onUp);
    this.canvas.removeEventListener("pointercancel", this.onUp);
    this.canvas.removeEventListener("wheel", this.onWheel);
  }

  invalidate(): void {
    this.resize();
  }

  private resize(): void {
    const r = (this.canvas.parentElement ?? this.canvas).getBoundingClientRect();
    if (r.width < 10 || r.height < 10) return; // 隠れている(タブが違う)
    this.dpr = window.devicePixelRatio || 1;
    this.w = Math.floor(r.width);
    this.h = Math.floor(r.height);
    this.canvas.width = Math.floor(this.w * this.dpr);
    this.canvas.height = Math.floor(this.h * this.dpr);
    this.canvas.style.width = `${this.w}px`;
    this.canvas.style.height = `${this.h}px`;
    this.clamp();
    this.dirty = true;
  }

  // ------------------------------------------------------------ 弦

  /** 弦の並び(高さの昇順)。12 音の音律は 88 鍵、pitch_grid があれば格子の高さ */
  strings(): Str[] {
    const pc = this.store.pitchCtx;
    if (this.strCache?.ctx === pc) return this.strCache.list;
    let list: Str[];
    if (pc.gridMode) list = pc.grid.map((p) => stringAt(p, pc)).filter((s) => s.pitch >= KEY_MIN - 0.5 && s.pitch <= KEY_MAX + 0.5);
    else {
      list = [];
      for (let k = KEY_MIN; k <= KEY_MAX; k++) list.push({ key: k, cents: 0, pitch: keyPitch(k, pc) });
    }
    this.strCache = { ctx: pc, list };
    return list;
  }

  /** 物体が付く弦(表の行の高さに一番近い弦。§8.13) */
  stringOfItem(it: Pick<PrepItem, "key" | "cents">): Str {
    const pc = this.store.pitchCtx;
    return rowStringOf(it.key, it.cents, pc);
  }

  /** y に一番近い弦 */
  private stringNear(y: number): Str | null {
    const p = this.pitchOfY(y);
    let best: Str | null = null;
    for (const s of this.strings()) if (!best || Math.abs(s.pitch - p) < Math.abs(best.pitch - p)) best = s;
    return best;
  }

  /** 弦の行の高さ [px](隣の弦との間。行の線を重ねないため) */
  private rowSpan(s: Str): number {
    const list = this.strings();
    const i = list.findIndex((x) => strId(x) === strId(s));
    const prev = list[i - 1]?.pitch ?? s.pitch - 1;
    const next = list[i + 1]?.pitch ?? s.pitch + 1;
    return Math.min(1, next - s.pitch, s.pitch - prev) * this.rowH;
  }

  // ------------------------------------------------------------ 位置

  private get x0(): number {
    return KEY_W + 14;
  }
  private get x1(): number {
    return this.w - PAD_R;
  }
  xOfPos(p: number): number {
    return this.x0 + p * (this.x1 - this.x0);
  }
  posOfX(x: number): number {
    return (x - this.x0) / (this.x1 - this.x0);
  }
  /** 名目の高さ → y(行の真ん中が鍵の 12 平均律の高さ) */
  yOfPitch(p: number): number {
    return RULER_H + (KEY_MAX - p) * this.rowH + this.rowH / 2 - this.scrollY;
  }
  pitchOfY(y: number): number {
    return KEY_MAX - (y - RULER_H + this.scrollY - this.rowH / 2) / this.rowH;
  }
  /** 鍵の帯の上端 */
  yOfKey(k: number): number {
    return this.yOfPitch(k) - this.rowH / 2;
  }
  private clamp(): void {
    const max = Math.max(0, (KEY_MAX - KEY_MIN + 1) * this.rowH - (this.h - RULER_H));
    this.scrollY = Math.min(max, Math.max(0, this.scrollY));
  }

  private f0(s: Str): number {
    const k = this.store.keyInfo(s.key)?.f0 ?? 440 * 2 ** ((s.key - 69) / 12);
    return k * 2 ** (s.cents / 1200);
  }

  /** 弦の i 本目(1 から)の y */
  private stringY(s: Str, i: number): number {
    const n = stringCount(this.f0(s));
    const span = this.rowSpan(s);
    const gap = Math.max(1.5, Math.min(5, (span - 6) / Math.max(1, n - 1)));
    return this.yOfPitch(s.pitch) + (i - 1 - (n - 1) / 2) * gap;
  }

  /** 物体が置かれている弦の線(1 から) */
  private linesOf(it: PrepItem, s: Str): number[] {
    const n = stringCount(this.f0(s));
    if (it.strings === "all") return Array.from({ length: n }, (_, i) => i + 1);
    return it.strings.filter((x) => x >= 1 && x <= n);
  }

  private hitItem(x: number, y: number): PrepItem | null {
    const doc = this.store.prepDoc;
    const s = this.stringNear(y);
    if (!s || Math.abs(this.yOfPitch(s.pitch) - y) > Math.max(6, this.rowSpan(s) / 2)) return null;
    let best: PrepItem | null = null;
    let bd = 9;
    for (const it of doc.items) {
      if (strId(this.stringOfItem(it)) !== strId(s)) continue;
      const r = resolveItem(it, doc);
      if (!r) continue;
      const d = Math.abs(this.xOfPos(r.pos) - x);
      if (d < bd) {
        bd = d;
        best = it;
      }
    }
    return best;
  }

  private local(e: PointerEvent | WheelEvent): { x: number; y: number } {
    const r = this.canvas.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }

  // ------------------------------------------------------------ 操作

  private onDown = (e: PointerEvent): void => {
    const { x, y } = this.local(e);
    const store = this.store;
    store.unlockAudio();
    if (y < RULER_H) return;
    const s = this.stringNear(y);
    if (!s) return;
    // 左の鍵盤: 仕込んだ音を試聴(その高さに一番近い弦)
    if (x < KEY_W) {
      store.auditionFinal(s.key, s.cents);
      this.flash(s);
      return;
    }
    this.canvas.setPointerCapture(e.pointerId);
    const doc = store.prepDoc;
    const hit = this.hitItem(x, y);
    if (e.button === 2) {
      if (hit) this.removeItem(hit.id);
      return;
    }
    if (hit) {
      store.setPrepSel(hit.id);
      const r = resolveItem(hit, doc);
      store.beginGesture();
      this.drag = { kind: "move", id: hit.id, dx: x - this.xOfPos(r?.pos ?? 0), y0: y, str0: this.stringOfItem(hit), moved: false };
      return;
    }
    // 何もないところ: いまの物体を置く(Shift なら押した弦の線だけ)
    if (x < this.x0 - 4 || x > this.x1 + 4) return;
    const pos = Math.min(0.99, Math.max(0.01, Math.round(this.posOfX(x) * 200) / 200));
    let lines: PrepItem["strings"] = "all";
    if (e.shiftKey) {
      const n = stringCount(this.f0(s));
      let bi = 1;
      for (let i = 1; i <= n; i++) if (Math.abs(this.stringY(s, i) - y) < Math.abs(this.stringY(s, bi) - y)) bi = i;
      lines = [bi];
    }
    const it: PrepItem = { id: newItemId(), key: s.key, cents: s.cents, object: store.brush, pos, strings: lines, params: {} };
    store.beginGesture();
    store.applyPrepDoc({ ...doc, items: [...doc.items, it] });
    store.setPrepSel(it.id);
    this.drag = { kind: "move", id: it.id, dx: 0, y0: y, str0: s, moved: true };
  };

  private onMove = (e: PointerEvent): void => {
    const { x, y } = this.local(e);
    const d = this.drag;
    if (!d) {
      this.canvas.style.cursor = y < RULER_H ? "default" : x < KEY_W ? "pointer" : this.hitItem(x, y) ? "grab" : "crosshair";
      return;
    }
    d.moved = true;
    const store = this.store;
    const doc = store.prepDoc;
    const raw = this.posOfX(x - d.dx);
    const pos = Math.min(0.99, Math.max(0.01, e.altKey ? raw : Math.round(raw * 200) / 200));
    // 上下: 弦を移る(Shift で固定)
    const s = e.shiftKey ? d.str0 : (this.stringNear(y) ?? d.str0);
    const items = doc.items.map((it) => (it.id === d.id ? { ...it, pos, key: s.key, cents: s.cents } : it));
    store.applyPrepDoc({ ...doc, items });
  };

  private onUp = (e: PointerEvent): void => {
    const d = this.drag;
    this.drag = null;
    if (this.canvas.hasPointerCapture?.(e.pointerId)) this.canvas.releasePointerCapture(e.pointerId);
    if (!d) return;
    this.store.endGesture();
    const it = this.store.prepDoc.items.find((x) => x.id === d.id);
    // 置いた・動かしたら、その弦を試聴
    if (it && d.moved) {
      const s = this.stringOfItem(it);
      this.store.auditionFinal(s.key, s.cents);
      this.flash(s);
    }
  };

  private onWheel = (e: WheelEvent): void => {
    e.preventDefault();
    const { y } = this.local(e);
    if (e.ctrlKey || e.metaKey) {
      const p = this.pitchOfY(y);
      this.rowH = Math.min(80, Math.max(12, this.rowH * Math.exp(-e.deltaY * 0.0015)));
      this.scrollY = (KEY_MAX - p) * this.rowH + this.rowH / 2 - (y - RULER_H);
    } else this.scrollY += e.deltaY * 0.6;
    this.clamp();
    this.dirty = true;
  };

  removeItem(id: string): void {
    const store = this.store;
    const doc = store.prepDoc;
    store.applyPrepDoc({ ...doc, items: doc.items.filter((x) => x.id !== id) });
    if (store.prepSel === id) store.setPrepSel(null);
  }

  /** 高さを画面の真ん中に */
  revealPitch(p: number): void {
    this.scrollY = (KEY_MAX - p) * this.rowH + this.rowH / 2 - (this.h - RULER_H) / 2;
    this.clamp();
    this.dirty = true;
  }

  /** 鍵を画面の真ん中に */
  revealKey(k: number): void {
    this.revealPitch(k);
  }

  private flash(s: Str): void {
    const t = performance.now();
    const id = strId(s);
    this.lit.set(id, t);
    this.dirty = true;
    setTimeout(() => {
      if (this.lit.get(id) === t) this.lit.delete(id);
      this.dirty = true;
    }, 900);
  }

  // ------------------------------------------------------------ 描画

  private draw(): void {
    const { ctx, w, h } = this;
    if (w === 0) return;
    const store = this.store;
    const doc: PrepDoc = store.prepDoc;
    if (!this.yInit) {
      this.yInit = true;
      const first = doc.items.length ? Math.round(doc.items.reduce((a, it) => a + it.key, 0) / doc.items.length) : 60;
      this.revealPitch(first);
    }
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.fillStyle = UI.bg;
    ctx.fillRect(0, 0, w, h);
    ctx.textBaseline = "middle";

    const pc = store.pitchCtx;
    const pTop = this.pitchOfY(RULER_H) + 1;
    const pBot = this.pitchOfY(h) - 1;
    const usedStrings = new Set(store.project.notes.map((n) => strId(noteStringOf(n, pc))));

    ctx.save();
    ctx.beginPath();
    ctx.rect(0, RULER_H, w, h - RULER_H);
    ctx.clip();
    // ---- 背景: 普通の鍵盤の白黒の帯(12 平均律の鍵)
    for (let k = Math.min(KEY_MAX, Math.ceil(pTop)); k >= Math.max(KEY_MIN, Math.floor(pBot)); k--) {
      const y = this.yOfKey(k);
      const black = [1, 3, 6, 8, 10].includes(k % 12);
      ctx.fillStyle = black ? UI.gridBgBlack : UI.gridBg;
      ctx.fillRect(KEY_W, y, w - KEY_W, this.rowH);
      ctx.fillStyle = k % 12 === 0 ? UI.octaveLine : UI.rowLine;
      ctx.fillRect(0, y + this.rowH - 1, w, 1);
      // 鍵(左)
      ctx.fillStyle = black ? UI.blackKey : UI.whiteKey;
      ctx.fillRect(0, y, KEY_W - 22, this.rowH - 1);
      ctx.fillStyle = black ? UI.blackKeyText : UI.whiteKeyText;
      ctx.font = `11px ${PIX_FONT}`;
      if (this.rowH >= 13 || k % 12 === 0) ctx.fillText(keyLabel(k), 5, y + this.rowH / 2);
    }

    // ---- 弦の行
    const strs = this.strings().filter((s) => s.pitch <= pTop && s.pitch >= pBot);
    for (const s of strs) {
      const yc = this.yOfPitch(s.pitch);
      const lit = this.lit.has(strId(s));
      const offKey = Math.abs(s.cents) >= 0.5;
      // 鍵の間の弦: 鍵盤の右の列に小さい印とセント(鍵盤の見た目はそのまま)
      if (offKey) {
        ctx.fillStyle = lit ? UI.red : UI.textDim;
        ctx.fillRect(KEY_W - 22, Math.round(yc) - 0.5, 6, 1);
        if (this.rowSpan(s) >= 9) {
          ctx.font = `9px ${PIX_FONT}`;
          const t = `${s.cents > 0 ? "+" : "−"}${Math.abs(Math.round(s.cents * 10) / 10)}`;
          ctx.fillText(t, KEY_W - 14, yc);
        }
      } else if (lit) {
        ctx.fillStyle = UI.red;
        ctx.fillRect(KEY_W - 22, Math.round(yc) - 2, 4, 4);
      }
      // 譜面で使っている弦: 点
      if (usedStrings.has(strId(s))) {
        ctx.fillStyle = UI.text;
        ctx.fillRect(KEY_W - 4, yc - 1.5, 3, 3);
      }
      // 弦(駒まで)
      const n = stringCount(this.f0(s));
      ctx.fillStyle = lit ? UI.red : n === 1 ? UI.pedal : UI.barLine;
      for (let i = 1; i <= n; i++) {
        const sy = Math.round(this.stringY(s, i)) + 0.5;
        ctx.fillRect(this.x0, sy - 0.5, this.x1 - this.x0, n === 1 ? 1.4 : 1);
      }
    }
    // ハンマーの位置(縦の赤い点線)と節(淡い線)
    ctx.strokeStyle = UI.red;
    ctx.setLineDash([2, 3]);
    ctx.beginPath();
    const hx = Math.round(this.xOfPos(STRIKE)) + 0.5;
    ctx.moveTo(hx, RULER_H);
    ctx.lineTo(hx, h);
    ctx.stroke();
    ctx.strokeStyle = UI.octaveLine;
    ctx.beginPath();
    for (const [p] of NODES) {
      const x = Math.round(this.xOfPos(p)) + 0.5;
      ctx.moveTo(x, RULER_H);
      ctx.lineTo(x, h);
    }
    ctx.stroke();
    ctx.setLineDash([]);
    // 両端(鍵盤側のアグラフ・駒)
    ctx.fillStyle = UI.pedal;
    ctx.fillRect(this.x0 - 2, RULER_H, 2, h - RULER_H);
    ctx.fillRect(this.x1, RULER_H, 2, h - RULER_H);

    // ---- 物体
    for (const it of doc.items) {
      const s = this.stringOfItem(it);
      if (s.pitch > pTop || s.pitch < pBot) continue;
      const r = resolveItem(it, doc);
      if (!r) continue;
      const x = this.xOfPos(r.pos);
      const sel = store.prepSel === it.id;
      const lines = this.linesOf(it, s);
      const sc = Math.min(1.2, Math.max(0.6, this.rowSpan(s) / 18));
      if (lines.length > 1) {
        ctx.fillStyle = sel ? UI.red : UI.barLine;
        ctx.fillRect(Math.round(x) - 0.5, this.stringY(s, lines[0]), 1, this.stringY(s, lines[lines.length - 1]) - this.stringY(s, lines[0]));
      }
      for (const li of lines) glyph(ctx, r.kind, x, this.stringY(s, li), sc, sel);
    }
    ctx.restore();

    // ---- 上の目盛り: 位置 0〜1 と、ハンマー・節の印
    ctx.fillStyle = UI.ruler;
    ctx.fillRect(0, 0, w, RULER_H);
    ctx.fillStyle = UI.octaveLine;
    ctx.fillRect(0, RULER_H - 1, w, 1);
    ctx.font = `10px ${PIX_FONT}`;
    ctx.letterSpacing = "1.4px";
    ctx.fillStyle = UI.textDim;
    ctx.fillText(pc.gridMode ? "STRING" : "KEY", 5, RULER_H / 2);
    ctx.letterSpacing = "0px";
    for (let i = 0; i <= 10; i++) {
      const x = Math.round(this.xOfPos(i / 10)) + 0.5;
      ctx.fillStyle = UI.beatLine;
      ctx.fillRect(x, RULER_H - 6, 1, 6);
      if (i % 2 === 0) {
        ctx.fillStyle = UI.textDim;
        const t = (i / 10).toFixed(1);
        ctx.fillText(t, x - ctx.measureText(t).width / 2, 8);
      }
    }
    for (const [p, label] of NODES.slice(0, 5)) {
      const x = this.xOfPos(p);
      ctx.fillStyle = UI.textDim;
      ctx.fillText(label, x - ctx.measureText(label).width / 2, 19);
    }
    ctx.fillStyle = UI.red;
    ctx.fillText("H", this.xOfPos(STRIKE) - 3, 19);

    if (doc.error) {
      ctx.fillStyle = UI.red;
      ctx.font = `12px ${PIX_FONT}`;
      ctx.fillText(`仕込み表が読めない: ${doc.error}`, this.x0 + 10, RULER_H + 18);
    }
  }
}

/** 物体の印(楽器の画面・ピアノロールと同じ形): ゴム = 角の丸い四角、重り = 黒い丸、ボルト = 赤い六角 */
function glyph(ctx: CanvasRenderingContext2D, kind: string, x: number, y: number, s: number, sel: boolean): void {
  ctx.save();
  ctx.lineWidth = sel ? 1.6 : 1;
  if (kind === "rubber") {
    ctx.fillStyle = UI.case;
    ctx.strokeStyle = sel ? UI.red : UI.pedal;
    ctx.beginPath();
    ctx.roundRect(x - 3 * s, y - 4.5 * s, 6 * s, 9 * s, 1.5 * s);
    ctx.fill();
    ctx.stroke();
  } else if (kind === "weight") {
    ctx.fillStyle = sel ? UI.red : UI.pedal;
    ctx.beginPath();
    ctx.arc(x, y, 3.6 * s, 0, Math.PI * 2);
    ctx.fill();
  } else {
    ctx.fillStyle = UI.case;
    ctx.strokeStyle = UI.red;
    ctx.beginPath();
    for (let i = 0; i < 6; i++) {
      const a = Math.PI / 6 + (i * Math.PI) / 3;
      ctx.lineTo(x + 4.2 * s * Math.cos(a), y + 4.2 * s * Math.sin(a));
    }
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = UI.red;
    ctx.beginPath();
    ctx.arc(x, y, 1.2 * s, 0, Math.PI * 2);
    ctx.fill();
  }
  if (sel && kind !== "rubber") {
    ctx.strokeStyle = UI.red;
    ctx.lineWidth = 1;
    ctx.strokeRect(x - 6.5 * s, y - 6.5 * s, 13 * s, 13 * s);
  }
  ctx.restore();
}
