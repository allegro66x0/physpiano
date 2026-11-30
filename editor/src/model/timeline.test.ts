import { describe, expect, it } from "vitest";
import { MeterMap } from "./meter";
import { newProject, validateProject } from "./project";
import { TempoMap } from "./time";
import {
  deleteMeterPoint,
  deleteTempoPoint,
  moveMeterPoint,
  moveTempoPoint,
  parseMeter,
  setMeterAt,
  setMeterPoint,
  setTempoAt,
  setTempoPoint,
} from "./timeline";

describe("テンポのトラック", () => {
  it("点を置くと beat の昇順に並び、同じ拍は置き換える", () => {
    let p = newProject("t");
    p = setTempoPoint(p, 8, 90);
    p = setTempoPoint(p, 4, 60);
    p = setTempoPoint(p, 8, 100);
    expect(p.tempo.map((q) => [q.beat, q.bpm])).toEqual([[0, 120], [4, 60], [8, 100]]);
    // 秒: 0〜4 拍 = 2 秒、4〜8 拍 = 4 秒、8 拍から 100 bpm
    const t = new TempoMap(p.tempo);
    expect(t.beatToSec(8)).toBeCloseTo(6, 9);
    expect(t.beatToSec(9)).toBeCloseTo(6.6, 9);
    expect(() => validateProject(p)).not.toThrow();
  });

  it("その拍で効いている点を変える(点は増やさない)", () => {
    let p = setTempoPoint(newProject("t"), 4, 60);
    p = setTempoAt(p, 5.5, 72);
    expect(p.tempo.map((q) => [q.beat, q.bpm])).toEqual([[0, 120], [4, 72]]);
    p = setTempoAt(p, 1, 130);
    expect(p.tempo.map((q) => [q.beat, q.bpm])).toEqual([[0, 130], [4, 72]]);
  });

  it("動かす: beat 0 の点は位置が動かず、ほかの点は行き先の点を置き換える", () => {
    let p = setTempoPoint(setTempoPoint(newProject("t"), 4, 60), 8, 90);
    expect(moveTempoPoint(p, 0, 3, 100).tempo[0]).toEqual({ beat: 0, bpm: 100 });
    p = moveTempoPoint(p, 4, 8, 66);
    expect(p.tempo.map((q) => [q.beat, q.bpm])).toEqual([[0, 120], [8, 66]]);
    // beat 0 には重ねない
    expect(moveTempoPoint(p, 8, 0, 66)).toBe(p);
  });

  it("消す: beat 0 の点は消せない。bpm は 1〜1000 に収める", () => {
    let p = setTempoPoint(newProject("t"), 4, 5000);
    expect(p.tempo[1].bpm).toBe(1000);
    expect(deleteTempoPoint(p, 0)).toBe(p);
    p = deleteTempoPoint(p, 4);
    expect(p.tempo).toEqual([{ beat: 0, bpm: 120 }]);
  });

  it("知らない項目は残す", () => {
    let p = newProject("t");
    p = { ...p, tempo: [{ beat: 0, bpm: 120, label: "intro" }] };
    p = setTempoAt(p, 0, 90);
    expect(p.tempo[0]).toEqual({ beat: 0, bpm: 90, label: "intro" });
  });
});

describe("拍子のトラック(変拍子)", () => {
  it("小節の頭で拍子を変え、小節の頭の拍が拍子どおりに並ぶ", () => {
    let p = newProject("m");
    p = setMeterPoint(p, 3, 7, 8);
    p = setMeterPoint(p, 5, 5, 4);
    const m = new MeterMap(p.meter);
    // 4/4 × 2(8 拍)→ 7/8 × 2(3.5 拍ずつ)→ 5/4
    expect([1, 2, 3, 4, 5, 6].map((b) => m.barStartBeat(b))).toEqual([0, 4, 8, 11.5, 15, 20]);
    expect(() => validateProject(p)).not.toThrow();
  });

  it("分母は 2 の累乗でなくてよい(1〜64 の整数)", () => {
    const p = setMeterPoint(newProject("m"), 2, 3, 10);
    expect(new MeterMap(p.meter).barStartBeat(3)).toBeCloseTo(4 + 1.2, 9);
    expect(() => validateProject(p)).not.toThrow();
    expect(() => validateProject(setMeterPoint(newProject("m"), 2, 3, 65))).toThrow();
  });

  it("効いている拍子を変える・動かす・消す(bar 1 は動かさない・消さない)", () => {
    let p = setMeterPoint(newProject("m"), 3, 7, 8);
    expect(setMeterAt(p, 4, 6, 8).meter).toEqual([{ bar: 1, num: 4, den: 4 }, { bar: 3, num: 6, den: 8 }]);
    expect(setMeterAt(p, 2, 3, 4).meter[0]).toEqual({ bar: 1, num: 3, den: 4 });
    p = moveMeterPoint(p, 3, 5);
    expect(p.meter).toEqual([{ bar: 1, num: 4, den: 4 }, { bar: 5, num: 7, den: 8 }]);
    expect(moveMeterPoint(p, 1, 4)).toBe(p);
    expect(deleteMeterPoint(p, 1)).toBe(p);
    expect(deleteMeterPoint(p, 5).meter).toEqual([{ bar: 1, num: 4, den: 4 }]);
  });

  it("「7/8」のような入力を読む", () => {
    expect(parseMeter("7/8", 4)).toEqual({ num: 7, den: 8 });
    expect(parseMeter(" 5 / 16 ", 4)).toEqual({ num: 5, den: 16 });
    expect(parseMeter("3", 8)).toEqual({ num: 3, den: 8 });
    expect(parseMeter("3/10", 4)).toEqual({ num: 3, den: 10 });
    expect(parseMeter("0/4", 4)).toBeNull();
    expect(parseMeter("4/65", 4)).toBeNull();
    expect(parseMeter("abc", 4)).toBeNull();
  });
});

describe("三連の吸着", () => {
  it("1/8 三連(1/3 拍)は小節の頭から数える。7/8 の小節でも", () => {
    const m = new MeterMap([{ bar: 1, num: 4, den: 4 }, { bar: 2, num: 7, den: 8 }]);
    expect(m.snap(0.3, 1 / 3)).toBeCloseTo(1 / 3, 9);
    expect(m.snap(1.6, 1 / 3)).toBeCloseTo(5 / 3, 9);
    // 2 小節目の頭 = 4 拍。そこから 1/3 ずつ
    expect(m.snap(4.7, 1 / 3)).toBeCloseTo(4 + 2 / 3, 9);
    expect(m.snap(4.7, 1 / 6)).toBeCloseTo(4 + 4 / 6, 9);
    const lines = m.gridLines(0, 1, 1 / 3).filter((l) => l.kind === "sub").map((l) => l.beat);
    expect(lines.map((b) => Math.round(b * 1000) / 1000)).toEqual([0.333, 0.667]);
  });
});

describe("5・7 連符の吸着", () => {
  it("8 分の 5 連符(0.4 拍)・4 分の 7 連符(4/7 拍)も小節の頭から数える", () => {
    const m = new MeterMap([{ bar: 1, num: 4, den: 4 }]);
    expect(m.snap(0.75, 0.5 * (4 / 5))).toBeCloseTo(0.8, 9);
    expect(m.snap(1.1, 1 * (4 / 7))).toBeCloseTo(8 / 7, 9);
    expect(m.snap(4.3, 0.5 * (4 / 5))).toBeCloseTo(4.4, 9);
  });
});
