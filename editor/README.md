# physpiano エディタ(画面・試作)

`docs/app_design.md` §7 の範囲の画面。TypeScript + Vite + React(ピアノロールだけ Canvas)。
取り決めは `docs/app_design.md` の §2・§4 と `docs/schema/` が正。

## 動かし方

Node 22 以上(この PC は Node 24 / npm 11)。

```sh
cd editor
npm install
npm run dev      # http://127.0.0.1:5173/ を開く(エンジンなし → モックで動く)
npm test         # Vitest(docs/schema/examples の値でテスト)
npm run build    # 型の検査 + dist/ に書き出し(エンジンが配る静的ファイル)
```

### 接続先

- URL の `?port=…&token=…` で本物のエンジンにつなぐ(`ws://127.0.0.1:<port>/ws?token=<token>`)。
  エンジンが画面を配るときに付ける想定。
- `?mock=1`、または `port` がないときは**モック**(偽のエンジン、ブラウザの中だけで動く)。
- `port` があっても最初の接続が開かなければモックに切り替える(画面の右上に「モック」と出る)。
- 一度つながったあとで切れたら、1 秒おきにつなぎ直す(`hello` と `project.set` を送り直す)。

開発中は `window.physpiano`(状態)と `window.physpianoRoll`(ピアノロール)をコンソールから見られる。

## 操作

| 操作 | 動き |
|---|---|
| 何もないところをクリック / 右へドラッグ | 音符を置く(ドラッグで長さ)。置くと試聴 |
| 音符をドラッグ | 移動(左右 = 時刻、上下 = 鍵)。右の端をドラッグで長さ |
| Shift / Ctrl + クリック、何もないところから Shift / Ctrl + ドラッグ | 選択に足す・外す / 範囲選択 |
| 右クリック、Delete | 消す(選択中の音符なら選択ごと) |
| 強さのスライダー、Alt + ホイール | 選んだ音符の強さ(選んでいなければ次に置く音の強さ) |
| ホイール / Shift + ホイール / Ctrl + ホイール | 上下 / 左右 / 横の拡大縮小 |
| 上の目盛りをクリック | 再生位置(再生中ならそこから鳴らし直す) |
| ペダルのレーン | クリックで次の点まで、ドラッグで範囲を、その高さの値に(0.05 刻み)。右ドラッグで 0 |
| 鍵盤をクリック | その鍵を試聴 |
| Space / Home | 再生・停止 / 頭へ |
| Ctrl+Z / Ctrl+Y(Ctrl+Shift+Z) | 元に戻す / やり直す |
| Ctrl+A / Esc | 全部選ぶ / 選択を外す |
| Ctrl+S / Ctrl+Shift+S / Ctrl+O | 保存 / 別名で保存 / 開く |

- 吸着は 1/4・1/8・1/16・なし。小節の頭から数える(拍子に合わせる)。
- 同じ鍵の音符は重ねない(§2.3): あとの音の `beat` で前の音の `len` を切る。
- 音符の描き方(塗り・枠・点線)= `status` の状態、目盛りの下の帯 = `coverage`(画面の下に凡例)。
- 見た目はドット文字 + モノクロ + 赤(`docs/app_design.md` §8.7 と同じ)。右上の 白 / 黒 で配色を切り替える(覚えておく)。
  書体は `docs/mockups/fonts/` の woff2(OFL)を読む(`vite.config.ts` の `server.fs.allow`)。
- テンポと拍子は最初の点だけ編集する(ほかの点は残す)。音律・仕込み・整音・楽器の画面はまだない(データは保存で消さない)。

## 中身

```
src/model/    プロジェクトの型(§2)、拍 ↔ 秒、拍子、ペダル、重なりの規則、読み書き、undo / redo
src/engine/   メッセージの型(§4)、接続(client.ts)、WebSocket、モック(mock.ts)と代わりの音(synth.ts)
src/ui/       ピアノロール(Canvas)、ファイルの読み書き
src/store.ts  画面の状態(プロジェクト・選択・エンジンからの状態)
src/App.tsx   ツールバー・状態の表示
```

### モックの振る舞い

- `hello` → `hello.ok` と `tuning.keys`(12 平均律、鍵 21〜108。音律の項目は見ない)。
- `project.set` → 音符を `waiting → draft → rendering → strings_done` と 200 ms ごとに進め、変化があったときだけ
  `status` を送る(版が変わった最初は `full: true`)。(鍵, 強さ, セント, 長さ)が同じ音は計算し直さない(キャッシュのまね)。
  見えている範囲(`view`)と再生位置より先の音を先に計算する。`coverage` は 2 秒の区間ごと(`draft` / `stale` / `final` / `empty`)。
- `audition`・再生は WebAudio の減衰するサイン波(倍音少し)で鳴らす。サスティンが 0.5 以上ならダンパーを上げたままにする。
  再生中は `transport` を 20 Hz で送り、曲の終わりで止まる。
- `export` は「エンジンが必要」の `export.error` を返す。
