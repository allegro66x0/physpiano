# physpiano Link(Windows は VST3、Mac は VST3 と AU)

DAW のトラックに挿す薄いプラグイン。エンジン(`python -m engine`)が共有バッファに書いた音を、DAW の再生位置に合わせて出す。
プロジェクト(音符・楽器・仕込みなど)は DAW のソングに保存される。取り決めは `docs/app_design.md` §6・§6.1。

JUCE 8 を **AGPLv3** で使う(このリポジトリのソースを公開する)。VST3 SDK は MIT。

## ビルド

ふつうは `tools/install_windows.ps1`・`tools/install_mac.sh`(リポジトリの直下の INSTALL.md)がビルドして入れる。手でするときは下。
JUCE は `-DJUCE_DIR=...` か、Windows は `C:/JUCE`、なければ GitHub から 8.0.14 を取ってくる。

Mac(できたものは `~/Library/Audio/Plug-Ins/VST3`・`Components` に写る):

```sh
cmake -S link -B link/build -DCMAKE_BUILD_TYPE=Release
cmake --build link/build --target PhyspianoLink_All -j 8
```

Windows: Visual Studio 2026(C++ のデスクトップ開発)が要る。CMake は Visual Studio に入っているもの。
WebView2 の SDK を `link/third_party/` に置く(install_windows.ps1 が取ってくる)。

```powershell
$cmake = "C:\Program Files\Microsoft Visual Studio\18\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"
& $cmake -S link -B link/build -G "Visual Studio 18 2026" -A x64
& $cmake --build link/build --config Release --target PhyspianoLink_VST3 -- -m
```

できるもの: `link/build/PhyspianoLink_artefacts/Release/VST3/physpiano Link.vst3`

Mac の共有フォルダは `~/Library/Application Support/physpiano`(Windows の `%LOCALAPPDATA%\physpiano` にあたる)。
環境変数 `PHYSPIANO_HOME` があれば、エンジンも Link もそこを使う(試すとき用)。

## DAW で使う(開発中)

1. 最初の 1 回だけ、エンジンを手で起動する: `python -m engine --headless`(リポジトリで。numpy などが入った python で)。
   これで `%LOCALAPPDATA%\physpiano\install.json`(Link がエンジンを起動する方法)ができる。
   次からは DAW だけでよい: Link がエンジンを見つけられないと自分で起動し(窓に「starting the engine (N s)」)、
   DAW を閉じて Link も画面もいなくなると、エンジンは 90 秒後に自分で終わる。「START ENGINE」でも起動できる。
2. DAW に Link を見せる: `C:\Program Files\Common Files\VST3` に `physpiano Link.vst3` を写す(管理者の権限が要る)か、
   DAW の VST3 を探す場所に `link/build/PhyspianoLink_artefacts/Release/VST3` を足す
   (Fender Studio Pro: オプション → 場所 → VST プラグイン)。
3. インストゥルメントのトラックに「physpiano Link」を挿す。窓の「OPEN EDITOR」でエディタを開いて音符を書く。
   DAW を再生すると、その位置の音が出る。

- テンポは DAW とプロジェクトで合わせる(違うと窓に赤で出る)。拍 0 = DAW の 1 小節目。
- サンプルレートが DAW とエンジンで違う間は無音(エンジンが DAW のサンプルレートで計算し直す)。
- バウンス(書き出し)は、本番の音ができるまで待つ(1 回につき最長 30 秒。過ぎたら窓に出て、そのバウンスの残りは待たない)。
  エンジンが起動中(バッファがない)・計算し直し中(サンプルレートが違う)のときも待つ。
- 第 1 段階では、エンジン 1 つにつき Link 1 つ(2 つ目は「used by another Link」)。
- うまくいかないときは `%LOCALAPPDATA%\physpiano\link.log`(探した場所・attach の結果・起動した命令と Windows のエラー番号)と
  `engine.log`(Link が起動したエンジンの出力)を見る。
- Claude のデスクトップアプリから起動したエンジンは、`%LOCALAPPDATA%` が Claude 専用の場所に振り替えられるので DAW から見えない。
  DAW で試すときは、ふつうの PowerShell か Link から起動する。

## 中身

| ファイル | 中身 |
|---|---|
| `Source/SharedBuffer.*` | 共有バッファ(メモリマップ)を読む・Link の状態を書く。seqlock で読み途中を捨てる |
| `Source/EngineClient.*` | エンジンとの HTTP(0.5 秒ごと。attach・status・project)とバッファの入れ替え。エンジンの起動 |
| `Source/PluginProcessor.*` | DAW の再生位置 → バッファの音。ソングへの保存・読み込み |
| `Source/PluginEditor.*` | 小さい窓(状態と「OPEN EDITOR」「START ENGINE」) |
