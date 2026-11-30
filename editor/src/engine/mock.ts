// 偽のエンジン(モック)。ブラウザの中だけで動き、本物と同じ EngineSocket のつなぎ口を持つ。
// - hello → hello.ok と tuning.keys(12 平均律、鍵 21〜108)
// - project.set → 音符を waiting → draft → rendering → strings_done と少しずつ進めて status を送る(多くても 5 Hz)。
//   本物のキャッシュのまねで、(鍵, 強さ, セント, 長さ) が同じ音は計算し直さない。coverage は 2 秒の区間ごと。
// - audition・再生は WebAudio の簡単な音で鳴らす。再生中は transport を 20 Hz で送る。
// - export は「エンジンが必要」の export.error を返す。

import { pedalValueAt, normalizePedal } from "../model/pedal";
import { TempoMap } from "../model/time";
import { tuningKeys } from "../model/tuning";
import { cleanBend } from "../model/bend";
import { parsePrepDoc, prepKeysOf } from "../model/prepDoc";
import { contextOfProject, rowStringOf } from "../model/pitchGrid";
import type { Note, Project } from "../model/types";
import type {
  CoverageSpan,
  CoverageState,
  EditorToEngine,
  EngineSocket,
  EngineToEditor,
  KeyInfo,
  NoteState,
} from "./messages";
import { PROTOCOL, type PrepsKeysMsg } from "./messages";
import { MockSynth, type Voice } from "./synth";

export const MOCK_VERSION = "mock-0.1";
const BLOCK_S = 2;
const TICK_S = 0.2;
const WORKERS = 3;
const DRAFT_KEYS_PER_TICK = 6;

/** 12 平均律の表(鍵 21〜108) */
export function twelveTetKeys(): KeyInfo[] {
  const out: KeyInfo[] = [];
  for (let key = 21; key <= 108; key++) {
    out.push({ key, f0: Math.round(440 * Math.pow(2, (key - 69) / 12) * 1e4) / 1e4, cents_from_12tet: 0 });
  }
  return out;
}

interface NoteTiming {
  start: number; // 秒
  release: number; // ダンパーが降りる秒(サスティンを考える)
}

function noteTiming(n: Note, tempo: TempoMap, sustain: [number, number][]): NoteTiming {
  const start = tempo.beatToSec(n.beat);
  const endBeat = n.beat + n.len;
  let relBeat = endBeat;
  if (pedalValueAt(sustain, endBeat) >= 0.5) {
    relBeat = Infinity;
    for (const [b, v] of sustain) {
      if (b > endBeat && v < 0.5) {
        relBeat = b;
        break;
      }
    }
  }
  const endSec = tempo.beatToSec(endBeat);
  const release = relBeat === Infinity ? endSec + 8 : Math.min(tempo.beatToSec(relBeat), endSec + 8);
  return { start, release };
}

class MockSocket implements EngineSocket {
  onopen: (() => void) | null = null;
  onmessage: ((msg: EngineToEditor) => void) | null = null;
  onclose: (() => void) | null = null;
  closed = false;

  constructor(private readonly engine: MockEngine) {
    setTimeout(() => {
      if (!this.closed) this.onopen?.();
    }, 30);
  }

  /** 画面 → モック。音を鳴らすものは、ユーザーの操作の中で鳴らせるように同期で処理する */
  send(msg: EditorToEngine): void {
    if (!this.closed) this.engine.receive(this, msg);
  }

  /** モック → 画面(本物と同じく非同期で届ける) */
  deliver(msg: EngineToEditor): void {
    setTimeout(() => {
      if (!this.closed) this.onmessage?.(msg);
    }, 0);
  }

  close(): void {
    if (this.closed) return;
    this.closed = true;
    this.engine.disconnected(this);
    setTimeout(() => this.onclose?.(), 0);
  }
}

export interface MockOptions {
  /** 音を出す(テストでは null) */
  synth?: MockSynth | null;
  tickMs?: number;
}

export class MockEngine {
  /** 音律の表(project.tuning から作る。ストレッチ調律は入れない) */
  keys: KeyInfo[] = twelveTetKeys();
  private f0 = new Map(this.keys.map((k) => [k.key, k.f0]));
  private tuningSig = "null";
  private sock: MockSocket | null = null;
  private synth: MockSynth | null;
  private tickMs: number;
  private tickTimer: ReturnType<typeof setInterval> | null = null;

