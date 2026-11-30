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

    auto* buf = client->acquireBuffer();
    flags.noBuffer.store (buf == nullptr);
    if (buf == nullptr)
    {
        client->releaseBuffer();
        return;
    }

    const auto fs = (double) buf->getSampleRate();
    const bool rateOk = std::abs (fs - getSampleRate()) < 0.5;
    flags.sampleRateMismatch.store (! rateOk);

    if (st.playing && rateOk && n <= scratchSize)
    {
        const auto sec = buf->beatToSeconds (st.ppq);
        const auto start = (std::int64_t) std::floor (sec * fs);
        // テンポがプロジェクトと違えば警告(拍 → 秒の傾きで見る)
        const auto projBpm = 60.0 / juce::jmax (1.0e-9, buf->beatToSeconds (st.ppq + 1.0) - sec);
        flags.projectBpm.store (projBpm);
        flags.tempoMismatch.store (st.bpm > 0.0 && std::abs (projBpm - st.bpm) > 0.01);

        if (st.offline)
        {
            // バウンス: 本番になるまで待つ(要る区間をエンジンに知らせる。最長 30 秒)
            st.needStart = sec;
            st.needEnd = sec + (double) n / fs;
            buf->writeStatus (st);
            const auto t0 = juce::Time::getMillisecondCounterHiRes();
            bool timeout = false;
            while (! buf->isFinal (start, n))
            {
                if (juce::Time::getMillisecondCounterHiRes() - t0 > 30000.0)
                {
                    timeout = true;
                    break;
                }
                juce::Thread::sleep (5);
                buf->writeStatus (st); // heartbeat を進める(エンジンが Link を見失わないように)
            }
            flags.bounceTimeout.store (timeout);
        }
        else
            buf->writeStatus (st);

        buf->read (start, n, scratchL.get(), scratchR.get());
        out.copyFrom (0, 0, scratchL.get(), n);
        if (out.getNumChannels() > 1)
            out.copyFrom (1, 0, scratchR.get(), n);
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

} // namespace physpiano

juce::AudioProcessor* JUCE_CALLTYPE createPluginFilter()
{
    return new physpiano::LinkProcessor();
}
