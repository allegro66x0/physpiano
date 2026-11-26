// テストだけで使う: docs/schema/ の正のファイルを読む
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const SCHEMA_DIR = new URL("../../docs/schema/", import.meta.url);

export function readSchemaFile(rel: string): string {
  return readFileSync(fileURLToPath(new URL(rel, SCHEMA_DIR)), "utf-8");
}

export function readExample<T = unknown>(name: string): T {
  return JSON.parse(readSchemaFile(`examples/${name}`)) as T;
}