  private project: Project | null = null;
  private rev = 0;
  private tempo: TempoMap | null = null;
  private timing = new Map<string, NoteTiming>();
  private sig = new Map<string, string>();
  private state = new Map<string, NoteState>();
  private work = new Map<string, number>(); // 計算中の音の残りの秒
  private doneSigs = new Set<string>();
  private draftKeys = new Set<number>();
  private blockFinal = new Map<number, string>(); // 区間 → 本番にしたときの中身
  private lastSent = new Map<string, NoteState>();
  private lastCoverage = "";
  private needFull = true;
  private lastPrepToml: string | null | undefined = undefined;
  private view: [number, number] = [0, 32];

  // 再生
  private playing = false;
  private playStartSec = 0;
  private playT0 = 0;
  private playEndSec = 0;
  private stopSec = 0;
  private transportTimer: ReturnType<typeof setInterval> | null = null;
  private scheduled = new Map<string, Voice>();
  private auditions = new Map<number, Voice>();

  constructor(opts: MockOptions = {}) {
    this.synth = opts.synth === undefined ? (MockSynth.supported ? new MockSynth() : null) : opts.synth;
    this.tickMs = opts.tickMs ?? TICK_S * 1000;
  }

  /** つなぎ口を作る(後から来たほうが勝つ: 前の接続には error: replaced を送って切る) */
  createSocket(): EngineSocket {
    if (this.sock) {
      const old = this.sock;
      old.deliver({ type: "error", code: "replaced", message: "別の画面が接続した" });
      setTimeout(() => old.close(), 10);
    }
    const s = new MockSocket(this);
    this.sock = s;
    return s;
  }

  /** ユーザーの操作のときに呼ぶと、WebAudio が鳴らせるようになる */
  unlockAudio(): void {
    this.synth?.ensure();
  }

  disconnected(s: MockSocket): void {
    if (this.sock !== s) return;
    this.sock = null;
    this.stopPlayback(false);
    if (this.tickTimer) clearInterval(this.tickTimer);
    this.tickTimer = null;
  }

  private out(msg: EngineToEditor): void {
    this.sock?.deliver(msg);
  }

  receive(from: MockSocket, msg: EditorToEngine): void {
    if (from !== this.sock) return;
    switch (msg.type) {
      case "hello":
        this.out({
          type: "hello.ok",
          engine_version: MOCK_VERSION,
          protocol: PROTOCOL,
          project_id: msg.project_id,
          sample_rate: this.synth?.sampleRate ?? 48000,
        });
        this.out({ type: "tuning.keys", rev: this.rev, keys: this.keys });
        if (!this.tickTimer) this.tickTimer = setInterval(() => this.tick(), this.tickMs);
        break;
      case "project.set":
        this.setProject(msg.rev, msg.project);
        break;
      case "view":
        this.view = [msg.start_beat, msg.end_beat];
        break;
      case "transport.play":
        this.startPlayback(msg.beat);
        break;
      case "transport.stop":
        this.stopPlayback(true);
        break;
      case "audition":
        this.audition(msg.key, msg.cents, msg.vel, msg.len_s);
        break;
      case "audition.stop":
        for (const v of this.auditions.values()) v.cancel();
        this.auditions.clear();
        break;
      case "export":
        setTimeout(() => {
          this.out({
            type: "export.error",
            req: msg.req,
            code: "internal",
            message: "wav の書き出しにはエンジンが必要です(モックでは書き出せません)",
          });
        }, 100);
        break;
      default:
        this.out({ type: "error", code: "bad_request", message: `知らない type: ${(msg as { type: string }).type}` });
    }
  }

  // ------------------------------------------------------------ 計算のまね

  private noteSig(n: Note, t: NoteTiming): string {
    return `${n.key}|${n.vel}|${n.cents}|${(t.release - t.start).toFixed(3)}`;
  }

