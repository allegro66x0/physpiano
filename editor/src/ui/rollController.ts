// ピアノロール(Canvas)の描画と操作。
//   上: 小節の目盛り(クリックで再生位置)+ coverage の帯
//   左: 鍵盤と、各行の周波数・12 平均律との差(セント)
//   中: 音符(行 = tuning.keys の鍵。鳴らない鍵は出さない)
//   下: サスティンのペダルのレーン

import { setPedalFrom, setPedalRange, pedalSteps, pedalValueAt } from "../model/pedal";
import { isBlackKey, keyName, nextNoteId } from "../model/notes";
import { projectEndBeat, setPedalPoints, upsertNotes, deleteNotes } from "../model/project";
import type { Note, Project } from "../model/types";
import type { KeyInfo, NoteState } from "../engine/messages";
import type { EditorStore } from "../store";
import { COVERAGE_STYLES, NOTE_STYLES, PIX_FONT, UI } from "./colors";

export const LEFT = 172;
const KEY_W = 38;
const RULER_H = 20;
const COVER_H = 8;
const TOP = RULER_H + COVER_H;
const PEDAL_H = 66;
const SEP = 4;
const ROW_H = 14;
const EDGE_PX = 6;

type Drag =
  | { kind: "create"; base: Project; note: Note; x0: number; moved: boolean }
  | { kind: "move"; base: Project; anchor: Note; orig: Note[]; beat0: number; y0: number; x0: number; lastKey: number; moved: boolean; clickedSelected: boolean }
  | { kind: "resize"; base: Project; anchor: Note; orig: Note[]; beat0: number }
  | { kind: "select"; x0: number; y0: number; x1: number; y1: number; base: Set<string> }
  | { kind: "pedal"; base: Project; b0: number; x0: number; erase: boolean; moved: boolean }
  | { kind: "seek" };

