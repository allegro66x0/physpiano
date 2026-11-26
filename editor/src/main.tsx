import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { EditorStore, readConnectionFromUrl } from "./store";
import "./styles.css";

// 接続先・token は URL の ?port=…&token=… から(エンジンが配るときに付ける)。
// ?mock=1 か port がなければモック。port があってもつながらなければモックに切り替える。
const store = new EditorStore(readConnectionFromUrl(window.location.search));
store.start();
// 開発中に調べやすいように
(window as unknown as { physpiano: EditorStore }).physpiano = store;

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App store={store} />
  </StrictMode>,
);
