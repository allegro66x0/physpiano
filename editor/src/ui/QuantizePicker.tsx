// 吸着の刻みを音符の絵で選ぶ(Studio One のクオンタイズの左下と同じ):
// 全・2 分・4 分・8 分・16 分・32 分・64 分音符のボタンと、ストレート / 3 / 5 / 7 連符。
// 「SNAP」の文字(と E)でオン・オフ。選ぶとオンになる。

import { SNAP_NOTES, TUPLET_FACTOR, type EditorStore, type Tuplet } from "../store";

const NOTE_NAMES: Record<number, string> = {
  4: "全音符",
  2: "2 分音符",
  1: "4 分音符",
  0.5: "8 分音符",
  0.25: "16 分音符",
  0.125: "32 分音符",
  0.0625: "64 分音符",
};

/** 音符の絵(線で描く。書体に音符の字がなくても出る) */
function NoteGlyph({ beats }: { beats: number }) {
  const hollow = beats >= 2;
  const stem = beats < 4;
  const flags = beats >= 1 ? 0 : Math.round(Math.log2(1 / beats)); // 8 分 = 1 本 … 64 分 = 4 本
  const headX = beats >= 4 ? 7 : 5.4;
  return (
    <svg className="note-glyph" viewBox="0 0 14 20" width="14" height="20" aria-hidden="true">
      <ellipse
        cx={headX}
        cy={15.5}
        rx={beats >= 4 ? 4.2 : 3.4}
        ry={2.5}
        transform={`rotate(${beats >= 4 ? 0 : -22} ${headX} 15.5)`}
        fill={hollow ? "none" : "currentColor"}
        stroke="currentColor"
        strokeWidth={hollow ? 1.3 : 0.8}
      />
      {stem ? <line x1={8.5} y1={15} x2={8.5} y2={2} stroke="currentColor" strokeWidth={1.1} /> : null}
      {Array.from({ length: flags }, (_, i) => (
        <path key={i} d={`M8.5 ${2 + i * 3.2} q 4.6 2.2 3.4 6.6`} fill="none" stroke="currentColor" strokeWidth={1.1} />
      ))}
    </svg>
  );
}

const TUPLETS: { t: Tuplet; label: string; title: string }[] = [
  { t: 1, label: "—", title: "ストレート" },
  { t: 3, label: "3", title: "3 連符" },
  { t: 5, label: "5", title: "5 連符" },
  { t: 7, label: "7", title: "7 連符" },
];

export function QuantizePicker({ store }: { store: EditorStore }) {
  const on = store.snap !== null;
  const step = store.snapNote * TUPLET_FACTOR[store.tuplet];
  const blurAfter = (e: React.MouseEvent<HTMLButtonElement>) => e.currentTarget.blur(); // Space で押し直さない
  return (
    <div className={on ? "quant" : "quant off"}>
      <button
        className="toggle-word"
        aria-pressed={on}
        onClick={(e) => {
          store.toggleSnap();
          blurAfter(e);
        }}
        title={on ? `吸着はオン(${Math.round(step * 1000) / 1000} 拍)。押すか E でオフ` : "吸着はオフ。押すか E でオン"}
      >
        Snap
      </button>
      <div className="quant-notes" role="radiogroup" aria-label="吸着の音符">
        {SNAP_NOTES.map((b) => (
          <button
            key={b}
            role="radio"
            aria-checked={store.snapNote === b}
            className={store.snapNote === b ? "on" : ""}
            title={NOTE_NAMES[b]}
            onClick={(e) => {
              store.setSnapNote(b);
              blurAfter(e);
            }}
          >
            <NoteGlyph beats={b} />
          </button>
        ))}
      </div>
      <div className="quant-tuplets" role="radiogroup" aria-label="連符">
        {TUPLETS.map((x) => (
          <button
            key={x.t}
            role="radio"
            aria-checked={store.tuplet === x.t}
            className={store.tuplet === x.t ? "on" : ""}
            title={x.title}
            onClick={(e) => {
              store.setTuplet(x.t);
              blurAfter(e);
            }}
          >
            {x.label}
          </button>
        ))}
      </div>
    </div>
  );
}