export class RollController {
  private ctx: CanvasRenderingContext2D;
  private w = 0;
  private h = 0;
  private dpr = 1;
  scrollBeat = 0;
  pxPerBeat = 48;
  scrollY = 0;
  private yInitialized = false;
  private drag: Drag | null = null;
  private dirty = true;
  private raf = 0;
  private unsub: () => void;
  private viewTimer: ReturnType<typeof setTimeout> | null = null;
  private lastView = "";
  private wheelTimer: ReturnType<typeof setTimeout> | null = null;
  private ro: ResizeObserver;
  /** 外から再描画の合図をもらうため */
  onViewChange: (() => void) | null = null;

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
    canvas.addEventListener("pointercancel", this.onCancel);
    canvas.addEventListener("wheel", this.onWheel, { passive: false });
    canvas.addEventListener("contextmenu", (e) => e.preventDefault());
    const loop = () => {
      this.raf = requestAnimationFrame(loop);
      if (this.dirty || this.store.playing) {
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
    this.canvas.removeEventListener("pointercancel", this.onCancel);
    this.canvas.removeEventListener("wheel", this.onWheel);
  }

  private resize(): void {
    const parent = this.canvas.parentElement;
    const r = (parent ?? this.canvas).getBoundingClientRect();
    this.dpr = window.devicePixelRatio || 1;
    this.w = Math.max(200, Math.floor(r.width));
    this.h = Math.max(200, Math.floor(r.height));
    this.canvas.width = Math.floor(this.w * this.dpr);
    this.canvas.height = Math.floor(this.h * this.dpr);
    this.canvas.style.width = `${this.w}px`;
    this.canvas.style.height = `${this.h}px`;
    this.clampScroll();
    this.dirty = true;
    this.draw();
  }

  // ------------------------------------------------------------ 位置

  private get gridBottom(): number {
    return this.h - PEDAL_H - SEP;
  }
  private get pedalTop(): number {
    return this.h - PEDAL_H;
  }
  private get pedalInner(): [number, number] {
    return [this.pedalTop + 8, this.h - 6];
  }

  /** 行 = 鍵(高い音が上) */
  private rows(): KeyInfo[] {
    return this.store.keys.slice().reverse();
  }

  private rowIndex(): Map<number, number> {
    const m = new Map<number, number>();
    this.rows().forEach((k, i) => m.set(k.key, i));
    return m;
  }

  xOf(beat: number): number {
    return LEFT + (beat - this.scrollBeat) * this.pxPerBeat;
  }
  beatOf(x: number): number {
    return this.scrollBeat + (x - LEFT) / this.pxPerBeat;
  }
  private yOfRow(i: number): number {
    return TOP + i * ROW_H - this.scrollY;
  }
  private rowOfY(y: number): number {
    return Math.floor((y - TOP + this.scrollY) / ROW_H);
  }

  private visibleBeats(): [number, number] {
    return [this.scrollBeat, this.beatOf(this.w)];
  }

  private maxScrollY(): number {
    return Math.max(0, this.rows().length * ROW_H - (this.gridBottom - TOP));
  }

  private clampScroll(): void {
    this.scrollY = Math.min(this.maxScrollY(), Math.max(0, this.scrollY));
    const end = Math.max(projectEndBeat(this.store.project) + 32, 64);
    this.scrollBeat = Math.min(end, Math.max(0, this.scrollBeat));
    this.scheduleView();
  }

  /** 見えている範囲をエンジンに知らせる(まとめて) */
  private scheduleView(): void {
    if (this.viewTimer) return;
    this.viewTimer = setTimeout(() => {
      this.viewTimer = null;
      const [a, b] = this.visibleBeats();
      const key = `${a.toFixed(3)}:${b.toFixed(3)}`;
      if (key === this.lastView) return;
      this.lastView = key;
      this.store.client.view(Math.max(0, Math.round(a * 1000) / 1000), Math.round(b * 1000) / 1000);
      this.onViewChange?.();
    }, 200);
  }

  private snapStep(): number | null {
    return this.store.snap;
  }

  private minLen(): number {
    return this.store.snap ?? 1 / 16;
  }

  private snap(beat: number, mode: "round" | "floor" | "ceil" = "round"): number {
    return this.store.meter.snap(beat, this.snapStep(), mode);
  }

  private local(e: PointerEvent | WheelEvent): { x: number; y: number } {
    const r = this.canvas.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }

  private hitNote(x: number, y: number): { note: Note; edge: boolean } | null {
    if (x < LEFT || y < TOP || y >= this.gridBottom) return null;
    const row = this.rowOfY(y);
    const idx = this.rowIndex();
    const notes = this.store.project.notes;
    for (let i = notes.length - 1; i >= 0; i--) {
      const n = notes[i];
      if (idx.get(n.key) !== row) continue;
      const x0 = this.xOf(n.beat);
      const x1 = this.xOf(n.beat + n.len);
      if (x >= x0 && x <= x1 + 1) {
        const edge = x >= x1 - Math.min(EDGE_PX, (x1 - x0) / 2);
        return { note: n, edge };
      }
    }
    return null;
  }

  // ------------------------------------------------------------ 操作

  private onDown = (e: PointerEvent): void => {
    const { x, y } = this.local(e);
    this.store.unlockAudio();
    this.canvas.setPointerCapture(e.pointerId);
    const store = this.store;
    const project = store.project;

    // 上の目盛り: 再生位置
    if (y < TOP && x >= LEFT) {
      this.drag = { kind: "seek" };
      if (!store.playing) store.seek(this.snap(this.beatOf(x)));
      return;
    }
    // ペダルのレーン
    if (y >= this.pedalTop && x >= LEFT) {
      store.beginGesture();
      this.drag = { kind: "pedal", base: project, b0: this.beatOf(x), x0: x, erase: e.button === 2, moved: false };
      this.applyPedal(x, y);
      return;
    }
    // 鍵盤: 試聴
    if (x < LEFT && y >= TOP && y < this.gridBottom) {
      const k = this.rows()[this.rowOfY(y)];
      if (k) store.audition({ key: k.key, cents: 0, vel: store.defaultVel, beat: 0, len: 1 });
      return;
    }
    if (x < LEFT || y < TOP || y >= this.gridBottom) return;

    const hit = this.hitNote(x, y);
    const additive = e.shiftKey || e.ctrlKey || e.metaKey;

    // 右クリック: 消す
    if (e.button === 2) {
      if (hit) {
        const ids = store.selection.has(hit.note.id) ? store.selection : new Set([hit.note.id]);
        store.apply(deleteNotes(project, ids));
      }
      return;
    }

    if (hit) {
      const n = hit.note;
      let sel = new Set(store.selection);
      const wasSelected = sel.has(n.id);
      if (additive) {
        if (wasSelected) sel.delete(n.id);
        else sel.add(n.id);
        store.setSelection(sel);
        if (!sel.has(n.id)) return;
      } else if (!wasSelected) {
        sel = new Set([n.id]);
        store.setSelection(sel);
      }
      const orig = project.notes.filter((m) => sel.has(m.id));
      store.beginGesture();
      if (hit.edge) {
        this.drag = { kind: "resize", base: project, anchor: n, orig, beat0: this.beatOf(x) };
      } else {
        this.drag = {
          kind: "move", base: project, anchor: n, orig, beat0: this.beatOf(x), x0: x, y0: y,
          lastKey: n.key, moved: false, clickedSelected: wasSelected && !additive,
        };
        store.defaultVel = n.vel;
        store.audition(n);
      }
      return;
    }

    if (additive) {
      this.drag = { kind: "select", x0: x, y0: y, x1: x, y1: y, base: new Set(store.selection) };
      return;
    }

    // 何もないところ: 音符を足す
    const k = this.rows()[this.rowOfY(y)];
    if (!k) return;
    const beat = Math.max(0, this.snap(this.beatOf(x), "floor"));
    const note: Note = {
      id: nextNoteId(project.notes),
      beat,
      len: store.defaultLen,
      key: k.key,
      cents: 0,
      vel: store.defaultVel,
    };
    store.beginGesture();
    store.apply(upsertNotes(project, [note]));
    store.setSelection([note.id]);
    this.drag = { kind: "create", base: project, note, x0: x, moved: false };
    store.audition(note);
  };

  private onMove = (e: PointerEvent): void => {
    const { x, y } = this.local(e);
    const d = this.drag;
    const store = this.store;
    if (!d) {
      this.updateCursor(x, y);
      return;
    }
    switch (d.kind) {
      case "seek":
        if (!store.playing) store.seek(this.snap(this.beatOf(x)));
        break;
      case "pedal":
        if (Math.abs(x - d.x0) > 3) d.moved = true;
        this.applyPedal(x, y);
        break;
      case "create": {
        if (Math.abs(x - d.x0) > 4) d.moved = true;
        if (!d.moved) break;
        const end = this.snap(this.beatOf(x), "ceil");
        const len = Math.max(this.minLen(), end - d.note.beat);
        store.apply(upsertNotes(d.base, [{ ...d.note, len }]));
        break;
      }
      case "move": {
        if (Math.abs(x - d.x0) > 3 || Math.abs(y - d.y0) > 3) d.moved = true;
        if (!d.moved) break;
        const raw = this.beatOf(x) - d.beat0;
        const target = this.snapStep() === null ? d.anchor.beat + raw : this.snap(d.anchor.beat + raw);
        let db = target - d.anchor.beat;
        const minBeat = Math.min(...d.orig.map((n) => n.beat));
        db = Math.max(db, -minBeat);
        const idx = this.rowIndex();
        const rows = this.rows();
        let dr = Math.round((y - d.y0) / ROW_H);
        const visRows = d.orig.map((n) => idx.get(n.key)).filter((r): r is number => r !== undefined);
        if (visRows.length) {
          dr = Math.max(dr, -Math.min(...visRows));
          dr = Math.min(dr, rows.length - 1 - Math.max(...visRows));
        }
        const moved = d.orig.map((n) => {
          const r = idx.get(n.key);
          const key = r === undefined ? n.key : rows[r + dr].key;
          return { ...n, beat: Math.max(0, n.beat + db), key };
        });
        store.apply(upsertNotes(d.base, moved));
        const a = moved.find((n) => n.id === d.anchor.id)!;
        if (a.key !== d.lastKey) {
          d.lastKey = a.key;
          store.audition(a);
        }
        break;
      }
      case "resize": {
        const raw = this.beatOf(x) - d.beat0;
        const endRaw = d.anchor.beat + d.anchor.len + raw;
        const end = this.snapStep() === null ? endRaw : this.snap(endRaw);
        const newLen = Math.max(this.minLen(), end - d.anchor.beat);
        const dl = newLen - d.anchor.len;
        const changed = d.orig.map((n) => ({ ...n, len: Math.max(this.minLen(), n.len + dl) }));
        store.apply(upsertNotes(d.base, changed));
        store.defaultLen = newLen;
        break;
      }
      case "select": {
        d.x1 = x;
        d.y1 = y;
        const b0 = this.beatOf(Math.min(d.x0, d.x1));
        const b1 = this.beatOf(Math.max(d.x0, d.x1));
        const r0 = this.rowOfY(Math.min(d.y0, d.y1));
        const r1 = this.rowOfY(Math.max(d.y0, d.y1));
        const idx = this.rowIndex();
        const sel = new Set(d.base);
        for (const n of store.project.notes) {
          const r = idx.get(n.key);
          if (r === undefined || r < r0 || r > r1) continue;
          if (n.beat + n.len >= b0 && n.beat <= b1) sel.add(n.id);
        }
        store.setSelection(sel);
        break;
      }
    }
  };

  private onUp = (e: PointerEvent): void => {
    const d = this.drag;
    this.drag = null;
    if (this.canvas.hasPointerCapture(e.pointerId)) this.canvas.releasePointerCapture(e.pointerId);
    if (!d) return;
    const store = this.store;
    switch (d.kind) {
      case "seek": {
        const { x } = this.local(e);
        if (store.playing) store.seek(this.snap(this.beatOf(x)));
        break;
      }
      case "create": {
        const cur = store.project.notes.find((n) => n.id === d.note.id);
        if (d.moved && cur) store.defaultLen = cur.len;
        store.endGesture();
        break;
      }
      case "move":
        // 複数選んだうちの1つをクリックしただけなら、それだけを選ぶ
        if (!d.moved && d.clickedSelected && store.selection.size > 1) store.setSelection([d.anchor.id]);
        store.endGesture();
        break;
      case "resize":
      case "pedal":
        store.endGesture();
        break;
      case "select":
        this.dirty = true;
        break;
    }
  };

  private onCancel = (): void => {
    if (this.drag && this.drag.kind !== "select" && this.drag.kind !== "seek") this.store.endGesture();
    this.drag = null;
    this.dirty = true;
  };

  private applyPedal(x: number, y: number): void {
    const d = this.drag;
    if (!d || d.kind !== "pedal") return;
    const [top, bottom] = this.pedalInner;
    let v = (bottom - y) / (bottom - top);
    v = Math.round(Math.min(1, Math.max(0, v)) * 20) / 20;
    if (d.erase) v = 0;
    const base = d.base.pedals.sustain;
    let pts;
    if (!d.moved) {
      pts = setPedalFrom(base, Math.max(0, this.snap(d.b0, "floor")), v);
    } else {
      const b1 = this.beatOf(x);
      const lo = Math.max(0, this.snap(Math.min(d.b0, b1), "floor"));
      let hi = this.snap(Math.max(d.b0, b1), "ceil");
      const step = this.snapStep() ?? 1 / 16;
      if (hi - lo < step) hi = lo + step;
      pts = setPedalRange(base, lo, hi, v);
    }
    this.store.apply(setPedalPoints(d.base, "sustain", pts));
  }

  private onWheel = (e: WheelEvent): void => {
    e.preventDefault();
    const { x } = this.local(e);
    if (e.ctrlKey || e.metaKey) {
      // 横の拡大・縮小(マウスの位置を中心に)
      const b = this.beatOf(x);
      const f = Math.exp(-e.deltaY * 0.0015);
      this.pxPerBeat = Math.min(480, Math.max(6, this.pxPerBeat * f));
      this.scrollBeat = b - (x - LEFT) / this.pxPerBeat;
    } else if (e.altKey) {
      // 選んだ音符の強さ
      if (this.store.selection.size === 0) return;
      if (!this.wheelTimer) this.store.beginGesture();
      else clearTimeout(this.wheelTimer);
      this.wheelTimer = setTimeout(() => {
        this.wheelTimer = null;
        this.store.endGesture();
      }, 400);
      const dir = e.deltaY < 0 || e.deltaX < 0 ? 1 : -1;
      this.store.nudgeSelectedVelocity(dir * (e.shiftKey ? 1 : 4));
    } else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      const d = e.deltaX || e.deltaY;
      this.scrollBeat += d / this.pxPerBeat;
    } else {
      this.scrollY += e.deltaY;
    }
    this.clampScroll();
    this.dirty = true;
  };

