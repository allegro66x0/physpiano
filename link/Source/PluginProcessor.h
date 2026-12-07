// physpiano Link の本体(docs/app_design.md §6・§6.1)。
// processBlock: DAW の再生位置をバッファの状態の場所に書き、その位置の音をバッファから読んで出す。
// get/setStateInformation: プロジェクトを DAW のソングに保存する・読む。

#pragma once

#include "EngineClient.h"

#include <juce_audio_processors/juce_audio_processors.h>

#include <atomic>

namespace physpiano
{

/** 画面に出す警告(オーディオのスレッドが立てる) */
struct LinkFlags
{
    std::atomic<bool> sampleRateMismatch { false };
    std::atomic<bool> tempoMismatch { false };
    std::atomic<bool> bounceTimeout { false };
    std::atomic<bool> noBuffer { true };
    std::atomic<double> hostBpm { 0.0 };
    std::atomic<double> projectBpm { 0.0 };
    std::atomic<double> ppq { 0.0 };
    std::atomic<bool> playing { false };
};

class LinkProcessor : public juce::AudioProcessor
{
public:
    LinkProcessor();
    ~LinkProcessor() override;

    void prepareToPlay (double sampleRate, int samplesPerBlock) override;
    void releaseResources() override {}
    bool isBusesLayoutSupported (const BusesLayout& layouts) const override;
    void processBlock (juce::AudioBuffer<float>&, juce::MidiBuffer&) override;
    using AudioProcessor::processBlock;

    juce::AudioProcessorEditor* createEditor() override;
    bool hasEditor() const override { return true; }

    const juce::String getName() const override { return "physpiano Link"; }
    bool acceptsMidi() const override { return false; }
    bool producesMidi() const override { return false; }
    bool isMidiEffect() const override { return false; }
    double getTailLengthSeconds() const override { return 0.0; }

    int getNumPrograms() override { return 1; }
    int getCurrentProgram() override { return 0; }
    void setCurrentProgram (int) override {}
    const juce::String getProgramName (int) override { return {}; }
    void changeProgramName (int, const juce::String&) override {}

    void getStateInformation (juce::MemoryBlock& destData) override;
    void setStateInformation (const void* data, int sizeInBytes) override;
    void updateTrackProperties (const TrackProperties& properties) override;

    /** DAW のトラック名(TAKE のファイル名に使う。分からなければ空) */
    juce::String getTrackName() const;

    EngineClient& getClient() noexcept { return *client; }
    const LinkFlags& getFlags() const noexcept { return flags; }
    double getHostSampleRate() const noexcept { return hostRate.load(); }

    /** 窓の大きさ(ソングに保存する。開き直しても同じ大きさで出す)。0 = まだ決めていない(画面に合わせる) */
    std::atomic<int> editorWidth { 0 }, editorHeight { 0 };
    /** MUTED: 無音を出し、バウンスでも待たない(TAKE をトラックに置いたあと、二重に鳴らないように。§6.2)。ソングに保存する */
    std::atomic<bool> muted { false };

private:
    juce::String instanceId;
    std::unique_ptr<EngineClient> client;
    LinkFlags flags;
    std::atomic<double> hostRate { 0.0 };
    juce::HeapBlock<float> scratchL, scratchR;
    int scratchSize = 0;
    /** このバウンスで一度タイムアウトした(残りのブロックでは待たない)。オーディオのスレッドだけが読み書きする */
    bool bounceGaveUp = false;
    mutable juce::CriticalSection trackLock;
    juce::String trackName;

    JUCE_DECLARE_NON_COPYABLE_WITH_LEAK_DETECTOR (LinkProcessor)
};

} // namespace physpiano
