// ピアノロールの鍵盤を Ctrl + クリックしたとき、その鍵の弦だけを鍵盤の右に開く(docs/app_design.md §8.12)。
//   弦の上で右クリック = 物体の一覧から選んで置く(Shift で押した弦だけ)。物体の上で右クリック = 替える・外す。
//   物体を左ドラッグ = 位置(Alt で細かく)。Ctrl を離すと閉じてロールに戻る(ドラッグ中は離し終わってから)。
//   値は PREP のタブと同じ project.preparations.toml(元に戻せる)。

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { keyLabel, newItemId, objectNames, OBJECTS, resolveItem, resolvePreset, stringCount, type PrepItem, type PrepKind } from "../../model/prepDoc";
import { rowStringOf } from "../../model/pitchGrid";
import type { EditorStore } from "../../store";

const H = 118;
/** 右クリックの一覧の 1 列の幅 [px] */
const MENU_COL_W = 150;
const HEAD = 24;
const PAD = 18;
const STRIKE = 1 / 8.6;
const NODES: [number, string][] = [
  [1 / 2, "1/2"],
  [1 / 3, "1/3"],
  [2 / 3, "2/3"],
  [1 / 4, "1/4"],
  [3 / 4, "3/4"],
  [1 / 5, "1/5"],
];

interface Menu {
  x: number;
  y: number;
  /** 置く位置と弦(何もないところで開いたとき) */
  pos: number;
  strings: PrepItem["strings"];
  /** 物体の上で開いたとき */
  item: string | null;
}

function Glyph({ kind, x, y, sel }: { kind: PrepKind; x: number; y: number; sel: boolean }) {
  if (kind === "rubber") {
    return <rect x={x - 4} y={y - 6} width={8} height={12} rx={2} fill="var(--case)" stroke={sel ? "var(--red)" : "var(--ink)"} strokeWidth={sel ? 1.8 : 1.2} />;
  }
  if (kind === "weight") {
    return (
      <g>
        <circle cx={x} cy={y} r={5} fill={sel ? "var(--red)" : "var(--ink)"} />
      </g>
    );
  }
  const pts = Array.from({ length: 6 }, (_, i) => {
    const a = Math.PI / 6 + (i * Math.PI) / 3;
    return `${(x + 5.6 * Math.cos(a)).toFixed(1)},${(y + 5.6 * Math.sin(a)).toFixed(1)}`;
  }).join(" ");
  return (
    <g>
      <polygon points={pts} fill="var(--case)" stroke="var(--red)" strokeWidth={sel ? 2 : 1.3} />
      <circle cx={x} cy={y} r={1.6} fill="var(--red)" />
    </g>
  );
}

