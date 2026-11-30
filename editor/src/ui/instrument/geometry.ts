// 楽器の図面の形(docs/app_design.md §8.7。試作 docs/mockups/instrument.html と同じ寸法)。
// 蓋を外したグランドピアノを真上から見た図。鍵盤が左、直線の側板が上(低音が上)。viewBox は 1600 × 900。

import { K0, K1, nStrings } from "../../model/instrument";

export const Y_TOP = 112;
export const Y_BOT = 812;
export const DY = (Y_BOT - Y_TOP) / 88;
/** 鍵 → y(低音が上) */
export const ky = (k: number) => Y_TOP + (k - K0 + 0.5) * DY;

export const X_KEY0 = 26;
export const X_KEY1 = 150;
/** 整音の帯 */
export const LANE0 = 168;
export const LANE1 = 300;
export const LANE_C = (LANE0 + LANE1) / 2;
export const LANE_S = (LANE1 - LANE0) / 2 / 1.6;
/** チューニングピン・アグラフ */
export const X_PIN = 314;
export const X0 = 332;

export type Pt = [number, number];

const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

function cubic(p0: Pt, p1: Pt, p2: Pt, p3: Pt, n = 60): Pt[] {
  const out: Pt[] = [];
  for (let i = 0; i <= n; i++) {
    const t = i / n;
    const u = 1 - t;
    out.push([
      u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
      u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1],
    ]);
  }
  return out;
}

function arcPts(cx: number, cy: number, r: number, a0: number, a1: number, n = 60): Pt[] {
  const out: Pt[] = [];
  for (let i = 0; i <= n; i++) {
    const a = a0 + (a1 - a0) * (i / n);
    out.push([cx + r * Math.cos(a), cy + r * Math.sin(a)]);
  }
  return out;
}

// 外形: 直線の側板 → しっぽ(半径一定の円弧)→ 内側にえぐれた曲がり → 角でカクッと折れて → 高音側の腕木 → 手前
const TAIL = { cx: 1342, cy: 322, r: 230 };
const A_J = (89.5 * Math.PI) / 180;
const J: Pt = [TAIL.cx + TAIL.r * Math.cos(A_J), TAIL.cy + TAIL.r * Math.sin(A_J)];
const J_C: Pt = [J[0] - 250 * Math.sin(A_J), J[1] + 250 * Math.cos(A_J)];
const KINK: Pt = [693, 846];
const K_C: Pt = [KINK[0] + 225 * 0.55, KINK[1] - 225 * 0.835];
const f1 = (p: Pt) => p[0].toFixed(1) + " " + p[1].toFixed(1);
export const BENT: Pt[] = arcPts(TAIL.cx, TAIL.cy, TAIL.r, -Math.PI / 2, A_J).concat(cubic(J, J_C, K_C, KINK).slice(1));
export const OUT = {
  d: `M150 92 L${TAIL.cx} 92 A${TAIL.r} ${TAIL.r} 0 0 1 ${f1(J)} C${f1(J_C)} ${f1(K_C)} ${f1(KINK)} L150 846 Z`,
  pts: ([[150, 92]] as Pt[]).concat(BENT).concat([
    [150, 846],
    [150, 92],
  ]),
};
// 駒: 長駒(中音〜高音)と低音駒
export const LONG_BRIDGE = cubic([1262, 238], [1070, 290], [700, 540], [466, 828], 80);
export const BASS_BRIDGE = cubic([1500, 212], [1460, 270], [1400, 350], [1330, 418], 40);

function rayHit(p: Pt, d: Pt, poly: Pt[]): number {
  let best = Infinity;
  for (let i = 0; i < poly.length - 1; i++) {
    const [ax, ay] = poly[i];
    const [bx, by] = poly[i + 1];
    const ex = bx - ax;
    const ey = by - ay;
    const den = d[0] * ey - d[1] * ex;
    if (Math.abs(den) < 1e-9) continue;
    const t = ((ax - p[0]) * ey - (ay - p[1]) * ex) / den;
    const u = ((ax - p[0]) * d[1] - (ay - p[1]) * d[0]) / den;
    if (t > 1e-6 && u >= 0 && u <= 1) best = Math.min(best, t);
  }
  return best;
}

const tilt = (k: number) => (k <= 40 ? lerp(0.085, 0.15, (k - 21) / 19) : lerp(-0.02, 0.06, (k - 41) / 67));

export interface StringGeo {
  p: Pt;
  d: Pt;
  /** 駒までの長さ */
  tb: number;
  /** ヒッチピンまでの長さ */
  th: number;
}
export interface KeyGeo {
  y: number;
  d: Pt;
  strs: StringGeo[];
  L: number;
  bass: boolean;
}

/** 鍵ごとの弦の位置(線の始まりと駒・ヒッチピン) */
export const GEO: Record<number, KeyGeo> = {};
for (let k = K0; k <= K1; k++) {
  const n = nStrings(k);
  const y = ky(k);
  const t = tilt(k);
  const len = Math.hypot(1, t);
  const d: Pt = [1 / len, t / len];
  const strs: StringGeo[] = [];
  for (let i = 0; i < n; i++) {
    const p: Pt = [X0, y + (i - (n - 1) / 2) * 1.8];
    const th = rayHit(p, d, OUT.pts) - 16;
    let tb = rayHit(p, d, k <= 40 ? BASS_BRIDGE : LONG_BRIDGE);
    if (!Number.isFinite(tb)) tb = th - 40;
    strs.push({ p, d, tb, th });
  }
  GEO[k] = { y, d, strs, L: strs[0].tb, bass: k <= 40 };
}

/** 打弦位置(弦の長さの 1/8.6 × 詳細の打弦位置の倍率) */
export const strikeX = (k: number, strike: number) => X0 + GEO[k].L * (1 / 8.6) * strike;
export const strikeY = (k: number, strike: number) => GEO[k].y + (GEO[k].d[1] / GEO[k].d[0]) * (strikeX(k, strike) - X0);

/** 点の並び → points 属性 */
export const P = (pts: Pt[]) => pts.map((p) => p[0].toFixed(1) + "," + p[1].toFixed(1)).join(" ");
