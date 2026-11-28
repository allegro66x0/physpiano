/// <reference types="vitest" />
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const here = fileURLToPath(new URL(".", import.meta.url));
// ドット文字の書体は試作と同じもの(docs/mockups/fonts/)を読む。開発サーバーにそこを読んでよいと伝える
const fonts = fileURLToPath(new URL("../docs/mockups/fonts", import.meta.url));

// エンジンが静的ファイルを配るので、相対パスで書き出す(どのパスに置いても開ける)
export default defineConfig({
  base: "./",
  plugins: [react()],
  server: { port: 5173, host: "127.0.0.1", fs: { allow: [here, fonts] } },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
