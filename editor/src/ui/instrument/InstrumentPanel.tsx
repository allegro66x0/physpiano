// 楽器のタブ(docs/app_design.md §8.7)。上の帯(状態・試し弾き・A / B・個体・詳細・仕込み・全リセット)、
// 図面(SVG。描画と操作は InstrumentView)、右から出る詳細(仕様書)。
// 値は store.project.instrument / preparations。変えるときは store.apply(undo / redo が効く)。

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import {
  DETAIL, ROOM_ONLY, defaultInstrument, detailValue, isDefault, numValue, resetItem, setDetail, setNum, setPreparations,
  type InstrumentSlot, slotOf, applySlot,
} from "../../model/instrument";
import type { Instrument, Project } from "../../model/types";
import type { EditorStore } from "../../store";
import { InstrumentView } from "./instrumentView";

function useStore(store: EditorStore): number {
  return useSyncExternalStore(store.subscribe, store.getVersion);
}

/** Doto の数字。小数点は DotGothic16 の点にする */
function DotNum({ text }: { text: string }) {
  return (
    <>
      {text.split(".").map((p, i) => (
        <span key={i}>
          {i > 0 ? <span className="pd">.</span> : null}
          {p}
        </span>
      ))}
    </>
  );
}

interface PrepEntry {
  file: string;
  name: string;
  description?: string;
  summary?: string;
}

/** エンジンの HTTP(仕込み表の例を配る)。同じオリジンなら相対で */
function engineHttp(store: EditorStore, path: string): string | null {
  const { port, token } = store.connection;
  if (!port || !token || store.client.mock) return null;
  const q = `${path}${path.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}`;
  if (location.port === port) return q;
  return `http://${location.hostname || "127.0.0.1"}:${port}${q}`;
}

/** 弦にかかる設定が同じか(響板・部屋の段だけの項目を除いて比べる) */
function sameStrings(a: Instrument, b: Instrument): boolean {
  if (JSON.stringify(a.voicing) !== JSON.stringify(b.voicing)) return false;
  for (const id of ["mistune", "seed", "mass", "damper"]) if (numValue(a, id) !== numValue(b, id)) return false;
  for (const r of DETAIL) if (!ROOM_ONLY.has(r.id) && detailValue(a, r.id) !== detailValue(b, r.id)) return false;
  return true;
}

function StatusLine({ store, view }: { store: EditorStore; view: InstrumentView | null }) {
  useStore(store);
  const p = store.project;
  const prev = useRef<Instrument>(p.instrument);
  const [roomAt, setRoomAt] = useState(0);
  const [, tick] = useState(0);
  useEffect(() => {
    const a = prev.current;
    const b = p.instrument;
    prev.current = b;
    if (a !== b && sameStrings(a, b) && JSON.stringify(a) !== JSON.stringify(b)) {
      setRoomAt(Date.now());
      const t = setTimeout(() => tick((x) => x + 1), 1600);
      return () => clearTimeout(t);
    }
  }, [p.instrument]);

  const st = store.status;
  const tag = store.client.mock ? "Mock" : `Engine ${store.engineVersion ?? ""}`;
  const prepName = p.preparations ? (store.preps?.name ?? p.preparations.file ?? "prep") : null;
  const tagP = prepName ? ` · ${prepName}` : "";
  if (store.conn === "connecting" || store.conn === "disconnected") {
    return <div className="inst-status"><b>Connecting</b></div>;
  }
  const { pending, total } = view ? view.pendingKeys() : { pending: new Set<number>(), total: 0 };
  const eta = st.eta_s != null ? ` · ${Math.max(1, Math.round(st.eta_s))}s` : "";
  if (Date.now() - roomAt < 1500 && pending.size === 0) {
    return <div className="inst-status" title="響板・部屋だけ計算し直し(弦はそのまま。数秒で反映)"><b>Body</b> · {tag}</div>;
  }
  if (p.notes.length === 0) {
    return (
      <div className="inst-status" title="譜面に音符がない。鍵盤・弦のクリックと試し弾きは下書きの音(共鳴弦・ペダル・仕込みなし)">
        <b>Draft</b> · {tag}{tagP}
      </div>
    );
  }
  if (pending.size) {
    const done = total - pending.size;
    return (
      <div className="inst-status" title="弦を計算し直し中。終わるまでは下書きの音で鳴る">
        <b>Strings</b>
        <span className="prog"><i style={{ width: `${((100 * done) / Math.max(1, total)).toFixed(0)}%` }} /></span>
        {done}/{total}{eta} · {tag}
      </div>
    );
  }
  const allFinal = st.coverage.length > 0 && st.coverage.every((c) => c[2] === "final" || c[2] === "empty");
  if (!allFinal) return <div className="inst-status" title="共鳴弦・響板を計算中"><b>Body</b>{eta} · {tag}</div>;
  return (
    <div className="inst-status">
      <b>Final</b> · {store.slot}{tagP} · {tag}{store.playing ? " · Playing" : ""}
    </div>
  );
}

