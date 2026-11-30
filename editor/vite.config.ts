/// <reference types="vitest" />
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const here = fileURLToPath(new URL(".", import.meta.url));
// ドット文字の書体は試作と同じもの(docs/mockups/fonts/)を読む。開発サーバーにそこを読んでよいと伝える
const fonts = fileURLToPath(new URL("../docs/mockups/fonts", import.meta.url));
// 音律の一覧は、リポジトリの scales/ の .scl をそのまま読み込む(src/model/tuning.ts)
const scales = fileURLToPath(new URL("../scales", import.meta.url));
// 仕込み表の例(preps/*.toml)と物体の一覧(preps/objects.json)も読む(src/model/prepDoc.ts・ui/prep/)
const preps = fileURLToPath(new URL("../preps", import.meta.url));

// エンジンが静的ファイルを配るので、相対パスで書き出す(どのパスに置いても開ける)
export default defineConfig({
  base: "./",
  plugins: [react()],
  server: { port: 5173, host: "127.0.0.1", fs: { allow: [here, fonts, scales, preps] } },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
