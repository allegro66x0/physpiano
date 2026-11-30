# physpiano

物理モデリングのピアノ音源。弦・ハンマー・響板を差分法で解いて鳴らす。
微分音の音律やプリペアドピアノのように、実物のピアノではやりにくい音を作るための実験的な音源。

*A physically modeled piano (FDTD strings, felt hammers, soundboard) with a piano-roll editor and a DAW plugin.
Microtonal tunings and prepared-piano objects are first-class. Documentation is in Japanese.*

![エディタ](docs/images/editor.png)

## できること

- **物理モデルの音**: 硬い弦の波動方程式 + 非線形フェルトのハンマー、1〜3 本の複弦と駒、共鳴弦(ペダル)、
  モード合成の響板・筐体・蓋・部屋。サスティン・ソフト・ソステヌートの 3 本のペダル
- **音律**: 12・19・24 平均律、純正律、ミーントーン、Scala(.scl / .kbm)。ストレッチ調律。
  鍵盤はふつうのピアノのまま、鍵と鍵のあいだの高さにも音符を置ける
- **プリペアドピアノ**: ゴム・ボルト・ネジ・硬貨などを、鍵ごと・弦ごとに好きな位置に挟む。有名曲風・音のサンプルのプリセットつき
- **エディタ**: ピアノロール、テンポ・拍子のトラック(変拍子)、ベロシティ・ペダル・ピッチベンドのレーン、
  クオンタイズ、楽器(整音・響板・部屋)とプリペアドの画面
- **DAW で使う**: プラグイン **physpiano Link**(Mac は VST3・AU、Windows は VST3)を挿すと、その窓でエディタが開き、
  DAW の再生・バウンスに合わせて鳴る。プロジェクトは DAW のソングに保存される

## 入れる

[INSTALL.md](INSTALL.md) を見る。ソースからビルドして入れる(スクリプトが全部やる)。

```sh
git clone https://github.com/allegro66x0/physpiano.git
cd physpiano
bash tools/install_mac.sh                                    # Mac
powershell -ExecutionPolicy Bypass -File tools\install_windows.ps1   # Windows
```

## しくみ

```
 DAW ── physpiano Link(プラグイン)── 共有バッファ(メモリマップ)──┐
            │  窓の中にエディタを表示                              │
            ▼                                                       │
       エディタ(React)── WebSocket ──▶ エンジン(Python + numba)─┘
                                          弦・ハンマー・響板を計算して書く
```

- **エンジン**(`engine/`、Python): 音符が変わるたびに、変わったところから後ろを計算し直す。音ごとの弦はキャッシュする。
  本番の音ができるまでは下書きの音で鳴らす。Link が起動し、誰もいなくなると自分で終わる
- **エディタ**(`editor/`、React + TypeScript): エンジンが配る画面。ブラウザでも、Link の窓の中でも開ける
- **physpiano Link**(`link/`、C++ / JUCE): DAW の再生位置で共有バッファの音を読んで出す。リアルタイムの計算はしない

取り決めと設計は [docs/app_design.md](docs/app_design.md)、プロジェクトの形式は [docs/schema/](docs/schema/)。

## リポジトリの中身

| 場所 | 中身 |
|---|---|
| `piano.py`・`strings.py`・`body.py`・`sympathetic.py`・`perform.py` ほか | 音の計算(弦・響板・共鳴弦・演奏) |
| `tuning.py`・`scales/` | 音律(Scala)とストレッチ調律 |
| `prep_table.py`・`preps/` | プリペアドの仕込み表(TOML)とプリセット |
| `engine/` | エディタと Link につなぐエンジン(HTTP + WebSocket) |
| `editor/` | エディタ |
| `link/` | DAW のプラグイン physpiano Link |
| `tools/` | インストールのスクリプト、偽の Link(試験用) |
| `docs/` | 設計・開発メモ・画面の試作 |
| `tests_*.py` | 確認(`python tests_engine.py` など) |

研究用のスクリプトの使い方・音色のつまみ・エンジンの中身は [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。

## 状態

実験中。Windows + Fender Studio Pro で使っている。Mac のビルドは CI で通しているが、DAW の中ではまだ試していない。
リアルタイムに弾いて鳴らすことはまだできない(書いた音符を先に計算して流す)。

## ライセンス

[GNU AGPL v3](LICENSE)(またはそれ以降)。

| 使っているもの | ライセンス |
|---|---|
| [JUCE](https://juce.com)(Link) | AGPLv3 |
| VST3 SDK(JUCE に入っている) | MIT |
| WebView2 SDK(Windows の Link。リポジトリには入れず、ビルドのときに取ってくる) | Microsoft の BSD 風のライセンス |
| フォント [DotGothic16](https://fonts.google.com/specimen/DotGothic16)・[Doto](https://fonts.google.com/specimen/Doto) | SIL Open Font License 1.1(`docs/mockups/fonts/`) |
| Python・npm のパッケージ | それぞれのライセンス(`requirements.txt`・`editor/package.json`) |