  /** 音律が変わったら鍵の表を作り直して tuning.keys を送る(読めなければ前の表のまま tuning_error) */
  private updateTuning(rev: number, project: Project): void {
    const sig = JSON.stringify(project.tuning ?? null);
    if (sig === this.tuningSig) return;
    try {
      const keys = project.tuning ? tuningKeys(project.tuning) : twelveTetKeys();
      this.keys = keys;
      this.f0 = new Map(keys.map((k) => [k.key, k.f0]));
      this.tuningSig = sig;
      // 鍵の高さが変わったので、計算済みの印も捨てる
      this.doneSigs.clear();
      this.out({ type: "tuning.keys", rev, keys: this.keys });
    } catch (e) {
      this.tuningSig = sig;
      this.out({ type: "error", code: "tuning_error", message: `音律が読めない: ${(e as Error).message}`, rev, path: "/tuning" });
    }
  }

  private setProject(rev: number, project: Project): void {
    this.project = project;
    this.rev = rev;
    try {
      this.tempo = new TempoMap(project.tempo);
    } catch (e) {
      this.out({ type: "error", code: "invalid_project", message: String((e as Error).message), rev, path: "/tempo" });
      return;
    }
    this.updateTuning(rev, project);
    const sustain = normalizePedal(project.pedals?.sustain ?? []);
    const timing = new Map<string, NoteTiming>();
    const sig = new Map<string, string>();
    const state = new Map<string, NoteState>();
    const work = new Map<string, number>();
    for (const n of project.notes) {
      const t = noteTiming(n, this.tempo, sustain);
      const s = this.noteSig(n, t);
      timing.set(n.id, t);
      sig.set(n.id, s);
      if (!this.f0.has(n.key)) {
        state.set(n.id, "silent");
        if (this.state.get(n.id) !== "silent") {
          this.out({ type: "error", code: "tuning_error", message: `鍵 ${n.key} は音律にない`, rev });
        }
      } else if (this.doneSigs.has(s)) state.set(n.id, "strings_done");
      else if (this.sig.get(n.id) === s && this.state.get(n.id) === "rendering") {
        state.set(n.id, "rendering"); // 同じ計算を続ける
        work.set(n.id, this.work.get(n.id) ?? 0);
      } else state.set(n.id, this.draftKeys.has(n.key) ? "draft" : "waiting");
    }
    // 仕込み表: 画面の読み手(prepDoc.ts)で読んで、エンジンと同じ形の preps.keys を返す(音には入らない)
    const toml = project.preparations?.toml ?? null;
    if (toml !== this.lastPrepToml) {
      this.lastPrepToml = toml;
      const doc = toml ? parsePrepDoc(toml) : null;
      const pctx = contextOfProject(project);
      this.out({
        type: "preps.keys", rev, name: doc?.name || null, description: doc?.description ?? "",
        notices: doc?.error ? [`仕込み表が読めない: ${doc.error}`] : toml ? ["モックの音には仕込みが入らない"] : [],
        keys: doc && !doc.error ? (prepKeysOf(doc, (k, c) => rowStringOf(k, c, pctx)) as PrepsKeysMsg["keys"]) : [],
      });
    }
    this.timing = timing;
    this.sig = sig;
    this.state = state;
    this.work = work;
    this.needFull = true;
    this.sendStatus();
    if (this.playing) this.reschedule();
  }

  /** 区間ごとの中身と状態 */
  private blocks(): { index: number; sig: string; ids: string[] }[] {
    const out = new Map<number, { index: number; sig: string; ids: string[] }>();
    for (const [id, t] of this.timing) {
      const a = Math.floor(t.start / BLOCK_S);
      const b = Math.floor((t.release + 1) / BLOCK_S);
      for (let i = a; i <= b; i++) {
        let blk = out.get(i);
        if (!blk) out.set(i, (blk = { index: i, sig: "", ids: [] }));
        blk.ids.push(id);
      }
    }
    for (const blk of out.values()) {
      blk.ids.sort();
      blk.sig = blk.ids.map((id) => `${id}:${this.sig.get(id)}:${this.timing.get(id)!.start.toFixed(4)}`).join(",");
    }
    return [...out.values()].sort((x, y) => x.index - y.index);
  }

  private blockState(blk: { index: number; sig: string; ids: string[] }): CoverageState {
    if (this.blockFinal.get(blk.index) === blk.sig) return "final";
    if (this.blockFinal.has(blk.index)) return "stale";
    const audible = blk.ids.some((id) => {
      const s = this.state.get(id);
      return s === "draft" || s === "rendering" || s === "strings_done";
    });
    return audible ? "draft" : "empty";
  }

