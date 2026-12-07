import { describe, expect, it } from "vitest";
import { newProject, upsertNotes, validateProject, withRoot, withTuning } from "./project";
import { notePitch, pitchContext, placePitch, rowStringOf, snapPitch, stringAt, stringIdOf } from "./pitchGrid";
import {
  TUNING_PRESETS, canPickRoot, identifyTuning, presetSetting, rootedKbm, setRoot, setTuningSetting, settingFromScl, tuningHz,
} from "./tuning";
import type { Note } from "./types";

// 期待値はエンジン(tuning.py。ストレッチなし)で求めたもの
const KEY_CASES: [string, number, [number, number][]][] = [
  ["ji", 0, [[60, 264.0], [64, 330.0], [67, 396.0], [69, 440.0]]],
  ["ji", 2, [[62, 293.333333], [66, 366.666667], [69, 440.0]]],
  ["meantone", 0, [[60, 263.181429], [64, 328.97684], [69, 440.0]]],
];

const withSetting = (id: string, root = 0) => setTuningSetting(newProject("t"), presetSetting(id, root));

describe("音律の設定(§2.2・§8.9)", () => {
  it("12 平均律は tuning も pitch_grid もなし", () => {
    const p = withSetting("12edo");
    expect(p.tuning).toBeNull();
    expect(p.pitch_grid).toBeUndefined();
  });

  it("24・19 平均律はピアノを 12 平均律のまま、pitch_grid に入れる", () => {
    for (const id of ["24edo", "19edo"]) {
      const p = withSetting(id);
      expect(p.tuning).toBeNull();
      expect(p.pitch_grid?.scl).toContain("平均律");
      expect(() => validateProject(p)).not.toThrow();
    }
  });

  KEY_CASES.forEach(([id, root, pts]) => {
    it(`${id}(主音 ${root})は鍵ごとに調律し、周波数がエンジンと同じ`, () => {
      const hz = tuningHz(withSetting(id, root).tuning);
      for (const [k, f] of pts) expect(hz(k)).toBeCloseTo(f, 5);
    });
  });

  it("選んだ音律と主音を見分ける(保存して開き直しても同じ)", () => {
    for (const pre of TUNING_PRESETS) {
      for (const root of pre.kind === "keys" && pre.scl ? [0, 2, 11] : [0]) {
        const back = JSON.parse(JSON.stringify(withSetting(pre.id, root)));
        expect(identifyTuning(back)).toMatchObject({ id: pre.id, root, kind: pre.kind });
      }
    }
  });

  it("自分の .scl: 12 音なら鍵ごとに調律(主音を選べる)、それ以外は格子", () => {
    const twelve = "! x\n12 音\n 12\n!\n" + Array.from({ length: 11 }, (_, i) => ` ${(i + 1) * 100 + 3}.0`).join("\n") + "\n 2/1\n";
    const five = "! x\n5 平均律\n 5\n!\n 240.0\n 480.0\n 720.0\n 960.0\n 2/1\n";
    const a = setTuningSetting(newProject("t"), settingFromScl(twelve, "a.scl"));
    expect(a.tuning?.kbm).toBe(rootedKbm(0));
    expect(identifyTuning(a)).toMatchObject({ id: "file", kind: "keys" });
    expect(canPickRoot(a)).toBe(true);
    expect(identifyTuning(setRoot(a, 7)).root).toBe(7);
    const b = setTuningSetting(newProject("t"), settingFromScl(five, "b.scl"));
    expect(b.tuning).toBeNull();
    expect(identifyTuning(b)).toMatchObject({ id: "file", kind: "grid", name: "5 平均律" });
  });
});

