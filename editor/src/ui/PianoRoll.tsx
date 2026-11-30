import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { LANE_KINDS, type EditorStore, type LaneKind } from "../store";
import { LEFT, RollController } from "./rollController";
import { StringPeek } from "./prep/StringPeek";

/**
 * ピアノロール(Canvas)と、下のレーンの出し入れの部品(Studio One のように):
 * 帯の小さい「+ −」でレーンを足す・いちばん下を引っ込める。レーンごとにプルダウンで出すものを選ぶ。
 */
export function PianoRoll({ store, onController }: { store: EditorStore; onController?: (c: RollController | null) => void }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [ctl, setCtl] = useState<RollController | null>(null);
  const [, setLayout] = useState(0);
  useSyncExternalStore(store.subscribe, store.getVersion);
  useEffect(() => {
    const c = new RollController(ref.current!, store);
    c.onLayout = () => setLayout((v) => v + 1);
    setCtl(c);
    onController?.(c);
    (window as unknown as { physpianoRoll: RollController }).physpianoRoll = c; // 調べる用
    return () => {
      onController?.(null);
      setCtl(null);
      c.dispose();
    };
  }, [store, onController]);
  const lanes = ctl ? ctl.laneLayout() : [];
  const allShown = store.lanes.length >= LANE_KINDS.length;
  // レーンはしまわずに + − で出し入れする(古い設定でしまってあっても出す)
  if (!store.lanesOpen) queueMicrotask(() => store.lanesOpen || store.toggleLanes());
  return (
    <div className="roll">
      <canvas ref={ref} />
      {ctl ? (
        <div className="lane-bar" style={{ top: ctl.laneBarTop, width: LEFT - 1 }}>
          <button className="lane-btn" disabled={allShown} onClick={() => store.addLane()} title="レーンを足す(強さ・ペダル・ベンド)">
            +
          </button>
          <button className="lane-btn" disabled={store.lanes.length === 0} onClick={() => store.removeLane(store.lanes.length - 1)} title="いちばん下のレーンを引っ込める">
            −
          </button>
        </div>
      ) : null}
      {ctl && store.peekKey !== null && store.tab === "roll" ? (
        <StringPeek
          store={store}
          left={LEFT + 6}
          width={Math.max(320, Math.min(720, ctl.size.w - LEFT - 40))}
          top={Math.max(ctl.size.top + 4, Math.min(ctl.size.bottom - 122, ctl.pitchCenterY(store.peekKey + store.peekCents / 100) - 59))}
        />
      ) : null}
      {lanes.map((l) => (
        <div key={l.i} className="lane-head" style={{ top: l.top + 4, width: LEFT - 1 }}>
          <select
            value={l.kind}
            title={LANE_KINDS.find((k) => k.kind === l.kind)?.hint}
            onChange={(e) => store.setLaneKind(l.i, e.target.value as LaneKind)}
          >
            {LANE_KINDS.map((k) => (
              <option key={k.kind} value={k.kind}>
                {k.label}
              </option>
            ))}
          </select>
          {l.kind === "bend" ? (
            <select className="lane-range" value={store.bendRange} title="ピッチベンドのレーンの縦の範囲" onChange={(e) => store.setBendRange(Number(e.target.value))}>
              <option value={200}>±2</option>
              <option value={1200}>±12</option>
            </select>
          ) : null}
        </div>
      ))}
    </div>
  );
}
