// 保存・読み込み(ブラウザのファイルの読み書き)。
// File System Access API があれば保存先を選べる(同じファイルに上書きもできる)。なければダウンロード。

import { parseProject, serializeProject } from "../model/project";
import type { EditorStore } from "../store";

type SaveHandle = { name: string; createWritable(): Promise<{ write(t: string): Promise<void>; close(): Promise<void> }> };
type PickerWindow = Window & {
  showSaveFilePicker?: (o: unknown) => Promise<SaveHandle>;
};

let currentHandle: SaveHandle | null = null;

export function forgetSaveHandle(): void {
  currentHandle = null;
}

function download(text: string, name: string): void {
  const blob = new Blob([text], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** 保存する。saveAs なら毎回保存先を聞く */
export async function saveProjectFile(store: EditorStore, saveAs = false): Promise<void> {
  const saving = store.project; // 書き始めたときの版(書き終わるまでに編集されても、ここまでを保存したとする)
  const text = serializeProject(store.projectForSave());
  const w = window as PickerWindow;
  if (w.showSaveFilePicker) {
    try {
      if (!currentHandle || saveAs) {
        currentHandle = await w.showSaveFilePicker({
          suggestedName: store.fileName,
          types: [{ description: "physpiano プロジェクト", accept: { "application/json": [".json"] } }],
        });
      }
      const ws = await currentHandle.createWritable();
      await ws.write(text);
      await ws.close();
      store.fileName = currentHandle.name;
      store.markSaved(saving);
      store.addLog("info", `保存しました: ${currentHandle.name}`);
      store.emit();
      return;
    } catch (e) {
      if ((e as Error).name === "AbortError") return;
      currentHandle = null;
      store.addLog("error", `保存先に書けなかったのでダウンロードにします: ${(e as Error).message}`);
    }
  }
  download(text, store.fileName);
  store.markSaved(saving);
  store.addLog("info", `ダウンロードしました: ${store.fileName}`);
  store.emit();
}

export async function openProjectFile(store: EditorStore, file: File): Promise<void> {
  try {
    const p = parseProject(await file.text());
    currentHandle = null;
    store.replaceProject(p, file.name);
    store.addLog("info", `開きました: ${file.name}(音符 ${p.notes.length} 個)`);
  } catch (e) {
    store.addLog("error", `開けませんでした(${file.name}): ${(e as Error).message}`);
  }
  store.emit();
}
