#include "PluginProcessor.h"
#include "PluginEditor.h"

#include <chrono>

namespace physpiano
{

LinkProcessor::LinkProcessor()
    : AudioProcessor (BusesProperties().withOutput ("Output", juce::AudioChannelSet::stereo(), true)),
      instanceId (juce::Uuid().toString())
{
    client = std::make_unique<EngineClient> (instanceId);
}

LinkProcessor::~LinkProcessor()
{
    client.reset();
}

bool LinkProcessor::isBusesLayoutSupported (const BusesLayout& layouts) const
{
    return layouts.getMainOutputChannelSet() == juce::AudioChannelSet::stereo();
}

void LinkProcessor::prepareToPlay (double sampleRate, int samplesPerBlock)
{
    hostRate.store (sampleRate);
    scratchSize = juce::jmax (samplesPerBlock, 4096);
    scratchL.allocate ((size_t) scratchSize, true);
    scratchR.allocate ((size_t) scratchSize, true);
    // 鳴らす準備ができた: エンジンがいなければ起動してよい。DAW がプラグインを調べるときにも呼ばれることがあるので、
    // 少し待ってもまだこの Link があれば起動する(調べるだけのインスタンスはすぐ消える)
    client->wantEngine (2000.0);
}

void LinkProcessor::processBlock (juce::AudioBuffer<float>& out, juce::MidiBuffer&)
{
    juce::ScopedNoDenormals noDenormals;
    const int n = out.getNumSamples();
    out.clear();

    // DAW の再生位置
    LinkStatus st;
    st.sampleRate = (std::uint32_t) std::lround (getSampleRate());
    st.offline = isNonRealtime();
    st.wallTime = std::chrono::duration<double> (std::chrono::steady_clock::now().time_since_epoch()).count();
    if (auto* ph = getPlayHead())
    {
        if (auto pos = ph->getPosition())
        {
            st.playing = pos->getIsPlaying();
            st.ppq = pos->getPpqPosition().orFallback (0.0);
            st.bpm = pos->getBpm().orFallback (0.0);
        }
    }
    flags.playing.store (st.playing);
    flags.ppq.store (st.ppq);
    flags.hostBpm.store (st.bpm);

    if (! st.offline)
        bounceGaveUp = false; // バウンスが終わった。次のバウンスではまた待つ

    const double hostFs = getSampleRate();
    const auto usable = [hostFs] (SharedBuffer* b) { return b != nullptr && std::abs ((double) b->getSampleRate() - hostFs) < 0.5; };
    auto* buf = client->acquireBuffer();

    const bool mute = muted.load();
    if (st.offline && st.playing && scratchSize > 0 && ! bounceGaveUp && ! mute)
    {
        // バウンス: 読む区間が本番になるまで待つ(要る区間をエンジンに知らせる)。
        // - 5 ms ごとにバッファを放して取り直す。待っている間に新しい generation に変われば、そちらを読む
        //   (以前は最初に取ったバッファを最長 30 秒握り続け、その間にエンジンが落ちて起動し直すと DAW ごと落ちた)
        // - バッファがない(エンジンの起動中)・サンプルレートが違う(計算し直し中)ときも待つ(以前はすぐ無音を書き出した)
        // - 待つのは 1 回につき最長 30 秒。一度タイムアウトしたら、そのバウンスの残りは待たない(以前はブロックごとに 30 秒)
        const auto t0 = juce::Time::getMillisecondCounterHiRes();
        for (;;)
        {
            if (usable (buf))
            {
                const auto fs = (double) buf->getSampleRate();
                st.needStart = buf->beatToSeconds (st.ppq);
                st.needEnd = st.needStart + (double) n / fs;
                buf->writeStatus (st); // heartbeat を進め、要る区間を知らせる
                if (buf->isFinal ((std::int64_t) std::llround (st.needStart * fs), n))
                    break;
            }
            else if (buf != nullptr)
                buf->writeStatus (st); // DAW のサンプルレートを知らせる(エンジンがその fs で計算し直す)
            if (juce::Time::getMillisecondCounterHiRes() - t0 > 30000.0)
            {
                bounceGaveUp = true;
                break;
            }
            client->releaseBuffer();
            juce::Thread::sleep (5);
            buf = client->acquireBuffer();
        }
        flags.bounceTimeout.store (bounceGaveUp);
    }

    flags.noBuffer.store (buf == nullptr);
    if (buf == nullptr)
    {
        client->releaseBuffer();
        return;
    }

    const auto fs = (double) buf->getSampleRate();
    const bool rateOk = usable (buf);
    flags.sampleRateMismatch.store (! rateOk);

    if (st.playing && rateOk && scratchSize > 0 && ! mute)
    {
        const auto sec = buf->beatToSeconds (st.ppq);
        // いちばん近いサンプル。拍 → 秒 → サンプルの丸めの誤差で、切り捨てだと 1 つ手前になることがあり、
        // そのブロックだけ 1 サンプルずれて、境目で同じサンプルが 2 回出た(バウンスで小さなノイズ)
        const auto start = (std::int64_t) std::llround (sec * fs);
        // テンポがプロジェクトと違えば警告(拍 → 秒の傾きで見る)
        const auto projBpm = 60.0 / juce::jmax (1.0e-9, buf->beatToSeconds (st.ppq + 1.0) - sec);
        flags.projectBpm.store (projBpm);
        flags.tempoMismatch.store (st.bpm > 0.0 && std::abs (projBpm - st.bpm) > 0.01);

        if (st.offline)
        {
            st.needStart = sec;
            st.needEnd = sec + (double) n / fs;
        }
        buf->writeStatus (st);

        // prepareToPlay で聞いたより大きいブロックが来ることがある(DAW による)。以前はそのブロックを黙って無音にしていた。
        // 作業用の配列の大きさずつ読んで写す
        for (int off = 0; off < n; off += scratchSize)
        {
            const int m = juce::jmin (scratchSize, n - off);
            buf->read (start + off, m, scratchL.get(), scratchR.get());
            out.copyFrom (0, off, scratchL.get(), m);
            if (out.getNumChannels() > 1)
                out.copyFrom (1, off, scratchR.get(), m);
        }
    }
    else
        buf->writeStatus (st);

    client->releaseBuffer();
}

juce::AudioProcessorEditor* LinkProcessor::createEditor()
{
    return new LinkEditor (*this);
}

// DAW のソングに保存する中身: {"format": "physpiano-link/1", "instance": "...", "project": {...}}
void LinkProcessor::getStateInformation (juce::MemoryBlock& destData)
{
    auto* o = new juce::DynamicObject();
    o->setProperty ("format", "physpiano-link/1");
    o->setProperty ("instance", instanceId);
    if (muted.load())
        o->setProperty ("muted", true);
    if (editorWidth.load() > 0 && editorHeight.load() > 0)
    {
        auto* win = new juce::DynamicObject();
        win->setProperty ("w", editorWidth.load());
        win->setProperty ("h", editorHeight.load());
        o->setProperty ("window", juce::var (win));
    }
    const auto pj = client->getProjectForSave();
    o->setProperty ("project", pj.isNotEmpty() ? juce::JSON::parse (pj) : juce::var());
    const auto text = juce::JSON::toString (juce::var (o), true);
    destData.replaceAll (text.toRawUTF8(), text.getNumBytesAsUTF8());
}

void LinkProcessor::setStateInformation (const void* data, int sizeInBytes)
{
    const auto text = juce::String::fromUTF8 (static_cast<const char*> (data), sizeInBytes);
    const auto v = juce::JSON::parse (text);
    if (v.getProperty ("format", "").toString() != "physpiano-link/1")
    {
        EngineClient::log ("setState: unknown format (" + juce::String (sizeInBytes) + " bytes, head: " + text.substring (0, 40).quoted() + ")");
        return;
    }
    muted.store ((bool) v.getProperty ("muted", false));
    // 窓の大きさ(前の版の "ui" は小さすぎたので読まない)
    const auto win = v.getProperty ("window", juce::var());
    if (win.isObject() && (int) win.getProperty ("w", 0) > 0 && (int) win.getProperty ("h", 0) > 0)
    {
        editorWidth.store (juce::jlimit (720, 8192, (int) win.getProperty ("w", 0)));
        editorHeight.store (juce::jlimit (420, 8192, (int) win.getProperty ("h", 0)));
    }
    const auto project = v.getProperty ("project", juce::var());
    EngineClient::log ("setState: " + juce::String (sizeInBytes) + " bytes, project " + (project.isObject() ? "present" : "none"));
    if (project.isObject())
        client->setSavedProject (juce::JSON::toString (project, true));
}

void LinkProcessor::updateTrackProperties (const TrackProperties& properties)
{
    const juce::ScopedLock sl (trackLock);
    trackName = properties.name.value_or (juce::String());
}

juce::String LinkProcessor::getTrackName() const
{
    const juce::ScopedLock sl (trackLock);
    return trackName;
}

} // namespace physpiano

juce::AudioProcessor* JUCE_CALLTYPE createPluginFilter()
{
    return new physpiano::LinkProcessor();
}
