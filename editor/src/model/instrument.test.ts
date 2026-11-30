import { describe, expect, it } from "vitest";
import {
  applySlot, choiceValue, defaultInstrument, isDefault, numValue, resetItem, setChoice, setNum, setPreparations, setVoicing,
  slotOf, voicingAt,
} from "./instrument";
import { newProject } from "./project";

describe("楽器の設定(model/instrument.ts)", () => {
  it("省いた項目は既定値として読む", () => {
    const inst = newProject().instrument;
    expect(numValue(inst, "mistune")).toBe(1);
    expect(numValue(inst, "seed")).toBe(0);
    expect(numValue(inst, "stretch")).toBe(1);
    expect(numValue(inst, "mass")).toBe(1);
    expect(numValue(inst, "damper")).toBe(0.25);
    expect(numValue(inst, "wet")).toBe(0.3);
    expect(choiceValue(inst, "tone_version")).toBe("4");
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
