// 楽器の図面(SVG)の描画と操作。試作 docs/mockups/instrument.html を移したもの(§8.7)。
// 値はいつも store.project.instrument / preparations から読み、変えるときは store.apply で書く(undo / redo が効く)。
// ドラッグ・ホイールは beginGesture 〜 endGesture で 1 段にする。
//
// 層: 筐体などの動かない線(最初に1回)→ 弦 → 仕込みの物体 → 弦の上の見えない帯(試聴)→ ダンパー → ハンマー →
//     整音の折れ線 → 鍵盤 → 引出線 → つまみ → 読み出しの行

import { K0, K1, nStrings, freq12, numValue, setNum, setVoicing, stringCents, voicingAt } from "../../model/instrument";
import { isBlackKey, keyName } from "../../model/notes";
import { pedalValueAt } from "../../model/pedal";
import type { Project } from "../../model/types";
import type { EditorStore } from "../../store";
import {
  BASS_BRIDGE, BENT, DY, GEO, LANE0, LANE1, LANE_C, LANE_S, LONG_BRIDGE, OUT, P, X0, X_KEY0, X_KEY1, X_PIN, Y_BOT, Y_TOP,
  ky, strikeX, strikeY,
} from "./geometry";

const NS = "http://www.w3.org/2000/svg";
const clamp = (x: number, a: number, b: number) => Math.max(a, Math.min(b, x));
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

function el(tag: string, attrs: Record<string, string | number>, parent?: Element): SVGElement {
  const e = document.createElementNS(NS, tag);
  for (const a in attrs) e.setAttribute(a, String(attrs[a]));
  if (parent) parent.appendChild(e);
  return e;
}

/** Doto の数字の小数点を DotGothic16 の点にする */
const dotNum = (s: string) => s.replace(/\./g, `<tspan class="pd">.</tspan>`);
const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

const word = (v: number, table: [number, string][]) => {
  let w = table[0][1];
  for (const [t, s] of table) if (v >= t) w = s;
  return w;
};

interface Dial {
  id: string;
  jp: string;
  en: string;
  x: number;
  get: (p: Project) => number;
  set: (p: Project, v: number) => Project;
  toN: (v: number) => number;
  fromN: (n: number) => number;
  def: number;
  fmt: (v: number) => string;
  word: (v: number) => string;
  target: (p: Project) => [number, number];
}

const avgVoicing = (p: Project) => {
  let a = 0;
  for (let k = K0; k <= K1; k++) a += voicingAt(p.instrument.voicing, k);
  return a / 88;
};
const strikeOf = (p: Project) => numValue(p.instrument, "strike");

