// undo / redo。値は丸ごと(不変のオブジェクト)を積む。
// ドラッグなどの一続きの操作は begin() 〜 end() の間に何度 set() しても 1 段になる。

export class History<T> {
  private past: T[] = [];
  private future: T[] = [];
  private base: T | null = null;
  present: T;

  constructor(initial: T, readonly limit = 500) {
    this.present = initial;
  }

  get inGesture(): boolean {
    return this.base !== null;
  }

  /** 変更を積む(操作の途中なら、いまの値を置き換えるだけ) */
  set(next: T): void {
    if (next === this.present) return;
    if (this.base !== null) {
      this.present = next;
      return;
    }
    this.past.push(this.present);
    if (this.past.length > this.limit) this.past.shift();
    this.future = [];
    this.present = next;
  }

  begin(): void {
    if (this.base === null) this.base = this.present;
  }

  /** 操作を終える。始めと値が変わっていれば 1 段積む */
  end(): void {
    const base = this.base;
    this.base = null;
    if (base === null || base === this.present) return;
    this.past.push(base);
    if (this.past.length > this.limit) this.past.shift();
    this.future = [];
  }

  /**
   * 操作の途中に、操作とは別の 1 回きりの変更を入れる(ドラッグの途中に数値欄を確定したときなど)。
   * 操作の前に入れたものとして 1 段積み(操作の始めの値に f を当てる)、今の値にも f を当てる。操作の途中でなければ set と同じ
   */
  setOutside(f: (v: T) => T): void {
    if (this.base === null) {
      this.set(f(this.present));
      return;
    }
    const b = f(this.base);
    if (b !== this.base) {
      this.past.push(this.base);
      if (this.past.length > this.limit) this.past.shift();
      this.future = [];
      this.base = b;
    }
    this.present = f(this.present);
  }

  /** 操作を取り消して始めの値に戻す */
  cancel(): void {
    if (this.base !== null) this.present = this.base;
    this.base = null;
  }

  get canUndo(): boolean {
    return this.past.length > 0 || (this.base !== null && this.base !== this.present);
  }

  get canRedo(): boolean {
    return this.future.length > 0;
  }

  undo(): boolean {
    this.end();
    const prev = this.past.pop();
    if (prev === undefined) return false;
    this.future.push(this.present);
    this.present = prev;
    return true;
  }

  redo(): boolean {
    this.end();
    const next = this.future.pop();
    if (next === undefined) return false;
    this.past.push(this.present);
    this.present = next;
    return true;
  }

  /** 履歴を消して置き換える(ファイルを開いた・エンジンから project.load が来た) */
  reset(value: T): void {
    this.past = [];
    this.future = [];
    this.base = null;
    this.present = value;
  }
}
