#include "EngineClient.h"

#include <string>
#include <vector>

#if JUCE_WINDOWS
 #include <windows.h>
#else
 #include <cerrno>
 #include <fcntl.h>
 #include <sys/wait.h>
 #include <unistd.h>
#endif

namespace physpiano
{

EngineClient::EngineClient (juce::String instanceId)
    : juce::Thread ("physpiano Link"), instance (std::move (instanceId))
{
    startThread (juce::Thread::Priority::low);
}

EngineClient::~EngineClient()
{
    signalThreadShouldExit();
    notify();
    stopThread (3000);
    // 別れを告げる(エンジンが 1 つの Link だけを受けるので)
    if (port != 0)
    {
        auto* o = new juce::DynamicObject();
        o->setProperty ("instance", instance);
        request ("POST", "/link/detach", juce::JSON::toString (juce::var (o), true));
    }
#if JUCE_WINDOWS
    {
        // エンジンは止めない(ほかのソングや画面が使っているかもしれない。誰もいなくなればエンジンが自分で終わる)
        const juce::ScopedLock pl (procLock);
        if (engineProcess != nullptr)
            CloseHandle ((HANDLE) engineProcess);
        engineProcess = nullptr;
    }
#endif
    active.store (-1);
    slots[0].reset();
    slots[1].reset();
}

juce::File EngineClient::appDataDir()
{
    // エンジンの state_dir()(engine/__init__.py)と同じ場所。PHYSPIANO_HOME があればそこ(試すとき用)
    const auto override = juce::SystemStats::getEnvironmentVariable ("PHYSPIANO_HOME", {});
    if (override.isNotEmpty())
        return juce::File (override);
#if JUCE_WINDOWS
    auto local = juce::SystemStats::getEnvironmentVariable ("LOCALAPPDATA", {});
    if (local.isNotEmpty())
        return juce::File (local).getChildFile ("physpiano");
#endif
    const auto home = juce::File::getSpecialLocation (juce::File::userHomeDirectory);
#if JUCE_MAC
    return home.getChildFile ("Library/Application Support/physpiano");
#else
    const auto xdg = juce::SystemStats::getEnvironmentVariable ("XDG_DATA_HOME", {});
    return (xdg.isNotEmpty() ? juce::File (xdg) : home.getChildFile (".local/share")).getChildFile ("physpiano");
#endif
}

void EngineClient::log (const juce::String& line)
{
    static juce::CriticalSection logLock;
    const juce::ScopedLock sl (logLock);
    const auto text = juce::Time::getCurrentTime().toString (true, true, true, true) + "  " + line + "\n";
    // ふだんは %LOCALAPPDATA%\physpiano\link.log。書けなければ TEMP の physpiano-link.log に
    for (const auto& f : { appDataDir().getChildFile ("link.log"),
                           juce::File::getSpecialLocation (juce::File::tempDirectory).getChildFile ("physpiano-link.log") })
    {
        f.getParentDirectory().createDirectory();
        if (f.getSize() > 200 * 1024)
            f.deleteFile();
        if (f.appendText (text, false, false, "\n"))
            return;
    }
}

juce::String EngineClient::fileProblem (const juce::File& f)
{
#if JUCE_WINDOWS
    const auto h = CreateFileW (f.getFullPathName().toWideCharPointer(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h != INVALID_HANDLE_VALUE)
    {
        CloseHandle (h);
        return "readable";
    }
    const auto e = (int) GetLastError();
    return "Windows error " + juce::String (e) + (e == 2 ? " (not found)" : e == 3 ? " (folder not found)" : e == 5 ? " (access denied)" : "");
#else
    return f.existsAsFile() ? "readable" : "not found";
#endif
}

juce::String EngineClient::processInfo()
{
#if JUCE_WINDOWS
    juce::String s;
    HANDLE tok = nullptr;
    if (OpenProcessToken (GetCurrentProcess(), TOKEN_QUERY, &tok))
    {
        TOKEN_ELEVATION el {};
        DWORD n = 0;
        if (GetTokenInformation (tok, TokenElevation, &el, sizeof (el), &n))
            s << (el.TokenIsElevated ? "elevated" : "not elevated");
        DWORD ac = 0;
        if (GetTokenInformation (tok, TokenIsAppContainer, &ac, sizeof (ac), &n))
            s << (ac ? ", app container" : "");
        char buf[256];
        if (GetTokenInformation (tok, TokenIntegrityLevel, buf, sizeof (buf), &n))
        {
            auto* til = reinterpret_cast<TOKEN_MANDATORY_LABEL*> (buf);
            const auto rid = *GetSidSubAuthority (til->Label.Sid, (DWORD) (UCHAR) (*GetSidSubAuthorityCount (til->Label.Sid) - 1));
            s << ", integrity " << (rid >= SECURITY_MANDATORY_HIGH_RID ? "high" : rid >= SECURITY_MANDATORY_MEDIUM_RID ? "medium" : "low");
        }
        CloseHandle (tok);
    }
    s << ", LOCALAPPDATA=" << juce::SystemStats::getEnvironmentVariable ("LOCALAPPDATA", "(none)")
      << ", user " << juce::SystemStats::getLogonName();
    return s;
#else
    return {};
#endif
}

void EngineClient::setError (const juce::String& e)
{
    log ("error: " + e);
    const juce::ScopedLock sl (lock);
    stickyError = e;
    stickyAt = juce::Time::getMillisecondCounterHiRes();
}

void EngineClient::wantEngine (double delayMs) noexcept
{
    const auto t = juce::Time::getMillisecondCounterHiRes() + delayMs;
    auto cur = wantAtMs.load();
    while (t < cur && ! wantAtMs.compare_exchange_weak (cur, t))
    {
    }
    notify();
}

void EngineClient::setSavedProject (const juce::String& json)
{
    wantEngine(); // ソングを開いた(§6: ソングを開いたらエンジンを画面なしで起動)
    const juce::ScopedLock sl (lock);
    savedProject = json;
    // DAW から来た中身(ソングを開いた・DAW の undo・プリセット)がいちばん新しい。前にエンジンから取った版を捨てる
    // (以前は残っていて、エンジンがいない間はずっと古い版を保存していた)
    latestProject = json;
    latestRev = -1;
    ++savedVersion;
    needAttach = true;
    notify();
}

juce::String EngineClient::getProjectForSave() const
{
    const juce::ScopedLock sl (lock);
    return latestProject.isNotEmpty() ? latestProject : savedProject;
}

EngineInfo EngineClient::getInfo() const
{
    const juce::ScopedLock sl (lock);
    return info;
}

SharedBuffer* EngineClient::acquireBuffer() noexcept
{
    // inUse を書いてから active を読み直す。switchBuffer は active を書いてから inUse を読む。この「書いてから読む」の
    // 組み合わせは release / acquire では並べ替わりうる(x86 でも)ので、seq_cst にする(どちらかが必ず相手の書いた値を見る)
    const int a = active.load (std::memory_order_seq_cst);
    inUse.store (a, std::memory_order_seq_cst);
    if (a < 0)
        return nullptr;
    // 入れ替わった直後なら、新しいほうを使い直す
    if (active.load (std::memory_order_seq_cst) != a)
    {
        inUse.store (-1, std::memory_order_seq_cst);
        return nullptr;
    }
    return slots[a].get();
}

void EngineClient::releaseBuffer() noexcept
{
    inUse.store (-1, std::memory_order_seq_cst);
}

bool EngineClient::readEngineJson()
{
    const auto f = appDataDir().getChildFile ("engine.json");
    if (! f.existsAsFile())
        return false;
    const auto v = juce::JSON::parse (f.loadFileAsString());
    port = (int) v.getProperty ("port", 0);
    token = v.getProperty ("token", "").toString();
    return port != 0;
}

juce::String EngineClient::request (const juce::String& method, const juce::String& path, const juce::String& body, int* status)
{
    return httpRequest (port, token, method, path, body, status);
}

juce::String EngineClient::httpRequest (int port, const juce::String& token, const juce::String& method, const juce::String& path,
                                        const juce::String& body, int* status)
{
    juce::URL url ("http://127.0.0.1:" + juce::String (port) + path);
    const auto post = method == "POST";
    if (post)
        url = url.withPOSTData (body);
    auto opts = juce::URL::InputStreamOptions (post ? juce::URL::ParameterHandling::inPostData : juce::URL::ParameterHandling::inAddress)
                    .withExtraHeaders ("X-Physpiano-Token: " + token + "\r\nContent-Type: application/json")
                    .withConnectionTimeoutMs (1500)
                    .withStatusCode (status);
    auto stream = url.createInputStream (opts);
    if (stream == nullptr)
    {
        if (status != nullptr)
            *status = 0;
        return {};
    }
    return stream->readEntireStreamAsString();
}

void EngineClient::switchBuffer (const juce::String& path)
{
    const int a = active.load();
    if (a >= 0 && slots[a] != nullptr && slots[a]->getFile().getFullPathName() == path)
        return;
    if (a < 0 && path.isEmpty())
        return;
    const int next = a == 0 ? 1 : 0;
    // 入れ替える前に、空いている枠がオーディオのスレッドに使われていないことを確かめる。使われていれば今回は入れ替えず、
    // 次の周回(0.5 秒後)にやり直す。使用中の枠を上書きするとマップが外れ、オーディオのスレッドが落ちる(DAW ごと)。
    // 以前は 200 ms 待ったあと上書きしていたので、バウンスの待ち(最長 30 秒)の間にエンジンが落ちて起動し直すと落ちた
    for (int i = 0; i < 100 && inUse.load (std::memory_order_seq_cst) == next; ++i)
        juce::Thread::sleep (2);
    if (inUse.load (std::memory_order_seq_cst) == next)
        return;
    slots[next] = path.isNotEmpty() ? SharedBuffer::open (juce::File (path)) : nullptr;
    active.store (slots[next] != nullptr ? next : -1, std::memory_order_seq_cst);
    // 古い枠は、オーディオのスレッドが使わなくなってから閉じる(使われ続けていれば残し、次に空き枠として選ぶときに閉じる)
    if (a >= 0)
    {
        for (int i = 0; i < 200 && inUse.load (std::memory_order_seq_cst) == a; ++i)
            juce::Thread::sleep (2);
        if (inUse.load (std::memory_order_seq_cst) != a)
            slots[a].reset();
    }
}

void EngineClient::run()
{
    while (! threadShouldExit())
    {
        EngineInfo now;
        now.checking = false;
        now.engineFound = readEngineJson();
        now.port = port;
        now.token = token;
        if (! firstLoopLogged)
        {
            firstLoopLogged = true;
            log ("Link started (instance " + instance.substring (0, 8) + "). folder: " + appDataDir().getFullPathName()
                 + ", engine.json " + (now.engineFound ? "found (port " + juce::String (port) + ")" : fileProblem (appDataDir().getChildFile ("engine.json")))
                 + ", process: " + processInfo());
        }
        if (now.engineFound)
        {
            int st = 0;
            bool attach;
            int ver;
            juce::String saved;
            {
                const juce::ScopedLock sl (lock);
                attach = needAttach || ! info.attached;
                // 送るのは手元でいちばん新しい版(エンジンから取った版、DAW から来ればその版)。以前はいつもソングを開いた
                // 時点の版を送っていたので、エンジンが落ちて起動し直すと、それまでの編集が消えた
                saved = latestProject.isNotEmpty() ? latestProject : savedProject;
                ver = savedVersion;
            }
            if (attach)
            {
                auto* o = new juce::DynamicObject();
                o->setProperty ("instance", instance);
                o->setProperty ("project", saved.isNotEmpty() ? juce::JSON::parse (saved) : juce::var());
                const auto body = juce::JSON::toString (juce::var (o), true);
                const auto t0 = juce::Time::getMillisecondCounterHiRes();
                const auto res = request ("POST", "/link/attach", body, &st);
                const auto ms = juce::Time::getMillisecondCounterHiRes() - t0;
                log ("attach " + juce::String (saved.isNotEmpty() ? "with project" : "(no project)") + " -> HTTP " + juce::String (st)
                     + " " + res.substring (0, 200) + " (body " + juce::String (body.length()) + " chars, " + juce::String ((int) ms) + " ms)");
                now.connected = st != 0;
                now.otherLinkActive = st == 409;
                if (st == 200)
                {
                    const juce::ScopedLock sl (lock);
                    // attach の間に DAW から別の中身が来ていれば、もう一度 attach する
                    needAttach = savedVersion != ver;
                    // 送ったプロジェクトはエンジンに渡ったので、以後はエンジンの版を保存する
                    latestRev = -1;
                    now.attached = true;
                }
                else if (st != 0 && st != 409)
                    now.error = "attach: HTTP " + juce::String (st) + " " + res.substring (0, 120);
            }
            else
                now.attached = true;

            if (now.attached)
            {
                const auto res = request ("GET", "/link/status?instance=" + juce::URL::addEscapeChars (instance, true), {}, &st);
                now.connected = st != 0;
                if (st == 200)
                {
                    const auto v = juce::JSON::parse (res);
                    now.projectId = v.getProperty ("project_id", "").toString();
                    now.rev = (juce::int64) v.getProperty ("rev", -1);
                    now.bufferPath = v.getProperty ("buffer", "").toString();
                    now.sampleRate = (juce::uint32) (int) v.getProperty ("sample_rate", 0);
                    now.editorOpen = (bool) v.getProperty ("editor", false);
                    now.pending = (int) v.getProperty ("pending", 0);
                    const auto eta = v.getProperty ("eta_s", juce::var());
                    now.etaS = eta.isVoid() ? -1.0 : (double) eta;
                    const auto tk = v.getProperty ("take", juce::var());
                    if (tk.isObject())
                    {
                        const auto num = [&tk] (const char* k, double d) { const auto x = tk.getProperty (k, juce::var()); return x.isVoid() ? d : (double) x; };
                        now.take.state = tk.getProperty ("state", "idle").toString();
                        now.take.fraction = num ("fraction", 0.0);
                        now.take.path = tk.getProperty ("path", juce::var()).isString() ? tk.getProperty ("path", "").toString() : juce::String();
                        now.take.rev = (juce::int64) num ("rev", -1.0);
                        now.take.bar = (int) num ("bar", 0.0);
                        now.take.frames = (juce::int64) num ("frames", 0.0);
                        now.take.sampleRate = (int) num ("sample_rate", 0.0);
                        now.take.error = tk.getProperty ("error", juce::var()).isString() ? tk.getProperty ("error", "").toString() : juce::String();
                    }
                    if (! (bool) v.getProperty ("attached", true))
                    {
                        const juce::ScopedLock sl (lock);
                        needAttach = true; // エンジンが起動し直した
                    }
                    switchBuffer (now.bufferPath);
                    // プロジェクトが変わっていれば取り直す(DAW に保存する中身)
                    juce::int64 have;
                    {
                        const juce::ScopedLock sl (lock);
                        have = latestRev;
                    }
                    if (now.rev != have)
                    {
                        const auto pj = request ("GET", "/link/project", {}, &st);
                        if (st == 200)
                        {
                            const auto pv = juce::JSON::parse (pj);
                            const juce::ScopedLock sl (lock);
                            latestProject = juce::JSON::toString (pv.getProperty ("project", juce::var()), true);
                            latestRev = (juce::int64) pv.getProperty ("rev", now.rev);
                        }
                    }
                }
                else if (st == 0)
                {
                    now.attached = false;
                    switchBuffer ({});
                    const juce::ScopedLock sl (lock);
                    needAttach = true;
                }
            }
        }
        else
            switchBuffer ({});

        // エンジンがいない(engine.json がない・つながらない)なら、自動で起動する(§6: ソングを開いたらエンジンを画面なしで起動)。
        // 起動したエンジンが生きている間は待つ(起動に 10 秒ほどかかる。numba を読み込み直すときはもっと)。
        // ただし、この Link が使われ始めてから(wantEngine)。以前は作っただけで起動したので、DAW がプラグインを調べるたびにエンジンが立ち上がった
        const bool alive = checkEngineProcess (now.connected);
        const auto nowMs = juce::Time::getMillisecondCounterHiRes();
        const auto sinceStart = nowMs - lastStartMs.load();
        if (! now.connected && ! alive && sinceStart > 20000.0 && nowMs >= wantAtMs.load())
        {
            log (now.engineFound ? "engine.json found but the engine does not answer -> starting the engine" : "no engine.json -> starting the engine");
            startEngine();
        }
        const auto since = juce::Time::getMillisecondCounterHiRes() - lastStartMs.load();
        now.starting = ! now.connected && (alive || since < 3000.0);
        now.startingS = (int) (since / 1000.0);
        if (now.starting && since > 120000.0)
            now.error = "the engine is taking long to start. Last output: " + lastEngineLogLine();
        {
            const juce::ScopedLock sl (lock);
            if (now.error.isEmpty() && stickyError.isNotEmpty() && juce::Time::getMillisecondCounterHiRes() - stickyAt < 15000.0)
                now.error = stickyError;
            info = now;
        }
        wait (500);
    }
}

bool EngineClient::checkEngineProcess (bool connected)
{
    const juce::ScopedLock pl (procLock);
#if JUCE_WINDOWS
    if (engineProcess == nullptr)
        return false;
    if (WaitForSingleObject ((HANDLE) engineProcess, 0) == WAIT_TIMEOUT)
        return true;
    DWORD code = 0;
    GetExitCodeProcess ((HANDLE) engineProcess, &code);
    CloseHandle ((HANDLE) engineProcess);
    engineProcess = nullptr;
#else
    if (enginePid <= 0)
        return false;
    int status = 0;
    const auto r = waitpid ((pid_t) enginePid, &status, WNOHANG);
    if (r == 0)
        return true;
    enginePid = 0;
    if (r < 0)
        return false; // もう誰かが片付けた
    // シグナルで終わったら 128 + 番号(シェルと同じ)
    const int code = WIFEXITED (status) ? WEXITSTATUS (status) : 128 + (WIFSIGNALED (status) ? WTERMSIG (status) : 0);
#endif
    const auto last = lastEngineLogLine();
    log ("the engine exited (code " + juce::String ((int) code) + "): " + last);
    // 0 で終わってつながっている = もう動いていたエンジンがいた(二重に起動しなかった)
    if (! (connected && code == 0))
        setError ("the engine stopped (code " + juce::String ((int) code) + "): " + last);
    return false;
}

juce::String EngineClient::lastEngineLogLine()
{
    const auto f = appDataDir().getChildFile ("engine.log");
    juce::FileInputStream in (f);
    if (! in.openedOk())
        return "(no engine.log)";
    const auto size = in.getTotalLength();
    in.setPosition (juce::jmax ((juce::int64) 0, size - 4096));
    juce::MemoryBlock mb;
    in.readIntoMemoryBlock (mb);
    auto lines = juce::StringArray::fromLines (juce::String::fromUTF8 (static_cast<const char*> (mb.getData()), (int) mb.getSize()));
    lines.removeEmptyStrings (true);
    return lines.isEmpty() ? "(engine.log is empty)" : lines[lines.size() - 1].trim().substring (0, 200);
}

void EngineClient::showEditor()
{
    if (port == 0)
        return;
    // この Link が先に消えてもよいように、port と token を写して送る
    juce::Thread::launch ([p = port, t = token] { httpRequest (p, t, "POST", "/app/show", "{}", nullptr); });
}

void EngineClient::startTake (const juce::String& trackName)
{
    if (port == 0)
        return;
    auto* o = new juce::DynamicObject();
    o->setProperty ("instance", instance);
    if (trackName.isNotEmpty())
        o->setProperty ("name", trackName);
    const auto body = juce::JSON::toString (juce::var (o), true);
    // showEditor と同じく、この Link が先に消えてもよいように写して送る。書いている途中(409)なら何もしない
    juce::Thread::launch ([p = port, t = token, body]
    {
        int st = 0;
        const auto res = httpRequest (p, t, "POST", "/link/take", body, &st);
        log ("take -> HTTP " + juce::String (st) + " " + res.substring (0, 120));
    });
}

void EngineClient::startEngine()
{
    lastStartMs.store (juce::Time::getMillisecondCounterHiRes());
    const auto f = appDataDir().getChildFile ("install.json");
    if (! f.existsAsFile())
    {
        setError ("cannot read " + f.getFullPathName() + ": " + fileProblem (f) + " [" + processInfo() + "]");
        return;
    }
    const auto v = juce::JSON::parse (f.loadFileAsString());
    const auto* cmd = v.getProperty ("command", juce::var()).getArray();
    if (cmd == nullptr || cmd->isEmpty())
    {
        setError ("install.json has no command");
        return;
    }
    const auto cwd = v.getProperty ("cwd", "").toString();
#if JUCE_WINDOWS
    // DAW と切り離して起動する(Link が消えてもエンジンは残る)。cwd はリポジトリ(開発中)かインストール先
    juce::String line;
    for (const auto& a : *cmd)
        line << "\"" << a.toString().replace ("\"", "\\\"") << "\" ";
    {
        // 前に起動したエンジンがまだ生きていれば、もう 1 つは起動しない
        const juce::ScopedLock pl (procLock);
        if (engineProcess != nullptr && WaitForSingleObject ((HANDLE) engineProcess, 0) == WAIT_TIMEOUT)
        {
            log ("start: the engine started before is still starting");
            return;
        }
    }
    // エンジンの出力(print・エラー)は engine.log に書かせる(画面がないので、ここでしか見えない)。
    // 渡すハンドルはこれだけにする(DAW が開いているほかのハンドルを継がせない)
    SECURITY_ATTRIBUTES sa { sizeof (sa), nullptr, TRUE };
    const auto logPath = appDataDir().getChildFile ("engine.log").getFullPathName();
    HANDLE logFile = CreateFileW (logPath.toWideCharPointer(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                  &sa, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    STARTUPINFOEXW six {};
    six.StartupInfo.cb = sizeof (six);
    SIZE_T attrSize = 0;
    std::vector<char> attrBuf;
    DWORD extra = 0;
    if (logFile != INVALID_HANDLE_VALUE)
    {
        InitializeProcThreadAttributeList (nullptr, 1, 0, &attrSize);
        attrBuf.resize (attrSize);
        six.lpAttributeList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST> (attrBuf.data());
        if (InitializeProcThreadAttributeList (six.lpAttributeList, 1, 0, &attrSize)
            && UpdateProcThreadAttribute (six.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, &logFile, sizeof (HANDLE), nullptr, nullptr))
        {
            six.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
            six.StartupInfo.hStdOutput = logFile;
            six.StartupInfo.hStdError = logFile;
            six.StartupInfo.hStdInput = nullptr;
            extra = EXTENDED_STARTUPINFO_PRESENT;
        }
        else
            six.lpAttributeList = nullptr;
    }
    const BOOL inherit = extra != 0 ? TRUE : FALSE;
    auto& si = six.StartupInfo;
    PROCESS_INFORMATION pi {};
    // 一時の String の toWideCharPointer() は文の終わりで消えるので、名前を付けて持ってから写す
    const auto trimmed = line.trimEnd();
    std::wstring buf (trimmed.toWideCharPointer());
    const std::wstring wcwd (cwd.toWideCharPointer());
    log ("start: " + line.trimEnd() + " (cwd " + cwd + ")");
    const DWORD flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | extra;
    const bool ok = CreateProcessW (nullptr, buf.data(), nullptr, nullptr, inherit, flags | CREATE_BREAKAWAY_FROM_JOB,
                                    nullptr, wcwd.empty() ? nullptr : wcwd.c_str(), &si, &pi)
                    || CreateProcessW (nullptr, buf.data(), nullptr, nullptr, inherit, flags,
                                       nullptr, wcwd.empty() ? nullptr : wcwd.c_str(), &si, &pi);
    const auto err = GetLastError();
    if (six.lpAttributeList != nullptr)
        DeleteProcThreadAttributeList (six.lpAttributeList);
    if (logFile != INVALID_HANDLE_VALUE)
        CloseHandle (logFile);
    if (ok)
    {
        log ("started (pid " + juce::String ((int) pi.dwProcessId) + "), output: " + logPath);
        CloseHandle (pi.hThread);
        const juce::ScopedLock pl (procLock);
        if (engineProcess != nullptr)
            CloseHandle ((HANDLE) engineProcess);
        engineProcess = pi.hProcess;
    }
    else
        setError ("cannot start the engine (Windows error " + juce::String ((int) err) + "): " + line.trimEnd());
#else
    // Mac など: fork して DAW と別のセッションにし(setsid)、出力を engine.log に向けて exec する。
    // fork のあとは async-signal-safe な呼び出しだけにするので、要るものはここで全部そろえる
    {
        const juce::ScopedLock pl (procLock);
        if (enginePid > 0 && waitpid ((pid_t) enginePid, nullptr, WNOHANG) == 0)
        {
            log ("start: the engine started before is still starting");
            return;
        }
    }
    juce::String line;
    std::vector<std::string> args;
    for (const auto& a : *cmd)
    {
        args.push_back (a.toString().toStdString());
        line << "\"" << a.toString() << "\" ";
    }
    std::vector<char*> argv;
    for (auto& a : args)
        argv.push_back (a.data());
    argv.push_back (nullptr);
    const auto logFile = appDataDir().getChildFile ("engine.log");
    logFile.getParentDirectory().createDirectory();
    const std::string logPath = logFile.getFullPathName().toStdString();
    const std::string cwdPath = cwd.toStdString();
    const int maxFd = (int) juce::jlimit (256L, 65536L, sysconf (_SC_OPEN_MAX));
    log ("start: " + line.trimEnd() + " (cwd " + cwd + ")");

    const pid_t pid = fork();
    if (pid == 0)
    {
        setsid();
        if (! cwdPath.empty() && chdir (cwdPath.c_str()) != 0)
            _exit (126);
        const int out = open (logPath.c_str(), O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (out >= 0)
        {
            dup2 (out, 1);
            dup2 (out, 2);
        }
        const int nul = open ("/dev/null", O_RDONLY);
        if (nul >= 0)
            dup2 (nul, 0);
        for (int fd = 3; fd < maxFd; ++fd) // DAW が開いているほかのファイルを継がせない
            close (fd);
        execv (argv[0], argv.data());
        _exit (127);
    }
    if (pid > 0)
    {
        log ("started (pid " + juce::String ((int) pid) + "), output: " + juce::String (logPath));
        const juce::ScopedLock pl (procLock);
        enginePid = (int) pid;
    }
    else
        setError ("cannot start the engine (fork failed, errno " + juce::String (errno) + "): " + line.trimEnd());
#endif
    notify();
}

} // namespace physpiano