  private updateCursor(x: number, y: number): void {
    let c = "default";
    if (y < TOP && x >= LEFT) c = "pointer";
    else if (y >= this.pedalTop && x >= LEFT) c = "crosshair";
    else if (x < LEFT) c = "pointer";
    else {
      const hit = this.hitNote(x, y);
      c = hit ? (hit.edge ? "ew-resize" : "move") : "crosshair";
    }
    if (this.canvas.style.cursor !== c) this.canvas.style.cursor = c;
  }

  /** 音符の画面の上の位置(調べる用) */
  noteRect(id: string): { x0: number; x1: number; y: number } | null {
    const n = this.store.project.notes.find((m) => m.id === id);
    const r = n ? this.rowIndex().get(n.key) : undefined;
    if (!n || r === undefined) return null;
    return { x0: this.xOf(n.beat), x1: this.xOf(n.beat + n.len), y: this.yOfRow(r) + ROW_H / 2 };
  }

  /** 拍を画面の中に入れる */
  revealBeat(beat: number): void {
    const [a, b] = this.visibleBeats();
    if (beat < a || beat > b - 1) {
      this.scrollBeat = Math.max(0, beat - 1);
      this.clampScroll();
    }
    this.dirty = true;
  }

  // ------------------------------------------------------------ 描画

