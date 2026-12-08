import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { identifyTuning } from "./model/tuning";
import { BPM_MAX, BPM_MIN, METER_DEN_MAX, METER_NUM_MAX, setMeterAt, setTempoAt } from "./model/timeline";
import { SNAP_NOTES, type EditorStore } from "./store";
import { PianoRoll } from "./ui/PianoRoll";
import { TuningSelect } from "./ui/TuningSelect";
import { QuantizePicker } from "./ui/QuantizePicker";
import { PrepPanel } from "./ui/prep/PrepPanel";
import { InstrumentPanel } from "./ui/instrument/InstrumentPanel";
import type { RollController } from "./ui/rollController";
import { applyTheme, COVERAGE_LABELS, currentTheme, NOTE_LABELS, type Theme } from "./ui/colors";
import { forgetSaveHandle, openProjectFile, saveProjectFile } from "./ui/files";
import { FIELD_ATTR, FieldKeys, leaveFieldBeforePress, type FieldResult } from "./ui/numberField";

function useStore(store: EditorStore): number {
  return useSyncExternalStore(store.subscribe, store.getVersion);
}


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

/**
 * 数の入力(Enter か、外に出たら確定。Escape で打った値を捨てる)。value が null なら空欄(選んだ音符の値がそろっていないとき)。
 * 確定の決まりは ui/numberField.ts(Enter・Escape のあとの blur では確定しない)
 */
function NumberField(props: { value: number | null; min: number; max: number; step?: number; width?: number; onCommit: (v: number) => void; title?: string }) {
  const show = (v: number | null) => (v === null ? "" : String(v));
  const [text, setText] = useState(show(props.value));
  const keys = useRef(new FieldKeys());
  useEffect(() => setText(show(props.value)), [props.value]);
  const run = (r: FieldResult) => {
    if (r === "revert") setText(show(props.value));
    else if (r) props.onCommit(r.commit);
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
      {...{ [FIELD_ATTR]: "" }}
      onChange={(e) => setText(e.target.value)}
      onFocus={() => keys.current.focus()}
      onBlur={() => run(keys.current.blur(text, props.min, props.max))}
      onKeyDown={(e) => {
        const r = keys.current.key(e.key, text, props.min, props.max);
        if (e.key !== "Enter" && e.key !== "Escape") return;
        run(r);
        (e.target as HTMLInputElement).blur();
      }}
    />
  );
}

function ConnBadge({ store }: { store: EditorStore }) {
  const s = store.conn;
  const daw = !!store.host && performance.now() / 1000 - store.hostAt < 5;
  // エンジンに断られた(起動し直して token が変わった)。読み込み直しでは戻れない(エンジンは古い token に新しい token を
  // 渡さない)ので押させない。開き直し方は title とログに出す
  const rejected = store.client.rejected;
  const label = rejected ? "Restarted" : s === "connected" ? (daw ? "Engine · DAW" : "Engine") : s === "mock" ? "Mock" : s === "connecting" ? "Connecting" : "Offline";
  const full = s === "connected" ? "エンジンに接続中" : s === "mock" ? "モック(偽のエンジン)" : s === "connecting" ? "接続しています" : "切れた";
  const st = store.status;
  return (
    <span className={`conn conn-${rejected ? "disconnected" : s}`} title={`${full}${store.engineVersion ? ` ${store.engineVersion}` : ""}${store.connDetail ? ` — ${store.connDetail}` : ""}`}>
      <span className="dot" />
      {label}
      <span className="eta" title="残りの仕事の数と、全部済むまでの見込み(eta_s)">
        {st.pending > 0 ? `${st.pending} · ${st.eta_s === null ? "?" : st.eta_s.toFixed(1)}s` : st.rev >= 0 ? "Ready" : ""}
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
      <button className={theme === "paper" ? "on" : ""} onClick={() => pick("paper")} title="紙">Light</button>
      <button className={theme === "night" ? "on" : ""} onClick={() => pick("night")} title="夜">Dark</button>
    </div>
  );
}

