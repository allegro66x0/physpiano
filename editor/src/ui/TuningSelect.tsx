// 音律の選択(譜面のツールバー。docs/app_design.md §8.9)。
// 12・24・19 平均律・純正律・ミーントーン / 自分の .scl。鍵ごとに調律する音律(12 音)は主音も選ぶ。

import { useRef } from "react";
import { withRoot, withTuning } from "../model/project";
import { NOTE_NAMES, TUNING_PRESETS, canPickRoot, identifyTuning, parseScl, presetSetting, settingFromScl } from "../model/tuning";
import type { EditorStore } from "../store";

export function TuningSelect({ store }: { store: EditorStore }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const p = store.project;
  const cur = identifyTuning(p);
  const preset = TUNING_PRESETS.find((x) => x.id === cur.id);
  const pick = (id: string) => {
    if (id === "__file") {
      fileRef.current?.click();
      return;
    }
    if (id === "file") return;
    // 替えて同じ弦に重なった音符は切る(withTuning。音符を動かしたときと同じ規則)
    store.apply(withTuning(store.project, presetSetting(id, cur.root)));
  };
  const hint = preset
    ? preset.hint
    : cur.kind === "grid"
      ? "自分の .scl(12 音でないので、ピアノは 12 平均律のまま高さの格子にする。0 段目 = C4)"
      : "自分の .scl(12 音なので鍵ごとに調律する)";
  return (
    <label title={`音律。${hint}。縦の吸着は Alt で外せる(1 ¢ 刻み)`}>
      Tuning
      <select className="tuning" value={cur.id} onChange={(e) => pick(e.target.value)}>
        {TUNING_PRESETS.map((x) => (
          <option key={x.id} value={x.id} title={x.hint}>
            {x.name}
          </option>
        ))}
        {cur.id === "file" ? <option value="file">{cur.name}</option> : null}
        <option value="__file">Load .scl…</option>
      </select>
      {canPickRoot(p) ? (
        <select value={cur.root} title="主音(音律の 0 段目にする音)。A4 は 440 Hz のまま" onChange={(e) => store.apply(withRoot(store.project, Number(e.target.value)))}>
          {NOTE_NAMES.map((n, i) => (
            <option key={n} value={i}>
              {n}
            </option>
          ))}
        </select>
      ) : null}
      <input
        ref={fileRef}
        type="file"
        accept=".scl"
        hidden
        onChange={async (e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (!f) return;
          const text = await f.text();
          try {
            parseScl(text);
          } catch (err) {
            store.addLog("error", `.scl が読めない(${f.name}): ${(err as Error).message}`);
            store.emit();
            return;
          }
          store.apply(withTuning(store.project, settingFromScl(text, f.name, cur.root)));
        }}
      />
    </label>
  );
}