  private draw(): void {
    const { ctx, w, h } = this;
    const store = this.store;
    const project = store.project;
    const rows = this.rows();

    if (!this.yInitialized && rows.length) {
      // 最初は C4 あたりを真ん中に
      const i = rows.findIndex((k) => k.key <= 66);
      this.scrollY = i * ROW_H - (this.gridBottom - TOP) / 2;
      this.yInitialized = true;
      this.clampScroll();
    }

    // 再生中は再生位置を追いかける
    const playing = store.playing;
    const head = store.playheadBeat();
    if (playing && !this.drag) {
      const [a, b] = this.visibleBeats();
      if (head > b - (b - a) * 0.1 || head < a) {
        this.scrollBeat = Math.max(0, head - (b - a) * 0.1);
        this.scheduleView();
      }
    }

    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.fillStyle = UI.bg;
    ctx.fillRect(0, 0, w, h);
    ctx.font = `11px ${PIX_FONT}`;
    ctx.textBaseline = "middle";

    const [vb0, vb1] = this.visibleBeats();
    const meter = store.meter;
    const lines = meter.gridLines(Math.max(0, vb0), vb1, this.pxPerBeat * (this.snapStep() ?? 0.25) >= 10 ? this.snapStep() : null);
    const gb = this.gridBottom;

    // ---- 音符の場所
    ctx.save();
    ctx.beginPath();
    ctx.rect(LEFT, TOP, w - LEFT, gb - TOP);
    ctx.clip();
    rows.forEach((k, i) => {
      const y = this.yOfRow(i);
      if (y + ROW_H < TOP || y > gb) return;
      ctx.fillStyle = isBlackKey(k.key) ? UI.gridBgBlack : UI.gridBg;
      ctx.fillRect(LEFT, y, w - LEFT, ROW_H);
      ctx.fillStyle = k.key % 12 === 0 ? UI.octaveLine : UI.rowLine;
      ctx.fillRect(LEFT, y + ROW_H - 1, w - LEFT, 1);
    });
    this.drawVLines(lines, TOP, gb);

    // 音符
    const idx = this.rowIndex();
    const status = store.status.notes;
    for (const n of project.notes) {
      const r = idx.get(n.key);
      if (r === undefined) continue;
      const y = this.yOfRow(r);
      if (y + ROW_H < TOP || y > gb) continue;
      const x0 = this.xOf(n.beat);
      const x1 = this.xOf(n.beat + n.len);
      if (x1 < LEFT || x0 > w) continue;
      const st: NoteState | "unknown" = (status[n.id] as NoteState | undefined) ?? "unknown";
      const sel = store.selection.has(n.id);
      const nw = Math.max(2, x1 - x0 - 1);
      const ns = NOTE_STYLES[st];
      if (ns.fill) {
        ctx.globalAlpha = 0.45 + 0.55 * (n.vel / 127);
        ctx.fillStyle = ns.fill;
        ctx.fillRect(x0, y + 1, nw, ROW_H - 2);
        ctx.globalAlpha = 1;
      } else {
        ctx.fillStyle = UI.case;
        ctx.fillRect(x0, y + 1, nw, ROW_H - 2);
      }
      if (ns.stroke) {
        if (ns.dash) ctx.setLineDash([3, 2]);
        ctx.strokeStyle = ns.stroke;
        ctx.strokeRect(x0 + 0.5, y + 1.5, nw - 1, ROW_H - 3);
        ctx.setLineDash([]);
      }
      // 強さの棒(下の線の長さ)
      ctx.fillStyle = ns.onFill;
      ctx.globalAlpha = 0.6;
      ctx.fillRect(x0 + 1, y + ROW_H - 3, Math.max(1, (nw - 2) * (n.vel / 127)), 1);
      ctx.globalAlpha = 1;
      if (sel) {
        ctx.strokeStyle = UI.selected;
        ctx.lineWidth = 1.5;
        ctx.strokeRect(x0 + 0.75, y + 1.75, nw - 1.5, ROW_H - 3.5);
        ctx.lineWidth = 1;
      }
      if (nw > 34) {
        ctx.fillStyle = ns.onFill;
        ctx.fillText(`${n.vel}${n.cents ? ` ${n.cents > 0 ? "+" : ""}${n.cents}¢` : ""}`, x0 + 4, y + ROW_H / 2);
      }
    }

    // 範囲の選択
    const d = this.drag;
    if (d && d.kind === "select") {
      const rx = Math.min(d.x0, d.x1);
      const ry = Math.min(d.y0, d.y1);
      ctx.fillStyle = UI.select;
      ctx.fillRect(rx, ry, Math.abs(d.x1 - d.x0), Math.abs(d.y1 - d.y0));
      ctx.strokeStyle = UI.selectLine;
      ctx.strokeRect(rx + 0.5, ry + 0.5, Math.abs(d.x1 - d.x0), Math.abs(d.y1 - d.y0));
    }
    if (!rows.length) {
      ctx.fillStyle = UI.textDim;
      ctx.font = `13px ${PIX_FONT}`;
      ctx.fillText("音律の表(tuning.keys)を待っています…", LEFT + 20, TOP + 30);
    }
    ctx.restore();

    // ---- ペダルのレーン
    const pt = this.pedalTop;
    ctx.fillStyle = UI.pedalBg;
    ctx.fillRect(LEFT, pt, w - LEFT, PEDAL_H);
    ctx.save();
    ctx.beginPath();
    ctx.rect(LEFT, pt, w - LEFT, PEDAL_H);
    ctx.clip();
    this.drawVLines(lines, pt, h);
    const [it, ib] = this.pedalInner;
    ctx.fillStyle = UI.pedalMid;
    ctx.fillRect(LEFT, it + (ib - it) * 0.5, w - LEFT, 1); // 0.5(ダンパーが降りる境目)
    const steps = pedalSteps(project.pedals.sustain, Math.max(0, vb0), vb1);
    ctx.beginPath();
    ctx.moveTo(this.xOf(steps[0][0]), ib);
    for (const [a, b, v] of steps) {
      const yy = ib - v * (ib - it);
      ctx.lineTo(this.xOf(a), yy);
      ctx.lineTo(this.xOf(b), yy);
    }
    ctx.lineTo(this.xOf(steps[steps.length - 1][1]), ib);
    ctx.closePath();
    ctx.fillStyle = UI.pedalFill;
    ctx.fill();
    ctx.strokeStyle = UI.pedal;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    steps.forEach(([a, b, v], i) => {
      const yy = ib - v * (ib - it);
      if (i === 0) ctx.moveTo(this.xOf(a), yy);
      else ctx.lineTo(this.xOf(a), yy);
      ctx.lineTo(this.xOf(b), yy);
    });
    ctx.stroke();
    ctx.lineWidth = 1;
    ctx.restore();
    ctx.fillStyle = UI.bg;
    ctx.fillRect(LEFT, gb, w - LEFT, SEP);

    // ---- 上の目盛りと coverage
    ctx.fillStyle = UI.ruler;
    ctx.fillRect(LEFT, 0, w - LEFT, TOP);
    ctx.save();
    ctx.beginPath();
    ctx.rect(LEFT, 0, w - LEFT, TOP);
    ctx.clip();
    for (const l of lines) {
      if (l.kind === "sub") continue;
      const x = Math.round(this.xOf(l.beat)) + 0.5;
      ctx.fillStyle = l.kind === "bar" ? UI.barLine : UI.beatLine;
      ctx.fillRect(x, l.kind === "bar" ? 2 : RULER_H - 6, 1, l.kind === "bar" ? RULER_H - 2 : 6);
      if (l.kind === "bar") {
        ctx.fillStyle = UI.text;
        const info = meter.barAt(l.beat);
        const showMeter = meter.segments.some((s) => s.bar === l.bar);
        ctx.fillText(`${l.bar}${showMeter ? `  ${info.num}/${info.den}` : ""}`, x + 4, RULER_H / 2);
      }
    }
    ctx.fillStyle = COVERAGE_STYLES.empty.fill;
    ctx.fillRect(LEFT, RULER_H, w - LEFT, COVER_H);
    for (const [a, b, s] of store.status.coverage) {
      const x0 = this.xOf(a);
      const x1 = this.xOf(b);
      if (x1 < LEFT || x0 > w) continue;
      const cs = COVERAGE_STYLES[s] ?? COVERAGE_STYLES.empty;
      if (cs.dotted) {
        // 前の版の本番: 点の列
        ctx.fillStyle = COVERAGE_STYLES.empty.fill;
        ctx.fillRect(x0, RULER_H + 1, Math.max(1, x1 - x0), COVER_H - 2);
        ctx.fillStyle = cs.fill;
        for (let x = Math.ceil(x0 / 4) * 4; x < x1; x += 4) ctx.fillRect(x, RULER_H + COVER_H / 2 - 1, 2, 2);
      } else {
        ctx.fillStyle = cs.fill;
        ctx.fillRect(x0, RULER_H + 1, Math.max(1, x1 - x0), COVER_H - 2);
      }
    }
    // 止まっているときの開始位置
    const cx = this.xOf(store.cursorBeat);
    ctx.fillStyle = UI.cursor;
    ctx.beginPath();
    ctx.moveTo(cx - 5, 2);
    ctx.lineTo(cx + 5, 2);
    ctx.lineTo(cx, 10);
    ctx.closePath();
    ctx.fill();
    ctx.restore();

    // ---- 再生位置の線
    const drawLine = (beat: number, color: string, width: number) => {
      const x = this.xOf(beat);
      if (x < LEFT || x > w) return;
      ctx.fillStyle = color;
      ctx.fillRect(Math.round(x - width / 2), TOP, width, h - TOP);
    };
    drawLine(store.cursorBeat, UI.cursorLine, 1);
    if (playing) drawLine(head, UI.playhead, 2);

    // ---- 鍵盤と各行の周波数・セント
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, TOP, LEFT, gb - TOP);
    ctx.clip();
    ctx.fillStyle = UI.ruler;
    ctx.fillRect(0, TOP, LEFT, gb - TOP);
    rows.forEach((k, i) => {
      const y = this.yOfRow(i);
      if (y + ROW_H < TOP || y > gb) return;
      const black = isBlackKey(k.key);
      ctx.fillStyle = black ? UI.blackKey : UI.whiteKey;
      ctx.fillRect(0, y, KEY_W, ROW_H - 1);
      ctx.fillStyle = black ? UI.blackKeyText : UI.whiteKeyText;
      ctx.fillText(keyName(k.key), 4, y + ROW_H / 2);
      ctx.fillStyle = UI.text;
      ctx.fillText(`${k.f0 >= 1000 ? k.f0.toFixed(1) : k.f0.toFixed(2)} Hz`, KEY_W + 6, y + ROW_H / 2);
      const c = k.cents_from_12tet;
      ctx.fillStyle = Math.abs(c) < 0.05 ? UI.textDim : UI.cents;
      const ct = `${c > 0 ? "+" : c < 0 ? "−" : "±"}${Math.abs(c).toFixed(1)}¢`;
      ctx.fillText(ct, LEFT - 6 - ctx.measureText(ct).width, y + ROW_H / 2);
      ctx.fillStyle = k.key % 12 === 0 ? UI.octaveLine : UI.rowLine;
      ctx.fillRect(KEY_W, y + ROW_H - 1, LEFT - KEY_W, 1);
    });
    ctx.restore();
    ctx.fillStyle = UI.barLine;
    ctx.fillRect(LEFT - 1, 0, 1, h);