const DIALS: Dial[] = [
  {
    id: "voicing", jp: "整音", en: "VOICING", x: 1010,
    get: avgVoicing,
    set: (p, v) => {
      const d = v - avgVoicing(p);
      return setVoicing(p, p.instrument.voicing.map(([k, x]) => [k, clamp(x + d, -1.5, 1.5)]));
    },
    toN: (v) => (v + 1.5) / 3, fromN: (n) => n * 3 - 1.5, def: 0,
    fmt: (v) => (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(2),
    word: (v) => word(v, [[-9, "柔らかい"], [-0.6, "やや柔らかい"], [-0.15, "標準"], [0.15, "やや明るい"], [0.6, "明るい"]]),
    target: () => [LANE1, ky(96)],
  },
  {
    id: "mass", jp: "ハンマーの重さ", en: "HAMMER MASS", x: 1175,
    get: (p) => numValue(p.instrument, "mass"), set: (p, v) => setNum(p, "mass", v),
    toN: (v) => Math.log(v / 0.5) / Math.log(4), fromN: (n) => 0.5 * 4 ** n, def: 1,
    fmt: (v) => "×" + v.toFixed(2),
    word: (v) => word(v, [[0, "軽い"], [0.8, "やや軽い"], [0.93, "標準"], [1.08, "やや重い"], [1.35, "重い"]]),
    target: (p) => [strikeX(76, strikeOf(p)), strikeY(76, strikeOf(p))],
  },
  {
    id: "damper", jp: "ダンパーの速さ", en: "DAMPER", x: 1340,
    get: (p) => numValue(p.instrument, "damper"), set: (p, v) => setNum(p, "damper", v),
    // 右に回すほど速い(T60 が短い)
    toN: (v) => Math.log(1.5 / v) / Math.log(1.5 / 0.06), fromN: (n) => 1.5 * (0.06 / 1.5) ** n, def: 0.25,
    fmt: (v) => "T60 " + (v < 1 ? v.toFixed(2) : v.toFixed(1)) + " s",
    word: (v) => word(-v, [[-99, "とても遅い"], [-1, "ゆっくり"], [-0.45, "ふつう"], [-0.13, "速い"]]),
    target: (p) => [strikeX(70, strikeOf(p)) + 16, strikeY(70, strikeOf(p)) + 1],
  },
  {
    id: "mistune", jp: "調律の狂い", en: "MISTUNE", x: 1505,
    get: (p) => numValue(p.instrument, "mistune"), set: (p, v) => setNum(p, "mistune", v),
    toN: (v) => v / 4, fromN: (n) => n * 4, def: 1,
    fmt: (v) => v.toFixed(2),
    word: (v) => word(v, [[0, "調律したて"], [0.5, "ふつう"], [1.5, "しばらく調律していない"], [2.6, "ホンキートンク"]]),
    target: () => [1000, ky(60) + 2],
  },
];
const DIAL_Y = 792;
const R = 30;
const A0 = -135;
const A1 = 135;
const ang = (n: number) => ((A0 + (A1 - A0) * n) * Math.PI) / 180;
const onArc = (cx: number, cy: number, r: number, n: number): [number, number] => [cx + r * Math.sin(ang(n)), cy - r * Math.cos(ang(n))];
function arcPath(cx: number, cy: number, r: number, n0: number, n1: number): string {
  if (n1 < n0) [n0, n1] = [n1, n0];
  const [x0, y0] = onArc(cx, cy, r, n0);
  const [x1, y1] = onArc(cx, cy, r, n1);
  const large = (n1 - n0) * 270 > 180 ? 1 : 0;
  return `M${x0.toFixed(2)} ${y0.toFixed(2)} A${r} ${r} 0 ${large} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`;
}

function hammerColor(v: number): string {
  // 整音: 柔らかい(−)ほど淡く、硬い(+)ほど濃く
  const t = clamp((v + 1.5) / 3, 0, 1);
  return `color-mix(in srgb, var(--red) ${Math.round(35 + 65 * t)}%, var(--red-pale))`;
}

function prepGlyph(kind: string, x: number, y: number, h: number): string {
  if (kind === "rubber") {
    return `<rect x="${(x - 3).toFixed(1)}" y="${(y - h / 2 - 2.5).toFixed(1)}" width="6" height="${(h + 5).toFixed(1)}" rx="2" fill="var(--case)" stroke="var(--ink)" stroke-width="1"/>`;
  }
  if (kind === "weight") {
    return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.6" fill="var(--ink)"/><line x1="${(x - 2).toFixed(1)}" y1="${y.toFixed(1)}" x2="${(x + 2).toFixed(1)}" y2="${y.toFixed(1)}" stroke="var(--case)" stroke-width="0.9"/>`;
  }
  const pts: string[] = [];
  for (let i = 0; i < 6; i++) {
    const a = Math.PI / 6 + (i * Math.PI) / 3;
    pts.push(`${(x + 4 * Math.cos(a)).toFixed(1)},${(y + 4 * Math.sin(a)).toFixed(1)}`);
  }
  return `<polygon points="${pts.join(" ")}" fill="var(--case)" stroke="var(--red)" stroke-width="1.1"/><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="1.2" fill="var(--red)"/>`;
}

export class InstrumentView {
  private layers: Record<string, SVGGElement> = {};
  private unsub: () => void;
  private raf = 0;
  private dirty = true;
  private lastSig = "";
  private lastRefs: unknown[] = [];
  private readK = 60;
  /** 鍵盤・弦のクリックで鳴らしている鍵(光らせる) */
  private pressed = new Map<number, ReturnType<typeof setTimeout>>();
  private wheelTimer: ReturnType<typeof setTimeout> | null = null;
  private lastDown: { id: string; t: number } | null = null;
  private dragCleanup: (() => void) | null = null;

  constructor(
    private readonly svg: SVGSVGElement,
    private readonly store: EditorStore,
  ) {
    this.drawStatic();
    this.unsub = store.subscribe(() => (this.dirty = true));
    const loop = () => {
      this.raf = requestAnimationFrame(loop);
      if (this.store.tab !== "instrument") return;
      if (this.dirty || this.store.playing) {
        this.dirty = false;
        this.render();
      }
    };
    this.raf = requestAnimationFrame(loop);
  }

  dispose(): void {
    cancelAnimationFrame(this.raf);
    this.unsub();
    this.dragCleanup?.();
    for (const t of this.pressed.values()) clearTimeout(t);
    if (this.wheelTimer) clearTimeout(this.wheelTimer);
    this.svg.innerHTML = "";
  }

  private get project(): Project {
    return this.store.project;
  }

  /** 同じ部品を 300 ms 以内に2回押したか(描き直しで要素が入れ替わるので dblclick は使わない) */
  private isDouble(id: string): boolean {
    const now = performance.now();
    const dbl = !!this.lastDown && this.lastDown.id === id && now - this.lastDown.t < 320;
    this.lastDown = dbl ? null : { id, t: now };
    return dbl;
  }

  private svgPoint(e: PointerEvent | MouseEvent): DOMPoint {
    const pt = this.svg.createSVGPoint();
    pt.x = e.clientX;
    pt.y = e.clientY;
    return pt.matrixTransform(this.svg.getScreenCTM()!.inverse());
  }

  /** ドラッグ: 動かしている間は window で受ける */
  private track(move: (e: PointerEvent) => void, up?: () => void): void {
    this.dragCleanup?.();
    const onUp = () => {
      cleanup();
      up?.();
    };
    const cleanup = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      this.dragCleanup = null;
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    this.dragCleanup = cleanup;
  }

  // ------------------------------------------------------------ 動かない線

  private drawStatic(): void {
    const svg = this.svg;
    svg.innerHTML = "";
    const g = el("g", {}, svg);
    // 側板の厚み: 太い線の上に地の色の線を重ねて、外と内の2本の線にする
    el("path", { d: OUT.d, fill: "var(--case)", stroke: "var(--line)", "stroke-width": 13, "stroke-linejoin": "miter" }, g);
    el("path", { d: OUT.d, fill: "none", stroke: "var(--case)", "stroke-width": 10.6, "stroke-linejoin": "miter" }, g);
    // 鍵盤の台と腕木
    el("rect", { x: X_KEY0 - 8, y: 92, width: 150 - X_KEY0 + 8, height: 846 - 92, fill: "var(--case)", stroke: "var(--line)", "stroke-width": 1 }, g);
    el("rect", { x: X_KEY0 - 8, y: 92, width: 150 - X_KEY0 + 8, height: Y_TOP - 92 - 4, fill: "none", stroke: "var(--hair)" }, g);
    el("rect", { x: X_KEY0 - 8, y: Y_BOT + 4, width: 150 - X_KEY0 + 8, height: 846 - Y_BOT - 4, fill: "none", stroke: "var(--hair)" }, g);

    // フレームの穴: 曲がった側板に沿って、内側に一定の距離で並べる
    const cum = [0];
    for (let i = 1; i < BENT.length; i++) cum.push(cum[i - 1] + Math.hypot(BENT[i][0] - BENT[i - 1][0], BENT[i][1] - BENT[i - 1][1]));
    const tot = cum[cum.length - 1];
    for (let h = 0; h < 8; h++) {
      const s = tot * lerp(0.2, 0.86, h / 7);
      const i = Math.max(1, cum.findIndex((c) => c >= s));
      const [ax, ay] = BENT[i - 1];
      const [bx, by] = BENT[i];
      const L = Math.hypot(bx - ax, by - ay);
      const dx = (bx - ax) / L;
      const dy = (by - ay) / L;
      const x = ax - dy * 66;
      const y = ay + dx * 66;
      el("circle", { cx: x, cy: y, r: 18, fill: "none", stroke: "var(--hair)", "stroke-width": 0.9 }, g);
      el("circle", { cx: x, cy: y, r: 13, fill: "none", stroke: "var(--faint)", "stroke-width": 0.6 }, g);
    }
    // 支柱
    for (const [y0, y1, x1] of [
      [150, 170, 1420],
      [300, 300, 1236],
      [520, 470, 980],
    ]) {
      el("line", { x1: X0 + 40, y1: y0, x2: x1, y2: y1, stroke: "var(--faint)", "stroke-width": 7 }, g);
      el("line", { x1: X0 + 40, y1: y0, x2: x1, y2: y1, stroke: "var(--hair)", "stroke-width": 0.6 }, g);
    }
    // 作図線
    const aux = el("g", { stroke: "var(--hair)", "stroke-width": 0.5, "stroke-dasharray": "2 4", fill: "none" }, g);
    el("line", { x1: X0, y1: 60, x2: X0, y2: 872 }, aux);
    el("line", { x1: 0, y1: 92, x2: 1600, y2: 92 }, aux);
    el("line", { x1: 1572, y1: 40, x2: 1572, y2: 880 }, aux);
    el("line", { x1: 0, y1: 846, x2: 1600, y2: 846 }, aux);
    // 駒
    el("polyline", { points: P(LONG_BRIDGE), fill: "none", stroke: "var(--line)", "stroke-width": 3.2, "stroke-linecap": "round", opacity: 0.55 }, g);
    el("polyline", { points: P(BASS_BRIDGE), fill: "none", stroke: "var(--line)", "stroke-width": 3.2, "stroke-linecap": "round", opacity: 0.55 }, g);

    // 整音の帯
    const lane = el("g", { class: "lane" }, g);
    el("rect", { x: LANE0, y: Y_TOP, width: LANE1 - LANE0, height: Y_BOT - Y_TOP, fill: "var(--case)", stroke: "var(--hair)" }, lane);
    for (const v of [-1.5, -1, -0.5, 0, 0.5, 1, 1.5]) {
      const x = LANE_C + v * LANE_S;
      el("line", { x1: x, y1: Y_TOP, x2: x, y2: Y_BOT, stroke: v === 0 ? "var(--line)" : "var(--faint)", "stroke-width": v === 0 ? 0.8 : 0.6 }, lane);
    }
    for (let k = 24; k <= K1; k += 12) {
      el("line", { x1: LANE0, y1: ky(k) - DY / 2, x2: LANE1, y2: ky(k) - DY / 2, stroke: "var(--faint)", "stroke-width": 0.6 }, lane);
    }
    const lab = (x: number, y: number, s: string, opt: Record<string, string | number> = {}) => {
      const t = el("text", { x, y, "font-size": 10, fill: "var(--dim)", ...opt }, g);
      t.textContent = s;
      return t;
    };
    lab(LANE0, Y_TOP - 8, "VOICING", { "letter-spacing": "0.16em", "font-size": 10, fill: "var(--text)" });
    lab(LANE0, Y_BOT + 16, "SOFT", { "letter-spacing": "0.12em", "font-size": 8 });
    lab(LANE1 - 24, Y_BOT + 16, "HARD", { "letter-spacing": "0.12em", "font-size": 8 });
    lab(LANE_C - 3, Y_BOT + 16, "0");
    // 寸法線
    const dim = el("g", { stroke: "var(--line)", "stroke-width": 0.6, fill: "none" }, g);
    el("line", { x1: 150, y1: 890, x2: 1572, y2: 890 }, dim);
    el("line", { x1: 150, y1: 884, x2: 150, y2: 896 }, dim);
    el("line", { x1: 1572, y1: 884, x2: 1572, y2: 896 }, dim);
    lab(1180, 886, "2 274", { "text-anchor": "middle" });

    for (const id of ["strings", "preps", "hits", "dampers", "hammers", "vcurve", "keys", "leaders", "dials", "readout"]) {
      this.layers[id] = el("g", {}, g) as SVGGElement;
    }
    this.drawKeys();
    this.drawHits();
    lane.addEventListener("pointerdown", (e) => this.laneDown(e as PointerEvent));
    this.layers.vcurve.addEventListener("pointerdown", (e) => this.pointDown(e as PointerEvent));
    this.layers.dials.addEventListener("pointerdown", (e) => this.dialDown(e as PointerEvent));
    this.layers.dials.addEventListener("wheel", (e) => this.dialWheel(e as WheelEvent), { passive: false });
  }

  // 鍵盤(クリックで試聴)
  private drawKeys(): void {
    const g = this.layers.keys;
    const nW = 52;
    const wh = (Y_BOT - Y_TOP) / nW;
    let wi = 0;
    const blacks: [number, number][] = [];
    for (let k = K0; k <= K1; k++) {
      if (isBlackKey(k)) {
        blacks.push([k, wi]);
        continue;
      }
      el("rect", { x: X_KEY0, y: Y_TOP + wi * wh, width: X_KEY1 - X_KEY0, height: wh, fill: "var(--case)", stroke: "var(--line)", "stroke-width": 0.6, class: "key", "data-k": k }, g);
      if (k % 12 === 0) {
        const t = el("text", { x: X_KEY0 + 4, y: Y_TOP + wi * wh + wh - 3.5, "font-size": 7.5, fill: "var(--dim)", "pointer-events": "none" }, g);
        t.textContent = keyName(k);
      }
      wi++;
    }
    for (const [k, w] of blacks) {
      const bh = wh * 0.62;
      el("rect", { x: X_KEY0 + (X_KEY1 - X_KEY0) * 0.4, y: Y_TOP + w * wh - bh / 2, width: (X_KEY1 - X_KEY0) * 0.6, height: bh, fill: "var(--damper)", stroke: "var(--damper)", "stroke-width": 0.5, class: "key", "data-k": k }, g);
    }
    this.bindKeyEvents(g);
  }

  // 弦の上も鍵と同じように試聴できる(見えない帯)
  private drawHits(): void {
    const g = this.layers.hits;
    for (let k = K0; k <= K1; k++) {
      const G = GEO[k];
      const s = G.strs[0];
      const x1 = X0;
      const x2 = X0 + s.d[0] * s.tb;
      const y1 = G.y;
      const y2 = G.y + s.d[1] * s.tb;
      el("polygon", {
        points: `${x1},${y1 - DY / 2} ${x2},${y2 - DY / 2} ${x2},${y2 + DY / 2} ${x1},${y1 + DY / 2}`,
        fill: "transparent", "data-k": k, class: "key",
      }, g);
    }
    this.bindKeyEvents(g);
  }

  private bindKeyEvents(g: SVGGElement): void {
    const keyOf = (e: Event) => Number((e.target as Element).getAttribute("data-k")) || 0;
    g.addEventListener("pointerdown", (e) => {
      const k = keyOf(e);
      if (k) this.pressKey(k);
    });
    g.addEventListener("pointermove", (e) => {
      const k = keyOf(e);
      if (k && k !== this.readK) {
        this.readK = k;
        this.dirty = true;
      }
    });
  }

  /** 鍵を試聴する(下書きの音。1 秒押さえて離した音) */
  private pressKey(k: number): void {
    this.store.unlockAudio();
    this.store.client.audition(k, 0, 90, 1.0);
    this.readK = k;
    const old = this.pressed.get(k);
    if (old) clearTimeout(old);
    this.pressed.set(
      k,
      setTimeout(() => {
        this.pressed.delete(k);
        this.dirty = true;
      }, 1000),
    );
    this.dirty = true;
  }

  // ------------------------------------------------------------ 整音の帯

  private laneDown(e: PointerEvent): void {
    if ((e.target as Element).classList.contains("vpt")) return;
    e.preventDefault();
    const p = this.svgPoint(e);
    const k = clamp(Math.round(K0 + (p.y - Y_TOP) / DY - 0.5), K0, K1);
    const v = clamp(Math.round(((p.x - LANE_C) / LANE_S) * 20) / 20, -1.5, 1.5);
    const pts = this.project.instrument.voicing.map((q) => [q[0], q[1]] as [number, number]);
    const same = pts.findIndex((q) => q[0] === k);
    if (same >= 0) pts[same][1] = v;
    else {
      pts.push([k, v]);
      pts.sort((a, b) => a[0] - b[0]);
    }
    this.store.beginGesture();
    this.store.apply(setVoicing(this.project, pts));
    this.dragPoint(pts.findIndex((q) => q[0] === k));
  }

  private pointDown(e: PointerEvent): void {
    const t = e.target as Element;
    if (!t.classList.contains("vpt")) return;
    e.preventDefault();
    e.stopPropagation();
    const i = Number(t.getAttribute("data-i"));
    const pts = this.project.instrument.voicing;
    if (this.isDouble(`vpt${i}`)) {
      // ダブルクリック: 点を消す(両端は消さない)
      if (i > 0 && i < pts.length - 1) this.store.apply(setVoicing(this.project, pts.filter((_, j) => j !== i)));
      return;
    }
    this.store.beginGesture();
    this.dragPoint(i);
  }

  private dragPoint(i: number): void {
    const base = this.project.instrument.voicing.map((q) => [q[0], q[1]] as [number, number]);
    const isEnd = i === 0 || i === base.length - 1;
    this.track(
      (e) => {
        const p = this.svgPoint(e);
        const pts = base.map((q) => [q[0], q[1]] as [number, number]);
        const div = e.shiftKey ? 100 : 20;
        pts[i][1] = clamp(Math.round(((p.x - LANE_C) / LANE_S) * div) / div, -1.5, 1.5);
        if (!isEnd) {
          const lo = pts[i - 1][0] + 1;
          const hi = pts[i + 1][0] - 1;
          pts[i][0] = clamp(Math.round(K0 + (p.y - Y_TOP) / DY - 0.5), lo, hi);
        }
        this.readK = pts[i][0];
        this.store.apply(setVoicing(this.project, pts));
      },
      () => this.store.endGesture(),
    );
  }

  // ------------------------------------------------------------ つまみ

  private dialOf(e: Event): Dial | undefined {
    const g = (e.target as Element).closest(".dial");
    const id = g?.getAttribute("data-id");
    return DIALS.find((d) => d.id === id);
  }

  private dialDown(e: PointerEvent): void {
    const D = this.dialOf(e);
    if (!D) return;
    e.preventDefault();
    if (this.isDouble(`dial-${D.id}`)) {
      // ダブルクリック: 既定に戻す
      this.store.apply(D.set(this.project, D.def));
      return;
    }
    let n = clamp(D.toN(D.get(this.project)), 0, 1);
    let y = e.clientY;
    this.store.beginGesture();
    this.track(
      (ev) => {
        const dy = y - ev.clientY;
        y = ev.clientY;
        n = clamp(n + dy / (ev.shiftKey ? 1200 : 220), 0, 1);
        // 既定値に軽く吸い付く
        const dn = D.toN(D.def);
        this.store.apply(D.set(this.project, Math.abs(n - dn) < 0.012 && !ev.shiftKey ? D.def : D.fromN(n)));
      },
      () => this.store.endGesture(),
    );
  }

  private dialWheel(e: WheelEvent): void {
    const D = this.dialOf(e);
    if (!D) return;
    e.preventDefault();
    if (!this.wheelTimer) this.store.beginGesture();
    else clearTimeout(this.wheelTimer);
    this.wheelTimer = setTimeout(() => {
      this.wheelTimer = null;
      this.store.endGesture();
    }, 400);
    const n = clamp(D.toN(D.get(this.project)) - Math.sign(e.deltaY) * (e.shiftKey ? 0.005 : 0.025), 0, 1);
    this.store.apply(D.set(this.project, D.fromN(n)));
  }

  // ------------------------------------------------------------ 状態

  /** 鳴っている鍵: 試し弾き・クリックの試聴・譜面の再生(再生位置で鳴っている音符) */
  private litKeys(): Set<number> {
    const s = new Set<number>([...this.store.lit, ...this.pressed.keys()]);
    if (this.store.playing) {
      const b = this.store.playheadBeat();
      for (const n of this.project.notes) if (b >= n.beat && b < n.beat + n.len) s.add(n.key);
    }
    return s;
  }

  /** 弦を計算し直している鍵: その鍵の音符がひとつでも strings_done(か silent)でない */
  pendingKeys(): { pending: Set<number>; total: number } {
    const st = this.store.status.notes;
    const byKey = new Map<number, boolean>();
    for (const n of this.project.notes) {
      const s = st[n.id];
      const done = s === "strings_done" || s === "silent";
      byKey.set(n.key, (byKey.get(n.key) ?? false) || !done);
    }
    const pending = new Set<number>();
    for (const [k, p] of byKey) if (p) pending.add(k);
    return { pending, total: byKey.size };
  }

  // ------------------------------------------------------------ 描画

  private render(): void {
    const store = this.store;
    const p = this.project;
    const lit = this.litKeys();
    const sustainDown = store.playing && pedalValueAt(p.pedals.sustain, store.playheadBeat()) >= 0.5;
    // 描き直すのは、元になる値が変わったときだけ(再生中は毎フレーム呼ばれる)
    const refs = [p, store.status, store.preps, store.keys];
    const sig = [[...lit].sort().join(","), sustainDown, this.readK].join("|");
    if (sig === this.lastSig && refs.every((r, i) => r === this.lastRefs[i])) return;
    this.lastSig = sig;
    this.lastRefs = refs;
    const { pending } = this.pendingKeys();
    this.drawStrings(lit, pending);
    this.drawPreps();
    this.drawDampers(lit, sustainDown);
    this.drawHammers(lit);
    this.drawCurve();
    this.drawDials();
    this.drawReadout(pending);
  }

  /** 強制的に描き直す(テーマを変えたときなど) */
  invalidate(): void {
    this.lastSig = "";
    this.dirty = true;
  }

  private drawStrings(lit: Set<number>, pending: Set<number>): void {
    const inst = this.project.instrument;
    const mis = numValue(inst, "mistune");
    const seed = numValue(inst, "seed");
    const EXAG = 1.6; // 1 セント → 1.6 px(誇張)
    let html = "";
    for (let k = K0; k <= K1; k++) {
      const G = GEO[k];
      const cs = stringCents(k, mis, seed);
      const pend = pending.has(k);
      const col = lit.has(k) ? "var(--red)" : G.bass ? "var(--ink)" : "var(--line)";
      const w = G.bass ? 1.05 : 0.6;
      G.strs.forEach((s, i) => {
        const ex = s.p[0] + s.d[0] * s.tb;
        const ey = s.p[1] + s.d[1] * s.tb + cs[i] * EXAG;
        const hx = s.p[0] + s.d[0] * s.th;
        const hy = s.p[1] + s.d[1] * s.th + cs[i] * EXAG * 1.1;
        html += `<circle cx="${X_PIN}" cy="${s.p[1].toFixed(1)}" r="0.9" fill="var(--line)"/>`;
        html += `<line x1="${s.p[0]}" y1="${s.p[1].toFixed(2)}" x2="${ex.toFixed(1)}" y2="${ey.toFixed(2)}" stroke="${col}" stroke-width="${w}"${pend ? ' stroke-dasharray="2 3" opacity="0.45"' : ""}/>`;
        html += `<line x1="${ex.toFixed(1)}" y1="${ey.toFixed(2)}" x2="${hx.toFixed(1)}" y2="${hy.toFixed(2)}" stroke="var(--hair)" stroke-width="0.5"/>`;
      });
    }
    this.layers.strings.innerHTML = html;
  }

  private drawHammers(lit: Set<number>): void {
    const inst = this.project.instrument;
    const m = numValue(inst, "mass");
    const strike = numValue(inst, "strike");
    let html = "";
    for (let k = K0; k <= K1; k++) {
      const x = strikeX(k, strike);
      const y = strikeY(k, strike);
      const h = (nStrings(k) - 1) * 1.8 + 3.2;
      const w = (5 + 9 * (1 - (k - K0) / 87)) * Math.sqrt(m);
      const fill = lit.has(k) ? "var(--ink)" : hammerColor(voicingAt(inst.voicing, k));
      html += `<rect x="${(x - w / 2).toFixed(1)}" y="${(y - h / 2).toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" fill="${fill}"/>`;
    }
    this.layers.hammers.innerHTML = html;
  }

  private drawDampers(lit: Set<number>, sustainDown: boolean): void {
    const inst = this.project.instrument;
    const strike = numValue(inst, "strike");
    // ダンパーの速さ: 速い(T60 小)ほどフェルトが厚い
    const sp = clamp(Math.log(0.6 / numValue(inst, "damper")) / Math.log(0.6 / 0.06), 0, 1.4);
    let html = "";
    for (let k = K0; k <= 88; k++) {
      if (lit.has(k) || sustainDown) continue; // ダンパーが上がっている
      const x = strikeX(k, strike) + 10 + 6 * (1 - (k - K0) / 67);
      const y = strikeY(k, strike) + GEO[k].d[1] * 10;
      const h = (nStrings(k) - 1) * 1.8 + 4;
      const w = (6 + 22 * (1 - (k - K0) / 67)) * (0.55 + 0.45 * sp);
      html += `<rect x="${x.toFixed(1)}" y="${(y - h / 2).toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" fill="var(--damper)"/>`;
    }
    this.layers.dampers.innerHTML = html;
  }

  private drawCurve(): void {
    const pts = this.project.instrument.voicing;
    const line: [number, number][] = [];
    for (let k = K0; k <= K1; k++) line.push([LANE_C + voicingAt(pts, k) * LANE_S, ky(k)]);
    const area: [number, number][] = [[LANE_C, ky(K0)], ...line, [LANE_C, ky(K1)]];
    let html = `<polygon points="${P(area)}" fill="var(--red)" opacity="0.08" pointer-events="none"/>`;
    html += `<polyline points="${P(line)}" fill="none" stroke="var(--red)" stroke-width="1.4" pointer-events="none"/>`;
    pts.forEach(([k, v], i) => {
      html += `<circle class="vpt" data-i="${i}" cx="${(LANE_C + v * LANE_S).toFixed(1)}" cy="${ky(k).toFixed(1)}" r="4" fill="var(--case)" stroke="var(--red)" stroke-width="1.4"/>`;
    });
    this.layers.vcurve.innerHTML = html;
  }

  private drawDials(): void {
    const p = this.project;
    let html = "";
    let lh = "";
    DIALS.forEach((D, idx) => {
      const v = D.get(p);
      const n = clamp(D.toN(v), 0, 1);
      const cx = D.x;
      const cy = DIAL_Y;
      const dn = clamp(D.toN(D.def), 0, 1);
      html += `<g class="dial" data-id="${D.id}">`;
      html += `<circle cx="${cx}" cy="${cy}" r="${R + 14}" fill="transparent"/>`;
      for (let i = 0; i <= 26; i++) {
        const t = i / 26;
        const major = i % 13 === 0;
        const [ax, ay] = onArc(cx, cy, R + 4, t);
        const [bx, by] = onArc(cx, cy, R + (major ? 10 : 7), t);
        html += `<line x1="${ax.toFixed(1)}" y1="${ay.toFixed(1)}" x2="${bx.toFixed(1)}" y2="${by.toFixed(1)}" stroke="var(--line)" stroke-width="${major ? 0.9 : 0.5}"/>`;
      }
      html += `<circle class="ring" cx="${cx}" cy="${cy}" r="${R}" fill="var(--case)" stroke="var(--line)" stroke-width="1"/>`;
      html += `<circle cx="${cx}" cy="${cy}" r="${R - 6}" fill="none" stroke="var(--faint)" stroke-width="0.6"/>`;
      if (Math.abs(n - dn) > 0.002) html += `<path d="${arcPath(cx, cy, R + 4, dn, n)}" fill="none" stroke="var(--red)" stroke-width="2"/>`;
      const [dx, dy] = onArc(cx, cy, R + 4, dn);
      html += `<circle cx="${dx.toFixed(1)}" cy="${dy.toFixed(1)}" r="1.6" fill="var(--text)"/>`;
      const [ix, iy] = onArc(cx, cy, R - 3, n);
      const [jx, jy] = onArc(cx, cy, 7, n);
      html += `<line x1="${jx.toFixed(1)}" y1="${jy.toFixed(1)}" x2="${ix.toFixed(1)}" y2="${iy.toFixed(1)}" stroke="var(--ink)" stroke-width="2" stroke-linecap="round"/>`;
      html += `<circle cx="${cx}" cy="${cy}" r="2.5" fill="var(--ink)"/>`;
      html += `<title>${D.jp} — ${D.word(v)}</title>`;
      html += `<text x="${cx}" y="${cy - R - 22}" text-anchor="middle" font-size="10" letter-spacing="0.16em" fill="var(--text)">${D.en}</text>`;
      html += `<text x="${cx}" y="${cy + R + 30}" text-anchor="middle" font-size="21" font-weight="800" class="dnum">${dotNum(D.fmt(v))}</text>`;

      html += `</g>`;
      // 引出線
      const [tx, ty] = D.target(p);
      const top = cy - R - 50;
      lh += `<polyline points="${cx},${top} ${cx},${top - 18 - idx * 22} ${tx},${ty}" fill="none" stroke="var(--line)" stroke-width="0.6"/>`;
      lh += `<circle cx="${tx}" cy="${ty}" r="4" fill="none" stroke="var(--text)" stroke-width="0.8"/><circle cx="${tx}" cy="${ty}" r="1.2" fill="var(--text)"/>`;
    });
    this.layers.dials.innerHTML = html;
    this.layers.leaders.innerHTML = lh;
  }

  /** 仕込み: 物体を弦の上の位置 x/L に描く(エンジンの preps.keys) */
  private drawPreps(): void {
    const preps = this.project.preparations ? this.store.preps : null;
    let html = "";
    for (const { key, items } of preps?.keys ?? []) {
      const G = GEO[key];
      if (!G) continue;
      const a = G.strs[0];
      const b = G.strs[G.strs.length - 1];
      const h = Math.abs(b.p[1] - a.p[1]);
      for (const q of items) {
        const t = q.pos * a.tb;
        const x = (a.p[0] + b.p[0]) / 2 + G.d[0] * t;
        const y = (a.p[1] + b.p[1]) / 2 + G.d[1] * t;
        html += prepGlyph(q.kind, x, y, h);
      }
    }
    this.layers.preps.innerHTML = html;
  }

  /** いま触っている鍵の数値(図面の下) */
  private drawReadout(pending: Set<number>): void {
    const k = this.readK;
    const inst = this.project.instrument;
    const cs = stringCents(k, numValue(inst, "mistune"), numValue(inst, "seed"))
      .map((c) => (c >= 0 ? "+" : "−") + Math.abs(c).toFixed(2))
      .join(" / ");
    const v = voicingAt(inst.voicing, k);
    const info = this.store.keyInfo(k);
    const f0 = info ? info.f0 : freq12(k);
    const st = pending.has(k) ? "rendering" : this.project.notes.some((n) => n.key === k) ? "final" : "—";
    const preps = this.project.preparations ? this.store.preps : null;
    const items = preps?.keys.find((q) => q.key === k)?.items ?? [];
    const pp = items.map((q) => `${q.object} @ ${q.pos.toFixed(2)}`).join(", ");
    const text = `${keyName(k).padEnd(4, " ")}  ${f0.toFixed(2)} Hz${info ? "" : " (no key)"}  ·  ${nStrings(k)} str  ·  ${cs} ¢  ·  voicing ${(v >= 0 ? "+" : "−") + Math.abs(v).toFixed(2)}  ·  ${st}${pp ? `  ·  ${pp}` : ""}`;
    this.layers.readout.innerHTML = `<text x="${X_KEY0}" y="878" font-size="12" xml:space="preserve">${esc(text)}</text>`;
  }
}
