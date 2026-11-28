import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { newProject, setFirstBpm, setFirstMeter } from "./model/project";
import type { EditorStore, Snap } from "./store";
import { PianoRoll } from "./ui/PianoRoll";
import type { RollController } from "./ui/rollController";
import { applyTheme, COVERAGE_LABELS, currentTheme, NOTE_LABELS, type Theme } from "./ui/colors";
import { forgetSaveHandle, openProjectFile, saveProjectFile } from "./ui/files";

function useStore(store: EditorStore): number {
  return useSyncExternalStore(store.subscribe, store.getVersion);
}

const SNAPS: { label: string; value: Snap }[] = [
  { label: "1/4", value: 1 },
  { label: "1/8", value: 0.5 },
  { label: "1/16", value: 0.25 },
  { label: "なし", value: null },
];

function fmtTime(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec - m * 60;
  return `${m}:${s.toFixed(2).padStart(5, "0")}`;
}

/** Doto の数字。小数点は Doto だと「+」に見えるので DotGothic16 の点にする(.pd) */
function DotNum({ text }: { text: string }) {
  const parts = text.split(".");
  return (
    <>
      {parts.map((p, i) => (
        <span key={i}>
          {i > 0 ? <span className="pd">.</span> : null}
          {p}
        </span>
      ))}
    </>
  );
}

/** 再生位置(再生中は 20 回 / 秒 書き直す) */
function Position({ store }: { store: EditorStore }) {
  useStore(store);
  const [, tick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => store.playing && tick((t) => t + 1), 50);
    return () => clearInterval(id);
  }, [store]);
  const beat = store.playheadBeat();
  const bar = store.meter.barAt(beat);
  const inBar = (beat - bar.start) / (4 / bar.den);
  return (
    <span className="pos" title="小節.拍(拍子の分母の音符で数える)/ 秒">
      <DotNum text={`${bar.bar}.${Math.floor(inBar + 1e-9) + 1}`} />
      <small>
        <DotNum text={`.${String(Math.floor(((inBar % 1) + 1e-9) * 100)).padStart(2, "0")}`} />
      </small>
      <span className="time">
        <DotNum text={fmtTime(store.tempo.beatToSec(beat))} />
      </span>
    </span>
  );
}

/** 数の入力(Enter か、外に出たら確定) */
function NumberField(props: { value: number; min: number; max: number; step?: number; width?: number; onCommit: (v: number) => void; title?: string }) {
  const [text, setText] = useState(String(props.value));
  useEffect(() => setText(String(props.value)), [props.value]);
  const commit = () => {
    const v = Number(text);
    if (Number.isFinite(v) && v >= props.min && v <= props.max) props.onCommit(v);
    else setText(String(props.value));
  };
  return (
    <input
      type="number"
      title={props.title}
      value={text}
      min={props.min}
      max={props.max}
      step={props.step ?? 1}
      style={{ width: props.width ?? 56 }}
      onChange={(e) => setText(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          commit();
          (e.target as HTMLInputElement).blur();
        }
        if (e.key === "Escape") {
          setText(String(props.value));
          (e.target as HTMLInputElement).blur();
        }
      }}
    />
  );
}

function ConnBadge({ store }: { store: EditorStore }) {
  const s = store.conn;
  const label = s === "connected" ? "エンジンに接続中" : s === "mock" ? "モック(偽のエンジン)" : s === "connecting" ? "接続しています…" : "切れた";
  const st = store.status;
  return (
    <span className={`conn conn-${s}`} title={store.connDetail || undefined}>
      <span className="dot" />
      {label}
      {store.engineVersion && s !== "disconnected" ? <span className="dim"> {store.engineVersion}</span> : null}
      <span className="eta" title="残りの仕事の数と、全部済むまでの見込み(eta_s)">
        {st.pending > 0
          ? `残り ${st.pending} 件・約 ${st.eta_s === null ? "?" : st.eta_s.toFixed(1)} 秒`
          : st.rev >= 0
            ? "計算済み"
            : ""}
      </span>
    </span>
  );
}

/** 配色(紙 / 夜)。Canvas は store.emit() で描き直す */
function ThemeSwitch({ store }: { store: EditorStore }) {
  const [theme, setTheme] = useState<Theme>(currentTheme());
  const pick = (t: Theme) => {
    applyTheme(t);
    setTheme(t);
    store.emit();
  };
  return (
    <div className="seg" title="配色">
      <button className={theme === "paper" ? "on" : ""} onClick={() => pick("paper")}>白</button>
      <button className={theme === "night" ? "on" : ""} onClick={() => pick("night")}>黒</button>
    </div>
  );
}

