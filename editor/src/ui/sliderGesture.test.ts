// スライダーのドラッグを 1 段にする(離す・取り消すのどちらでも 1 回だけ終える)
import { describe, expect, it } from "vitest";
import { sliderGesture } from "./sliderGesture";

describe("スライダーのドラッグ", () => {
  it("離したら 1 回だけ終える(あとの pointerup では終えない)", () => {
    const w = new EventTarget();
    let begun = 0;
    let ended = 0;
    sliderGesture(() => begun++, () => ended++, w);
    expect(begun).toBe(1);
    w.dispatchEvent(new Event("pointerup"));
    w.dispatchEvent(new Event("pointerup"));
    w.dispatchEvent(new Event("pointercancel"));
    expect(ended).toBe(1);
  });

  it("取り消された(pointercancel)ときも終え、残った pointerup の待ちで、あとの操作を終えない", () => {
    const w = new EventTarget();
    let ended = 0;
    sliderGesture(() => {}, () => ended++, w);
    w.dispatchEvent(new Event("pointercancel"));
    expect(ended).toBe(1);
    w.dispatchEvent(new Event("pointerup"));
    expect(ended).toBe(1);
  });
});
