import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { parseKeys, parsePrepDoc, prepKeysOf, resolveItem, serializePrepDoc } from "./prepDoc";
import { parseToml, tomlNumber } from "./toml";

const PREPS = join(__dirname, "../../../preps");
const files = readdirSync(PREPS).filter((f) => f.endsWith(".toml"));

describe("TOML の読み手", () => {
  it("使っている書き方を読む", () => {
    const t = parseToml(`
# コメント
name = "表" # 行末のコメント
presets.loose = { base = "bolt", gap = 6e-5 }
prep = [
  { keys = "C4", object = "bolt", pos = 0.17 },
  { keys = ["F3", 60, "A2-C3"], object = "rubber" },   # 末尾のカンマ
]
[[more]]
x = 1_000
y = 'リテラル'
`);
    expect(t.name).toBe("表");
    expect(t.presets).toEqual({ loose: { base: "bolt", gap: 6e-5 } });
    expect((t.prep as unknown[]).length).toBe(2);
    expect(t.more).toEqual([{ x: 1000, y: "リテラル" }]);
  });

  it("数を TOML に書く", () => {
    expect(tomlNumber(0.17)).toBe("0.17");
    expect(tomlNumber(3e-5)).toBe("3e-5");
    expect(tomlNumber(30000)).toBe("30000");
    expect(tomlNumber(1.5e6)).toBe("1.5e+6");
  });
});

describe("鍵の指定", () => {
  it("番号・音名・範囲・リスト", () => {
    expect(parseKeys(60)).toEqual([60]);
    expect(parseKeys("F#3")).toEqual([54]);
    expect(parseKeys("Bb2")).toEqual([46]);
    expect(parseKeys("A2-C3")).toEqual([45, 46, 47, 48]);
    expect(parseKeys(["C4", 62, "36-37"])).toEqual([60, 62, 36, 37]);
  });
});

describe("preps/ の仕込み表", () => {
  for (const f of files) {
    it(`${f}: 読めて、書き戻しても同じ中身`, () => {
      const doc = parsePrepDoc(readFileSync(join(PREPS, f), "utf-8"));
      expect(doc.error).toBeUndefined();
      expect(doc.items.length).toBeGreaterThan(0);
      // どの物体もプリセットが引ける
      for (const it of doc.items) expect(resolveItem(it, doc), `${f} ${it.object}`).not.toBeNull();
      const back = parsePrepDoc(serializePrepDoc(doc));
      const strip = (d: typeof doc) => d.items.map(({ id: _id, ...rest }) => rest).sort((a, b) => a.key - b.key || a.object.localeCompare(b.object));
      expect(strip(back)).toEqual(strip(doc));
      expect(back.name).toBe(doc.name);
      expect(back.presets).toEqual(doc.presets);
      expect(prepKeysOf(back).length).toBeGreaterThan(0);
    });
  }
});
