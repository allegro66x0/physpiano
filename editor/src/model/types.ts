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

export interface PitchGrid extends Extra {
  scl: string;
  /** 元のファイル名(表示用) */
  file?: string | null;
}

export interface Room extends Extra {
  wet: number;
  room_size: number;
  lid: number;
  width: number;
  brightness: number;
}

/** 弦の音色のつまみ(§8.7「データ」)。どれも省くとエンジンの既定 */
export interface Tone extends Extra {
  hammer_mass?: number;
  damper_t60?: number;
  sustain?: number;
  prompt?: number;
  strike?: number;
  inharm?: number;
  long?: number;
  mid_felt?: number;
  /** 弦の非線形(physical3 など)。省くとエンジンの既定(strings.NONLINEAR) */
  nonlinear?: string;
  /** 音色の版 1〜7。省くとエンジンの既定(params.TONE_VERSION)。共鳴弦・ストレッチ調律にもかかる */
  version?: number;
  /** 響板の版(v10 など)。省くとエンジンの既定(body.BOARD)。響板・部屋の段だけにかかる */
  board?: string;
}

export interface Instrument extends Extra {
  voicing: [number, number][];
  warmth_db: number;
  resonance: number;
  room: Room;
  gain_db: number;
  /** ストレッチ調律の強さ 0〜2(省くと 1) */
  stretch?: number;
  /** 調律の狂い 0〜4(省くと 1) */
  mistune?: number;
  /** 調律の狂いの乱数の種(ピアノの個体。省くと 0) */
  mistune_seed?: number;
  tone?: Tone;
}

export interface Preparations extends Extra {
  toml: string;
  /** 画面が付ける: 選んだ仕込み表の名前(preps/ の例のファイル名か、読んだファイルの名前)。エンジンは読まない */
  file?: string;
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

/** [拍, セント −1200〜+1200] */
export type BendPoint = [number, number];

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
  /**
   * 譜面の高さの格子(置ける高さ)。省くか null なら「鍵の高さ」(tuning の各鍵)。
   * 1 オクターブが 12 音でない音律(24・19 平均律など)はピアノを 12 平均律のまま(tuning: null)にして、ここに .scl を入れる。
   * 0 段目 = C4(鍵 60、261.6256 Hz)。音符は近い鍵 + cents で鳴らす(§8.9)。エンジンは読まない
   */
  pitch_grid?: PitchGrid | null;
  /**
   * ピッチベンド [拍, セント] の並び(省略可)。点と点の間は直線、最初の点より前は最初の値、最後の点より後は最後の値。
   * 全部の音にかかる。弦の音高だけを動かす(§8.10)
   */
  bend?: BendPoint[];
  instrument: Instrument;
  preparations: Preparations | null;
  notes: Note[];
  pedals: Pedals;
}

export const KEY_MIN = 21;
export const KEY_MAX = 108;
export const VEL_MIN = 1;
export const VEL_MAX = 127;