function PrepSelect({ store }: { store: EditorStore }) {
  useStore(store);
  const [index, setIndex] = useState<PrepEntry[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);
  const connected = store.conn === "connected";
  useEffect(() => {
    const url = connected ? engineHttp(store, "/preps/index.json") : null;
    if (!url) {
      setIndex([]);
      return;
    }
    let alive = true;
    fetch(url)
      .then((r) => (r.ok ? r.json() : []))
      .then((j: PrepEntry[]) => alive && setIndex(Array.isArray(j) ? j : []))
      .catch(() => alive && setIndex([]));
    return () => {
      alive = false;
    };
  }, [store, connected]);

  const prep = store.project.preparations;
  const cur = prep ? (prep.file ?? "(名前なし)") : "";
  const pick = async (v: string) => {
    if (v === "__file") {
      fileRef.current?.click();
      return;
    }
    if (!v) {
      store.apply(setPreparations(store.project, null));
      return;
    }
    const url = engineHttp(store, `/preps/${encodeURIComponent(v)}`);
    if (!url) return;
    try {
      const r = await fetch(url);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const toml = await r.text();
      store.apply(setPreparations(store.project, { toml, file: v }));
    } catch (e) {
      store.addLog("error", `仕込み表が読めない: ${(e as Error).message}`);
      store.emit();
    }
  };
  return (
    <>
      <select
        className="barsel"
        value={cur}
        title="プリペアドの仕込み表(鍵ごとに弦に挟む物体)。A / B ごとに持つ。試聴(下書き)の音には入らない"
        onChange={(e) => void pick(e.target.value)}
      >
        <option value="">None</option>
        {index.map((x) => (
          <option key={x.file} value={x.file} title={x.summary ?? x.description ?? ""}>
            {x.name}
          </option>
        ))}
        {prep && !index.some((x) => x.file === cur) ? <option value={cur}>{cur}</option> : null}
        <option value="__file">Load .toml…</option>
      </select>
      <input
        ref={fileRef}
        type="file"
        accept=".toml"
        hidden
        onChange={async (e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (!f) return;
          store.apply(setPreparations(store.project, { toml: await f.text(), file: f.name }));
        }}
      />
    </>
  );
}

function ResetAll({ store }: { store: EditorStore }) {
  const [undo, setUndo] = useState<InstrumentSlot | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => void (timer.current && clearTimeout(timer.current)), []);
  const click = () => {
    if (timer.current) clearTimeout(timer.current);
    if (undo) {
      store.apply(applySlot(store.project, undo));
      setUndo(null);
      return;
    }
    const p: Project = store.project;
    setUndo(slotOf(p));
    store.apply({ ...p, instrument: defaultInstrument(p.instrument), preparations: null });
    timer.current = setTimeout(() => setUndo(null), 5000);
  };
  return (
    <button onClick={click} title={`いまの設定(${store.slot})のつまみ・整音・個体・詳細・仕込みを全部既定に戻す`}>
      {undo ? "Undo" : "Reset"}
    </button>
  );
}

