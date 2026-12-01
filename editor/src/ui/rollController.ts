// ピアノロール(Canvas)の描画と操作。
//   上: 小節の目盛り(クリックで再生位置)+ coverage の帯
//   左: 鍵盤と、各行の周波数・12 平均律との差(セント)
//   中: 音符(行 = tuning.keys の鍵。鳴らない鍵は出さない)
//   下: 強さのレーン(音符ごとの棒)、サスティンのペダルのレーン

import { setPedalFrom, setPedalRange, pedalSteps, pedalValueAt } from "../model/pedal";
import { isBlackKey, keyName, nextNoteId } from "../model/notes";
import { MeterMap } from "../model/meter";
import { projectEndBeat, setPedalPoints, upsertNotes } from "../model/project";
import {
  BPM_MAX,
  BPM_MIN,
  METER_DEN_MAX,
  METER_NUM_MAX,
  cleanTempo,
  clampBpm,
  deleteMeterPoint,
  deleteTempoPoint,
  moveMeterPoint,
  moveTempoPoint,
  setMeterPoint,
  setTempoPoint,
  validMeterPart,
} from "../model/timeline";
import { KEY_MAX, KEY_MIN, type BendPoint, type Note, type PedalName, type Project } from "../model/types";
import { addBendPoint, bendAt, cleanBend, deleteBendPoint, eraseBend, moveBendPoint, setBend } from "../model/bend";
import { keyPitch, notePitch, noteStringOf, placePitch, snapPitch, stringAt } from "../model/pitchGrid";
import type { KeyInfo, NoteState } from "../engine/messages";
import { LANE_H_DEFAULT, type EditorStore, type LaneKind } from "../store";
import { COVERAGE_STYLES, NOTE_STYLES, PIX_FONT, UI } from "./colors";

export const LEFT = 172;
const KEY_W = 38;
/** 目盛り: 上の LOOP_H はループの帯、その下が小節番号(クリックで再生位置) */
const LOOP_H = 10;
const RULER_H = 30;
const COVER_H = 8;
/** 拍子のトラック(小節の頭に「7/8」の印) */
const METER_Y = RULER_H + COVER_H;
const METER_H = 20;
/** テンポのトラック(階段状の bpm) */
const TEMPO_Y = METER_Y + METER_H;
const TEMPO_H = 46;
const TOP = TEMPO_Y + TEMPO_H;
const TEMPO_PAD = 7;
const TEMPO_HIT = 6;
/** 下のレーン(強さ・ペダル・ピッチベンド)。上に出し入れの帯(LANE_BAR_H)。レーンの高さはレーンごと(store.laneHeight)*/
const LANE_BAR_H = 24;
/** ピッチベンドを塗るときの点の間隔(拍) */
/** ピッチベンドの点をつかめる距離 [px] */
const BEND_HIT = 6;
const SEP = 4;
/** 行の高さの既定(Ctrl+ホイールで 6〜40 px) */
const ROW_H_DEFAULT = 14;
const EDGE_PX = 6;

type Drag =
  | { kind: "create"; base: Project; note: Note; x0: number; moved: boolean }
  | { kind: "move"; base: Project; anchor: Note; orig: Note[]; beat0: number; y0: number; x0: number; lastPitch: number; moved: boolean; clickedSelected: boolean }
  | { kind: "resize"; base: Project; anchor: Note; orig: Note[]; beat0: number; x0: number; moved: boolean }
  /** レーンの上の縁をドラッグして高さを変える */
  | { kind: "laneSize"; lane: LaneKind; y0: number; h0: number }
  | { kind: "select"; x0: number; y0: number; x1: number; y1: number; base: Set<string>; right?: boolean; hit?: string | null }
  /** 強さの棒をドラッグ(group の強さを、つかんだ棒の動いた分だけ変える) */
  | { kind: "vel"; base: Project; top: number; group: Note[]; v0: number }
  /** ループの帯をドラッグ(動かさずに離したら入り切り) */
  | { kind: "loop"; b0: number; moved: boolean }
  | { kind: "pedal"; base: Project; name: PedalName; top: number; b0: number; x0: number; erase: boolean; moved: boolean }
  /** ピッチベンドを塗る(右ボタンは消す)。painted = 塗った点(拍 → セント) */
  /** ピッチベンドの点を動かす(置いたばかりの点も)。pts = つかんだときの並び、index = 動かす点 */
  | { kind: "bendPt"; base: Project; pts: BendPoint[]; index: number; top: number; range: number; x0: number; y0: number; moved: boolean }
  /** ピッチベンドを右ドラッグで消す([lo, hi] の点を消す) */
  | { kind: "bendErase"; base: Project; b0: number }
  | { kind: "seek" }
  /** テンポの点を動かす(beat 0 の点と、段の横線をつかんだときは bpm だけ) */
  | { kind: "tempo"; base: Project; beat: number; bpm0: number; x0: number; y0: number; lockBeat: boolean; moved: boolean; range: [number, number] }
  /** 拍子の印を別の小節へ動かす。動かさずに離したら打ち直しの欄を出す */
  | { kind: "meter"; base: Project; bar: number; x0: number; moved: boolean; isNew: boolean };

/** トラックの数の入力欄(Canvas の上に重ねる) */
interface FieldEditor {
  el: HTMLDivElement;
  close: (commit: boolean) => void;
}

export class RollController {
  private ctx: CanvasRenderingContext2D;
  private w = 0;
  private h = 0;
  private dpr = 1;
  scrollBeat = 0;
  pxPerBeat = 48;
  /** 1 鍵(半音)の行の高さ [px]。Ctrl+ホイールで変える */
  rowH = ROW_H_DEFAULT;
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
  private field: FieldEditor | null = null;
  /** テンポのトラックの縦の範囲(ドラッグ中は固定する) */
  private tempoRange: [number, number] | null = null;
  /** レーンの位置が変わった(画面の部品を置き直す) */
  onLayout: (() => void) | null = null;
  private layoutSig = "";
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
    canvas.addEventListener("pointerleave", this.onLeave);
    canvas.addEventListener("pointermove", this.onMove);
    canvas.addEventListener("pointerup", this.onUp);
    canvas.addEventListener("pointercancel", this.onCancel);
    canvas.addEventListener("wheel", this.onWheel, { passive: false });
    canvas.addEventListener("dblclick", this.onDblClick);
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
    this.canvas.removeEventListener("dblclick", this.onDblClick);
    this.canvas.removeEventListener("pointerleave", this.onLeave);
    this.field?.close(false);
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

  /** 下のレーンの高さの合計(しまっていれば 0) */
  private get lanesH(): number {
    if (!this.store.lanesOpen) return 0;
    return this.store.lanes.reduce((s, k) => s + this.store.laneHeight(k) + SEP, 0);
  }
  private get gridBottom(): number {
    return this.h - this.lanesH - LANE_BAR_H;
  }
  /** 出し入れの帯の上端 */
  get laneBarTop(): number {
    return this.gridBottom;
  }
  /** 出ているレーンの位置(上から)。画面の左の列のプルダウン・ボタンもこれに合わせて置く */
  laneLayout(): { i: number; kind: LaneKind; top: number; h: number }[] {
    if (!this.store.lanesOpen) return [];
    let t = this.gridBottom + LANE_BAR_H;
    return this.store.lanes.map((kind, i) => {
      const h = this.store.laneHeight(kind);
      const l = { i, kind, top: t, h };
      t += h + SEP;
      return l;
    });
  }
  private laneAt(y: number): { i: number; kind: LaneKind; top: number; h: number } | null {
    return this.laneLayout().find((l) => y >= l.top + 3 && y < l.top + l.h) ?? null;
  }
  /** 高さを変えるつまみ(レーンの上の縁とその上のすき間)の上なら、そのレーン。レーンは下から積むので、上の縁を上へ引くと高くなる */
  private laneEdgeAt(y: number): { kind: LaneKind; h: number } | null {
    const l = this.laneLayout().find((l) => y >= l.top - SEP - 1 && y < l.top + 3);
    return l ? { kind: l.kind, h: l.h } : null;
  }
  /** レーンの中で値を描く範囲 [上, 下] */
  private laneInner(top: number): [number, number] {
    const l = this.laneLayout().find((l) => l.top === top);
    return [top + 7, top + (l?.h ?? LANE_H_DEFAULT) - 5];
  }
  private velOfY(y: number, top: number): number {
    const [t, b] = this.laneInner(top);
    return Math.round(Math.min(127, Math.max(1, ((b - y) / (b - t)) * 127)));
  }
  /** ピッチベンドのレーン: y ↔ セント(真ん中 = 0、上下の端 = ±範囲) */
  private bendOfY(y: number, top: number, range: number): number {
    const [t, b] = this.laneInner(top);
    const mid = (t + b) / 2;
    if (Math.abs(y - mid) < 4) return 0; // 真ん中の近くは 0 に吸い付く
    return Math.round(Math.max(-range, Math.min(range, ((mid - y) / ((b - t) / 2)) * range)));
  }
  private yOfBend(c: number, top: number, range: number): number {
    const [t, b] = this.laneInner(top);
    return (t + b) / 2 - (c / range) * ((b - t) / 2);
  }