/** 「ファイル」のプルダウン(新規・開く・保存・別名で保存・wav 書き出し) */
function FileMenu({ store, onOpen }: { store: EditorStore; onOpen: () => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("pointerdown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("pointerdown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);
  // DAW の窓の中(host=link)では、プロジェクトは DAW のソングのこのトラックのもの。New・Open はこのトラックの中身を
  // 置き換え(元に戻せるので確かめない)、Save は DAW のソングがする(押すとそう知らせる)。Save As は写しを書き出す
  const link = !!store.connection.inLink;
  const items: { label: string; key?: string; run: () => void; sep?: boolean; title?: string }[] = [
    {
      label: "New",
      title: link ? "このトラックを新しくする(Ctrl+Z で戻せる)" : undefined,
      run: () => {
        if (!link && store.dirty && !confirm("保存していない変更があります。閉じて新しく作りますか?(変更は消えます)")) return;
        forgetSaveHandle();
        store.newDocument();
      },
    },
    { label: "Open…", key: "Ctrl+O", run: onOpen, title: link ? "ファイルをこのトラックに読み込む(Ctrl+Z で戻せる)" : undefined },
    {
      label: "Save",
      key: "Ctrl+S",
      run: () => void saveProjectFile(store),
      sep: true,
      title: link ? "DAW の窓の中では、DAW のソングを保存すると一緒に保存されます" : undefined,
    },
    {
      label: link ? "Save Copy…" : "Save As…",
      key: "Ctrl+Shift+S",
      run: () => void saveProjectFile(store, true),
      title: link ? "このトラックの写しを .json に書き出す" : undefined,
    },
    { label: "Export WAV", run: () => store.exportWav(), sep: true, title: "wav(32 bit float)をエンジンに書き出してもらう" },
    {
      label: "Export Take",
      key: "Ctrl+Shift+E",
      run: () => store.exportTake(),
      title: link
        ? "DAW のトラックに置く wav を書き出す(ループがオンならその範囲)。できたら Link の窓の上の TAKE をトラックへドラッグ"
        : "DAW のトラックに置く wav(曲の位置つき)を書き出す(ループがオンならその範囲)",
    },
  ];
  return (
    <div className="menu" ref={ref}>
      <button className={open ? "menu-button on" : "menu-button"} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        File
      </button>
      {open ? (
        <div className="menu-list" role="menu">
          {items.map((it) => (
            <button
              key={it.label}
              role="menuitem"
              className={`${it.sep ? "menu-item sep" : "menu-item"}${link && it.label === "Save" ? " dim" : ""}`}
              title={it.title}
              onClick={() => {
                setOpen(false);
                it.run();
              }}
            >
              <span>{it.label}</span>
              {it.key ? <kbd>{it.key}</kbd> : null}
            </button>
          ))}
          <div className="menu-file" title={link ? "保存先" : "開いているファイル"}>{link ? "DAW song" : store.fileName}</div>
        </div>
      ) : null}
    </div>
  );
}

/** 下段: ピアノロールの設定(上段のテンポ・拍子・音律は曲全体の設定) */
function RollBar({ store }: { store: EditorStore }) {
  useStore(store);
  if (store.tab !== "roll") return null;
  return (
    <div className="subbar">
      <QuantizePicker store={store} />
    </div>
  );
}

function Toolbar({ store, onOpen, roll }: { store: EditorStore; onOpen: () => void; roll: RollController | null }) {
  useStore(store);
  // テンポ・拍子の欄は、開始位置(止まっているときの再生位置)で効いている点を編集する。
  // 確定は store.commit で、そのときの版に当てる(譜面を押した瞬間に確定が来ても、ドラッグに上書きされない)
  const at = store.cursorBeat;
  const bpmHere = store.tempo.bpmAt(at);
  const barHere = store.meter.barAt(at);
  return (
    <header className="toolbar">
      <span className="mark">PHYSPIANO</span>
      <FileMenu store={store} onOpen={onOpen} />
      <div className="tabs" role="tablist">
        <button role="tab" className={store.tab === "roll" ? "tab on" : "tab"} onClick={() => store.setTab("roll")} title="譜面(ピアノロール)">Roll</button>
        <button role="tab" className={store.tab === "instrument" ? "tab on" : "tab"} onClick={() => store.setTab("instrument")} title="楽器(整音・調律の狂い・ハンマー・ダンパー・部屋・仕込み)">Instrument</button>
        <button role="tab" className={store.tab === "prep" ? "tab on" : "tab"} onClick={() => store.setTab("prep")} title="プリペアド(弦に挟む物体を鍵ごと・弦ごとに)">Prep</button>
      </div>
      <div className="group">
        <button className={store.playing ? "play on" : "play"} onClick={() => store.togglePlay()} title="再生 / 停止(Space)">
          {store.playing ? "■" : "▶"}
        </button>
        <button onClick={() => { store.seek(0); roll?.revealBeat(0); }} title="頭へ(Home)">⏮</button>
        <Position store={store} />
      </div>
      <div className="group">
        <label title="開始位置で効いているテンポ(4 分音符 / 分)。途中で変えるときはテンポのトラックに点を置く">
          Tempo
          <NumberField value={bpmHere} min={BPM_MIN} max={BPM_MAX} step={0.1} width={60} onCommit={(v) => store.commit((q) => setTempoAt(q, at, v))} />
        </label>
        <label title={`開始位置の小節(${barHere.bar} 小節目)で効いている拍子。分子・分母とも 1〜64 の整数。途中で変えるときは拍子のトラックに置く`}>
          Meter
          <NumberField value={barHere.num} min={1} max={METER_NUM_MAX} width={40} onCommit={(v) => store.commit((q) => setMeterAt(q, barHere.bar, v, barHere.den))} />
          /
          <NumberField value={barHere.den} min={1} max={METER_DEN_MAX} width={40} onCommit={(v) => store.commit((q) => setMeterAt(q, barHere.bar, barHere.num, v))} />
        </label>
        <TuningSelect store={store} />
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
      <span className="dim">Notes</span>
      {(["waiting", "draft", "rendering", "strings_done", "silent", "unknown"] as const).map((s) => (
        <span key={s} className="chip">
          <i className={`note-${s}`} />
          {NOTE_LABELS[s]}
        </span>
      ))}
      <span className="dim sep">Band</span>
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
  ["音符をドラッグ", "移動(左右 = 時刻、上下 = 置ける高さ)。右の端をドラッグで長さ"],
  ["Shift / Ctrl + クリック", "選択に足す・外す。何もないところからドラッグで範囲選択"],
  ["右ドラッグ", "範囲選択(Shift・Ctrl で今の選択に足す)。動かさずに離すと、その音符を選ぶ"],
  ["Q / Delete", "選んだ音符を消す"],
  ["D", "選んだ音符を、すぐ後ろに複製"],
  ["Ctrl+C / Ctrl+X / Ctrl+V", "コピー / 切り取り / 再生位置に貼り付け"],
  ["Z / X(Shift で 1 オクターブ)", "選んだ音符を、置ける高さで 1 段下・上"],
  ["↑ / ↓(Shift で 1 ¢)", "選んだ音符を 1 段上・下"],
  ["Alt + 置く / ドラッグ", "音律の格子を外して 1 ¢ 刻みの高さに置く"],
  ["ホイール / Shift + ホイール(サイドホイール)", "上下 / 左右に送る"],
  ["Ctrl + ホイール / Ctrl + Shift + ホイール(Ctrl + サイドホイール)", "縦 / 横の拡大縮小(マウスの位置を中心に)"],
  ["Alt + ホイール", "選んだ音符の強さ(Shift も押すと 1 ずつ)"],
  ["目盛りの上の細い帯", "ドラッグでループの範囲。クリックで入り切り"],
  ["R / /", "ループの頭へ(なければ曲の頭へ)/ ループの入り切り"],
  ["上の目盛りをクリック", "再生位置を決める(再生中ならそこから)"],
  ["テンポのトラック", "何もないところをクリックで点を置く。点を上下にドラッグで bpm、左右で位置。ダブルクリックで数を打つ。右クリックで消す"],
  ["拍子のトラック", "小節をクリックで、その小節から拍子を変える(分子 / 分母を打つ)。印をダブルクリックで打ち直し、左右にドラッグで小節を動かす。右クリックで消す"],
  ["下のレーン(左の列)", "「▾ レーン」でしまう・出す。「+」で足す。プルダウンで出すものを選び、「−」で引っ込める"],
  ["ペダルのレーン", "クリックで次の点まで、ドラッグで範囲を、その高さの値に。右ドラッグで 0"],
  ["ベンドのレーン", "ドラッグでピッチベンドを塗る(真ん中の近くは 0)。右ドラッグで消す"],
  ["E / 「SNAP」の文字", "吸着のオン・オフ(オンは赤い点)"],
  ["1〜7", "吸着の音符: 全・2 分・4 分・8 分・16 分・32 分・64 分音符"],
  ["Shift + 3 / 5 / 7、Shift + 1", "3・5・7 連符 / ストレート"],
  ["鍵盤をクリック", "その鍵を試聴"],
  ["Ctrl + 鍵盤をクリック", "その鍵の弦を鍵盤の右に開いて、仕込んだ音を鳴らす。弦の上で右クリック = 物体を選んで置く(Shift で押した弦だけ)、物体の上で右クリック = 替える・外す、左ドラッグ = 位置。Ctrl を離すと閉じる。「PREP ↗」で PREP のタブへ"],
  ["Space / Home", "再生・停止 / 頭へ"],
  ["Ctrl+Z / Ctrl+Y", "元に戻す / やり直す"],
  ["Ctrl+A / Esc", "全部選ぶ / 選択を外す"],
  ["Ctrl+S / Ctrl+O", "保存 / 開く"],
];

/** マウスの下の高さ・時刻・音符。動かすたびに変わるので、これだけを描き直す(store.subscribeReadout) */
function ReadoutText({ store }: { store: EditorStore }) {
  useSyncExternalStore(store.subscribeReadout, store.getReadoutVersion);
  return <span className="read">{store.readout || " "}</span>;
}

/** 下の帯の読み出し(マウスの下の高さ・時刻・音符)と、選んだ音符の強さ・セントの欄(試作と同じ) */
function Readout({ store }: { store: EditorStore }) {
  const sel = store.selectedNotes();
  // 欄に出している音符(確定は、押した瞬間に選び直した音符ではなく、これに当てる)
  const ids = sel.map((n) => n.id);
  const same = (f: (n: (typeof sel)[number]) => number) => (sel.length && sel.every((n) => f(n) === f(sel[0])) ? f(sel[0]) : null);
  return (
    <div className="readout">
      <ReadoutText store={store} />
      {sel.length ? (
        <span className="insp">
          <span className="cap">{sel.length} sel</span>
          <label title="選んだ音符の強さ(1〜127)">
            Vel
            <NumberField value={same((n) => n.vel)} min={1} max={127} width={52} onCommit={(v) => store.setSelectedVelocity(v, ids)} />
          </label>
          <label title="選んだ音符の、鍵の高さからのずれ(−100〜+100 ¢)。音律の格子から外れた高さにもできる">
            Cent
            <NumberField value={same((n) => Math.round(n.cents * 10) / 10)} min={-100} max={100} step={0.1} width={60} onCommit={(v) => store.setSelectedCents(v, ids)} />
          </label>
        </span>
      ) : null}
    </div>
  );
}

function StatusBar({ store }: { store: EditorStore }) {
  useStore(store);
  const [help, setHelp] = useState(false);
  const p = store.project;
  const shown = new Set(store.keys.map((k) => k.key));
  const hidden = store.keys.length ? p.notes.filter((n) => !shown.has(n.key)).length : 0;
  const last = store.log[store.log.length - 1];
  return (
    <footer className="statusbar">
      {store.tab === "roll" ? <Readout store={store} /> : null}
      <div className="info">
        <span title={`音律 ${identifyTuning(p).name}`}>{p.notes.length} notes</span>
        {hidden ? <span className="warn" title="音律の表にない鍵の音符(表示しない。保存では残す)">鳴らない鍵の音符 {hidden} 個</span> : null}
        <span className="dim">rev {store.client.rev}</span>
        {store.connection.inLink ? (
          // DAW の窓の中: 保存は DAW のソングがするので、ファイル名と「*」は出さない
          <span className="dim" title="DAW のソングを保存すると一緒に保存されます">DAW song</span>
        ) : (
          <span className="dim" title={store.dirty ? "保存していない変更があります" : undefined}>
            {store.fileName}
            {store.dirty ? " *" : ""}
          </span>
        )}
        {last ? (
          <span className={`log ${last.level}`} title={store.log.map((l) => `${l.time} ${l.text}`).join("\n")}>
            {last.time} {last.text}
          </span>
        ) : null}
        <button className="small" onClick={() => setHelp(!help)} title={help ? "操作の一覧を閉じる" : "操作の一覧"} style={{ marginLeft: "auto" }}>
          {help ? "×" : "?"}
        </button>
      </div>
      {help ? (
        <div className="help">
          <Legend />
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

/** 譜面と楽器のタブ。ピアノロールは外さずに隠す(スクロールなどの状態を残し、戻したときに正しい大きさで描く) */
function Main({ store, onController }: { store: EditorStore; onController: (c: RollController | null) => void }) {
  useStore(store);
  const roll = store.tab === "roll";
  return (
    <div className="main">
      <div className={roll ? "pane" : "pane hidden"}>
        <PianoRoll store={store} onController={onController} />
      </div>
      <InstrumentPanel store={store} active={store.tab === "instrument"} />
      <PrepPanel store={store} active={store.tab === "prep"} />
    </div>
  );
}

export function App({ store }: { store: EditorStore }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [roll, setRoll] = useState<RollController | null>(null);
  /** ファイルを開く(保存していない変更があれば、消えてよいか先に聞く) */
  const openFile = useCallback(() => {
    // DAW の窓の中では、開くのはこのトラックへの読み込みで元に戻せる(保存も DAW のソングがする)ので確かめない
    if (!store.connection.inLink && store.dirty && !confirm("保存していない変更があります。別のファイルを開くと消えます。開きますか?")) return;
    fileRef.current?.click();
  }, [store]);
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
      if (mod && e.shiftKey && k === "e") {
        e.preventDefault();
        store.exportTake();
        return;
      }
      if (mod && k === "o") {
        e.preventDefault();
        openFile();
        return;
      }
      if (typing) return;
      // どちらのタブでも効くもの: 元に戻す・やり直す・再生・頭へ
      if (mod && k === "z" && !e.shiftKey) {
        e.preventDefault();
        store.undo();
        return;
      }
      if (mod && (k === "y" || (k === "z" && e.shiftKey))) {
        e.preventDefault();
        store.redo();
        return;
      }
      if (e.key === " ") {
        e.preventDefault();
        if (e.repeat) return;
        store.togglePlay();
        return;
      }
      if (e.key === "Home") {
        store.seek(0);
        roll?.revealBeat(0);
        return;
      }
      // ここから先は譜面のタブだけ(楽器のタブで見えていない音符を消したり動かしたりしない)
      if (store.tab !== "roll") return;
      // 試作(docs/mockups/roll.html)と同じキー操作。Studio One に合わせた
      if (mod && !e.altKey) {
        if (k === "a") store.selectAll();
        else if (k === "c") store.copySelected(false);
        else if (k === "x") store.copySelected(true);
        else if (k === "v") store.paste();
        else return;
        e.preventDefault();
        return;
      }
      if (mod || e.altKey) return;
      // 数字キー: 1〜7 = 全・2 分・4 分・8 分・16 分・32 分・64 分音符。Shift+3 / 5 / 7 = 連符、Shift+1 = ストレート
      const digit = /^Digit([1-7])$/.exec(e.code);
      if (digit) {
        e.preventDefault();
        const d = Number(digit[1]);
        if (e.shiftKey) {
          if (d === 1 || d === 3 || d === 5 || d === 7) store.setTuplet(d);
        } else store.setSnapNote(SNAP_NOTES[d - 1]);
        return;
      }
      if (k === "q" || e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        store.deleteSelected();
      } else if (k === "d") {
        e.preventDefault();
        store.duplicateSelected();
      } else if (k === "z" || k === "x") {
        // Z・X: 置ける高さで 1 段下・上(Shift で 1 オクターブ)
        e.preventDefault();
        const dir = k === "x" ? 1 : -1;
        store.transposeSelected(dir, e.shiftKey ? dir : 0);
      } else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
        // ↑↓: 1 段(Shift で 1 ¢)
        if (store.selection.size) {
          e.preventDefault();
          store.transposeSelected(e.key === "ArrowUp" ? 1 : -1, 0, e.shiftKey);
        }
      } else if (k === "r") {
        store.toLoopStart();
        roll?.revealBeat(store.cursorBeat);
      } else if (e.key === "/") {
        e.preventDefault();
        store.toggleLoop();
      } else if (k === "e") {
        e.preventDefault();
        store.toggleSnap();
      } else if (e.key === "Escape") {
        store.setSelection([]);
      }
    };
    window.addEventListener("keydown", onKey);
    const unlock = () => store.unlockAudio();
    window.addEventListener("pointerdown", unlock);
    // 打ちかけの数の欄は、押した処理(譜面のドラッグの始まり)より先に出て確定する(capture で先に受ける)
    const leaveField = (e: PointerEvent) => void leaveFieldBeforePress(document.activeElement as HTMLElement | null, e.target);
    window.addEventListener("pointerdown", leaveField, { capture: true });
    // ドラッグの途中で元に戻したときの「離すまで捨てる」を、離したら必ず解く(ドラッグを終え損ねた部品があっても止まらない)。
    // 押したまま窓を離れる(Alt+Tab など)と pointerup が来ないことがあるので、窓を離れたときも解く
    // (解かないと、次に押して離すまで Delete・貼り付けなどの編集が黙って捨てられる)
    const released = () => store.pointerReleased();
    window.addEventListener("pointerup", released);
    window.addEventListener("pointercancel", released);
    window.addEventListener("blur", released);
    // 保存していない変更があれば、ページを閉じる・読み込み直す前に確かめる(DAW の窓の中では、保存は DAW のソングがするので聞かない)
    const onUnload = (e: BeforeUnloadEvent) => {
      if (!store.dirty || store.connection.inLink) return;
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onUnload);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", unlock);
      window.removeEventListener("pointerdown", leaveField, { capture: true });
      window.removeEventListener("pointerup", released);
      window.removeEventListener("pointercancel", released);
      window.removeEventListener("blur", released);
      window.removeEventListener("beforeunload", onUnload);
    };
  }, [store, roll, openFile]);

  return (
    <div className="app">
      <Toolbar store={store} onOpen={openFile} roll={roll} />
      <RollBar store={store} />
      <Main store={store} onController={onController} />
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