    // ---- 左上・左下の見出し
    ctx.fillStyle = UI.ruler;
    ctx.fillRect(0, 0, LEFT - 1, TOP);
    ctx.fillStyle = UI.textDim;
    // 見出しは下の列にそろえる(ドット文字は幅が広いので、空白で並べると右がはみ出す)
    ctx.fillText("鍵", 4, TOP / 2);
    ctx.fillText("周波数", KEY_W + 6, TOP / 2);
    ctx.fillText("12平均律との差", LEFT - 6 - ctx.measureText("12平均律との差").width, TOP / 2);
    ctx.fillStyle = UI.pedalBg;
    ctx.fillRect(0, pt, LEFT - 1, PEDAL_H);
    ctx.fillStyle = UI.text;
    ctx.fillText("サスティン", 8, pt + 14);
    ctx.fillStyle = UI.textDim;
    const pv = pedalValueAt(project.pedals.sustain, playing ? head : store.cursorBeat);
    ctx.fillText(`再生位置の値 ${pv.toFixed(2)}`, 8, pt + 30);
    ctx.fillText("ドラッグで描く/右で 0", 8, pt + 46);
    ctx.fillStyle = UI.bg;
    ctx.fillRect(0, gb, LEFT, SEP);
  }

  private drawVLines(lines: ReturnType<EditorStore["meter"]["gridLines"]>, y0: number, y1: number): void {
    const ctx = this.ctx;
    for (const l of lines) {
      const x = Math.round(this.xOf(l.beat));
      if (x < LEFT || x > this.w) continue;
      ctx.fillStyle = l.kind === "bar" ? UI.barLine : l.kind === "beat" ? UI.beatLine : UI.subLine;
      ctx.fillRect(x, y0, 1, y1 - y0);
    }
  }
}
