# physpiano を入れる

物理モデルのピアノ。DAW のトラックに **physpiano Link** を挿すと、その窓の中で音符を書け、DAW の再生に合わせて鳴る。

中身は 3 つ:

| もの | 何をするか |
|---|---|
| エンジン(Python) | ピアノの音を計算する。Link が勝手に起動し、DAW を閉じると 90 秒後に勝手に終わる |
| エディタ | 音符・楽器・プリペアドを編集する画面。Link の窓の中に出る |
| physpiano Link | DAW に挿すプラグイン(Mac は VST3 と AU、Windows は VST3) |

ソースからビルドして入れる。スクリプトが全部やるので、要る道具を入れてから 1 行流すだけ。

## Mac

> Mac でのビルドはまだ誰も試していない。止まったら、出たエラーをそのまま送ってほしい。

### 要るもの

1. Xcode の Command Line Tools: `xcode-select --install`
2. [Homebrew](https://brew.sh) で CMake・Node.js・Python:

   ```sh
   brew install cmake node python@3.12
   ```

   Python は 3.11〜3.13 のどれか(3.10 は仕込み表の読み込みに使う tomllib がない。3.14 は numba がまだ対応していないことがある)。

### 入れる

```sh
git clone https://github.com/allegro66x0/physpiano.git
cd physpiano
bash tools/install_mac.sh
```

初回は 10 分くらい(JUCE を GitHub から取ってきてビルドし、Python のパッケージを入れる)。やること:

1. 道具を確かめる
2. `.venv` を作って Python のパッケージを入れる(`requirements.txt`)
3. エディタを作る(`editor/dist`)
4. Link をビルドして `~/Library/Audio/Plug-Ins/VST3` と `~/Library/Audio/Plug-Ins/Components` に入れる
5. Link がエンジンを起動する方法を `~/Library/Application Support/physpiano/install.json` に書く

### 使う

1. DAW を開き直す(新しいプラグインを探させる)。Logic は AU、Studio One・Ableton Live・Cubase などは VST3 で見える。
   Logic で出てこないときは「設定 → Plug-in Manager」で physpiano Link を「リセットして再スキャン」。
2. インストゥルメントのトラックに「physpiano Link」を挿して、窓を開く。
3. 窓の上に「starting the engine」と出て、つながるとエディタが出る。**初めての起動は数十秒かかる**(numba が計算の部品を作る)。
   2 回目からは 10 秒ほど。
4. エディタで音符を書き、DAW で再生する。プロジェクト(音符・楽器・プリペアド)は DAW のソングに保存される。

## Windows

### 要るもの

- Visual Studio 2022 か 2026 の「C++ によるデスクトップ開発」(CMake も入る)
- Git・Node.js・Python 3.11〜3.13:

  ```powershell
  winget install Git.Git OpenJS.NodeJS.LTS Python.Python.3.12
  ```

### 入れる

```powershell
git clone https://github.com/allegro66x0/physpiano.git
cd physpiano
powershell -ExecutionPolicy Bypass -File tools\install_windows.ps1
```

Mac と同じことをして、最後に VST3 を `C:\Program Files\Common Files\VST3` に写す(管理者の確認が出る。DAW は閉じておく)。
パッケージの入った Python がもうあれば `-Python <python.exe のパス>` で .venv を作らずにそれを使う。

## 気をつけること

- **テンポは DAW とエディタで合わせる。** 違うと Link の窓の上に赤で出る。拍 0 = DAW の 1 小節目。
- DAW のサンプルレートを変えると、エンジンが計算し直すまで少し無音になる。
- バウンス(書き出し)は、本番の音ができるまで待つ(1 回につき最長 30 秒。一度タイムアウトしたら、そのバウンスの残りは待たずに
  下書きか無音で書き出す)。エンジンが起動中・計算し直し中のときも待つ。
- Link を挿せるのは今のところ 1 つのソングにつき 1 トラック(2 つ目は「used by another Link」)。
- 窓の中のエディタで Space を押すと、エディタだけのプレビュー再生(DAW は動かない)。DAW ごと鳴らすときは DAW 側で再生する。
- 窓の上の「BROWSER」で、エディタをふつうのブラウザでも開ける。

## うまくいかないとき

記録は次のフォルダにある。困ったらこの 2 つを送ってほしい。

- Mac: `~/Library/Application Support/physpiano/`
- Windows: `%LOCALAPPDATA%\physpiano\`

| ファイル | 中身 |
|---|---|
| `link.log` | Link が探した場所・エンジンとのやりとり・エンジンを起動した命令 |
| `engine.log` | Link が起動したエンジンの出力(エラーもここ) |

- 「cannot read …install.json」: インストールのスクリプトの 5 番目が済んでいない。もう一度スクリプトを流す。
- 「the engine stopped」: エンジンが落ちた。窓に出た最後の行と `engine.log` を見る。
- エンジンを手で起動して様子を見る: リポジトリで `.venv/bin/python -m engine`(Windows は `.venv\Scripts\python -m engine`)。

## 消す

- Link: Mac は `~/Library/Audio/Plug-Ins/VST3/physpiano Link.vst3` と `~/Library/Audio/Plug-Ins/Components/physpiano Link.component`、
  Windows は `C:\Program Files\Common Files\VST3\physpiano Link.vst3`
- 記録と設定: 上の「うまくいかないとき」のフォルダ
- 残り: リポジトリのフォルダごと