  /**
   * 行 = 88 鍵(普通のピアノ。高い音が上)。音律の表(tuning.keys)にない鍵は silent にして淡く描く。
   * 縦の軸は名目の高さ(pitchGrid.ts)。行 i の真ん中 = 鍵 KEY_MAX − i の 12 平均律の高さ
   */
  private rows(): (KeyInfo & { silent?: boolean })[] {
    const byKey = new Map(this.store.keys.map((k) => [k.key, k]));
    const out: (KeyInfo & { silent?: boolean })[] = [];
    for (let k = KEY_MAX; k >= KEY_MIN; k--) {
      out.push(byKey.get(k) ?? { key: k, f0: 440 * 2 ** ((k - 69) / 12), cents_from_12tet: 0, silent: this.store.keys.length > 0 });
    }
    return out;
  }


  xOf(beat: number): number {
    return LEFT + (beat - this.scrollBeat) * this.pxPerBeat;
  }
  beatOf(x: number): number {
    return this.scrollBeat + (x - LEFT) / this.pxPerBeat;
  }
  private yOfRow(i: number): number {
    return TOP + i * this.rowH - this.scrollY;
  }
  private rowOfY(y: number): number {
    return Math.floor((y - TOP + this.scrollY) / this.rowH);
  }
  /** 名目の高さ(鍵の番号の小数)→ y(行の真ん中が鍵の 12 平均律の高さ) */
  /** 鍵の行の真ん中の y と、描いている範囲の幅・高さ(鍵盤の右に弦を開くとき使う) */
  keyCenterY(k: number): number {
    return this.yOfPitch(k);
  }
  /** 名目の高さの y(鍵 + cents/100 のような小数の高さ) */
  pitchCenterY(p: number): number {
    return this.yOfPitch(p);
  }
  get size(): { w: number; h: number; top: number; bottom: number } {
    return { w: this.w, h: this.h, top: TOP, bottom: this.gridBottom };
  }
  private yOfPitch(p: number): number {
    return TOP + (KEY_MAX - p) * this.rowH + this.rowH / 2 - this.scrollY;
  }
  private pitchOfY(y: number): number {
    return KEY_MAX - (y - TOP + this.scrollY - this.rowH / 2) / this.rowH;
  }
  /** y の高さを置ける高さにする(Alt で格子を外して 1 ¢ 刻み) */
  private pitchAt(y: number, free: boolean): number {
    const p = Math.min(KEY_MAX + 0.5, Math.max(KEY_MIN - 0.5, this.pitchOfY(y)));
    return free ? Math.round(p * 100) / 100 : snapPitch(p, this.store.pitchCtx);
  }

  private visibleBeats(): [number, number] {
    return [this.scrollBeat, this.beatOf(this.w)];
  }

