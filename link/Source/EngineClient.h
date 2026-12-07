// エンジンとの HTTP(docs/app_design.md §6.1)。リアルタイムでないスレッドで 0.5 秒ごとに:
//   engine.json を読む → attach → status を読む → バッファが変われば開き直す → rev が変われば project を取り直す。
// オーディオのスレッドは getBuffer() で今のバッファを使う(2 つの枠を入れ替える。閉じるのは使われなくなってから)。

#pragma once

#include "SharedBuffer.h"

#include <juce_core/juce_core.h>

#include <atomic>
#include <memory>

namespace physpiano
{

/** 最後の TAKE(DAW のトラックへ書き出した wav。docs/app_design.md §6.2)。/link/status の take */
struct TakeInfo
{
    juce::String state { "idle" }; // idle・rendering・done・error
    double fraction = 0.0;
    juce::String path;
    juce::int64 rev = -1;          // 書いた音のプロジェクトの版
    int bar = 0;                   // 始まりの小節(1 から)
    juce::int64 frames = 0;
    int sampleRate = 0;
    juce::String error;

    double seconds() const { return sampleRate > 0 ? (double) frames / sampleRate : 0.0; }
};

struct EngineInfo
{
    bool checking = true;       // まだ一度も調べ終わっていない(窓に "searching" と出す)
    bool starting = false;      // エンジンを起動したところ(つながるまで)
    int startingS = 0;          // 起動してから何秒たったか(窓に出す)
    bool engineFound = false;   // engine.json がある
    bool connected = false;     // HTTP が通った
    bool attached = false;      // attach できた
    bool otherLinkActive = false; // ほかの Link が使っている(409)
    juce::String projectId;
    juce::int64 rev = -1;
    juce::String bufferPath;
    juce::uint32 sampleRate = 0;
    bool editorOpen = false;
    int pending = 0;
    double etaS = -1.0;
    juce::String error;
    TakeInfo take;
    int port = 0;               // 画面(エディタ)の URL を作る用
    juce::String token;

    /** エンジンが配っているエディタの URL(つながっていなければ空)。host=link で「DAW の窓の中」と知らせる */
    juce::String editorUrl() const
    {
        if (! connected || port == 0)
            return {};
        return "http://127.0.0.1:" + juce::String (port) + "/?port=" + juce::String (port) + "&token=" + token + "&host=link";
    }
};

class EngineClient : private juce::Thread
{
public:
    explicit EngineClient (juce::String instanceId);
    ~EngineClient() override;

    /** DAW のソングから読んだプロジェクト(attach で送る)。空なら今のエンジンのプロジェクトを使う */
    void setSavedProject (const juce::String& json);
    /** DAW に保存する中身(最後に取ったプロジェクト。まだなければ setSavedProject の中身) */
    juce::String getProjectForSave() const;

    EngineInfo getInfo() const;

    /** オーディオのスレッドから: 今のバッファ(なければ nullptr)。使い終わるまで閉じられない */
    SharedBuffer* acquireBuffer() noexcept;
    void releaseBuffer() noexcept;

    /** 画面の窓を出す・エンジンを起動する(メッセージのスレッドから。待たない) */
    void showEditor();
    void startEngine();
    /** TAKE を書き始めてもらう(POST /link/take。待たない)。trackName は DAW のトラック名(ファイル名に使う。空なら省く) */
    void startTake (const juce::String& trackName);
    /** この Link が実際に使われ始めた: エンジンがいなければ、delayMs 後から自動で起動してよい(オーディオのスレッドからは呼ばない)。
     *  作っただけ(DAW がプラグインを調べるときなど)では起動しない */
    void wantEngine (double delayMs = 0.0) noexcept;

    static juce::File appDataDir();
    /** %LOCALAPPDATA%\physpiano\link.log に 1 行書く(200 KB を超えたら作り直す)。どのスレッドからでもよい(オーディオ以外) */
    static void log (const juce::String& line);
    /** ファイルが読めない理由(Windows のエラー番号。2 = ない、5 = アクセスできない など) */
    static juce::String fileProblem (const juce::File& f);
    /** この DAW のプロセスの権限(管理者か・整合性レベル・AppContainer か)。ファイルが読めないときの手がかり */
    static juce::String processInfo();

private:
    void run() override;
    bool readEngineJson();
    juce::String request (const juce::String& method, const juce::String& path, const juce::String& body, int* status = nullptr);
    static juce::String httpRequest (int port, const juce::String& token, const juce::String& method, const juce::String& path,
                                     const juce::String& body, int* status);
    void switchBuffer (const juce::String& path);

    const juce::String instance;
    mutable juce::CriticalSection lock;
    EngineInfo info;
    juce::String savedProject;     // ソングから読んだもの
    juce::String latestProject;    // エンジンから取ったもの
    juce::int64 latestRev = -1;
    bool needAttach = true;
    /** setSavedProject のたびに +1(attach の途中で新しい中身が来たら、attach が済んでも needAttach を消さない) */
    int savedVersion = 0;
    /** 窓に出し続けるエラー(15 秒)。info は 0.5 秒ごとに作り直すので別に持つ */
    juce::String stickyError;
    double stickyAt = 0.0;
    void setError (const juce::String& e);
    /** この時刻(ミリ秒)を過ぎたら、エンジンがいないときに自動で起動してよい。wantEngine が呼ばれるまでは起動しない */
    std::atomic<double> wantAtMs { 1.0e300 };
    /** 最後にエンジンを起動した時刻(ミリ秒)。起動し直しは 20 秒あける */
    std::atomic<double> lastStartMs { -1.0e9 };
    /** 起動したエンジンのプロセス(Windows の HANDLE)。生きている間は起動し直さない。終わったら終わり方を窓に出す */
    juce::CriticalSection procLock;
    void* engineProcess = nullptr; // Windows
    int enginePid = 0;             // Mac など(waitpid で終わりを見る)
    /** 起動したエンジンを見る: 生きていれば true。終わっていれば、つながっていないときだけエラーにする */
    bool checkEngineProcess (bool connected);
    /** engine.log(起動したエンジンの出力)の最後の行 */
    static juce::String lastEngineLogLine();
    bool firstLoopLogged = false;

    int port = 0;
    juce::String token;

    // バッファの 2 つの枠
    std::unique_ptr<SharedBuffer> slots[2];
    std::atomic<int> active { -1 };
    std::atomic<int> inUse { -1 };
};

} // namespace physpiano
