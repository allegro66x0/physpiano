/**
 * スライダー(<input type="range">)のドラッグを 1 段にする。押したときに start、離した・取り消されたときに end を 1 回だけ呼ぶ。
 * スライダーの onPointerUp だけだと、外で離したときに来ないので window で待つ。pointerup だけを待つと、取り消された
 * (pointercancel)ときに操作が開いたまま残り、残った待ちが、あとの別の操作の途中で終えてしまうので、両方を待って両方外す
 */
export function sliderGesture(start: () => void, end: () => void, target: EventTarget = window): void {
  start();
  const done = () => {
    target.removeEventListener("pointerup", done);
    target.removeEventListener("pointercancel", done);
    end();
  };
  target.addEventListener("pointerup", done);
  target.addEventListener("pointercancel", done);
}
