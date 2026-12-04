# physpiano を Windows に入れる(ソースからビルドする)。リポジトリの直下の PowerShell で:
#
#   powershell -ExecutionPolicy Bypass -File tools\install_windows.ps1                 # .venv を作って Python のパッケージを入れる
#   powershell -ExecutionPolicy Bypass -File tools\install_windows.ps1 -Python PATH    # パッケージの入った Python をそのまま使う
#   ... -NoCopy                                                                         # VST3 を写さない(管理者の確認を出さない)
#
# すること: ① 道具を確かめる ② Python の環境 ③ エディタ(editor/dist)④ physpiano Link(VST3。WebView2 の SDK も取ってくる)
# ⑤ Link がエンジンを起動する方法(install.json)を書く ⑥ VST3 を C:\Program Files\Common Files\VST3 に写す(管理者の確認が出る)。
# 何度やり直してもよい。手順の説明は INSTALL.md。
param(
    [string]$Python = "",
    [switch]$NoCopy
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Write-Step($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor White }
function Stop-Install($text) { Write-Host $text -ForegroundColor Red; exit 1 }
function Test-PythonVersion($exe) {
    try {
        & $exe -c "import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] <= (3, 13) else 1)" 2>$null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}
function Invoke-Checked($exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { Stop-Install "失敗した: $exe $($arguments -join ' ')" }
}

Write-Step "1/6 道具を確かめる"
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Stop-Install "git がない。入れ方: winget install Git.Git" }
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { Stop-Install "npm がない。入れ方: winget install OpenJS.NodeJS.LTS" }

# Visual Studio(C++ のデスクトップ開発)と、それに入っている CMake
$vswhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
$vs = ""
if (Test-Path $vswhere) {
    $vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
}
if (-not $vs) { Stop-Install "Visual Studio の「C++ によるデスクトップ開発」がない。入れ方: Visual Studio Installer で選ぶ" }
$cmake = (Get-Command cmake -ErrorAction SilentlyContinue).Source
if (-not $cmake) {
    $cmake = Join-Path $vs "Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"
    if (-not (Test-Path $cmake)) { Stop-Install "CMake がない。入れ方: winget install Kitware.CMake" }
}
Write-Host "Visual Studio: $vs"
Write-Host "CMake: $cmake"

if ($Python) {
    if (-not (Test-PythonVersion $Python)) { Stop-Install "$Python は Python 3.11〜3.13 ではない" }
    $basePy = $Python
} else {
    $basePy = ""
    foreach ($v in "3.13", "3.12", "3.11") {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            # その版の Python がないと py は stderr に書く。Windows PowerShell 5.1 では、$ErrorActionPreference = "Stop" のもとで
            # ネイティブのコマンドの stderr を 2>$null に送ると例外になるので、try で受けて次の版へ(以前はここで止まった)
            try {
                $p = & py "-$v" -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $p) { $basePy = "$p".Trim(); break }
            } catch { }
        }
    }
    if (-not $basePy) {
        $p = (Get-Command python -ErrorAction SilentlyContinue).Source
        if ($p -and (Test-PythonVersion $p)) { $basePy = $p }
    }
    if (-not $basePy) { Stop-Install "Python 3.11〜3.13 がない。入れ方: winget install Python.Python.3.12" }
}
Write-Host "Python: $basePy"

Write-Step "2/6 Python の環境"
if ($Python) {
    $enginePy = $Python
} else {
    if (-not (Test-Path ".venv\Scripts\python.exe")) { Invoke-Checked $basePy @("-m", "venv", ".venv") }
    $enginePy = Join-Path $Root ".venv\Scripts\python.exe"
    Invoke-Checked $enginePy @("-m", "pip", "install", "--upgrade", "pip")
    Invoke-Checked $enginePy @("-m", "pip", "install", "-r", "requirements.txt")
}
& $enginePy -c "import numpy, scipy, numba, aiohttp, sounddevice"
if ($LASTEXITCODE -ne 0) { Stop-Install "エンジンに要るパッケージが読み込めない(pip install -r requirements.txt)" }

Write-Step "3/6 エディタ(editor\dist)"
Push-Location editor
try {
    Invoke-Checked "npm" @("ci")
    Invoke-Checked "npm" @("run", "build")
} finally { Pop-Location }

Write-Step "4/6 physpiano Link(VST3)"
# 窓の中にエディタを出す WebView2 の SDK(NuGet の Microsoft 公式パッケージ)を link\third_party に置く
$wv = "1.0.4370.26"
$wvDir = Join-Path $Root "link\third_party\Microsoft.Web.WebView2.$wv"
if (-not (Test-Path (Join-Path $wvDir "build\native\include\WebView2.h"))) {
    New-Item -ItemType Directory -Force $wvDir | Out-Null
    $pkg = Join-Path $env:TEMP "microsoft.web.webview2.$wv.zip"
    Write-Host "WebView2 SDK を取ってくる(nuget.org、約 10 MB)"
    Invoke-WebRequest "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$wv/microsoft.web.webview2.$wv.nupkg" -OutFile $pkg -UseBasicParsing
    Expand-Archive $pkg -DestinationPath $wvDir -Force
    Remove-Item $pkg
}
# JUCE は C:\JUCE にあればそれを、なければ GitHub から取ってくる(初回は数分)
Invoke-Checked $cmake @("-S", "link", "-B", "link\build", "-A", "x64")
Invoke-Checked $cmake @("--build", "link\build", "--config", "Release", "--target", "PhyspianoLink_VST3", "--", "-m", "-v:minimal")
$vst3 = Join-Path $Root "link\build\PhyspianoLink_artefacts\Release\VST3\physpiano Link.vst3"
if (-not (Test-Path $vst3)) { Stop-Install "VST3 ができていない: $vst3" }

Write-Step "5/6 Link がエンジンを起動する方法(install.json)"
# Python は出力がパイプだと ANSI のコードページで書く。英語の Windows(GitHub の windows-latest も)は cp1252 なので、
# 日本語を print すると UnicodeEncodeError で落ちる。エンコーディングは既定のまま、表せない字だけ \uXXXX にして続ける
$oldIoEncoding = $env:PYTHONIOENCODING
$env:PYTHONIOENCODING = ":backslashreplace"
try {
    Invoke-Checked $enginePy @("-m", "engine", "--write-install")
} finally { $env:PYTHONIOENCODING = $oldIoEncoding }

Write-Step "6/6 VST3 を写す"
$dest = Join-Path $env:CommonProgramFiles "VST3"
if ($NoCopy) {
    Write-Host "写さなかった(-NoCopy)。DAW に $vst3 を見せる(VST3 を探す場所に $(Split-Path $vst3) を足すか、管理者で写す)"
} else {
    Write-Host "$dest に写す(管理者の確認が出る。DAW は閉じておく)"
    $cmd = "Copy-Item -Recurse -Force -LiteralPath '$vst3' -Destination '$dest'"
    $p = Start-Process powershell -Verb RunAs -Wait -PassThru -ArgumentList @("-NoProfile", "-Command", $cmd)
    if ($p.ExitCode -ne 0) { Stop-Install "写せなかった(DAW が開いていると上書きできない)" }
}

Write-Host ""
Write-Host "できた。DAW を開いて、インストゥルメントのトラックに「physpiano Link」を挿す。" -ForegroundColor Green
Write-Host "初めての起動は数十秒かかる(numba が計算の部品を作る)。2 回目からは 10 秒ほど。"
Write-Host "うまくいかないときの記録: $env:LOCALAPPDATA\physpiano\link.log と engine.log"