describe("譜面の高さの軸(pitchGrid)", () => {
  const note = (id: string, key: number, cents: number, beat = 0, len = 1): Note => ({ id, beat, len, key, cents, vel: 80 });

  it("24 平均律: 鍵の上と、鍵と鍵の間(±50 ¢)に吸着する", () => {
    const ctx = pitchContext(withSetting("24edo"));
    expect(snapPitch(60.1, ctx)).toBeCloseTo(60, 9);
    expect(snapPitch(60.4, ctx)).toBeCloseTo(60.5, 9);
    // 間の高さは下の鍵 + 50 ¢
    expect(placePitch(60.5, { beat: 0, len: 1 }, [], ctx)).toEqual({ key: 60, cents: 50 });
    // 格子の音律では高さごとに弦があるので、鍵 60 が同じ時刻に鳴っていても借りない(§8.13)
    expect(placePitch(60.5, { beat: 0, len: 1 }, [note("a", 60, 0)], ctx)).toEqual({ key: 60, cents: 50 });
  });

  it("19 平均律: 0 段目 = C4、1 段 ≒ 63 ¢", () => {
    const ctx = pitchContext(withSetting("19edo"));
    expect(snapPitch(60.6, ctx)).toBeCloseTo(60 + 1200 / 19 / 100, 6);
    const at = placePitch(60 + 2 * (12 / 19), { beat: 0, len: 1 }, [], ctx); // 126.3 ¢ → 鍵 61 + 26.3 ¢
    expect(at.key).toBe(61);
    expect(at.cents).toBeCloseTo(26.316, 3);
  });

  it("純正律: 置ける高さは鍵の調律の高さ(鍵 + cents 0)。音符の高さは鍵のずれ込み", () => {
    const ctx = pitchContext(withSetting("ji"));
    // 主音 C・A4 = 440 Hz なので C4 = 264 Hz(+15.6 ¢)、E4 = 330 Hz(+2.0 ¢)、A4 は ±0
    const e4 = snapPitch(64, ctx);
    expect(e4).toBeCloseTo(64 + (1200 * Math.log2(330 / (440 * 2 ** (-5 / 12)))) / 100, 6);
    expect(snapPitch(60.1, ctx)).toBeCloseTo(60 + (1200 * Math.log2(264 / (440 * 2 ** (-9 / 12)))) / 100, 6);
    expect(placePitch(e4, { beat: 0, len: 1 }, [], ctx)).toEqual({ key: 64, cents: 0 });
    expect(notePitch(note("e", 64, 0), ctx)).toBeCloseTo(e4, 9);
  });

  it("12 平均律: 今までどおり鍵の上だけ", () => {
    const ctx = pitchContext(newProject("t"));
    expect(snapPitch(60.4, ctx)).toBe(60);
    expect(placePitch(60, { beat: 0, len: 1 }, [], ctx)).toEqual({ key: 60, cents: 0 });
  });

  it("12 音の音律で Alt の自由な高さが重なったときだけ、隣の鍵を借りる(同じ仕込みの鍵だけ)", () => {
    const ctx = pitchContext(newProject("t"), (k) => (k === 61 ? "bolt" : ""));
    expect(placePitch(60.4, { beat: 0, len: 1 }, [note("a", 60, 0)], pitchContext(newProject("t")))).toEqual({ key: 61, cents: -60 });
    // 鍵 61 は仕込みが違うので使わない(鍵 60 のまま。前の音が切られる)
    expect(placePitch(60.4, { beat: 0, len: 1 }, [note("a", 60, 0)], ctx)).toEqual({ key: 60, cents: 40 });
  });

  it("弦(§8.13): 24 平均律では C4 と C4+50 は別の弦、同じ弦は重ねない", () => {
    let p = withSetting("24edo");
    p = upsertNotes(p, [note("a", 60, 0, 0, 2), note("b", 60, 50, 0, 2)]);
    expect(p.notes.map((n) => n.len)).toEqual([2, 2]); // 切られない
    p = upsertNotes(p, [note("c", 61, -50, 1, 2)]); // C4+50 と同じ弦(C#4 − 50)
    expect(p.notes.find((n) => n.id === "b")!.len).toBe(1); // 前の C4+50 が切られる
    // 12 平均律では今までどおり同じ鍵
    let q = upsertNotes(newProject("t"), [note("a", 60, 0, 0, 2), note("b", 60, 30, 1, 2)]);
    expect(q.notes.find((n) => n.id === "a")!.len).toBe(1);
    q = upsertNotes(q, []);
  });

  it("高さ → 弦: 19 平均律は一番近い格子の高さ、12 音の音律は一番近い鍵", () => {
    const c19 = pitchContext(withSetting("19edo"));
    const s = stringAt(62, c19); // D4 に一番近い 19 平均律の段 = 3 段目(189.5 ¢)
    expect(s.pitch).toBeCloseTo(60 + (3 * 12) / 19, 6);
    expect(s.key).toBe(62);
    expect(s.cents).toBeCloseTo(-10.526, 2);
    const ji = pitchContext(withSetting("ji"));
    expect(stringAt(60.5, ji)).toMatchObject({ key: 60, cents: 0 });
    // 仕込み表の行は 12 平均律の名目で一番近い鍵(エンジンと同じ。同点は下)
    expect(rowStringOf(60, 50, ji)).toMatchObject({ key: 60, cents: 0 });
    expect(rowStringOf(60, 51, ji)).toMatchObject({ key: 61, cents: 0 });
    expect(rowStringOf(60, 50, pitchContext(withSetting("24edo")))).toMatchObject({ key: 60, cents: 50 });
    expect(stringIdOf(note("x", 60, 50), pitchContext(withSetting("24edo")))).not.toBe(stringIdOf(note("y", 60, 0), pitchContext(withSetting("24edo"))));
  });
});

