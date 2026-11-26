import { useEffect, useRef } from "react";
import type { EditorStore } from "../store";
import { RollController } from "./rollController";

export function PianoRoll({ store, onController }: { store: EditorStore; onController?: (c: RollController | null) => void }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const c = new RollController(ref.current!, store);
    onController?.(c);
    (window as unknown as { physpianoRoll: RollController }).physpianoRoll = c; // 調べる用
    return () => {
      onController?.(null);
      c.dispose();
    };
  }, [store, onController]);
  return (
    <div className="roll">
      <canvas ref={ref} />
    </div>
  );
}
