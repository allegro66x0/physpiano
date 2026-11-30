// 仕込み表(preps/*.toml)を画面で読むための、TOML の小さな読み手。
// 使っている範囲だけ: コメント、key = value(点でつないだ key も)、[表] / [[表の配列]]、
// 値は文字列("…" と '…')・数・真偽・配列(複数行・末尾のカンマ可)・インラインの表。
// 日付・複数行の文字列("""…""")は使っていないので読まない(エラーにする)。

export class TomlError extends Error {}

type Val = string | number | boolean | Val[] | { [k: string]: Val };
export type TomlTable = { [k: string]: Val };

class Reader {
  i = 0;
  constructor(readonly s: string) {}

  line(): number {
    return this.s.slice(0, this.i).split("\n").length;
  }
  fail(msg: string): never {
    throw new TomlError(`${this.line()} 行目: ${msg}`);
  }
  peek(): string {
    return this.s[this.i] ?? "";
  }
  /** 空白とコメントを飛ばす(newline = true なら改行も) */
  ws(newline: boolean): void {
    for (;;) {
      const c = this.peek();
      if (c === " " || c === "\t" || c === "\r" || (newline && c === "\n")) this.i++;
      else if (c === "#") while (this.i < this.s.length && this.peek() !== "\n") this.i++;
      else return;
    }
  }
  key(): string[] {
    const parts: string[] = [];
    for (;;) {
      this.ws(false);
      const c = this.peek();
      if (c === '"' || c === "'") parts.push(this.str());
      else {
        const m = /^[A-Za-z0-9_-]+/.exec(this.s.slice(this.i));
        if (!m) this.fail("キーが読めない");
        parts.push(m[0]);
        this.i += m[0].length;
      }
      this.ws(false);
      if (this.peek() !== ".") return parts;
      this.i++;
    }
  }
  str(): string {
    const q = this.peek();
    if (this.s.startsWith(q.repeat(3), this.i)) this.fail("複数行の文字列は読めない");
    this.i++;
    let out = "";
    for (;;) {
      const c = this.s[this.i++];
      if (c === undefined || c === "\n") this.fail("文字列が閉じていない");
      if (c === q) return out;
      if (q === '"' && c === "\\") {
        const e = this.s[this.i++];
        const map: Record<string, string> = { n: "\n", t: "\t", r: "\r", '"': '"', "\\": "\\", b: "\b", f: "\f" };
        if (e in map) out += map[e];
        else if (e === "u" || e === "U") {
          const n = e === "u" ? 4 : 8;
          out += String.fromCodePoint(parseInt(this.s.slice(this.i, this.i + n), 16));
          this.i += n;
        } else this.fail(`知らないエスケープ \\${e}`);
      } else out += c;
    }
  }
  value(): Val {
    this.ws(false);
    const c = this.peek();
    if (c === '"' || c === "'") return this.str();
    if (c === "[") {
      this.i++;
      const arr: Val[] = [];
      for (;;) {
        this.ws(true);
        if (this.peek() === "]") {
          this.i++;
          return arr;
        }
        arr.push(this.value());
        this.ws(true);
        if (this.peek() === ",") this.i++;
        else if (this.peek() !== "]") this.fail("配列の , か ] がない");
      }
    }
    if (c === "{") {
      this.i++;
      const t: TomlTable = {};
      this.ws(false);
      if (this.peek() === "}") {
        this.i++;
        return t;
      }
      for (;;) {
        const k = this.key();
        if (this.peek() !== "=") this.fail("= がない");
        this.i++;
        setPath(t, k, this.value(), this);
        this.ws(false);
        if (this.peek() === ",") {
          this.i++;
          continue;
        }
        if (this.peek() === "}") {
          this.i++;
          return t;
        }
        this.fail("インラインの表の , か } がない");
      }
    }
    const m = /^(true|false|[+-]?(?:inf|nan)|[+-]?[0-9][0-9_]*(?:\.[0-9_]+)?(?:[eE][+-]?[0-9_]+)?)/.exec(this.s.slice(this.i));
    if (!m) this.fail("値が読めない");
    this.i += m[0].length;
    const t = m[0];
    if (t === "true") return true;
    if (t === "false") return false;
    if (/inf$/.test(t)) return t.startsWith("-") ? -Infinity : Infinity;
    if (/nan$/.test(t)) return NaN;
    return Number(t.replace(/_/g, ""));
  }
}

function isTable(v: unknown): v is TomlTable {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function setPath(t: TomlTable, path: string[], v: Val, r: Reader): void {
  let cur = t;
  for (const k of path.slice(0, -1)) {
    if (!(k in cur)) cur[k] = {};
    const nx = cur[k];
    if (!isTable(nx)) r.fail(`${k} は表ではない`);
    cur = nx;
  }
  const last = path[path.length - 1];
  if (last in cur) r.fail(`${path.join(".")} が 2 回ある`);
  cur[last] = v;
}

/** TOML の文字列 → 表。読めなければ TomlError */
export function parseToml(src: string): TomlTable {
  const r = new Reader(src.replace(/\r\n?/g, "\n"));
  const root: TomlTable = {};
  let cur = root;
  for (;;) {
    r.ws(true);
    if (r.i >= r.s.length) return root;
    if (r.peek() === "[") {
      const arr = r.s.startsWith("[[", r.i);
      r.i += arr ? 2 : 1;
      const path = r.key();
      if (!r.s.startsWith(arr ? "]]" : "]", r.i)) r.fail("表の見出しが閉じていない");
      r.i += arr ? 2 : 1;
      let parent = root;
      for (const k of path.slice(0, -1)) {
        if (!(k in parent)) parent[k] = {};
        const nx = parent[k];
        parent = (Array.isArray(nx) ? nx[nx.length - 1] : nx) as TomlTable;
        if (!isTable(parent)) r.fail(`${k} は表ではない`);
      }
      const last = path[path.length - 1];
      if (arr) {
        if (!(last in parent)) parent[last] = [];
        const a = parent[last];
        if (!Array.isArray(a)) return r.fail(`${last} は表の配列ではない`);
        const t: TomlTable = {};
        a.push(t);
        cur = t;
      } else {
        if (!(last in parent)) parent[last] = {};
        const t = parent[last];
        if (!isTable(t)) return r.fail(`${last} は表ではない`);
        cur = t;
      }
      continue;
    }
    const k = r.key();
    if (r.peek() !== "=") r.fail("= がない");
    r.i++;
    setPath(cur, k, r.value(), r);
    r.ws(false);
    if (r.i < r.s.length && r.peek() !== "\n") r.fail("行の終わりに余分なものがある");
  }
}

/** 文字列を TOML の文字列に */
export function tomlString(s: string): string {
  return `"${s.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n")}"`;
}

/** 数を TOML に(小さい・大きい値は 3e-05 の形) */
export function tomlNumber(v: number): string {
  if (!Number.isFinite(v)) return v > 0 ? "inf" : v < 0 ? "-inf" : "nan";
  const a = Math.abs(v);
  if (a !== 0 && (a < 1e-3 || a >= 1e6)) return v.toExponential().replace(/\.?0+e/, "e");
  const s = String(Math.round(v * 1e9) / 1e9);
  return s;
}
