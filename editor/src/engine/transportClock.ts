// 再生位置をなめらかに動かす(transport は 20 Hz でしか来ないので、その間を補う)。
// transport の beat は「engine_time の時点でエンジンが出力した位置」とみなし、
// 実際に聞こえるのは latency_s だけ遅れる、として表示する(設計に明記がないので、この解釈にした)。
// engine_time はエンジンの時計なので、画面の時計との差(届くまでの遅れの最小)を推定して使う。

import type { TempoMap } from "../model/time";
import type { TransportMsg } from "./messages";

export class TransportClock {
  private last: TransportMsg | null = null;
  private offsets: number[] = [];

  update(msg: TransportMsg, localNowS: number): void {
    if (!msg.playing) {
      this.offsets = [];
    } else {
      this.offsets.push(localNowS - msg.engine_time);
      if (this.offsets.length > 40) this.offsets.shift();
    }
    this.last = msg;
  }

  get playing(): boolean {
    return this.last?.playing ?? false;
  }

  /** いま聞こえている拍(わからなければ null) */
  beatAt(localNowS: number, tempo: TempoMap): number | null {
    const m = this.last;
    if (!m) return null;
    if (!m.playing || this.offsets.length === 0) return m.beat;
    const offset = Math.min(...this.offsets);
    const engineNow = localNowS - offset;
    const elapsed = Math.min(Math.max(0, engineNow - m.engine_time), 0.5); // 来なくなったら 0.5 秒で止める
    const sec = tempo.beatToSec(m.beat) + elapsed - (m.latency_s || 0);
    return Math.max(0, tempo.secToBeat(sec));
  }

  reset(): void {
    this.last = null;
    this.offsets = [];
  }
}