  private coverage(): CoverageSpan[] {
    if (!this.tempo) return [];
    const blks = new Map(this.blocks().map((b) => [b.index, b]));
    if (blks.size === 0) return [];
    const last = Math.max(...blks.keys());
    const spans: CoverageSpan[] = [];
    for (let i = 0; i <= last; i++) {
      const blk = blks.get(i);
      const st: CoverageState = blk ? this.blockState(blk) : "empty";
      const b0 = this.tempo.secToBeat(i * BLOCK_S);
      const b1 = this.tempo.secToBeat((i + 1) * BLOCK_S);
      const prev = spans[spans.length - 1];
      if (prev && prev[2] === st) prev[1] = b1;
      else spans.push([b0, b1, st]);
    }
    return spans.map(([a, b, s]) => [Math.round(a * 1e6) / 1e6, Math.round(b * 1e6) / 1e6, s]);
  }

  private estimate(): { pending: number; eta_s: number | null } {
    let notes = 0;
    let secs = 0;
    for (const [id, s] of this.state) {
      if (s === "silent" || s === "strings_done") continue;
      notes++;
      secs += s === "rendering" ? (this.work.get(id) ?? 0) : this.cost(id);
    }
    const blocks = this.blocks().filter((b) => this.blockState(b) !== "final").length;
    const pending = notes + blocks;
    return { pending, eta_s: pending === 0 ? 0 : Math.round((secs / WORKERS + blocks * TICK_S * 0.5) * 10) / 10 };
  }

  private cost(id: string): number {
    const t = this.timing.get(id);
    const hold = t ? Math.min(6, t.release - t.start) : 1;
    return 0.3 + hold * 0.12;
  }

  private sendStatus(): void {
    const coverage = this.coverage();
    const covKey = JSON.stringify(coverage);
    const changed: Record<string, NoteState> = {};
    let any = false;
    for (const [id, s] of this.state) {
      if (this.needFull || this.lastSent.get(id) !== s) {
        changed[id] = s;
        any = true;
      }
    }
    if (!this.needFull && !any && covKey === this.lastCoverage) return; // 変化がなければ送らない
    const { pending, eta_s } = this.estimate();
    this.out({ type: "status", rev: this.rev, full: this.needFull, notes: changed, coverage, pending, eta_s });
    this.needFull = false;
    this.lastSent = new Map(this.state);
    this.lastCoverage = covKey;
  }

  /** 200 ms ごと: 下書きを作る → 弦を計算する → 区間を本番にする */
  tick(): void {
    if (!this.project) return;
    // 1. 下書き(鍵ごと)
    const needKeys: number[] = [];
    for (const n of this.project.notes) {
      if (this.state.get(n.id) === "waiting" && !this.draftKeys.has(n.key) && !needKeys.includes(n.key)) needKeys.push(n.key);
    }
    for (const k of needKeys.slice(0, DRAFT_KEYS_PER_TICK)) this.draftKeys.add(k);
    for (const n of this.project.notes) {
      if (this.state.get(n.id) === "waiting" && this.draftKeys.has(n.key)) this.state.set(n.id, "draft");
    }
    // 2. 弦の計算(WORKERS 本)。見えている範囲・再生位置より先を先に
    for (const [id, left] of this.work) {
      const rest = left - TICK_S;
      if (rest <= 0) {
        this.work.delete(id);
        this.state.set(id, "strings_done");
        this.doneSigs.add(this.sig.get(id)!);
      } else this.work.set(id, rest);
    }
    const playBeat = this.playing && this.tempo ? this.tempo.secToBeat(this.currentSec()) : null;
    const cands = this.project.notes
      .filter((n) => this.state.get(n.id) === "draft")
      .map((n) => {
        const inView = n.beat + n.len >= this.view[0] && n.beat <= this.view[1];
        const ahead = playBeat === null ? 0 : n.beat + n.len >= playBeat ? 0 : 1;
        return { n, pri: (playBeat !== null ? ahead * 2 : 0) + (inView ? 0 : 1) };
      })
      .sort((a, b) => a.pri - b.pri || a.n.beat - b.n.beat);
    for (const { n } of cands) {
      if (this.work.size >= WORKERS) break;
      const s = this.sig.get(n.id)!;
      if (this.doneSigs.has(s)) {
        this.state.set(n.id, "strings_done");
        continue;
      }
      this.state.set(n.id, "rendering");
      this.work.set(n.id, this.cost(n.id));
    }
    // 3. 音がそろった区間を本番に(1 回に 2 区間)
    let made = 0;
    for (const blk of this.blocks()) {
      if (made >= 2) break;
      if (this.blockFinal.get(blk.index) === blk.sig) continue;
      if (blk.ids.every((id) => this.state.get(id) === "strings_done" || this.state.get(id) === "silent")) {
        this.blockFinal.set(blk.index, blk.sig);
        made++;
      }
    }
    this.sendStatus();
  }