  private maxScrollY(): number {
    return Math.max(0, this.rows().length * this.rowH - (this.gridBottom - TOP));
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

  /** クリックで置く音符の長さ: 吸着の刻み(グリッドの最小単位)。吸着がオフなら 16 分。前の音符の長さは引き継がない */
  private placeLen(): number {
    return this.store.snap ?? 1 / 4;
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
    const ctx = this.store.pitchCtx;
    const notes = this.store.project.notes;
    for (let i = notes.length - 1; i >= 0; i--) {
      const n = notes[i];
      // 当たりは音符の真ん中から ±(this.rowH / 2 − 1.5) px。行の境目の線の上は空ける(四分音を隣に置けるように)
      if (Math.abs(this.yOfPitch(notePitch(n, ctx)) - y) > this.rowH / 2 - 1.5) continue;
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
    // 入力欄を開いたまま Canvas を押した(Canvas はフォーカスを取らないので、ここで確定する)
    if (this.field) {
      this.field.close(true);
      if (this.field) return; // 読めない値で開いたまま
    }
    this.store.unlockAudio();
    this.canvas.setPointerCapture(e.pointerId);
    const store = this.store;
    const project = store.project;

    // 拍子のトラック: 小節をクリックでその小節から拍子を変える。印は左右にドラッグで動かす。右クリックで消す
    if (y >= METER_Y && y < TEMPO_Y && x >= LEFT) {
      const hit = this.hitMeter(x);
      if (e.button === 2) {
        if (hit) store.apply(deleteMeterPoint(project, hit.bar));
        return;
      }
      if (hit) {
        store.beginGesture();
        this.drag = { kind: "meter", base: project, bar: hit.bar, x0: x, moved: false, isNew: false };
      } else {
        const bar = store.meter.barAt(Math.max(0, this.beatOf(x))).bar;
        this.drag = { kind: "meter", base: project, bar, x0: x, moved: false, isNew: true };
      }
      return;
    }
    // テンポのトラック: 何もないところに点を置く。点・段をドラッグで動かす。右クリックで消す
    if (y >= TEMPO_Y && y < TOP && x >= LEFT) {
      const range = this.tempoRangeNow();
      const hit = this.hitTempo(x, y);
      if (e.button === 2) {
        if (hit && hit.kind === "point") store.apply(deleteTempoPoint(project, hit.beat));
        return;
      }
      store.beginGesture();
      if (hit) {
        this.drag = {
          kind: "tempo", base: project, beat: hit.beat, bpm0: hit.bpm, x0: x, y0: y,
          lockBeat: hit.kind === "segment" || hit.beat === 0, moved: false, range,
        };
      } else {
        const beat = Math.max(0, this.snap(this.beatOf(x)));
        const bpm = Math.round(this.bpmOfY(y, range));
        const next = setTempoPoint(project, beat, bpm);
        store.apply(next);
        this.drag = { kind: "tempo", base: next, beat, bpm0: bpm, x0: x, y0: y, lockBeat: beat === 0, moved: true, range };
      }
      this.tempoRange = range;
      return;
    }
    // 目盛りの上の帯: ドラッグでループの範囲。動かさずにクリックで入り切り
    if (y < LOOP_H + 1 && x >= LEFT) {
      this.drag = { kind: "loop", b0: Math.max(0, this.snap(this.beatOf(x))), moved: false };
      return;
    }
    // 上の目盛り: 再生位置
    if (y < METER_Y && x >= LEFT) {
      this.drag = { kind: "seek" };
      if (!store.playing) store.seek(this.snap(this.beatOf(x)));
      return;
    }
    // レーンの上の縁: 上下にドラッグで高さを変える(鍵盤の列の下でも)
    const edge = this.laneEdgeAt(y);
    if (edge) {
      this.drag = { kind: "laneSize", lane: edge.kind, y0: y, h0: edge.h };
      return;
    }
    // 下のレーン
    const lane = x >= LEFT ? this.laneAt(y) : null;
    if (y >= this.gridBottom && !lane) return; // 出し入れの帯・レーンの間・左の列
    // 強さのレーン: いちばん近い音符の棒をつかむ(選んでいる音符の棒なら、選んだ音符をまとめて)
    if (lane && lane.kind === "velocity") {
      let best: Note | null = null;
      let bd = 8;
      for (const n of project.notes) {
        const dx = Math.abs(this.xOf(n.beat) + 1 - x);
        if (dx < bd || (best && dx === bd && store.selection.has(n.id))) {
          bd = dx;
          best = n;
        }
      }
      if (!best) return;
      const group = store.selection.has(best.id) ? project.notes.filter((n) => store.selection.has(n.id)) : [best];
      if (!store.selection.has(best.id)) store.setSelection([best.id]);
      store.beginGesture();
      this.drag = { kind: "vel", base: project, top: lane.top, group, v0: best.vel };
      this.applyVel(y);
      return;
    }
    // ペダルのレーン(サスティン・ソフト・ソステヌート)
    if (lane && (lane.kind === "sustain" || lane.kind === "soft" || lane.kind === "sostenuto")) {
      store.beginGesture();
      this.drag = { kind: "pedal", base: project, name: lane.kind, top: lane.top, b0: this.beatOf(x), x0: x, erase: e.button === 2, moved: false };
      this.applyPedal(x, y);
      return;
    }
    // ピッチベンドのレーン: 点を置いて直線でつなぐ。クリックで点を足し(そのままドラッグで動かせる)、点をドラッグで動かす。
    // 点がある拍にもう 1 つ足すと 2 点になり、その拍で垂直に飛ぶ。右クリックで点を消す。右ドラッグで範囲の点を消す
    if (lane && lane.kind === "bend") {
      const pts = cleanBend(project.bend ?? []);
      const hitI = this.hitBendPoint(x, y, lane.top);
      if (e.button === 2) {
        store.beginGesture();
        if (hitI !== null) {
          store.apply(setBend(project, deleteBendPoint(pts, hitI)));
          store.endGesture();
          return;
        }
        this.drag = { kind: "bendErase", base: project, b0: Math.max(0, this.beatOf(x)) };
        return;
      }
      const range = store.bendRange;
      store.beginGesture();
      if (hitI !== null) {
        this.drag = { kind: "bendPt", base: project, pts, index: hitI, top: lane.top, range, x0: x, y0: y, moved: false };
        return;
      }
      const added = addBendPoint(pts, this.bendBeat(x, e.altKey), this.bendOfY(y, lane.top, range));
      if (!added) {
        store.endGesture();
        return;
      }
      store.apply(setBend(project, added.pts));
      this.drag = { kind: "bendPt", base: project, pts: added.pts, index: added.index, top: lane.top, range, x0: x, y0: y, moved: true };
      return;
    }
    // 鍵盤: 試聴。Ctrl + クリックはその鍵の仕込みを PREP のタブで開く
    if (x < LEFT && y >= TOP && y < this.gridBottom) {
      const k = this.rows()[this.rowOfY(y)];
      if (k && (e.ctrlKey || e.metaKey)) {
        // クリックした高さに一番近い弦(格子の音律で鍵の境目なら、その間の弦。§8.13)
        const s = stringAt(this.pitchAt(y, false), store.pitchCtx);
        store.openPeek(s.key, s.cents);
      }
      else if (k) store.audition({ key: k.key, cents: 0, vel: store.defaultVel, beat: 0, len: 1 });
      return;
    }
    if (x < LEFT || y < TOP || y >= this.gridBottom) return;

    const hit = this.hitNote(x, y);
    const additive = e.shiftKey || e.ctrlKey || e.metaKey;

    // 右ボタン: ドラッグで範囲選択(Shift・Ctrl で今の選択に足す)。動かさずに離したら、音符の上ならその音符を選ぶ
    if (e.button === 2) {
      this.drag = {
        kind: "select", x0: x, y0: y, x1: x, y1: y, base: additive ? new Set(store.selection) : new Set(),
        right: true, hit: hit ? hit.note.id : null,
      };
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
        this.drag = { kind: "resize", base: project, anchor: n, orig, beat0: this.beatOf(x), x0: x, moved: false };
      } else {
        this.drag = {
          kind: "move", base: project, anchor: n, orig, beat0: this.beatOf(x), x0: x, y0: y,
          lastPitch: notePitch(n, store.pitchCtx), moved: false, clickedSelected: wasSelected && !additive,
        };
        store.audition(n);
      }
      return;
    }

    if (additive) {
      this.drag = { kind: "select", x0: x, y0: y, x1: x, y1: y, base: new Set(store.selection) };
      return;
    }

    // 何もないところ: 音符を足す(縦は置ける高さに吸着。Alt で 1 ¢ 刻み)
    const beat = Math.max(0, this.snap(this.beatOf(x), "floor"));
    const pitch = this.pitchAt(y, e.altKey);
    const len = this.placeLen();
    const at = placePitch(pitch, { beat, len }, project.notes, store.pitchCtx);
    const note: Note = {
      id: nextNoteId(project.notes),
      beat,
      len,
      key: at.key,
      cents: at.cents,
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
      this.updateReadout(x, y, e.altKey);
      return;
    }
    if (d.kind === "move" || d.kind === "create" || d.kind === "resize") this.updateReadout(x, y, e.altKey);
    switch (d.kind) {
      case "laneSize": {
        // 譜面が狭くなりすぎないように(譜面は 80 px は残す)
        const room = this.gridBottom - TOP - 80;
        store.setLaneHeight(d.lane, Math.min(d.h0 + (d.y0 - y), store.laneHeight(d.lane) + room));
        break;
      }
      case "seek":
        if (!store.playing) store.seek(this.snap(this.beatOf(x)));
        break;
      case "vel":
        this.applyVel(y);
        break;
      case "bendPt": {
        if (!d.moved && Math.abs(x - d.x0) <= 2 && Math.abs(y - d.y0) <= 2) break;
        d.moved = true;
        const step = this.snapStep() ?? 1 / 64;
        const next = moveBendPoint(d.pts, d.index, this.bendBeat(x, e.altKey), this.bendOfY(y, d.top, d.range), step);
        store.apply(setBend(d.base, next));
        break;
      }
      case "bendErase": {
        const b = Math.max(0, this.beatOf(x));
        store.apply(setBend(d.base, eraseBend(d.base.bend ?? [], Math.min(d.b0, b), Math.max(d.b0, b))));
        break;
      }
      case "loop": {
        const b = Math.max(0, this.snap(this.beatOf(x)));
        if (Math.abs(b - d.b0) > 1e-9) {
          d.moved = true;
          store.setLoop(Math.min(d.b0, b), Math.max(d.b0, b), true);
        }
        break;
      }
      case "tempo": {
        if (Math.abs(x - d.x0) > 3 || Math.abs(y - d.y0) > 3) d.moved = true;
        if (!d.moved) break;
        // 上下 = bpm(Shift で 0.1 刻み)、左右 = 位置(beat 0 の点と段の横線は動かさない)
        const [lo, hi] = d.range;
        const perPx = (hi - lo) / (TEMPO_H - 2 * TEMPO_PAD);
        const raw = d.bpm0 + (d.y0 - y) * perPx * (e.shiftKey ? 0.2 : 1);
        const bpm = e.shiftKey ? Math.round(raw * 10) / 10 : Math.round(raw);
        let to = d.beat;
        if (!d.lockBeat) {
          const b = this.beatOf(x) - this.beatOf(d.x0) + d.beat;
          to = this.snapStep() === null ? b : this.snap(b);
          // 最初の点(beat 0)には重ねない
          if (to <= 0) to = this.snapStep() ?? 1 / 16;
        }
        store.apply(moveTempoPoint(d.base, d.beat, to, bpm));
        break;
      }
      case "meter": {
        if (Math.abs(x - d.x0) > 4) d.moved = true;
        if (!d.moved || d.isNew || d.bar === 1) break;
        store.apply(moveMeterPoint(d.base, d.bar, this.nearestBarWithout(d.base, d.bar, x)));
        break;
      }
      case "pedal":
        if (Math.abs(x - d.x0) > 3) d.moved = true;
        this.applyPedal(x, y);
        break;
      case "create": {
        if (Math.abs(x - d.x0) > 4) d.moved = true;
        if (!d.moved) break;
        const end = this.snap(this.beatOf(x), "ceil");
        const len = Math.max(d.note.len, end - d.note.beat);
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
        // 縦: つかんだ音符の高さを置ける高さに合わせ、ほかの音符も同じだけ動かして、それぞれ置ける高さに合わせる
        // (Alt で格子を外して 1 ¢ 刻み)。高さ → 鍵 + cents は、ほかの音符とぶつからない鍵を選ぶ
        const ctx = store.pitchCtx;
        const free = e.altKey;
        const p0 = notePitch(d.anchor, ctx);
        const dy = (d.y0 - y) / this.rowH;
        const pTarget = free ? Math.round((p0 + dy) * 100) / 100 : snapPitch(p0 + dy, ctx);
        let dp = pTarget - p0;
        const pitches = d.orig.map((n) => notePitch(n, ctx));
        dp = Math.min(dp, KEY_MAX + 0.5 - Math.max(...pitches));
        dp = Math.max(dp, KEY_MIN - 0.5 - Math.min(...pitches));
        const ids = new Set(d.orig.map((n) => n.id));
        const others: Note[] = d.base.notes.filter((n) => !ids.has(n.id));
        const moved = d.orig.map((n, i) => {
          const beat = Math.max(0, n.beat + db);
          const raw = pitches[i] + dp;
          const pitch = free || n.id === d.anchor.id ? raw : snapPitch(raw, ctx);
          const at = placePitch(pitch, { beat, len: n.len }, others, ctx);
          const m = { ...n, beat, key: at.key, cents: at.cents };
          others.push(m);
          return m;
        });
        store.apply(upsertNotes(d.base, moved));
        const a = moved.find((n) => n.id === d.anchor.id)!;
        const ap = notePitch(a, ctx);
        if (Math.abs(ap - d.lastPitch) > 1e-6) {
          d.lastPitch = ap;
          store.audition(a);
        }
        break;
      }
      case "resize": {
        // 3 px 動かすまでは変えない(つかんだだけで長さが跳ばないように)
        if (!d.moved && Math.abs(x - d.x0) <= 3) break;
        d.moved = true;
        const raw = this.beatOf(x) - d.beat0;
        const endRaw = d.anchor.beat + d.anchor.len + raw;
        const step = this.snapStep();
        let newLen: number;
        if (step === null) newLen = Math.max(1 / 64, endRaw - d.anchor.beat);
        else {
          // 終わりはグリッドの線に吸着。始まりが線の間(今の刻みより細かい位置)にあっても、
          // 始まりより後の最初の線までは縮められる(刻みより短くなってよい)
          const first = this.snap(d.anchor.beat + 1e-6, "ceil");
          const end = Math.max(first, this.snap(endRaw));
          newLen = end - d.anchor.beat;
        }
        const dl = newLen - d.anchor.len;
        const changed = d.orig.map((n) => ({ ...n, len: Math.max(Math.min(n.len, 1 / 64), n.len + dl, 1 / 64) }));
        store.apply(upsertNotes(d.base, changed));
        break;
      }
      case "select": {
        d.x1 = x;
        d.y1 = y;
        const b0 = this.beatOf(Math.min(d.x0, d.x1));
        const b1 = this.beatOf(Math.max(d.x0, d.x1));
        const pHi = this.pitchOfY(Math.min(d.y0, d.y1)) + 0.5;
        const pLo = this.pitchOfY(Math.max(d.y0, d.y1)) - 0.5;
        const ctx = store.pitchCtx;
        const sel = new Set(d.base);
        for (const n of store.project.notes) {
          const p = notePitch(n, ctx);
          if (p < pLo || p > pHi) continue;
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
      case "create":
        store.endGesture();
        break;
      case "laneSize":
        break;
      case "move":
        // 複数選んだうちの1つをクリックしただけなら、それだけを選ぶ
        if (!d.moved && d.clickedSelected && store.selection.size > 1) store.setSelection([d.anchor.id]);
        store.endGesture();
        break;
      case "resize":
      case "pedal":
      case "vel":
      case "bendPt":
      case "bendErase":
        store.endGesture();
        break;
      case "tempo":
        this.tempoRange = null;
        store.endGesture();
        break;
      case "meter":
        if (!d.isNew) store.endGesture();
        // 動かさずに離した: その小節の拍子を打つ欄を出す(新しい印なら、いま効いている拍子から)
        if (!d.moved) this.openMeterField(d.bar);
        break;
      case "select":
        if (d.right && Math.hypot(d.x1 - d.x0, d.y1 - d.y0) < 3) {
          const sel = new Set(d.base);
          if (d.hit) sel.add(d.hit);
          store.setSelection(sel);
        }
        this.dirty = true;
        break;
      case "loop": {
        const lp = store.loop;
        if (!d.moved && d.b0 >= lp.a && d.b0 <= lp.b) store.setLoop(lp.a, lp.b, !lp.on);
        break;
      }
    }
  };

  private onCancel = (): void => {
    const d = this.drag;
    if (d && d.kind !== "select" && d.kind !== "seek" && d.kind !== "loop" && d.kind !== "laneSize" && !(d.kind === "meter" && d.isNew)) this.store.endGesture();
    this.drag = null;
    this.tempoRange = null;
    this.dirty = true;
  };

  private onLeave = (): void => {
    if (!this.drag) this.store.setReadout("");
  };

  /**
   * 下の帯の読み出し(試作と同じ): 音符の上なら、その音の高さ・周波数・鍵 + セント・強さ・時刻・長さ・仕込み。
   * 何もないところなら、置ける高さ(Alt で 1 ¢ 刻み)とその周波数・時刻
   */
  private updateReadout(x: number, y: number, free: boolean): void {
    const store = this.store;
    if (x < LEFT || y < TOP || y >= this.gridBottom) {
      store.setReadout("");
      return;
    }
    const ctx = store.pitchCtx;
    const hit = this.hitNote(x, y);
    const fmtC = (c: number) => `${c >= 0 ? "+" : "−"}${Math.abs(Math.round(c * 10) / 10)}`;
    const label = (p: number) => {
      // ちょうど真ん中(四分音)は下の音名 + 50 ¢(鍵の選び方と同じ)
      const k = Math.floor(p + 0.5 - 1e-9);
      const c = (p - k) * 100;
      return `${keyName(k)}${Math.abs(c) >= 0.05 ? ` ${fmtC(c)}¢` : ""}`;
    };
    const hz = (key: number, cents: number) => {
      const k = store.keyInfo(key);
      const f0 = k ? k.f0 : 440 * 2 ** ((key - 69) / 12);
      return f0 * 2 ** (cents / 1200);
    };
    const when = (beat: number) => {
      const bar = store.meter.barAt(beat);
      return `${bar.bar} 小節 ${((beat - bar.start) / (4 / bar.den) + 1).toFixed(2)} 拍`;
    };
    if (hit) {
      const n = hit.note;
      const pp = (store.preps?.keys.find((k) => k.key === n.key)?.items ?? []).map((q) => `${q.object} @ ${q.pos.toFixed(2)}`).join(", ");
      store.setReadout(
        `${label(notePitch(n, ctx))} · ${hz(n.key, n.cents).toFixed(2)} Hz · 鍵 ${keyName(n.key)}${Math.abs(n.cents) >= 0.01 ? ` を ${fmtC(n.cents)}¢` : ""}` +
          ` · 強さ ${n.vel} · ${when(n.beat)} · 長さ ${Math.round(n.len * 1000) / 1000} 拍${pp ? ` · 仕込み ${pp}` : ""}`,
      );
      return;
    }
    const p = this.pitchAt(y, free);
    const at = placePitch(p, { beat: 0, len: 0 }, [], ctx);
    store.setReadout(`${label(p)} · ${hz(at.key, at.cents).toFixed(2)} Hz · ${when(Math.max(0, this.beatOf(x)))}`);
  }

  /** ダブルクリック: テンポの点の bpm を打つ */
  private onDblClick = (e: MouseEvent): void => {
    const r = this.canvas.getBoundingClientRect();
    const x = e.clientX - r.left;
    const y = e.clientY - r.top;
    if (y >= TEMPO_Y && y < TOP && x >= LEFT) {
      const hit = this.hitTempo(x, y);
      if (hit) this.openTempoField(hit.beat);
    }
  };

  // ------------------------------------------------------------ テンポ・拍子のトラック

  /** テンポのトラックの縦の範囲 [lo, hi](bpm) */
  private tempoRangeNow(): [number, number] {
    if (this.tempoRange) return this.tempoRange;
    const bpms = this.store.tempo.segments.map((s) => s.bpm);
    let lo = Math.min(...bpms);
    let hi = Math.max(...bpms);
    const span = Math.max(40, (hi - lo) * 0.3);
    lo = Math.max(BPM_MIN - 1, Math.floor((lo - span / 2) / 10) * 10);
    hi = Math.min(BPM_MAX, Math.ceil((hi + span / 2) / 10) * 10);
    return [lo, hi];
  }

  private yOfBpm(bpm: number, [lo, hi]: [number, number]): number {
    const t = (bpm - lo) / (hi - lo);
    return TEMPO_Y + TEMPO_H - TEMPO_PAD - t * (TEMPO_H - 2 * TEMPO_PAD);
  }

  private bpmOfY(y: number, [lo, hi]: [number, number]): number {
    const t = (TEMPO_Y + TEMPO_H - TEMPO_PAD - y) / (TEMPO_H - 2 * TEMPO_PAD);
    return clampBpm(lo + t * (hi - lo));
  }

  /** テンポの点(丸)か、段の横線(その段の始まりの点)に当たったか */
  private hitTempo(x: number, y: number): { kind: "point" | "segment"; beat: number; bpm: number } | null {
    const segs = this.store.tempo.segments;
    const range = this.tempoRangeNow();
    for (let i = segs.length - 1; i >= 0; i--) {
      const s = segs[i];
      if (Math.hypot(this.xOf(s.beat) - x, this.yOfBpm(s.bpm, range) - y) <= TEMPO_HIT) return { kind: "point", beat: s.beat, bpm: s.bpm };
    }
    const beat = this.beatOf(x);
    for (let i = segs.length - 1; i >= 0; i--) {
      const s = segs[i];
      if (s.beat > beat) continue;
      if (Math.abs(this.yOfBpm(s.bpm, range) - y) <= 4) return { kind: "segment", beat: s.beat, bpm: s.bpm };
      return null;
    }
    return null;
  }

  /** 拍子の印に当たったか(印は小節の頭から右に文字の幅だけ) */
  private hitMeter(x: number): { bar: number } | null {
    this.ctx.font = `11px ${PIX_FONT}`;
    for (const s of this.store.meter.segments) {
      const x0 = this.xOf(s.beat);
      const w = this.ctx.measureText(`${s.num}/${s.den}`).width + 12;
      if (x >= x0 - 3 && x <= x0 + w) return { bar: s.bar };
    }
    return null;
  }

  /** bar の印を除いた拍子で数えて、x にいちばん近い小節線の小節(2 以上) */
  private nearestBarWithout(base: Project, bar: number, x: number): number {
    const meter = new MeterMap(deleteMeterPoint(base, bar).meter);
    const beat = Math.max(0, this.beatOf(x));
    const info = meter.barAt(beat);
    const b = beat - info.start > info.barBeats / 2 ? info.bar + 1 : info.bar;
    return Math.max(2, b);
  }

  /** Canvas の上に入力欄を出す。Enter・外を押すと確定、Esc でやめる */
  private openField(x: number, y: number, build: (box: HTMLDivElement) => HTMLInputElement[], commit: () => boolean): void {
    this.field?.close(true);
    const parent = this.canvas.parentElement;
    if (!parent) return;
    const box = document.createElement("div");
    box.className = "track-field";
    Object.assign(box.style, {
      position: "absolute",
      left: `${Math.round(Math.min(Math.max(LEFT, x), this.w - 190))}px`,
      top: `${Math.round(y)}px`,
      zIndex: "5",
      display: "flex",
      alignItems: "center",
      gap: "4px",
      padding: "4px 8px",
      background: "var(--case)",
      border: "1px solid var(--text)",
      borderRadius: "0",
      boxShadow: "0 4px 14px rgba(0,0,0,0.08)",
      fontFamily: "var(--pix)",
      fontSize: "12px",
      color: "var(--text)",
    } satisfies Partial<CSSStyleDeclaration>);
    const inputs = build(box);
    parent.appendChild(box);
    let closed = false;
    const close = (doCommit: boolean) => {
      if (closed) return;
      if (doCommit && !commit()) {
        // 読めない値: 赤くして開いたままにする
        inputs.forEach((i) => (i.style.borderColor = "var(--red)"));
        inputs[0].focus();
        return;
      }
      closed = true;
      box.remove();
      if (this.field?.el === box) this.field = null;
      this.dirty = true;
    };
    for (const inp of inputs) {
      Object.assign(inp.style, {
        width: "46px",
        font: "inherit",
        fontSize: "13px",
        color: "var(--text)",
        background: "transparent",
        border: "1px solid var(--hair)",
        borderRadius: "0",
        padding: "1px 4px",
        textAlign: "right",
      } satisfies Partial<CSSStyleDeclaration>);
      inp.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Enter") close(true);
        else if (e.key === "Escape") close(false);
        else if (e.key === "/" && inputs.length > 1 && inp === inputs[0]) {
          // 「7/8」と続けて打てるように、/ で分母の欄へ
          e.preventDefault();
          inputs[1].focus();
          inputs[1].select();
        }
      });
    }
    // 欄の外を押したら確定(欄の中の移動では閉じない)
    box.addEventListener("focusout", (e) => {
      const next = e.relatedTarget as Node | null;
      if (next && box.contains(next)) return;
      setTimeout(() => close(true), 0);
    });
    this.field = { el: box, close };
    inputs[0].focus();
    inputs[0].select();
  }

  private makeInput(value: string, title: string): HTMLInputElement {
    const inp = document.createElement("input");
    inp.type = "text";
    inp.inputMode = "decimal";
    inp.value = value;
    inp.title = title;
    inp.spellcheck = false;
    return inp;
  }

  /** 拍子の欄: 分子 / 分母を直接打つ(どちらも 1〜64 の整数) */
  private openMeterField(bar: number): void {
    const store = this.store;
    const info = store.meter.barAt(store.meter.barStartBeat(bar));
    const exists = store.meter.segments.some((s) => s.bar === bar);
    let num!: HTMLInputElement;
    let den!: HTMLInputElement;
    this.openField(
      this.xOf(info.start) - 6,
      METER_Y + METER_H - 1,
      (box) => {
        const label = document.createElement("span");
        label.textContent = `BAR ${bar}`;
        label.style.letterSpacing = "0.14em";
        label.style.color = "var(--dim)";
        num = this.makeInput(String(info.num), `分子(1〜${METER_NUM_MAX})。/ で分母へ。「7/8」と続けて打ってもよい`);
        den = this.makeInput(String(info.den), `分母(1〜${METER_DEN_MAX})`);
        // 「7/8」を貼り付けた・まとめて入った: / の後ろを分母の欄へ
        num.addEventListener("input", () => {
          const m = num.value.replace(/[／]/g, "/").match(/^\s*(\d*)\s*\/\s*(\d*)\s*$/);
          if (!m) return;
          num.value = m[1];
          if (m[2]) den.value = m[2];
          den.focus();
          if (!m[2]) den.select();
        });
        const slash = document.createElement("span");
        slash.textContent = "/";
        box.append(label, num, slash, den);

        return [num, den];
      },
      () => {
        const n = Number(num.value.trim());
        const d = Number(den.value.trim());
        if (!validMeterPart(n, METER_NUM_MAX) || !validMeterPart(d, METER_DEN_MAX)) return false;
        // 今と同じ拍子を新しく置くだけなら何もしない
        if (!exists && n === info.num && d === info.den) return true;
        store.apply(setMeterPoint(store.project, bar, n, d));
        return true;
      },
    );
  }

  /** テンポの欄: その点の bpm を打つ */
  private openTempoField(beat: number): void {
    const store = this.store;
    const pt = cleanTempo(store.project.tempo).find((q) => Math.abs(q.beat - beat) < 1e-9);
    if (!pt) return;
    let inp!: HTMLInputElement;
    const range = this.tempoRangeNow();
    this.openField(
      this.xOf(beat) - 6,
      Math.min(TOP - 2, this.yOfBpm(pt.bpm, range) + 8),
      (box) => {
        const label = document.createElement("span");
        label.textContent = "♩ =";
        inp = this.makeInput(String(pt.bpm), `bpm(${BPM_MIN}〜${BPM_MAX}、4 分音符 / 分)`);
        inp.style.width = "62px";
        box.append(label, inp);
        return [inp];
      },
      () => {
        const v = Number(inp.value.trim());
        if (!Number.isFinite(v) || v < BPM_MIN || v > BPM_MAX) return false;
        store.apply(setTempoPoint(store.project, beat, v));
        return true;
      },
    );
  }

  /** ピッチベンドの点の拍: 吸着の刻みに(Alt で外して 1/64 拍) */
  private bendBeat(x: number, free: boolean): number {
    const b = Math.max(0, this.beatOf(x));
    if (free || this.snapStep() === null) return Math.round(b * 64) / 64;
    return Math.max(0, this.snap(b));
  }

  /** ピッチベンドのレーンで (x, y) に一番近い点の番号(BEND_HIT px より遠ければ null)。2 点の拍では上下で近いほう */
  private hitBendPoint(x: number, y: number, top: number): number | null {
    const pts = cleanBend(this.store.project.bend ?? []);
    const range = this.store.bendRange;
    let best: number | null = null;
    let bd = BEND_HIT;
    pts.forEach(([b, v], i) => {
      const d = Math.hypot(this.xOf(b) - x, this.yOfBend(v, top, range) - y);
      if (d <= bd) {
        bd = d;
        best = i;
      }
    });
    return best;
  }

  private applyVel(y: number): void {
    const d = this.drag;
    if (!d || d.kind !== "vel") return;
    const v = this.velOfY(y, d.top);
    const dv = v - d.v0;
    const changed = d.group.map((n) => ({ ...n, vel: Math.min(127, Math.max(1, Math.round(n.vel + dv))) }));
    this.store.apply(upsertNotes(d.base, changed));
  }

  private applyPedal(x: number, y: number): void {
    const d = this.drag;
    if (!d || d.kind !== "pedal") return;
    const [top, bottom] = this.laneInner(d.top);
    let v = (bottom - y) / (bottom - top);
    v = Math.round(Math.min(1, Math.max(0, v)) * 20) / 20;
    if (d.erase) v = 0;
    const base = d.base.pedals[d.name];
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
    this.store.apply(setPedalPoints(d.base, d.name, pts));
  }

  /**
   * ホイール(試作 docs/mockups/roll.html と同じ。Studio One に合わせた):
   *   ホイール = 縦に送る / Shift+ホイール・サイドホイール = 横に送る
   *   Ctrl+ホイール = 縦の拡大 / Ctrl+Shift+ホイール・Ctrl+サイドホイール = 横の拡大(どちらもマウスの位置を中心に)
   *   Alt+ホイール = 選んだ音符の強さ
   */
  private onWheel = (e: WheelEvent): void => {
    e.preventDefault();
    const { x, y } = this.local(e);
    const side = Math.abs(e.deltaX) > Math.abs(e.deltaY); // サイドホイール(横の回転)。Shift+ホイールを横にするブラウザもある
    const d = side ? e.deltaX : e.deltaY;
    if ((e.ctrlKey || e.metaKey) && (side || e.shiftKey)) {
      const b = this.beatOf(Math.max(x, LEFT));
      this.pxPerBeat = Math.min(480, Math.max(6, this.pxPerBeat * Math.exp(-d * 0.0015)));
      this.scrollBeat = b - (Math.max(x, LEFT) - LEFT) / this.pxPerBeat;
    } else if (e.ctrlKey || e.metaKey) {
      // マウスの下の高さを動かさない
      const ya = Math.min(this.gridBottom, Math.max(TOP, y));
      const p = this.pitchOfY(ya);
      this.rowH = Math.min(40, Math.max(6, this.rowH * Math.exp(-d * 0.0015)));
      this.scrollY = (KEY_MAX - p) * this.rowH + this.rowH / 2 - (ya - TOP);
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
    } else if (e.shiftKey || side) {
      this.scrollBeat += (e.deltaX || e.deltaY) / this.pxPerBeat;
    } else {
      this.scrollY += e.deltaY * 0.6;
    }
    this.clampScroll();
    this.dirty = true;
  };

  private updateCursor(x: number, y: number): void {
    let c = "default";
    if (y >= this.gridBottom && this.laneEdgeAt(y)) c = "row-resize";
    else if (y >= METER_Y && y < TEMPO_Y && x >= LEFT) c = this.hitMeter(x) ? "ew-resize" : "pointer";
    else if (y >= TEMPO_Y && y < TOP && x >= LEFT) {
      const hit = this.hitTempo(x, y);
      c = !hit ? "copy" : hit.kind === "segment" || hit.beat === 0 ? "ns-resize" : "move";
    } else if (y < TOP && x >= LEFT) c = "pointer";
    else if (y >= this.gridBottom && x >= LEFT) {
      const ln = this.laneAt(y);
      c = !ln ? "default" : ln.kind === "velocity" ? "ns-resize" : ln.kind === "bend" ? (this.hitBendPoint(x, y, ln.top) ? "move" : "copy") : "crosshair";
    }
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
    if (!n) return null;
    return { x0: this.xOf(n.beat), x1: this.xOf(n.beat + n.len), y: this.yOfPitch(notePitch(n, this.store.pitchCtx)) };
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
      this.scrollY = i * this.rowH - (this.gridBottom - TOP) / 2;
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

    const sig = `${this.w}|${this.h}|${this.gridBottom}|${store.lanes.join(",")}|${store.lanesOpen}`;
    if (sig !== this.layoutSig) {
      this.layoutSig = sig;
      this.clampScroll();
      queueMicrotask(() => this.onLayout?.());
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
      if (y + this.rowH < TOP || y > gb) return;
      ctx.fillStyle = k.silent ? UI.bg : isBlackKey(k.key) ? UI.gridBgBlack : UI.gridBg;
      ctx.fillRect(LEFT, y, w - LEFT, this.rowH);
      ctx.fillStyle = k.key % 12 === 0 ? UI.octaveLine : UI.rowLine;
      ctx.fillRect(LEFT, y + this.rowH - 1, w - LEFT, 1);
    });
    this.drawVLines(lines, TOP, gb);
    this.drawPitchGrid(TOP, gb);

    // 音符(縦は名目の高さ。音律でずれた鍵・cents の音は行の真ん中からずれる。四分音は行の境目の線の上)
    const pctx = store.pitchCtx;
    const status = store.status.notes;
    // 弦ごとの仕込み(§8.13。弦 = key + cents。12 音の音律では鍵)
    const sid = (p: number) => Math.round(p * 1000);
    const prepByString = new Map((store.preps?.keys ?? []).map((k) => [sid(keyPitch(k.key, pctx) + (k.cents ?? 0) / 100), k.items]));
    for (const n of project.notes) {
      const y = this.yOfPitch(notePitch(n, pctx)) - this.rowH / 2;
      if (y + this.rowH < TOP || y > gb) continue;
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
        ctx.fillRect(x0, y + 1, nw, this.rowH - 2);
        ctx.globalAlpha = 1;
      } else {
        ctx.fillStyle = UI.case;
        ctx.fillRect(x0, y + 1, nw, this.rowH - 2);
      }
      if (ns.stroke) {
        if (ns.dash) ctx.setLineDash([3, 2]);
        ctx.strokeStyle = ns.stroke;
        ctx.strokeRect(x0 + 0.5, y + 1.5, nw - 1, this.rowH - 3);
        ctx.setLineDash([]);
      }
      // 強さの棒(下の線の長さ)
      ctx.fillStyle = ns.onFill;
      ctx.globalAlpha = 0.6;
      ctx.fillRect(x0 + 1, y + this.rowH - 3, Math.max(1, (nw - 2) * (n.vel / 127)), 1);
      ctx.globalAlpha = 1;
      if (sel) {
        ctx.strokeStyle = UI.selected;
        ctx.lineWidth = 1.5;
        ctx.strokeRect(x0 + 0.75, y + 1.75, nw - 1.5, this.rowH - 3.5);
        ctx.lineWidth = 1;
      }
      // 仕込んだ鍵で鳴る音符: 末尾に物体の印(鍵盤と同じ)
      const pk = prepByString.get(sid(noteStringOf(n, pctx).pitch));
      if (pk && nw > 14 && this.rowH >= 7) prepMark(ctx, pk[0].kind, x0 + nw - 6, y + this.rowH / 2, Math.min(0.8, this.rowH / 14));
      if (nw > 34 && this.rowH >= 11) {
        ctx.fillStyle = ns.onFill;
        const c = Math.round(n.cents * 10) / 10;
        ctx.fillText(`${n.vel}${c ? ` ${c > 0 ? "+" : "−"}${Math.abs(c)}¢` : ""}`, x0 + 4, y + this.rowH / 2);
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

    // ---- 下のレーン(出し入れの帯 + 出ているレーン)
    this.drawLanes(lines, playing ? head : store.cursorBeat);

    // ---- 上の目盛りと coverage
    ctx.fillStyle = UI.ruler;
    ctx.fillRect(LEFT, 0, w - LEFT, METER_Y);
    ctx.save();
    ctx.beginPath();
    ctx.rect(LEFT, 0, w - LEFT, METER_Y);
    ctx.clip();
    // 小節番号は、狭いときは間引く(拍子のトラックの印は全部出す)
    let lastLabelX = -Infinity;
    for (const l of lines) {
      if (l.kind === "sub") continue;
      const x = Math.round(this.xOf(l.beat)) + 0.5;
      ctx.fillStyle = l.kind === "bar" ? UI.barLine : UI.beatLine;
      ctx.fillRect(x, l.kind === "bar" ? LOOP_H + 2 : RULER_H - 6, 1, l.kind === "bar" ? RULER_H - LOOP_H - 2 : 6);
      if (l.kind === "bar" && x - lastLabelX > 26) {
        ctx.fillStyle = UI.text;
        ctx.fillText(`${l.bar}`, x + 4, (LOOP_H + RULER_H) / 2);
        lastLabelX = x;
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
    // ループの帯(上の細い帯): 入っていれば赤、切れていれば灰
    const lp = store.loop;
    if (lp.b > lp.a) {
      const xa = Math.max(LEFT, this.xOf(lp.a));
      const xb = this.xOf(lp.b);
      if (xb > LEFT) {
        ctx.fillStyle = lp.on ? UI.red : UI.beatLine;
        ctx.fillRect(xa, 2, Math.max(2, xb - xa), LOOP_H - 4);
      }
    }
    ctx.fillStyle = UI.rowLine;
    ctx.fillRect(LEFT, LOOP_H, w - LEFT, 1);
    // 止まっているときの開始位置
    const cx = this.xOf(store.cursorBeat);
    ctx.fillStyle = UI.cursor;
    ctx.beginPath();
    ctx.moveTo(cx - 5, LOOP_H + 1);
    ctx.lineTo(cx + 5, LOOP_H + 1);
    ctx.lineTo(cx, LOOP_H + 9);
    ctx.closePath();
    ctx.fill();
    ctx.restore();

    this.drawMeterTrack(lines);
    this.drawTempoTrack(lines, playing ? head : store.cursorBeat);

    // ---- 再生位置の線
    const drawLine = (beat: number, color: string, width: number) => {
      const x = this.xOf(beat);
      if (x < LEFT || x > w) return;
      ctx.fillStyle = color;
      ctx.fillRect(Math.round(x - width / 2), TOP, width, h - TOP);
    };
    drawLine(store.cursorBeat, UI.cursorLine, 1);
    if (playing) drawLine(head, UI.playhead, 2);

    ctx.letterSpacing = "0px";
    // ---- 鍵盤と各行の周波数・セント
    // 鍵の上の仕込みの印は鍵の行に、鍵の間の弦(格子の音律)の印はその高さに
    const kpc = store.pitchCtx;
    const keyPreps = new Map((store.preps?.keys ?? []).filter((k) => Math.abs(k.cents ?? 0) < 0.5).map((k) => [k.key, k.items]));
    const offPreps = (store.preps?.keys ?? []).filter((k) => Math.abs(k.cents ?? 0) >= 0.5);
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, TOP, LEFT, gb - TOP);
    ctx.clip();
    ctx.fillStyle = UI.ruler;
    ctx.fillRect(0, TOP, LEFT, gb - TOP);
    rows.forEach((k, i) => {
      const y = this.yOfRow(i);
      if (y + this.rowH < TOP || y > gb) return;
      // 鍵盤は普通のピアノのまま。周波数と差は、その鍵の実際の調律(エンジンの tuning.keys。ストレッチ込み)
      const black = isBlackKey(k.key);
      ctx.fillStyle = black ? UI.blackKey : UI.whiteKey;
      ctx.fillRect(0, y, KEY_W, this.rowH - 1);
      ctx.fillStyle = black ? UI.blackKeyText : UI.whiteKeyText;
      // 行が狭いときは C の行だけ文字を出す
      const showText = this.rowH >= 11 || k.key % 12 === 0;
      if (showText) ctx.fillText(keyName(k.key), 4, y + this.rowH / 2);
      // 仕込んだ鍵: 鍵の奥(右の端)に物体の印。2 つ以上なら左へ並べる
      const items = keyPreps.get(k.key);
      if (items) {
        const sc = Math.min(1, this.rowH / 13);
        items.forEach((q, j) => prepMark(ctx, q.kind, KEY_W - 6 - j * 9 * sc, y + this.rowH / 2, sc));
      }
      ctx.fillStyle = UI.text;
      if (showText) ctx.fillText(`${k.f0 >= 1000 ? k.f0.toFixed(1) : k.f0.toFixed(2)} Hz`, KEY_W + 6, y + this.rowH / 2);
      const c = k.cents_from_12tet;
      ctx.fillStyle = Math.abs(c) < 0.05 ? UI.textDim : UI.cents;
      const ct = `${c > 0 ? "+" : c < 0 ? "−" : "±"}${Math.abs(c).toFixed(1)}¢`;
      if (showText) ctx.fillText(ct, LEFT - 6 - ctx.measureText(ct).width, y + this.rowH / 2);
      ctx.fillStyle = k.key % 12 === 0 ? UI.octaveLine : UI.rowLine;
      ctx.fillRect(KEY_W, y + this.rowH - 1, LEFT - KEY_W, 1);
    });
    // 鍵の間の弦の仕込み: 鍵盤の右端のその高さ(鍵の境目など)に小さい印(鍵盤の見た目はそのまま)
    for (const k of offPreps) {
      const y = this.yOfPitch(keyPitch(k.key, kpc) + (k.cents ?? 0) / 100);
      if (y < TOP - 6 || y > gb + 6) continue;
      ctx.fillStyle = UI.red;
      ctx.fillRect(KEY_W - 12, Math.round(y) - 0.5, 12, 1);
      const sc = Math.min(0.9, this.rowH / 15);
      k.items.forEach((q, j) => prepMark(ctx, q.kind, KEY_W + 4 + j * 9 * sc, y, sc));
    }
    ctx.restore();
    ctx.fillStyle = UI.barLine;
    ctx.fillRect(LEFT - 1, 0, 1, h);

    // ---- 左上・左下の見出し
    ctx.fillStyle = UI.ruler;
    ctx.fillRect(0, 0, LEFT - 1, TOP);
    ctx.fillStyle = UI.textDim;
    // 見出しは下の列にそろえる(ドット文字は幅が広いので、空白で並べると右がはみ出す)
    const hy = (LOOP_H + RULER_H) / 2;
    capFont(ctx);
    ctx.fillText("KEY", 4, hy);
    ctx.fillText("HZ", KEY_W + 6, hy);
    ctx.fillText("CENT", LEFT - 6 - ctx.measureText("CENT").width, hy);
    // トラックの名前と、開始位置(再生中は再生位置)の値
    const at = playing ? head : store.cursorBeat;
    const barAt = meter.barAt(at);
    ctx.fillStyle = UI.octaveLine;
    ctx.fillRect(0, METER_Y, LEFT - 1, 1);
    ctx.fillRect(0, TEMPO_Y, LEFT - 1, 1);
    ctx.fillStyle = UI.text;
    capFont(ctx);
    ctx.fillText("METER", 8, METER_Y + METER_H / 2);
    ctx.fillText("TEMPO", 8, TEMPO_Y + 12);
    ctx.fillStyle = UI.textDim;
    ctx.font = `11px ${PIX_FONT}`;
    ctx.letterSpacing = "0px";
    const mt = `${barAt.num}/${barAt.den}`;
    ctx.fillText(mt, LEFT - 8 - ctx.measureText(mt).width, METER_Y + METER_H / 2);
    ctx.fillText(`♩ ${fmtBpm(store.tempo.bpmAt(at))}`, 8, TEMPO_Y + 30);
    // 縦の目盛り(トラックの上端・下端の bpm)
    const range = this.tempoRangeNow();
    ctx.font = `10px ${PIX_FONT}`;
    for (const [v, yy] of [[range[1], TEMPO_Y + TEMPO_PAD], [range[0], TOP - TEMPO_PAD]] as const) {
      const s = `${v}`;
      ctx.fillText(s, LEFT - 8 - ctx.measureText(s).width, yy);
      ctx.fillRect(LEFT - 5, Math.round(yy), 4, 1);
    }
    ctx.font = `11px ${PIX_FONT}`;
    this.drawLaneHeaders(playing ? head : store.cursorBeat);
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

  /**
   * 置ける高さの格子。pitch_grid(24・19 平均律など)は、行の真ん中にない高さに点線を引く(24 平均律なら行の境目)。
   * 鍵ごとに調律している音律(純正律など)は、鍵の高さが真ん中からずれている行の左端に短い印。
   */
  /**
   * 12 音でない音律のしるし: 格子の音律(24・19 平均律など)では何も描かない(点線は見にくいので出さない。
   * 鍵の間の高さは置いた音符と左の鍵盤で分かる)。12 音の音律では、12 平均律からずれた鍵の左端に赤い短い線
   */
  private drawPitchGrid(y0: number, y1: number): void {
    const { ctx } = this;
    const pc = this.store.pitchCtx;
    if (pc.gridMode) return;
    const pLo = this.pitchOfY(y1) - 1;
    const pHi = this.pitchOfY(y0) + 1;
    ctx.save();
    ctx.strokeStyle = UI.red;
    ctx.lineWidth = 1;
    for (const p of pc.grid) {
      if (p < pLo || p > pHi) continue;
      const off = p - Math.round(p);
      if (Math.abs(off) < 0.005) continue;
      const y = Math.round(this.yOfPitch(p)) + 0.5;
      ctx.beginPath();
      ctx.moveTo(LEFT, y);
      ctx.lineTo(LEFT + 10, y);
      ctx.stroke();
    }
    ctx.restore();
  }

  /** 下のレーン: 出し入れの帯と、出ているレーン */
  private drawLanes(lines: ReturnType<EditorStore["meter"]["gridLines"]>, at: number): void {
    const { ctx, w, h } = this;
    const gb = this.gridBottom;
    ctx.fillStyle = UI.bg;
    ctx.fillRect(LEFT, gb, w - LEFT, h - gb);
    // 出し入れの帯(左の列のボタンは画面の部品。ここは右の地と線)
    ctx.fillStyle = UI.ruler;
    ctx.fillRect(LEFT, gb, w - LEFT, LANE_BAR_H);
    ctx.fillStyle = UI.octaveLine;
    ctx.fillRect(LEFT, gb, w - LEFT, 1);
    ctx.fillRect(LEFT, gb + LANE_BAR_H - 1, w - LEFT, 1);
    for (const l of this.laneLayout()) {
      ctx.save();
      ctx.beginPath();
      ctx.rect(LEFT, l.top, w - LEFT, l.h);
      ctx.clip();
      ctx.fillStyle = UI.pedalBg;
      ctx.fillRect(LEFT, l.top, w - LEFT, l.h);
      this.drawVLines(lines, l.top, l.top + l.h);
      if (l.kind === "velocity") this.drawVelLane(l.top);
      else if (l.kind === "bend") this.drawBendLane(l.top, at);
      else this.drawPedalLane(l.kind, l.top);
      ctx.restore();
      ctx.fillStyle = UI.octaveLine;
      ctx.fillRect(LEFT, l.top + l.h, w - LEFT, 1);
    }
  }

  /** 左の列: レーンの名前とボタンは画面の部品(PianoRoll.tsx)。ここは地と、再生位置などの値 */
  private drawLaneHeaders(at: number): void {
    const { ctx, h } = this;
    const store = this.store;
    const gb = this.gridBottom;
    ctx.fillStyle = UI.bg;
    ctx.fillRect(0, gb, LEFT - 1, h - gb);
    ctx.fillStyle = UI.ruler;
    ctx.fillRect(0, gb, LEFT - 1, LANE_BAR_H);
    ctx.fillStyle = UI.octaveLine;
    ctx.fillRect(0, gb, LEFT - 1, 1);
    ctx.font = `11px ${PIX_FONT}`;
    for (const l of this.laneLayout()) {
      ctx.fillStyle = UI.pedalBg;
      ctx.fillRect(0, l.top, LEFT - 1, l.h);
      ctx.fillStyle = UI.textDim;
      let text = "";
      if (l.kind === "velocity") {
        const sel = store.selectedNotes();
        if (sel.length) {
          const lo = Math.min(...sel.map((n) => n.vel));
          const hi = Math.max(...sel.map((n) => n.vel));
          text = lo === hi ? `${lo}` : `${lo}–${hi}`;
        } else text = `${store.defaultVel}`;
      } else if (l.kind === "bend") {
        const c = bendAt(store.project.bend, at);
        text = `${c > 0 ? "+" : c < 0 ? "−" : "±"}${Math.abs(Math.round(c))}¢`;
      } else {
        text = pedalValueAt(store.project.pedals[l.kind], at).toFixed(2);
      }
      ctx.fillText(text, 10, l.top + 42);
      ctx.fillStyle = UI.octaveLine;
      ctx.fillRect(0, l.top + l.h, LEFT - 1, 1);
    }
  }

  /** 強さのレーン: 音符の頭に棒(高さ = 強さ)。選んだ音符は赤 */
  private drawVelLane(top: number): void {
    const { ctx, w } = this;
    const [t, b] = this.laneInner(top);
    ctx.fillStyle = UI.pedalMid;
    ctx.fillRect(LEFT, Math.round(b - (b - t) * (64 / 127)), w - LEFT, 1);
    const store = this.store;
    // 選んだ音符を後から描く(重なったとき上に来るように)
    const notes = store.project.notes.slice().sort((p, q) => Number(store.selection.has(p.id)) - Number(store.selection.has(q.id)));
    for (const n of notes) {
      const x = Math.round(this.xOf(n.beat)) + 1.5;
      if (x < LEFT - 4 || x > w + 4) continue;
      const y = b - (b - t) * (n.vel / 127);
      ctx.fillStyle = store.selection.has(n.id) ? UI.red : UI.pedal;
      ctx.fillRect(x - 0.5, y, 1, b - y);
      ctx.beginPath();
      ctx.arc(x, y, 2.6, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  /** ペダルのレーン(サスティン・ソフト・ソステヌート): 階段状。0.5 の線(サスティン・ソステヌートの踏んでいる境目) */
  private drawPedalLane(name: PedalName, top: number): void {
    const { ctx, w } = this;
    const [it, ib] = this.laneInner(top);
    const [vb0, vb1] = this.visibleBeats();
    if (name !== "soft") {
      ctx.fillStyle = UI.pedalMid;
      ctx.fillRect(LEFT, Math.round(it + (ib - it) * 0.5), w - LEFT, 1);
    }
    const steps = pedalSteps(this.store.project.pedals[name], Math.max(0, vb0), vb1);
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
  }

  /** ピッチベンドのレーン: 真ん中 = 0。点と点の間は直線(エンジンも同じ)。点に小さい丸 */
  private drawBendLane(top: number, at: number): void {
    const { ctx, w } = this;
    const store = this.store;
    const range = store.bendRange;
    const [t, b] = this.laneInner(top);
    const mid = Math.round((t + b) / 2) + 0.5;
    // 半音ごとの目盛り(±200 なら ±100 も)
    ctx.fillStyle = UI.pedalMid;
    for (let c = 100; c < range; c += range > 200 ? 300 : 100) {
      ctx.fillRect(LEFT, Math.round(this.yOfBend(c, top, range)), w - LEFT, 1);
      ctx.fillRect(LEFT, Math.round(this.yOfBend(-c, top, range)), w - LEFT, 1);
    }
    ctx.fillStyle = UI.octaveLine;
    ctx.fillRect(LEFT, mid - 0.5, w - LEFT, 1);
    const pts = store.project.bend ?? [];
    const [vb0, vb1] = this.visibleBeats();
    const path: [number, number][] = [[vb0 - 1, bendAt(pts, vb0 - 1)]];
    for (const [pb, pv] of pts) if (pb > vb0 - 1 && pb < vb1 + 1) path.push([pb, pv]);
    path.push([vb1 + 1, bendAt(pts, vb1 + 1)]);
    // 0 からの差を淡く塗る
    ctx.beginPath();
    ctx.moveTo(this.xOf(path[0][0]), mid);
    for (const [pb, pv] of path) ctx.lineTo(this.xOf(pb), this.yOfBend(pv, top, range));
    ctx.lineTo(this.xOf(path[path.length - 1][0]), mid);
    ctx.closePath();
    ctx.fillStyle = UI.pedalFill;
    ctx.fill();
    ctx.strokeStyle = pts.length ? UI.red : UI.pedal;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    path.forEach(([pb, pv], i) => {
      const x = this.xOf(pb);
      const y = this.yOfBend(pv, top, range);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.lineWidth = 1;
    // 点(四角。つかんで動かす)
    ctx.fillStyle = UI.red;
    for (const [pb, pv] of pts) {
      if (pb < vb0 - 1 || pb > vb1 + 1) continue;
      ctx.fillRect(Math.round(this.xOf(pb)) - 2.5, Math.round(this.yOfBend(pv, top, range)) - 2.5, 5, 5);
    }
    // 範囲の目盛りの数(左端)
    ctx.fillStyle = UI.textDim;
    ctx.font = `10px ${PIX_FONT}`;
    ctx.fillText(`+${range}`, LEFT + 3, t + 3);
    ctx.fillText(`−${range}`, LEFT + 3, b - 3);
    void at;
  }

  /** 拍子のトラック: 拍子が変わる小節の頭に「7/8」の印。間の小節は淡い線だけ */
  private drawMeterTrack(lines: ReturnType<EditorStore["meter"]["gridLines"]>): void {
    const { ctx, w } = this;
    const meter = this.store.meter;
    ctx.save();
    ctx.beginPath();
    ctx.rect(LEFT, METER_Y, w - LEFT, METER_H);
    ctx.clip();
    ctx.fillStyle = UI.ruler;
    ctx.fillRect(LEFT, METER_Y, w - LEFT, METER_H);
    ctx.fillStyle = UI.octaveLine;
    ctx.fillRect(LEFT, METER_Y, w - LEFT, 1);
    for (const l of lines) {
      if (l.kind !== "bar") continue;
      const x = Math.round(this.xOf(l.beat)) + 0.5;
      ctx.fillStyle = UI.beatLine;
      ctx.fillRect(x, METER_Y + METER_H - 5, 1, 5);
    }
    const d = this.drag;
    ctx.font = `11px ${PIX_FONT}`;
    for (const s of meter.segments) {
      const x = Math.round(this.xOf(s.beat));
      if (x > w) break;
      const label = `${s.num}/${s.den}`;
      const tw = ctx.measureText(label).width;
      if (x + tw + 12 < LEFT) continue;
      const active = d?.kind === "meter" && !d.isNew && d.bar === s.bar && d.moved;
      // 印: 小節線から右に錠剤の形(既定と違う拍子は黒、つかんでいるものは赤)
      const y0 = METER_Y + 3;
      const hh = METER_H - 6;
      ctx.beginPath();
      ctx.rect(x, y0, tw + 10, hh);
      ctx.fillStyle = active ? UI.red : UI.text;
      ctx.fill();
      ctx.fillStyle = UI.bg;
      ctx.fillText(label, x + 5, y0 + hh / 2 + 0.5);
      ctx.fillStyle = active ? UI.red : UI.text;
      ctx.fillRect(x, METER_Y + 1, 1, METER_H - 1);
    }
    ctx.restore();
  }

  /** テンポのトラック: 階段状の bpm(次の点まで一定)。点に bpm の数を添える */
  private drawTempoTrack(lines: ReturnType<EditorStore["meter"]["gridLines"]>, at: number): void {
    const { ctx, w } = this;
    const segs = this.store.tempo.segments;
    const range = this.tempoRangeNow();
    ctx.save();
    ctx.beginPath();
    ctx.rect(LEFT, TEMPO_Y, w - LEFT, TEMPO_H);
    ctx.clip();
    ctx.fillStyle = UI.case;
    ctx.fillRect(LEFT, TEMPO_Y, w - LEFT, TEMPO_H);
    ctx.fillStyle = UI.octaveLine;
    ctx.fillRect(LEFT, TEMPO_Y, w - LEFT, 1);
    ctx.fillRect(LEFT, TOP - 1, w - LEFT, 1);
    for (const l of lines) {
      if (l.kind === "sub") continue;
      const x = Math.round(this.xOf(l.beat));
      if (x < LEFT) continue;
      ctx.fillStyle = l.kind === "bar" ? UI.beatLine : UI.subLine;
      ctx.fillRect(x, TEMPO_Y + 1, 1, TEMPO_H - 2);
    }

    // 塗りと線
    const right = this.beatOf(w) + 1;
    const pts = segs.map((s, i) => ({ s, x0: this.xOf(s.beat), x1: this.xOf(i + 1 < segs.length ? segs[i + 1].beat : right), y: this.yOfBpm(s.bpm, range) }));
    ctx.fillStyle = UI.pedalFill;
    for (const p of pts) {
      if (p.x1 < LEFT || p.x0 > w) continue;
      ctx.fillRect(p.x0, p.y, p.x1 - p.x0, TOP - 1 - p.y);
    }
    ctx.strokeStyle = UI.pedal;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    pts.forEach((p, i) => {
      if (i === 0) ctx.moveTo(p.x0, p.y);
      else ctx.lineTo(p.x0, p.y);
      ctx.lineTo(p.x1, p.y);
    });
    ctx.stroke();
    ctx.lineWidth = 1;

    // 点と数
    const d = this.drag;
    ctx.font = `11px ${PIX_FONT}`;
    for (let i = 0; i < pts.length; i++) {
      const p = pts[i];
      if (p.x0 < LEFT - 60 || p.x0 > w + 4) continue;
      const active = d?.kind === "tempo" && d.moved && Math.abs(p.s.beat - this.dragTempoBeat()) < 1e-9;
      ctx.beginPath();
      ctx.arc(p.x0, p.y, active ? 4.5 : 3.5, 0, Math.PI * 2);
      ctx.fillStyle = UI.case;
      ctx.fill();
      ctx.strokeStyle = active ? UI.red : UI.pedal;
      ctx.lineWidth = 1.4;
      ctx.stroke();
      ctx.lineWidth = 1;
      const label = fmtBpm(p.s.bpm);
      const ly = p.y - 9 < TEMPO_Y + 6 ? p.y + 9 : p.y - 9;
      const room = p.x1 - p.x0;
      if (room > ctx.measureText(label).width + 10 || i === pts.length - 1 || active) {
        ctx.fillStyle = active ? UI.red : UI.text;
        ctx.fillText(label, p.x0 + 6, ly);
      }
    }
    // 開始位置(再生位置)の値
    const ax = this.xOf(at);
    if (ax >= LEFT && ax <= w) {
      ctx.fillStyle = UI.cursorLine;
      ctx.fillRect(Math.round(ax), TEMPO_Y + 1, 1, TEMPO_H - 2);
    }
    ctx.restore();
  }

  /** ドラッグ中のテンポの点の今の拍(動かすと拍が変わるので、bpm と位置から探し直す) */
  private dragTempoBeat(): number {
    const d = this.drag;
    if (!d || d.kind !== "tempo") return NaN;
    if (d.lockBeat) return d.beat;
    // 動かした点 = base になく、今のプロジェクトにある点(なければ元の拍)
    const before = new Set(cleanTempo(d.base.tempo).map((q) => q.beat));
    const now = cleanTempo(this.store.project.tempo).find((q) => !before.has(q.beat));
    return now ? now.beat : d.beat;
  }
}

function fmtBpm(bpm: number): string {
  return Number.isInteger(bpm) ? String(bpm) : bpm.toFixed(Math.abs(bpm * 10 - Math.round(bpm * 10)) < 1e-6 ? 1 : 2);
}

/** 仕込みの印(楽器のタブ・試作と同じ形): ゴム = 角の丸い四角、重り = 黒い丸、ボルト = 赤い六角(ビビる) */
function prepMark(ctx: CanvasRenderingContext2D, kind: string, x: number, y: number, s = 1): void {
  ctx.save();
  ctx.lineWidth = 1;
  if (kind === "rubber") {
    ctx.fillStyle = UI.case;
    ctx.strokeStyle = UI.pedal;
    ctx.beginPath();
    ctx.roundRect(x - 2.5 * s, y - 4 * s, 5 * s, 8 * s, 1.5 * s);
    ctx.fill();
    ctx.stroke();
  } else if (kind === "weight") {
    ctx.fillStyle = UI.pedal;
    ctx.beginPath();
    ctx.arc(x, y, 3.2 * s, 0, Math.PI * 2);
    ctx.fill();
  } else {
    ctx.fillStyle = UI.case;
    ctx.strokeStyle = UI.red;
    ctx.beginPath();
    for (let i = 0; i < 6; i++) {
      const a = Math.PI / 6 + (i * Math.PI) / 3;
      ctx.lineTo(x + 3.8 * s * Math.cos(a), y + 3.8 * s * Math.sin(a));
    }
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = UI.red;
    ctx.beginPath();
    ctx.arc(x, y, 1.1 * s, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

/** 小さい英字の見出し(KEY・METER など)の書体: 字間を空ける */
function capFont(ctx: CanvasRenderingContext2D): void {
  ctx.font = `10px ${PIX_FONT}`;
  ctx.letterSpacing = "1.4px";
}