describe("音律を替えたときの重なり(§2.3・§8.13)", () => {
  const n = (id: string, key: number, cents: number, beat: number, len: number): Note => ({ id, beat, len, key, cents, vel: 80 });

  it("24 平均律で別の弦だった C4 と C4+50 は、12 平均律にすると同じ鍵なので、音符を動かしたときと同じ規則で前の音を切る", () => {
    let p = upsertNotes(withSetting("24edo"), [n("a", 60, 0, 0, 2), n("b", 60, 50, 1, 2)]);
    expect(p.notes.map((x) => x.len)).toEqual([2, 2]); // 24 平均律では重ならない
    p = withTuning(p, presetSetting("12edo"));
    expect(p.tuning).toBeNull();
    expect(p.pitch_grid).toBeUndefined();
    expect(p.notes).toEqual([n("a", 60, 0, 0, 1), n("b", 60, 50, 1, 2)]);
  });

  it("同じ拍に重なったら、並びの後の音が勝つ(§8.5 の 1 と同じ)", () => {
    const p = upsertNotes(withSetting("24edo"), [n("a", 60, 0, 0, 1), n("b", 60, 50, 0, 1)]);
    expect(withTuning(p, presetSetting("12edo")).notes).toEqual([n("b", 60, 50, 0, 1)]);
  });

  it("重ならなければ音符はそのまま(同じ版を返す)", () => {
    const p = upsertNotes(withSetting("24edo"), [n("a", 60, 0, 0, 1), n("b", 60, 50, 1, 1)]);
    const q = withTuning(p, presetSetting("12edo"));
    expect(q.notes).toBe(p.notes);
    expect(withTuning(q, presetSetting("12edo"))).toBe(q);
  });

  it("主音を替えるときも同じ関数を通す(鍵ごとの調律では弦 = 鍵なので、重なりは増えない)", () => {
    const p = upsertNotes(withSetting("ji"), [n("a", 60, 0, 0, 1), n("b", 62, 0, 0, 1)]);
    const q = withRoot(p, 2);
    expect(identifyTuning(q).root).toBe(2);
    expect(q.notes).toBe(p.notes);
  });
});