  // ------------------------------------------------------------ 音

  private freq(key: number, cents: number): number | null {
    const f = this.f0.get(key);
    return f === undefined ? null : f * Math.pow(2, cents / 1200);
  }

  private audition(key: number, cents: number, vel: number, lenS: number): void {
    if (!this.synth) return;
    const f = this.freq(key, cents);
    if (f === null) return;
    this.auditions.get(key)?.cancel(); // 同じ鍵の前の試聴は切る
    const now = this.synth.now();
    const v = this.synth.voice(f, vel, now, now + Math.max(0.05, lenS));
    if (v) this.auditions.set(key, v);
  }

  private currentSec(): number {
    const now = this.synth ? this.synth.now() : performance.now() / 1000;
    return this.playStartSec + Math.max(0, now - this.playT0);
  }

  private startPlayback(beat: number): void {
    if (!this.project || !this.tempo) return;
    this.stopPlayback(false);
    this.synth?.ensure();
    const now = this.synth ? this.synth.now() : performance.now() / 1000;
    this.playing = true;
    this.playStartSec = this.tempo.beatToSec(Math.max(0, beat));
    this.playT0 = now + 0.05;
    this.updateEnd();
    this.reschedule();
    this.sendTransport();
    this.transportTimer = setInterval(() => {
      if (this.currentSec() > this.playEndSec) {
        this.stopPlayback(true);
        return;
      }
      this.sendTransport();
    }, 50);
  }

  private updateEnd(): void {
    let end = 0;
    for (const t of this.timing.values()) end = Math.max(end, Math.min(t.release + 1.5, t.start + 10));
    this.playEndSec = Math.max(end, this.playStartSec + 1);
  }

  private sendTransport(): void {
    if (!this.tempo) return;
    const now = this.synth ? this.synth.now() : performance.now() / 1000;
    this.out({
      type: "transport",
      beat: Math.round(this.tempo.secToBeat(this.playing ? this.currentSec() : this.stopSec) * 1e6) / 1e6,
      playing: this.playing,
      engine_time: now,
      latency_s: this.synth ? this.synth.latency() : 0,
    });
  }

  /** これから鳴る音を予約し直す(もう鳴っている音はそのまま) */
  private reschedule(): void {
    if (!this.project || !this.synth || !this.playing) return;
    const now = this.synth.now();
    for (const [id, v] of this.scheduled) {
      if (v.start > now + 0.02) {
        v.cancel();
        this.scheduled.delete(id);
      }
    }
    this.updateEnd();
    // ピッチベンド(§8.10): 拍 → AudioContext の時刻
    const tempo = this.tempo;
    const bend = tempo
      ? cleanBend(this.project.bend ?? []).map(([b, c]) => [this.playT0 + (tempo.beatToSec(b) - this.playStartSec), c] as const)
      : [];
    for (const n of this.project.notes) {
      if (this.scheduled.has(n.id) || this.state.get(n.id) === "silent") continue;
      const t = this.timing.get(n.id);
      const f = this.freq(n.key, n.cents);
      if (!t || f === null) continue;
      if (t.start < this.playStartSec - 1e-9) continue;
      const at = this.playT0 + (t.start - this.playStartSec);
      if (at < now + 0.02) continue;
      const v = this.synth.voice(f, n.vel, at, this.playT0 + (t.release - this.playStartSec), bend);
      if (v) this.scheduled.set(n.id, v);
    }
  }

  private stopPlayback(notify: boolean): void {
    if (this.playing) this.stopSec = this.currentSec();
    this.playing = false;
    if (this.transportTimer) clearInterval(this.transportTimer);
    this.transportTimer = null;
    for (const v of this.scheduled.values()) v.cancel();
    this.scheduled.clear();
    if (notify) this.sendTransport();
  }
}