function Toolbar({ store, onOpen, roll }: { store: EditorStore; onOpen: () => void; roll: RollController | null }) {
  useStore(store);
  const p = store.project;
  const sel = store.selectedNotes();
  const firstTempo = store.tempo.segments[0];
  const firstMeter = store.meter.segments[0];
  const velValue = sel.length ? Math.round(sel.reduce((a, n) => a + n.vel, 0) / sel.length) : store.defaultVel;
  return (
    <header className="toolbar">
      <span className="mark">PHYSPIANO</span>
      <div className="group">
        <button className={store.playing ? "play on" : "play"} onClick={() => store.togglePlay()} title="再生 / 停止(Space)">
          {store.playing ? "■ 停止" : "▶ 再生"}
        </button>
        <button onClick={() => { store.seek(0); roll?.revealBeat(0); }} title="頭へ(Home)">⏮</button>
        <Position store={store} />
      </div>
      <div className="group">
        <label>
          テンポ
          <NumberField value={firstTempo.bpm} min={1} max={1000} step={0.1} width={60} onCommit={(v) => store.apply(setFirstBpm(p, v))} title="4 分音符 / 分" />
        </label>
        {store.tempo.segments.length > 1 ? <span className="warn" title="この画面ではテンポは一定。最初の点だけ変えます(ほかの点は残します)">変化 {store.tempo.segments.length} 点</span> : null}
        <label>
          拍子
          <NumberField value={firstMeter.num} min={1} max={64} width={40} onCommit={(v) => store.apply(setFirstMeter(p, v, firstMeter.den))} />
          /
          <select value={firstMeter.den} onChange={(e) => store.apply(setFirstMeter(p, firstMeter.num, Number(e.target.value)))}>
            {[1, 2, 4, 8, 16, 32].map((d) => (
              <option key={d} value={d}>{d}</option>
            ))}
          </select>
        </label>
        {store.meter.segments.length > 1 ? <span className="warn" title="途中の拍子の変更は残しています(この画面では最初の拍子だけ変えられます)">変化 {store.meter.segments.length} 点</span> : null}
        <label>
          吸着
          <select value={store.snap === null ? "none" : String(store.snap)} onChange={(e) => store.setSnap(e.target.value === "none" ? null : (Number(e.target.value) as Snap))}>
            {SNAPS.map((s) => (
              <option key={s.label} value={s.value === null ? "none" : String(s.value)}>{s.label}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="group">
        <label title={sel.length ? "選んだ音符の強さ(Alt + ホイールでも変えられる)" : "次に置く音符の強さ"}>
          強さ{sel.length ? `(${sel.length} 個)` : "(次の音)"}
          <input
            type="range"
            min={1}
            max={127}
            value={velValue}
            onPointerDown={() => sel.length && store.beginGesture()}
            onPointerUp={() => sel.length && store.endGesture()}
            onChange={(e) => {
              const v = Number(e.target.value);
              if (sel.length) store.setSelectedVelocity(v);
              else {
                store.defaultVel = v;
                store.emit();
              }
            }}
          />
          <span className="num">{velValue}</span>
        </label>
      </div>
      <div className="group">
        <button disabled={!store.history.canUndo} onClick={() => store.undo()} title="元に戻す(Ctrl+Z)">↶ 戻す</button>
        <button disabled={!store.history.canRedo} onClick={() => store.redo()} title="やり直す(Ctrl+Y)">↷ やり直す</button>
      </div>
      <div className="group">
        <button
          onClick={() => {
            if (store.project.notes.length && !confirm("いまのプロジェクトを閉じて新しく作りますか?(保存していない変更は消えます)")) return;
            forgetSaveHandle();
            store.replaceProject(newProject(), "project.json");
          }}
        >
          新規
        </button>
        <button onClick={onOpen} title="JSON ファイルを開く(Ctrl+O)">開く</button>
        <button onClick={() => void saveProjectFile(store)} title="JSON ファイルに保存(Ctrl+S)">保存</button>
        <button onClick={() => void saveProjectFile(store, true)} title="別の名前で保存">別名</button>
        <button onClick={() => store.exportWav()} title="wav(32 bit float)をエンジンに書き出してもらう">wav 書き出し</button>
      </div>
      <div className="group right">
        <ConnBadge store={store} />
        <ThemeSwitch store={store} />
      </div>
    </header>
  );
}

function Legend() {
  return (
    <div className="legend">
      <span className="dim">音符:</span>
      {(["waiting", "draft", "rendering", "strings_done", "silent", "unknown"] as const).map((s) => (
        <span key={s} className="chip">
          <i className={`note-${s}`} />
          {NOTE_LABELS[s]}
        </span>
      ))}
      <span className="dim sep">帯:</span>
      {(["draft", "stale", "final", "empty"] as const).map((s) => (
        <span key={s} className="chip">
          <i className={`cov-${s}`} />
          {COVERAGE_LABELS[s]}
        </span>
      ))}
    </div>
  );
}

const HELP: [string, string][] = [
  ["クリック / ドラッグ(何もないところ)", "音符を置く(右へドラッグで長さ)。置くと試聴"],
  ["音符をドラッグ", "移動(左右 = 時刻、上下 = 鍵)。右の端をドラッグで長さ"],
  ["Shift / Ctrl + クリック", "選択に足す・外す。何もないところからドラッグで範囲選択"],
  ["右クリック / Delete", "音符を消す"],
  ["Alt + ホイール", "選んだ音符の強さ(Shift も押すと 1 ずつ)"],
  ["ホイール / Shift + ホイール / Ctrl + ホイール", "上下 / 左右 / 横の拡大縮小"],
  ["上の目盛りをクリック", "再生位置を決める(再生中ならそこから)"],
  ["ペダルのレーン", "クリックで次の点まで、ドラッグで範囲を、その高さの値に。右ドラッグで 0"],
  ["鍵盤をクリック", "その鍵を試聴"],
  ["Space / Home", "再生・停止 / 頭へ"],
  ["Ctrl+Z / Ctrl+Y", "元に戻す / やり直す"],
  ["Ctrl+A / Esc", "全部選ぶ / 選択を外す"],
  ["Ctrl+S / Ctrl+O", "保存 / 開く"],
];

function StatusBar({ store }: { store: EditorStore }) {
  useStore(store);
  const [help, setHelp] = useState(false);
  const p = store.project;
  const shown = new Set(store.keys.map((k) => k.key));
  const hidden = store.keys.length ? p.notes.filter((n) => !shown.has(n.key)).length : 0;
  const last = store.log[store.log.length - 1];
  return (
    <footer className="statusbar">
      <Legend />
      <div className="info">
        <span>音符 {p.notes.length} 個{store.selection.size ? `・選択 ${store.selection.size}` : ""}</span>
        {hidden ? <span className="warn" title="音律の表にない鍵の音符(表示しない。保存では残す)">鳴らない鍵の音符 {hidden} 個</span> : null}
        <span className="dim">rev {store.client.rev}</span>
        <span className="dim">{store.fileName}</span>
        {last ? (
          <span className={`log ${last.level}`} title={store.log.map((l) => `${l.time} ${l.text}`).join("\n")}>
            {last.time} {last.text}
          </span>
        ) : null}
        <button className="small" onClick={() => setHelp(!help)}>{help ? "操作の一覧を閉じる" : "操作の一覧"}</button>
      </div>
      {help ? (
        <div className="help">
          <table>
            <tbody>
              {HELP.map(([k, v]) => (
                <tr key={k}>
                  <th>{k}</th>
                  <td>{v}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </footer>
  );
}

export function App({ store }: { store: EditorStore }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [roll, setRoll] = useState<RollController | null>(null);
  const onController = useCallback((c: RollController | null) => setRoll(c), []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      const typing = t && (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA");
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      if (mod && k === "s") {
        e.preventDefault();
        void saveProjectFile(store, e.shiftKey);
        return;
      }
      if (mod && k === "o") {
        e.preventDefault();
        fileRef.current?.click();
        return;
      }
      if (typing) return;
      if (mod && k === "z" && !e.shiftKey) {
        e.preventDefault();
        store.undo();
      } else if (mod && (k === "y" || (k === "z" && e.shiftKey))) {
        e.preventDefault();
        store.redo();
      } else if (mod && k === "a") {
        e.preventDefault();
        store.selectAll();
      } else if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        store.deleteSelected();
      } else if (e.key === " ") {
        e.preventDefault();
        store.togglePlay();
      } else if (e.key === "Escape") {
        store.setSelection([]);
      } else if (e.key === "Home") {
        store.seek(0);
        roll?.revealBeat(0);
      }
    };
    window.addEventListener("keydown", onKey);
    const unlock = () => store.unlockAudio();
    window.addEventListener("pointerdown", unlock);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", unlock);
    };
  }, [store, roll]);

  return (
    <div className="app">
      <Toolbar store={store} onOpen={() => fileRef.current?.click()} roll={roll} />
      <PianoRoll store={store} onController={onController} />
      <StatusBar store={store} />
      <input
        ref={fileRef}
        type="file"
        accept=".json,application/json"
        style={{ display: "none" }}
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void openProjectFile(store, f);
          e.target.value = "";
        }}
      />
    </div>
  );
}
