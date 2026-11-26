// プロジェクトのデータ(physpiano/1)の型。docs/app_design.md §2 と docs/schema/project.schema.json が正。
// どの型にも「知らない項目」を入れられるようにしてある(§2.5: 画面は知らない項目を消さずに保存する)。
// 編集はいつも `{ ...old, 変える項目 }` の形で作り直すので、知らない項目はそのまま残る。

export type Extra = { [key: string]: unknown };

export const FORMAT = "physpiano/1";

export interface TempoPoint extends Extra {
  /** 拍(4 分音符、0 始まり) */
  beat: number;
  /** 4 分音符 / 分 */
  bpm: number;
}

export interface MeterPoint extends Extra {
  /** 小節(1 始まり) */
  bar: number;
  num: number;
  den: number;
}

export interface Tuning extends Extra {
  scl: string;
  kbm: string | null;
}

export interface Room extends Extra {
  wet: number;
  room_size: number;
  lid: number;
  width: number;
  brightness: number;
}

export interface Instrument extends Extra {
  voicing: [number, number][];
  warmth_db: number;
  resonance: number;
  room: Room;
  gain_db: number;
}

export interface Preparations extends Extra {
  toml: string;
}

export interface Note extends Extra {
  /** 画面が付ける。プロジェクトの中で一意。編集しても変えない */
  id: string;
  /** 拍 ≥ 0 */
  beat: number;
  /** 拍 > 0 */
  len: number;
  /** 21〜108 */
  key: number;
  /** −100〜+100 */
  cents: number;
  /** 1〜127 */
  vel: number;
}

/** [拍, 値 0〜1] */
export type PedalPoint = [number, number];

export interface Pedals extends Extra {
  sustain: PedalPoint[];
  soft: PedalPoint[];
  sostenuto: PedalPoint[];
}

export type PedalName = "sustain" | "soft" | "sostenuto";

export interface Project extends Extra {
  format: typeof FORMAT;
  id: string;
  engine_version?: string | null;
  tempo: TempoPoint[];
  meter: MeterPoint[];
  tuning: Tuning | null;
  instrument: Instrument;
  preparations: Preparations | null;
  notes: Note[];
  pedals: Pedals;
}

export const KEY_MIN = 21;
export const KEY_MAX = 108;
export const VEL_MIN = 1;
export const VEL_MAX = 127;