export function StringPeek({ store, left, top, width }: { store: EditorStore; left: number; top: number; width: number }) {
  useSyncExternalStore(store.subscribe, store.getVersion);
  const key = store.peekKey!;
  const cents = store.peekCents;
  const doc = store.prepDoc;
  const pc = store.pitchCtx;
  const here = rowStringOf(key, cents, pc).pitch;
  const onThis = (it: PrepItem) => Math.abs(rowStringOf(it.key, it.cents, pc).pitch - here) < 1e-6;
  const svgRef = useRef<SVGSVGElement>(null);
  const [menu, setMenu] = useState<Menu | null>(null);
  const drag = useRef<{ id: string; moved: boolean } | null>(null);
  const [, force] = useState(0);

  const f0 = (store.keyInfo(key)?.f0 ?? 440 * 2 ** ((key - 69) / 12)) * 2 ** (cents / 1200);
  const n = stringCount(f0);
  const x0 = PAD;
  const x1 = width - PAD;
  const xOf = (p: number) => x0 + p * (x1 - x0);
  const posOf = (x: number) => (x - x0) / (x1 - x0);
  const gap = 13;
  const yOf = (i: number) => HEAD + (H - HEAD) / 2 + 6 + (i - 1 - (n - 1) / 2) * gap;
  const items = doc.items.filter(onThis);
  const local = (e: { clientX: number; clientY: number }) => {
    const r = svgRef.current!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };
  const stringsOf = (it: PrepItem) => (it.strings === "all" ? Array.from({ length: n }, (_, i) => i + 1) : it.strings.filter((s) => s >= 1 && s <= n));
  const nearestString = (y: number) => {
    let b = 1;
    for (let i = 1; i <= n; i++) if (Math.abs(yOf(i) - y) < Math.abs(yOf(b) - y)) b = i;
    return b;
  };

  // Ctrl を離したら閉じる(ドラッグ中は離し終わってから)
  useEffect(() => {
    const up = (e: KeyboardEvent) => {
      if (e.key !== "Control" && e.key !== "Meta") return;
      if (drag.current) return;
      setMenu(null);
      store.closePeek();
    };
    const blur = () => store.closePeek();
    window.addEventListener("keyup", up);
    window.addEventListener("blur", blur);
    return () => {
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", blur);
    };
  }, [store]);

  const place = (object: string, m: Menu) => {
    const d = store.prepDoc;
    if (m.item) {
      // 替える
      store.applyPrepDoc({ ...d, items: d.items.map((it) => (it.id === m.item ? { ...it, object, params: {} } : it)) });
    } else {
      const it: PrepItem = { id: newItemId(), key, cents, object, pos: Math.round(m.pos * 200) / 200, strings: m.strings, params: {} };
      store.applyPrepDoc({ ...d, items: [...d.items, it] });
      store.setPrepSel(it.id);
    }
    setMenu(null);
    store.auditionFinal(key, cents);
  };
  const remove = (id: string) => {
    const d = store.prepDoc;
    store.applyPrepDoc({ ...d, items: d.items.filter((it) => it.id !== id) });
    setMenu(null);
    store.auditionFinal(key, cents);
  };

  const onPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    e.stopPropagation();
    if (e.button !== 0) return;
    setMenu(null);
    const { x, y } = local(e);
    const hit = items
      .map((it) => ({ it, r: resolveItem(it, doc) }))
      .filter((h) => h.r && Math.abs(xOf(h.r.pos) - x) < 9 && y > HEAD)
      .sort((a, b) => Math.abs(xOf(a.r!.pos) - x) - Math.abs(xOf(b.r!.pos) - x))[0];
    if (!hit) return;
    store.setPrepSel(hit.it.id);
    store.beginGesture();
    drag.current = { id: hit.it.id, moved: false };
    svgRef.current!.setPointerCapture(e.pointerId);
  };
  const onPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const d = drag.current;
    if (!d) return;
    d.moved = true;
    const { x } = local(e);
    const raw = posOf(x);
    const pos = Math.min(0.99, Math.max(0.01, e.altKey ? raw : Math.round(raw * 200) / 200));
    const docNow = store.prepDoc;
    store.applyPrepDoc({ ...docNow, items: docNow.items.map((it) => (it.id === d.id ? { ...it, pos } : it)) });
  };
  const onPointerUp = (e: React.PointerEvent<SVGSVGElement>) => {
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    store.endGesture();
    if (d.moved) store.auditionFinal(key, cents);
    // ドラッグの間に Ctrl を離していたら、ここで閉じる
    if (!e.ctrlKey && !e.metaKey) store.closePeek();
    force((v) => v + 1);
  };
  const onContextMenu = (e: React.MouseEvent<SVGSVGElement>) => {
    e.preventDefault();
    e.stopPropagation();
    const { x, y } = local(e);
    if (y < HEAD) return;
    const hit = items.find((it) => {
      const r = resolveItem(it, doc);
      return r && Math.abs(xOf(r.pos) - x) < 9;
    });
    const pos = Math.min(0.99, Math.max(0.01, posOf(x)));
    setMenu({ x, y, pos, strings: e.shiftKey ? [nearestString(y)] : "all", item: hit ? hit.id : null });
    if (hit) store.setPrepSel(hit.id);
  };

  const menuItem = menu?.item ? items.find((it) => it.id === menu.item) : null;
  // 一覧はスクロールさせずに全部見せる(Ctrl を押したままなので、ホイールは使わせない)。1 列 7 個までで列を増やす
  const names = objectNames(doc).filter((name) => resolvePreset(name, doc));
  const cols = Math.max(1, Math.ceil(names.length / 7));
  const menuW = cols * MENU_COL_W + 2;
  return (
    <div className="peek" style={{ left, top, width }} onPointerDown={(e) => e.stopPropagation()}>
      <svg
        ref={svgRef}
        width={width}
        height={H}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onContextMenu={onContextMenu}
      >
        {/* 見出し */}
        <text x={10} y={15} className="peek-key">{keyLabel(key, cents)}</text>
        <text x={Math.abs(cents) >= 0.5 ? 74 : 48} y={15} className="peek-dim">
          {n} {n === 1 ? "STRING" : "STRINGS"} · {items.length ? `${items.length} OBJ` : "EMPTY"}
        </text>
        {/* 節とハンマー */}
        {NODES.map(([p, label]) => (
          <g key={label}>
            <line x1={xOf(p)} x2={xOf(p)} y1={HEAD + 8} y2={H - 6} stroke="var(--hair)" strokeDasharray="2 3" />
            <text x={xOf(p)} y={HEAD + 4} textAnchor="middle" className="peek-dim">{label}</text>
          </g>
        ))}
        <line x1={xOf(STRIKE)} x2={xOf(STRIKE)} y1={HEAD + 8} y2={H - 6} stroke="var(--red)" strokeDasharray="2 3" />
        <text x={xOf(STRIKE)} y={HEAD + 4} textAnchor="middle" className="peek-red">H</text>
        {/* 両端と弦 */}
        <rect x={x0 - 3} y={HEAD + 10} width={3} height={H - HEAD - 18} fill="var(--ink)" />
        <rect x={x1} y={HEAD + 10} width={3} height={H - HEAD - 18} fill="var(--ink)" />
        {Array.from({ length: n }, (_, i) => (
          <line key={i} x1={x0} x2={x1} y1={yOf(i + 1)} y2={yOf(i + 1)} stroke="var(--ink)" strokeWidth={n === 1 ? 1.8 : 1.2} />
        ))}
        {/* 物体 */}
        {items.map((it) => {
          const r = resolveItem(it, doc);
          if (!r) return null;
          const sel = store.prepSel === it.id;
          const strs = stringsOf(it);
          return (
            <g key={it.id} style={{ cursor: "grab" }}>
              <title>{`${OBJECTS.objects.find((o) => o.name === it.object)?.label ?? it.object} @ ${r.pos.toFixed(3)} — ${r.note}`}</title>
              {strs.length > 1 ? <line x1={xOf(r.pos)} x2={xOf(r.pos)} y1={yOf(strs[0])} y2={yOf(strs[strs.length - 1])} stroke={sel ? "var(--red)" : "var(--line)"} /> : null}
              {strs.map((s) => (
                <Glyph key={s} kind={r.kind} x={xOf(r.pos)} y={yOf(s)} sel={sel} />
              ))}
              {sel ? (
                <text x={xOf(r.pos)} y={H - 4} textAnchor="middle" className="peek-red">
                  {it.object} {r.pos.toFixed(3)}
                </text>
              ) : null}
            </g>
          );
        })}
      </svg>
      <button
        className="peek-open"
        title="PREP のタブで開く(値を細かく)"
        onPointerDown={(e) => e.stopPropagation()}
        onClick={() => {
          store.closePeek();
          store.openPrepFor(key, cents);
        }}
      >
        Prep ↗
      </button>
      {menu ? (
        <div
          className="peek-menu"
          style={{ left: Math.max(0, Math.min(menu.x, width - menuW)), top: Math.min(menu.y, H - 10), width: menuW }}
          onPointerDown={(e) => e.stopPropagation()}
        >
          {menuItem ? (
            <button className="danger" onClick={() => remove(menuItem.id)}>
              Remove
            </button>
          ) : (
            <div className="peek-menu-h">{menu.strings === "all" ? "All strings" : `String ${menu.strings[0]}`} · {menu.pos.toFixed(2)}</div>
          )}
          <div className="peek-menu-grid" style={{ gridTemplateColumns: `repeat(${cols}, ${MENU_COL_W}px)` }}>
          {names.map((name) => {
            const r = resolvePreset(name, doc)!;
            return (
              <button key={name} title={r.note} className={menuItem?.object === name ? "on" : ""} onClick={() => place(name, menu)}>
                <svg width="12" height="12" viewBox="-6 -6 12 12" aria-hidden="true">
                  {r.kind === "rubber" ? <rect x={-2.5} y={-4.5} width={5} height={9} rx={1.5} fill="var(--case)" stroke="currentColor" /> : null}
                  {r.kind === "weight" ? <circle r={3.6} fill="currentColor" /> : null}
                  {r.kind === "bolt" ? <circle r={3.6} fill="var(--case)" stroke="var(--red)" /> : null}
                </svg>
                {OBJECTS.objects.find((o) => o.name === name)?.label ?? name}
              </button>
            );
          })}
          </div>
        </div>
      ) : null}
    </div>
  );
}
