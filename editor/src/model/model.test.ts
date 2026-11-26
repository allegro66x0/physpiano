import { describe, expect, it } from "vitest";
import Ajv2020 from "ajv/dist/2020";
import { readExample, readSchemaFile } from "../testutil";
import {
  History,
  MeterMap,
  TempoMap,
  deleteNotes,
  newProject,
  nextNoteId,
  parseProject,
  pedalValueAt,
  secToSample,
  serializeProject,
  setFirstBpm,
  setFirstMeter,
  setPedal,
  setPedalRange,
  trimOverlaps,
  upsertNotes,
  validateProject,
  ProjectError,
  type MeterPoint,
  type Note,
  type PedalPoint,
  type TempoPoint,
} from "./index";

interface TempoCases {
  cases: { tempo: TempoPoint[]; points: [number, number][] }[];
  samples: { seconds: number; fs: number; sample: number }[];
  pedal_cases: { pedal: PedalPoint[]; values: [number, number][] }[];
  meter_cases: { meter: MeterPoint[]; bar_start_beats: [number, number][] }[];
}

const tc = readExample<TempoCases>("tempo_cases.json");

describe("tempo_cases.json(§2.1・§2.4)", () => {
  tc.cases.forEach((c, ci) => {
    it(`拍 → 秒 ケース ${ci + 1}`, () => {
      const m = new TempoMap(c.tempo);
      for (const [beat, sec] of c.points) {
        expect(Math.abs(m.beatToSec(beat) - sec)).toBeLessThan(1e-9);
        // 逆向き(秒 → 拍)も戻る
        expect(Math.abs(m.secToBeat(sec) - beat)).toBeLessThan(1e-9);
      }
    });
  });

  it("秒 → サンプル = floor(t × fs)", () => {
    for (const s of tc.samples) expect(secToSample(s.seconds, s.fs)).toBe(s.sample);
  });

  tc.pedal_cases.forEach((c, ci) => {
    it(`ペダルの値 ケース ${ci + 1}`, () => {
      for (const [beat, v] of c.values) expect(pedalValueAt(c.pedal, beat)).toBe(v);
    });
  });

  tc.meter_cases.forEach((c, ci) => {
    it(`小節の頭の拍 ケース ${ci + 1}`, () => {
      const m = new MeterMap(c.meter);
      for (const [bar, beat] of c.bar_start_beats) {
        expect(m.barStartBeat(bar)).toBeCloseTo(beat, 12);
        expect(m.barAt(beat).bar).toBe(bar);
      }
    });
  });

  it("tempo の最初の点が beat 0 でなければエラー", () => {
    expect(() => new TempoMap([{ beat: 1, bpm: 120 }])).toThrow();
  });
});

describe("拍子", () => {
  it("6/8 は 1 小節 3 拍、拍線は 8 分音符ごと", () => {
    const m = new MeterMap([{ bar: 1, num: 6, den: 8 }]);
    const lines = m.gridLines(0, 3, null);
    expect(lines.filter((l) => l.kind === "bar").map((l) => l.beat)).toEqual([0, 3]);
    expect(lines.filter((l) => l.kind === "beat").map((l) => l.beat)).toEqual([0.5, 1, 1.5, 2, 2.5]);
  });

  it("吸着は小節の頭から数える", () => {
    const m = new MeterMap([{ bar: 1, num: 3, den: 8 }]); // 1 小節 1.5 拍
    expect(m.snap(1.6, 1)).toBeCloseTo(1.5); // 2 小節目の頭
    expect(m.snap(2.4, 1)).toBeCloseTo(2.5); // 2 小節目の頭 + 1
    expect(m.snap(0.3, 0.25, "floor")).toBeCloseTo(0.25);
    expect(m.snap(0.3, null)).toBe(0.3);
  });
});

describe("ペダルの編集", () => {
  it("範囲を塗ると、その後ろはもとの値のまま", () => {
    const p: PedalPoint[] = [[0, 1], [8, 0]];
    const q = setPedalRange(p, 2, 4, 0);
    expect(q).toEqual([[0, 1], [2, 0], [4, 1], [8, 0]]);
    expect(pedalValueAt(q, 3)).toBe(0);
    expect(pedalValueAt(q, 5)).toBe(1);
  });

  it("同じ値の点はまとめる", () => {
    expect(setPedalRange([], 0, 4, 0)).toEqual([]);
    expect(setPedalRange([[0, 0.5]], 2, 3, 0.5)).toEqual([[0, 0.5]]);
  });
});

describe("同じ鍵の重なり(§2.3)", () => {
  const n = (id: string, beat: number, len: number, key = 60): Note => ({ id, beat, len, key, cents: 0, vel: 80 });

  it("あとの音の beat で前の音の len を切る", () => {
    const out = trimOverlaps([n("a", 0, 4), n("b", 1, 1), n("c", 0, 4, 62)]);
    expect(out.find((x) => x.id === "a")!.len).toBe(1);
    expect(out.find((x) => x.id === "b")!.len).toBe(1);
    expect(out.find((x) => x.id === "c")!.len).toBe(4); // 鍵が違えば切らない
  });

  it("重なっていなければ同じオブジェクトのまま(並びも変えない)", () => {
    const a = n("a", 0, 1);
    const b = n("b", 1, 1);
    const out = trimOverlaps([b, a]);
    expect(out[0]).toBe(b);
    expect(out[1]).toBe(a);
  });

  it("同じ鍵・同じ beat は prefer が勝つ(なければ並びの後)", () => {
    expect(trimOverlaps([n("a", 0, 1), n("b", 0, 2)]).map((x) => x.id)).toEqual(["b"]);
    expect(trimOverlaps([n("a", 0, 1), n("b", 0, 2)], new Set(["a"])).map((x) => x.id)).toEqual(["a"]);
  });

  it("upsertNotes は動かした音符が重なった前の音を切る", () => {
    const p = { ...newProject("t"), notes: [n("a", 0, 4), n("b", 8, 1)] };
    const q = upsertNotes(p, [{ ...p.notes[1], beat: 2 }]);
    expect(q.notes.map((x) => [x.id, x.beat, x.len])).toEqual([
      ["a", 0, 2],
      ["b", 2, 1],
    ]);
    expect(p.notes[0].len).toBe(4); // もとは変えない
  });

  it("nextNoteId は使われていない id を返す", () => {
    expect(nextNoteId([n("n1", 0, 1), n("n7", 0, 1), n("x", 0, 1)])).toBe("n8");
  });
});

