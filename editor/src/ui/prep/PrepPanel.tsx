// PREP のタブ(docs/app_design.md §8.12): プリペアドの仕込みを詰める専用の画面。
//   左 = 仕込み表のプリセット(BASIC・PIECES・SAMPLES)と、置く物体(OBJECTS)
//   真ん中 = 弦を拡大した図(prepController.ts)
//   右 = 選んだ物体の設定(物体・位置・弦・値)。何も選んでいなければ表の説明
// 値は project.preparations.toml(store.applyPrepDoc で書き戻す。元に戻せる)。

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import {
  KIND_PARAMS, OBJECTS, keyLabel, objectNames, parsePrepDoc, resolveItem, resolvePreset, serializePrepDoc, stringCount,
  type ParamName, type PrepDoc, type PrepItem, type PrepKind,
} from "../../model/prepDoc";
import { rowStringOf } from "../../model/pitchGrid";
import type { EditorStore } from "../../store";
import { PrepController } from "./prepController";

function useStore(store: EditorStore): number {
  return useSyncExternalStore(store.subscribe, store.getVersion);
}

// リポジトリの preps/*.toml(エンジンが配るものと同じ)を画面に入れておく。エンジンなしでも選べる
const TABLES = import.meta.glob("../../../../preps/*.toml", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

interface TableEntry {
  file: string;
  name: string;
  category: string;
  summary: string;
  toml: string;
}

const TABLE_LIST: TableEntry[] = Object.entries(TABLES)
  .map(([path, toml]) => {
    const d = parsePrepDoc(toml);
    const file = path.split("/").pop()!;
    return { file, name: d.name || file, category: d.category || "basic", summary: d.summary || d.description, toml };
  })
  .sort((a, b) => a.name.localeCompare(b.name, "ja"));

const CATEGORIES: [string, string][] = [
  ["basic", "Basic"],
  ["piece", "Pieces"],
  ["sample", "Samples"],
];

/** 値のつまみ(対数のものは対数で動かす) */
const PARAM_UI: Record<ParamName, { label: string; hint: string; min: number; max: number; log: boolean; fmt: (v: number) => string }> = {
  K: { label: "Stiffness", hint: "押さえるばね K [N/m]。硬いほどその点が節になる", min: 1e2, max: 1e7, log: true, fmt: (v) => (v >= 1e3 ? `${+(v / 1e3).toPrecision(3)} kN/m` : `${Math.round(v)} N/m`) },
  R: { label: "Damping", hint: "押さえる点の減衰 R [N·s/m]。大きいほど止まる", min: 0.01, max: 100, log: true, fmt: (v) => `${+v.toPrecision(3)} N·s/m` },
  mass: { label: "Mass", hint: "物体の重さ [kg]", min: 1e-4, max: 5e-2, log: true, fmt: (v) => `${+(v * 1000).toPrecision(3)} g` },
  Kc: { label: "Contact", hint: "物体と弦の接触の硬さ Kc", min: 1e4, max: 1e7, log: true, fmt: (v) => `${+(v / 1e3).toPrecision(3)} k` },
  Rc: { label: "Contact damp", hint: "接触の減衰 Rc [N·s/m]", min: 1e-3, max: 10, log: true, fmt: (v) => `${+v.toPrecision(3)}` },
  alpha: { label: "Nonlinear", hint: "接触の非線形性(1 = 線形のばね)", min: 1, max: 4, log: false, fmt: (v) => v.toFixed(2) },
  gap: { label: "Gap", hint: "遊び [m]。大きいほどビビる", min: 1e-6, max: 1e-3, log: true, fmt: (v) => `${+(v * 1e6).toPrecision(3)} µm` },
};

const toN = (p: ParamName, v: number) => {
  const u = PARAM_UI[p];
  const x = Math.min(u.max, Math.max(u.min, v));
  return u.log ? Math.log(x / u.min) / Math.log(u.max / u.min) : (x - u.min) / (u.max - u.min);
};
const fromN = (p: ParamName, n: number) => {
  const u = PARAM_UI[p];
  return u.log ? u.min * (u.max / u.min) ** n : u.min + n * (u.max - u.min);
};

function KindGlyph({ kind }: { kind: PrepKind }) {
  return (
    <svg className="kind-glyph" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
      {kind === "rubber" ? <rect x="3.5" y="1.5" width="5" height="9" rx="1.5" fill="var(--case)" stroke="currentColor" /> : null}
      {kind === "weight" ? <circle cx="6" cy="6" r="3.6" fill="currentColor" /> : null}
      {kind === "bolt" ? (
        <>
          <polygon points="9.6,6 7.8,9.1 4.2,9.1 2.4,6 4.2,2.9 7.8,2.9" fill="var(--case)" stroke="var(--red)" />
          <circle cx="6" cy="6" r="1.1" fill="var(--red)" />
        </>
      ) : null}
    </svg>
  );
}

/**
 * スライダーのドラッグを 1 段にする。指を離したのがスライダーの外でも終える(スライダーの onPointerUp だけだと、
 * 外で離したときに操作が開いたまま残り、そのあとの編集が同じ段にまとまってしまう。InstrumentPanel と同じ)
 */
function sliderGesture(start: () => void, end: () => void): void {
  start();
  window.addEventListener("pointerup", end, { once: true });
}

function updateItem(store: EditorStore, id: string, f: (it: PrepItem) => PrepItem): void {
  const doc = store.prepDoc;
  store.applyPrepDoc({ ...doc, items: doc.items.map((it) => (it.id === id ? f(it) : it)) });
}

/** 左: 仕込み表のプリセットと、置く物体 */
function Library({ store }: { store: EditorStore }) {
  useStore(store);
  const doc = store.prepDoc;
  const curFile = store.project.preparations?.file ?? null;
  const load = (t: TableEntry | null) => {
    store.setPrepSel(null);
    // いまの表が読めなくても、None と別の表は選べる(編集ではなく置き換え)
    store.loadPrepToml(t ? t.toml : null, t?.file);
  };
  return (
    <div className="prep-lib">
      <div className="prep-h">Tables</div>
      <button className={!store.project.preparations ? "prep-row on" : "prep-row"} onClick={() => load(null)}>
        None
      </button>
      {CATEGORIES.map(([cat, label]) => {
        const list = TABLE_LIST.filter((t) => t.category === cat);
        if (!list.length) return null;
        return (
          <div key={cat}>
            <div className="prep-sub">{label}</div>
            {list.map((t) => (
              <button key={t.file} className={curFile === t.file ? "prep-row on" : "prep-row"} title={t.summary} onClick={() => load(t)}>
                {t.name}
              </button>
            ))}
          </div>
        );
      })}
      <div className="prep-h">Objects</div>
      {objectNames(doc).map((name) => {
        const r = resolvePreset(name, doc);
        if (!r) return null;
        return (
          <button key={name} className={store.brush === name ? "prep-row on" : "prep-row"} title={r.note} onClick={() => store.setBrush(name)}>
            <KindGlyph kind={r.kind} />
            {OBJECTS.objects.find((o) => o.name === name)?.label ?? name}
          </button>
        );
      })}
    </div>
  );
}

/** 値のつまみ 1 本(既定から変えていたら赤い点。押すと既定に戻す) */
function ParamRow({ p, value, base, onChange, onReset, onStart, onEnd }: {
  p: ParamName; value: number; base: number; onChange: (v: number) => void; onReset: () => void; onStart: () => void; onEnd: () => void;
}) {
  const u = PARAM_UI[p];
  const changed = Math.abs(value - base) > Math.abs(base) * 1e-6 + 1e-12;
  return (
    <div className="prep-param" title={u.hint}>
      <span className="cap">{u.label}</span>
      <input
        type="range"
        min={0}
        max={1000}
        value={Math.round(toN(p, value) * 1000)}
        onPointerDown={() => sliderGesture(onStart, onEnd)}
        onChange={(e) => onChange(+fromN(p, Number(e.target.value) / 1000).toPrecision(4))}
      />
      <span className="v">{u.fmt(value)}</span>
      <span className={changed ? "rst on" : "rst"} title="既定に戻す" onClick={changed ? onReset : undefined} />
    </div>
  );
}

/** 右: 選んだ物体の設定。何も選んでいなければ表の説明 */
function Inspector({ store, ctl }: { store: EditorStore; ctl: PrepController | null }) {
  useStore(store);
  const doc: PrepDoc = store.prepDoc;
  const it = doc.items.find((x) => x.id === store.prepSel) ?? null;
  if (!it) {
    const keys = new Set(doc.items.map((x) => x.key)).size;
    return (
      <div className="prep-insp">
        <div className="prep-h">Table</div>
        <input
          className="prep-name"
          value={doc.name}
          placeholder="Untitled"
          onChange={(e) => store.applyPrepDoc({ ...doc, name: e.target.value })}
          title="仕込み表の名前"
        />
        <p className="prep-desc">{doc.summary || doc.description || "鍵の行の弦の上を押すと、左で選んだ物体を置く。Shift で押した弦だけ、Alt で位置を細かく。"}</p>
        {doc.summary && doc.description ? <p className="prep-desc dim">{doc.description}</p> : null}
        <div className="prep-stat">
          {keys} keys · {doc.items.length} objects
        </div>
        {doc.error ? <p className="prep-desc warn">{doc.error}</p> : null}
      </div>
    );
  }
  const r = resolveItem(it, doc);
  const base = resolvePreset(it.object, doc);
  // この物体が付く弦(§8.13。表の行の高さに一番近い弦)
  const str = rowStringOf(it.key, it.cents, store.pitchCtx);
  const n = stringCount((store.keyInfo(str.key)?.f0 ?? 440 * 2 ** ((str.key - 69) / 12)) * 2 ** (str.cents / 1200));
  const strs = it.strings === "all" ? null : it.strings;
  const toggleString = (s: number) => {
    const cur = strs ?? Array.from({ length: n }, (_, i) => i + 1);
    const next = cur.includes(s) ? cur.filter((x) => x !== s) : [...cur, s].sort();
    if (next.length === 0) return;
    updateItem(store, it.id, (x) => ({ ...x, strings: next.length === n ? "all" : next }));
  };
  return (
    <div className="prep-insp">
      <div className="prep-h">
        {keyLabel(str.key, str.cents)} <span className="dim">· {n} {n === 1 ? "string" : "strings"}</span>
      </div>
      <label>
        Object
        <select value={it.object} onChange={(e) => updateItem(store, it.id, (x) => ({ ...x, object: e.target.value, params: {} }))}>
          {objectNames(doc).map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </label>
      {r ? <p className="prep-desc">{r.note}</p> : null}
      <div className="prep-param" title="弦の上の位置 x/L(0 = 鍵盤側、1 = 駒)。ハンマーは約 0.12">
        <span className="cap">Position</span>
        <input
          type="range"
          min={10}
          max={990}
          value={Math.round((r?.pos ?? 0.3) * 1000)}
          onPointerDown={() => sliderGesture(() => store.beginGesture(), () => store.endGesture())}
          onChange={(e) => updateItem(store, it.id, (x) => ({ ...x, pos: Number(e.target.value) / 1000 }))}
        />
        <span className="v">{(r?.pos ?? 0).toFixed(3)}</span>
        <span className={it.pos !== undefined && base && Math.abs(it.pos - base.pos) > 1e-9 ? "rst on" : "rst"} title="既定に戻す" onClick={() => updateItem(store, it.id, (x) => ({ ...x, pos: undefined }))} />
      </div>
      <div className="prep-param">
        <span className="cap">Strings</span>
        <div className="prep-strings">
          {Array.from({ length: n }, (_, i) => i + 1).map((s) => (
            <button key={s} className={!strs || strs.includes(s) ? "on" : ""} onClick={() => toggleString(s)} title={`${s} 本目の弦`}>
              {s}
            </button>
          ))}
        </div>
      </div>
      {r && base
        ? KIND_PARAMS[r.kind].map((p) => (
            <ParamRow
              key={p}
              p={p}
              value={r.params[p]}
              base={base.params[p]}
              onStart={() => store.beginGesture()}
              onEnd={() => store.endGesture()}
              onChange={(v) => updateItem(store, it.id, (x) => ({ ...x, params: { ...x.params, [p]: v } }))}
              onReset={() =>
                updateItem(store, it.id, (x) => {
                  const params = { ...x.params };
                  delete params[p];
                  return { ...x, params };
                })
              }
            />
          ))
        : null}
      <div className="prep-actions">
        <button onClick={() => store.auditionFinal(str.key, str.cents)} title="この弦の仕込んだ音を鳴らす(鍵盤を押しても同じ)">
          Hear
        </button>
        <button onClick={() => ctl?.removeItem(it.id)} title="この物体を外す(Delete / Q / 右クリック)">
          Remove
        </button>
      </div>
    </div>
  );
}

/** 下段: 表の読み書き */
function PrepBar({ store }: { store: EditorStore }) {
  useStore(store);
  const fileRef = useRef<HTMLInputElement>(null);
  const doc = store.prepDoc;
  const save = () => {
    // 読めない表は、画面が読めたところだけを書くと中身が消えるので、元のテキストのまま書き出す
    const raw = store.project.preparations?.toml;
    const text = doc.error && raw !== undefined ? raw : serializePrepDoc(doc);
    const blob = new Blob([text], { type: "application/toml" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = store.project.preparations?.file ?? `${doc.name || "preparation"}.toml`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  return (
    <div className="subbar">
      <span className="cap">Prep</span>
      <span className="prep-file">{store.project.preparations?.file ?? "—"}</span>
      <button onClick={() => fileRef.current?.click()} title="自分の仕込み表(.toml)を読む">
        Load
      </button>
      <button onClick={save} title="いまの仕込み表を .toml で書き出す">
        Save
      </button>
      <span className="prep-hint dim">Click a string to place · Shift one string · Alt fine · Right-click / Q remove · Click a key to hear</span>
      <input
        ref={fileRef}
        type="file"
        accept=".toml"
        hidden
        onChange={async (e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (!f) return;
          store.setPrepSel(null);
          store.loadPrepToml(await f.text(), f.name);
        }}
      />
    </div>
  );
}

export function PrepPanel({ store, active }: { store: EditorStore; active: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [ctl, setCtl] = useState<PrepController | null>(null);
  const version = useStore(store);
  // ピアノロールから鍵を指定して開かれた: その鍵を真ん中に出す
  useEffect(() => {
    if (!active || !ctl || store.prepFocusKey === null) return;
    ctl.invalidate();
    ctl.revealPitch(store.prepFocusPitch ?? store.prepFocusKey);
    store.prepFocusKey = null;
    store.prepFocusPitch = null;
  }, [active, ctl, store, version]);
  useEffect(() => {
    const c = new PrepController(ref.current!, store);
    setCtl(c);
    (window as unknown as { physpianoPrep: PrepController }).physpianoPrep = c; // 調べる用
    return () => {
      setCtl(null);
      c.dispose();
    };
  }, [store]);
  useEffect(() => {
    if (!active) return;
    ctl?.invalidate();
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t && (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA")) return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const k = e.key.toLowerCase();
      if ((k === "q" || e.key === "Delete" || e.key === "Backspace") && store.prepSel) {
        e.preventDefault();
        ctl?.removeItem(store.prepSel);
      } else if (e.key === "Escape") store.setPrepSel(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, ctl, store]);
  return (
    <div className={active ? "prep" : "prep hidden"}>
      <PrepBar store={store} />
      <div className="prep-body">
        <Library store={store} />
        <div className="prep-stage">
          <canvas ref={ref} />
        </div>
        <Inspector store={store} ctl={ctl} />
      </div>
    </div>
  );
}
