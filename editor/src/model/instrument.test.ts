import { describe, expect, it } from "vitest";
import { readSchemaFile } from "../testutil";
import {
  CHOICES, applySlot, choiceValue, defaultInstrument, freq12, isDefault, nStrings, numValue, resetItem, setChoice, setNum,
  setPreparations, setVoicing, slotOf, stringCents, voicingAt,
} from "./instrument";
import { stringCount } from "./prepDoc";
import { newProject } from "./project";

describe("弦の本数(楽器のタブの図)", () => {
  it("エンジン(params.n_strings_for: 40 Hz 未満 1 本、90 Hz 未満 2 本、それより上 3 本)と同じ", () => {
    expect(nStrings(27)).toBe(1); // D#1 38.9 Hz
    expect(nStrings(28)).toBe(2); // E1 41.2 Hz
    expect(nStrings(41)).toBe(2); // F2 87.3 Hz
    expect(nStrings(42)).toBe(3); // F#2 92.5 Hz(以前は 2 本で描いていた)
    expect(nStrings(43)).toBe(3); // G2 98.0 Hz(同上)
    expect(nStrings(44)).toBe(3);
    // PREP のタブ(stringCount)と全部の鍵で同じ
    for (let k = 21; k <= 108; k++) expect(nStrings(k), `鍵 ${k}`).toBe(stringCount(freq12(k)));
    expect(stringCents(42, 1, 0)).toHaveLength(3);
  });
});

describe("楽器の設定(model/instrument.ts)", () => {
  it("省いた項目は既定値として読む", () => {
    const inst = newProject().instrument;
    expect(numValue(inst, "mistune")).toBe(1);
    expect(numValue(inst, "seed")).toBe(0);
    expect(numValue(inst, "stretch")).toBe(1);
    expect(numValue(inst, "mass")).toBe(1);
    expect(numValue(inst, "damper")).toBe(0.25);
    expect(numValue(inst, "wet")).toBe(0.3);
    expect(choiceValue(inst, "tone_version")).toBe("6");
    expect(isDefault(inst, "prompt")).toBe(true);
  });

  it("tone の項目は既定と同じなら消す・知らない項目は残す", () => {
    let p = newProject();
    p = { ...p, instrument: { ...p.instrument, future: 1, tone: { other: "x" } } };
    p = setNum(p, "mass", 1.5);
    expect(p.instrument.tone).toEqual({ other: "x", hammer_mass: 1.5 });
    expect(p.instrument.future).toBe(1);
    p = setNum(p, "mass", 1);
    expect(p.instrument.tone).toEqual({ other: "x" });
    p = setChoice(p, "tone_version", "2");
    expect(p.instrument.tone?.version).toBe(2);
    p = resetItem(p, "tone_version");
    expect(p.instrument.tone?.version).toBeUndefined();
  });

  it("版の 3 つ(音色の版・弦の非線形・響板の版): 選択肢はスキーマ(エンジンが読むもの)と同じ。既定を選ぶと消す", () => {
    const tone = JSON.parse(readSchemaFile("project.schema.json")).properties.instrument.properties.tone.properties;
    for (const id of Object.keys(CHOICES)) {
      const c = CHOICES[id];
      const en = tone[c.key].enum as unknown[];
      expect(new Set(c.options.map(c.toData)), id).toEqual(new Set(en)); // 並びは画面の順(新しいものから)
      expect(c.options, id).toContain(c.def);
      // 既定はエンジンの既定(defaults.py)と同じ。スキーマの default が両方をつなぐ(エンジン側は tests_defaults.py が確かめる)
      expect(c.toData(c.def), id).toEqual(tone[c.key].default);
      let p = newProject();
      expect(choiceValue(p.instrument, id)).toBe(c.def);
      const other = c.options.find((o) => o !== c.def)!;
      p = setChoice(p, id, other);
      expect(p.instrument.tone?.[c.key]).toEqual(c.toData(other)); // version は数で書く(スキーマは integer)
      p = setChoice(p, id, c.def);
      expect(p.instrument.tone && c.key in p.instrument.tone, id).toBe(false); // 既定は書かない(省けばエンジンの既定)
    }
  });

  it("instrument・room の項目を書く。同じ値なら同じ Project を返す", () => {
    const p0 = newProject();
    expect(setNum(p0, "wet", 0.3)).toBe(p0);
    const p1 = setNum(p0, "wet", 0.5);
    expect(p1.instrument.room.wet).toBe(0.5);
    const p2 = setNum(p1, "seed", 42.4);
    expect(p2.instrument.mistune_seed).toBe(42);
    expect(p0.instrument.room.wet).toBe(0.3); // 元は変えない
  });

  it("整音の折れ線: 補間と端の外", () => {
    const pts: [number, number][] = [[30, -1], [60, 1], [90, 0]];
    expect(voicingAt(pts, 21)).toBe(-1);
    expect(voicingAt(pts, 45)).toBeCloseTo(0);
    expect(voicingAt(pts, 108)).toBe(0);
    const p = setVoicing(newProject(), [[21, 2], [108, -0.12345]]);
    expect(p.instrument.voicing).toEqual([[21, 1.5], [108, -0.123]]);
  });

  it("全リセットの既定は gain_db と知らない項目を残す・A / B の入れ替え", () => {
    let p = newProject();
    p = { ...p, instrument: { ...p.instrument, gain_db: -3, mistune: 3, future: true } };
    const d = defaultInstrument(p.instrument);
    expect(d.gain_db).toBe(-3);
    expect(d.future).toBe(true);
    expect(d.mistune).toBeUndefined();
    const a = slotOf(p);
    const q = setPreparations(setNum(p, "mistune", 0), { toml: "prep = []", file: "x.toml" });
    const back = applySlot(q, a);
    expect(back.instrument).toBe(p.instrument);
    expect(back.preparations).toBeNull();
  });
});