function Detail({ store, open, onClose }: { store: EditorStore; open: boolean; onClose: () => void }) {
  useStore(store);
  const inst = store.project.instrument;
  let group = "";
  return (
    <aside className={open ? "inst-detail open" : "inst-detail"}>
      <button className="close" onClick={onClose} title="閉じる">×</button>
      <h2>詳細の仕様</h2>
      <div className="sub">SPECIFICATION</div>
      {DETAIL.map((r) => {
        const head = r.g !== group ? <h3 key={`h-${r.g}`}>{r.g}</h3> : null;
        group = r.g;
        const v = detailValue(inst, r.id);
        const changed = !isDefault(inst, r.id);
        return (
          <div key={r.id}>
            {head}
            <div className={changed ? "row changed" : "row"} title={r.title}>
              <span>{r.name}</span>
              {r.options ? (
                <select value={String(v)} onChange={(e) => store.apply(setDetail(store.project, r.id, e.target.value))}>
                  {r.options.map((o) => (
                    <option key={o}>{o}</option>
                  ))}
                </select>
              ) : (
                <>
                  <input
                    type="range"
                    min={r.min}
                    max={r.max}
                    step={r.step}
                    value={Number(v)}
                    onPointerDown={() => {
                      // スライダーのドラッグは 1 段(指を離したのがスライダーの外でも終える)
                      store.beginGesture();
                      window.addEventListener("pointerup", () => store.endGesture(), { once: true });
                    }}
                    onChange={(e) => store.apply(setDetail(store.project, r.id, Number(e.target.value)))}
                  />
                  <span className="v">{r.fmt!(Number(v))}</span>
                </>
              )}
              <span className="rst" title="既定に戻す" onClick={() => store.apply(resetItem(store.project, r.id))} />
            </div>
          </div>
        );
      })}
      <div className="hint">
        部屋・低音のふくらみ・響板の版は響板と部屋の段だけ計算し直す(すぐ)。弦にかかるもの(余韻・二段減衰・打弦位置・硬さ・縦振動・
        非線形・音色の版・ストレッチ)は全部の音の弦を計算し直す。縦振動は選んだ非線形の縦の重みにかかる(physical3・physical・soft では A4 より下の音だけ)。
        音色の版を変えると、弦の硬さが変わるのでストレッチ調律も変わる。
      </div>
    </aside>
  );
}

function InstBar({ store, view, onDetail }: { store: EditorStore; view: InstrumentView | null; onDetail: () => void }) {
  useStore(store);
  const seed = numValue(store.project.instrument, "seed");
  const other = store.slot === "A" ? "B" : "A";
  return (
    <div className="instbar">
      <StatusLine store={store} view={view} />
      <button className={store.trialPlaying ? "play on" : "play"} onClick={() => store.toggleTrial()} title="低音から高音まで一通り弾く決まったフレーズ(下書きの音)">
        {store.trialPlaying ? "■ Stop" : "▶ Try"}
      </button>
      <div className="seg" title="A と B に別々の設定を持って聴き比べる(B はプロジェクトに保存しない)">
        {(["A", "B"] as const).map((s) => (
          <button key={s} className={store.slot === s ? "on" : ""} onClick={() => store.switchSlot(s)}>
            {s}
          </button>
        ))}
      </div>
      <button onClick={() => store.copySlot()} title="いまの設定をもう片方に写す">
        {store.slot}→{other}
      </button>
      <span className="seed" title="調律の狂いの乱数の種(mistune_seed)。同じ番号なら同じずれ方のピアノ">
        <b><DotNum text={`No. ${String(seed).padStart(6, "0")}`} /></b>
      </span>
      <button onClick={() => store.apply(setNum(store.project, "seed", Math.floor(Math.random() * 999999)))} title="別の個体(ずれ方の違うピアノ)にする">
        ↻
      </button>
      <button onClick={onDetail} title="詳細の仕様">Spec</button>
      <span className="seed cap">Prep</span>
      <PrepSelect store={store} />
      <ResetAll store={store} />
    </div>
  );
}

export function InstrumentPanel({ store, active }: { store: EditorStore; active: boolean }) {
  const ref = useRef<SVGSVGElement>(null);
  const [view, setView] = useState<InstrumentView | null>(null);
  const [detail, setDetail] = useState(false);
  useEffect(() => {
    const v = new InstrumentView(ref.current!, store);
    setView(v);
    (window as unknown as { physpianoInstrument: InstrumentView }).physpianoInstrument = v; // 調べる用
    return () => {
      setView(null);
      v.dispose();
    };
  }, [store]);
  useEffect(() => {
    if (!active) return;
    view?.invalidate();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDetail(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, view]);
  return (
    <div className={active ? "inst" : "inst hidden"}>
      <InstBar store={store} view={view} onDetail={() => setDetail(true)} />
      <div className="inst-stage">
        <svg ref={ref} viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid meet" />
        <Detail store={store} open={detail} onClose={() => setDetail(false)} />
      </div>
    </div>
  );
}
