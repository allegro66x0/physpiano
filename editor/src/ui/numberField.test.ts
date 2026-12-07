// 数の欄(テンポ・拍子・強さ・セント)の確定の決まり。キーを押してから欄を出る(blur)までを、画面と同じ順に呼ぶ
import { describe, expect, it } from "vitest";
import { FIELD_ATTR, FieldKeys, leaveFieldBeforePress } from "./numberField";

describe("打ちかけの欄から、ほかのところを押したとき", () => {
  const field = (mark: boolean) => {
    const el = {
      blurred: 0,
      blur() {
        el.blurred++;
      },
      contains: (n: unknown) => n === el,
      getAttribute: (name: string) => (mark && name === FIELD_ATTR ? "" : null),
    };
    return el;
  };

  it("押した処理(ドラッグの始まり)より先に欄を出る(確定が、ドラッグの前の 1 段になる)", () => {
    const f = field(true);
    expect(leaveFieldBeforePress(f, { canvas: true })).toBe(true);
    expect(f.blurred).toBe(1);
  });

  it("欄そのものを押したとき・数の欄でないときは何もしない", () => {
    const f = field(true);
    expect(leaveFieldBeforePress(f, f)).toBe(false);
    const other = field(false);
    expect(leaveFieldBeforePress(other, {})).toBe(false);
    expect(leaveFieldBeforePress(null, {})).toBe(false);
    expect(f.blurred + other.blurred).toBe(0);
  });
});

describe("数の欄の確定", () => {
  it("Escape は打った値を捨てる(続く blur で確定しない)", () => {
    const f = new FieldKeys();
    expect(f.key("Escape", "200", 1, 999)).toBe("revert");
    expect(f.blur("200", 1, 999)).toBeNull();
  });

  it("Enter は 1 回だけ確定する(続く blur でもう一度確定しない)", () => {
    const f = new FieldKeys();
    expect(f.key("Enter", "90", 1, 999)).toEqual({ commit: 90 });
    expect(f.blur("90", 1, 999)).toBeNull();
  });

  it("外に出たら確定する。範囲の外・空・数でなければ元に戻す", () => {
    const f = new FieldKeys();
    expect(f.blur("100", 1, 999)).toEqual({ commit: 100 });
    expect(f.blur("0", 1, 999)).toBe("revert");
    expect(f.blur(" ", 1, 999)).toBe("revert");
    expect(f.blur("abc", 1, 999)).toBe("revert");
  });

  it("Enter で読めない値なら元に戻す", () => {
    const f = new FieldKeys();
    expect(f.key("Enter", "5000", 1, 999)).toBe("revert");
    expect(f.blur("5000", 1, 999)).toBeNull();
  });

  it("Enter・Escape のあとにもう一度入って出たら、ふつうに確定する", () => {
    const f = new FieldKeys();
    f.key("Escape", "1", 1, 999);
    f.blur("1", 1, 999);
    f.focus();
    expect(f.blur("120", 1, 999)).toEqual({ commit: 120 });
    // blur が来ないまま入り直しても(欄が消えたなど)、前の Enter を引きずらない
    f.key("Enter", "130", 1, 999);
    f.focus();
    expect(f.blur("140", 1, 999)).toEqual({ commit: 140 });
  });

  it("ほかのキーは何もしない", () => {
    const f = new FieldKeys();
    expect(f.key("a", "1", 1, 999)).toBeNull();
    expect(f.key("Tab", "1", 1, 999)).toBeNull();
    expect(f.blur("12", 1, 999)).toEqual({ commit: 12 });
  });
});