describe("読み書き(§2.5 知らない項目を消さない)", () => {
  const fullText = readSchemaFile("examples/project_full.json");
  const minText = readSchemaFile("examples/project_min.json");

  it("project_full.json を読んで書くと、もとと同じ(x_future_field も残る)", () => {
    const p = parseProject(fullText);
    const back = JSON.parse(serializeProject(p));
    expect(back).toEqual(JSON.parse(fullText));
    expect(back.x_future_field).toEqual({ note: "知らない項目の例。画面は消さずに保存する" });
  });

  it("編集しても知らない項目は残る(プロジェクト・音符・ペダルの中)", () => {
    const raw = JSON.parse(fullText);
    raw.notes[0].x_note_extra = 1;
    raw.pedals.x_pedal_extra = "p";
    raw.instrument.room.x_room = true;
    let p = validateProject(raw);
    p = upsertNotes(p, [{ ...p.notes[0], vel: 100 }]);
    p = upsertNotes(p, [{ id: nextNoteId(p.notes), beat: 10, len: 1, key: 64, cents: 0, vel: 80 }]);
    p = deleteNotes(p, new Set(["n3"]));
    p = setFirstBpm(p, 100);
    p = setFirstMeter(p, 3, 4);
    p = setPedal(p, "sustain", 10, 12, 1);
    const back = JSON.parse(serializeProject(p));
    expect(back.x_future_field).toEqual(raw.x_future_field);
    expect(back.notes[0].x_note_extra).toBe(1);
    expect(back.notes[0].vel).toBe(100);
    expect(back.pedals.x_pedal_extra).toBe("p");
    expect(back.instrument.room.x_room).toBe(true);
    expect(back.tuning).toEqual(raw.tuning);
    expect(back.preparations).toEqual(raw.preparations);
    expect(back.tempo).toEqual([{ beat: 0, bpm: 100 }, { beat: 16, bpm: 72 }]);
    expect(back.meter).toEqual([{ bar: 1, num: 3, den: 4 }, { bar: 5, num: 6, den: 8 }]);
  });

  it("project_min.json も往復する", () => {
    expect(JSON.parse(serializeProject(parseProject(minText)))).toEqual(JSON.parse(minText));
  });

  it("新しいプロジェクトと、編集したものは JSON Schema に合う", () => {
    const ajv = new Ajv2020({ strict: false });
    const validate = ajv.compile(JSON.parse(readSchemaFile("project.schema.json")));
    let p = newProject();
    expect(validate(p), JSON.stringify(validate.errors)).toBe(true);
    p = upsertNotes(p, [{ id: "n1", beat: 0, len: 1, key: 60, cents: 0, vel: 80 }]);
    p = setPedal(p, "sustain", 0, 4, 0.5);
    expect(validate(JSON.parse(serializeProject(p))), JSON.stringify(validate.errors)).toBe(true);
    expect(validate(JSON.parse(fullText))).toBe(true);
  });

  it("形が違えばエラー(JSON Pointer 付き)", () => {
    const raw = JSON.parse(minText);
    raw.notes = [{ id: "n1", beat: 0, len: 1, key: 200, cents: 0, vel: 80 }];
    try {
      validateProject(raw);
      expect.unreachable();
    } catch (e) {
      expect(e).toBeInstanceOf(ProjectError);
      expect((e as ProjectError).path).toBe("/notes/0/key");
    }
    expect(() => parseProject('{"format": "physpiano/2"}')).toThrow(/format/);
    expect(() => parseProject("{")).toThrow(ProjectError);
  });
});

describe("undo / redo", () => {
  it("積む・戻す・やり直す", () => {
    const h = new History(0);
    h.set(1);
    h.set(2);
    expect(h.undo()).toBe(true);
    expect(h.present).toBe(1);
    expect(h.redo()).toBe(true);
    expect(h.present).toBe(2);
    h.undo();
    h.set(5); // 新しい変更で redo は消える
    expect(h.canRedo).toBe(false);
  });

  it("begin 〜 end の間の変更は 1 段", () => {
    const h = new History("a");
    h.begin();
    h.set("b");
    h.set("c");
    h.end();
    expect(h.present).toBe("c");
    h.undo();
    expect(h.present).toBe("a");
    h.begin();
    h.end(); // 変わっていなければ積まない
    expect(h.canUndo).toBe(false);
  });

  it("プロジェクトの undo は前のオブジェクトそのものに戻る", () => {
    const p0 = newProject("x");
    const h = new History(p0);
    h.set(upsertNotes(p0, [{ id: "n1", beat: 0, len: 1, key: 60, cents: 0, vel: 80 }]));
    h.undo();
    expect(h.present).toBe(p0);
  });
});
