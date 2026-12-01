import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { EditorStore, readConnectionFromUrl } from "./store";
import { applyTheme, savedTheme } from "./ui/colors";
import "./styles.css";

applyTheme(savedTheme()); // 前に選んだ配色(紙 / 夜)
// Ctrl + ホイールでページごと拡大しない(ピアノロールの Ctrl + ホイールは Canvas が受ける。弦のピークで Ctrl を押したままホイールしても崩れない)
window.addEventListener("wheel", (e) => e.ctrlKey && e.preventDefault(), { passive: false });

// 接続先・token は URL の ?port=…&token=… から(エンジンが配るときに付ける)。
// ?mock=1 か port がなければモック。port があってもつながらなければモックに切り替える。
const store = new EditorStore(readConnectionFromUrl(window.location.search));
store.start();
// ドット文字を読み込んだら Canvas を描き直す(読み込み前は代わりの書体で描かれる)
void document.fonts.ready.then(() => store.emit());
// 開発中に調べやすいように
(window as unknown as { physpiano: EditorStore }).physpiano = store;

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App store={store} />
  </StrictMode>,
);
