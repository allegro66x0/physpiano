// 数の欄(App.tsx の NumberField)の確定の決まり。React の外に出してテストする。
// - Enter: 確定して欄を出る。Escape: 打った値を捨てて欄を出る。外に出た(クリックなど): 確定。
// - Enter・Escape のあとは画面が自分で blur するので、その blur では何もしない。
//   以前は blur でも確定していたので、Escape でも打った値が確定し(blur の時点では、打った値がまだ残っている)、
//   Enter では 2 回確定して 2 段積まれ、Ctrl+Z を 1 回押しても何も起きないように見えた。

/** 数の欄の印(打ちかけのまま、ほかのところを押したら、押した処理より先に欄を出る) */
export const FIELD_ATTR = "data-commit-on-press";

/** leaveFieldBeforePress が触るもの(画面では document.activeElement) */
export interface FieldLike {
  blur(): void;
  contains(n: never): boolean;
  getAttribute(name: string): string | null;
}

/**
 * 打ちかけの数の欄から、ほかのところを押した: 押した処理(譜面のドラッグの始まり)より先に欄を出て確定する。
 * window の pointerdown(capture)で呼ぶ。ふつうは押したあとの mousedown で欄を出るので、確定がドラッグの始まりより
 * あとになり、ドラッグがつかんだときの版から計算して上書きした(欄の確定を消す)。先に出れば、確定はドラッグの前の 1 段になり、
 * ドラッグはそれを含む版から計算する(同じものを変えればドラッグが勝つ)。欄を出たら true
 */
export function leaveFieldBeforePress(active: FieldLike | null, target: unknown): boolean {
  if (!active || active.getAttribute(FIELD_ATTR) === null || active.contains(target as never)) return false;
  active.blur();
  return true;
}

/** 確定する値 / 元の値に戻す / 何もしない */
export type FieldResult = { commit: number } | "revert" | null;

/** 打った文字 → 値(空・数でない・範囲の外なら null) */
export function parseField(text: string, min: number, max: number): number | null {
  const v = Number(text);
  return text.trim() !== "" && Number.isFinite(v) && v >= min && v <= max ? v : null;
}

export class FieldKeys {
  /** Enter・Escape で決めたので、続く blur では何もしない */
  private settled = false;

  /** 欄に入った(前の Enter・Escape のあとに blur が来ていなくても引きずらない) */
  focus(): void {
    this.settled = false;
  }

  /** キーを押した。Enter・Escape なら決めて(呼び手はこのあと blur する)、ほかのキーは何もしない */
  key(key: string, text: string, min: number, max: number): FieldResult {
    if (key === "Escape") {
      this.settled = true;
      return "revert";
    }
    if (key !== "Enter") return null;
    this.settled = true;
    const v = parseField(text, min, max);
    return v === null ? "revert" : { commit: v };
  }

  /** 欄を出た */
  blur(text: string, min: number, max: number): FieldResult {
    if (this.settled) {
      this.settled = false;
      return null;
    }
    const v = parseField(text, min, max);
    return v === null ? "revert" : { commit: v };
  }
}
