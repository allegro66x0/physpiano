// 確かめる用の小さい VST3 ホスト(DAW なしで Link を動かす)。
//   LinkHost <physpiano Link.vst3> <out.wav> [--load-state s.bin] [--save-state s.bin] [--seconds 4] [--sr 44100] [--bpm 120]
//            [--offline] [--wait 4] [--block 512] [--scan 3]
// Link を読み込み、--load-state があれば DAW のソングを開いたつもりで setStateInformation し、
// 偽の再生位置(拍 0 から bpm で進む)で processBlock を回して、出てきた音を wav に書く。最後に保存の中身を確かめる。
// --block: 再生で渡すブロックの大きさ(prepareToPlay にもその大きさを伝える。伝えたより大きいブロックを渡すと、
//          VST3 の約束違反になり、JUCE のホストの側が落ちる)
// --scan: DAW がプラグインを調べるときのつもりで、作るだけで何秒か置いて消す(prepareToPlay も再生もしない)

#include <juce_audio_formats/juce_audio_formats.h>
#include <juce_audio_processors/juce_audio_processors.h>

#include <iostream>

namespace
{
struct FakePlayHead : juce::AudioPlayHead
{
    double ppq = 0.0, bpm = 120.0;
    juce::int64 samples = 0;
    bool playing = true;
    juce::Optional<PositionInfo> getPosition() const override
    {
        PositionInfo p;
        p.setIsPlaying (playing);
        p.setPpqPosition (ppq);
        p.setBpm (bpm);
        p.setTimeInSamples (samples);
        return p;
    }
};

juce::String arg (const juce::StringArray& a, const juce::String& name, const juce::String& def)
{
    const auto i = a.indexOf (name);
    return i >= 0 && i + 1 < a.size() ? a[i + 1] : def;
}
} // namespace

int main (int argc, char* argv[])
{
    juce::ScopedJuceInitialiser_GUI init;
    juce::StringArray a;
    for (int i = 1; i < argc; ++i)
        a.add (juce::String::fromUTF8 (argv[i]));
    if (a.size() < 2)
    {
        std::cout << "LinkHost <physpiano Link.vst3> <out.wav> [--load-state s.bin] [--save-state s.bin] [--seconds 4] [--sr 44100] [--bpm 120]"
                     " [--offline] [--wait 4] [--block 512] [--scan 3]\n";
        return 2;
    }
    const juce::File plugin (a[0]), out (a[1]);
    const double sr = arg (a, "--sr", "44100").getDoubleValue();
    const double bpm = arg (a, "--bpm", "120").getDoubleValue();
    const double seconds = arg (a, "--seconds", "4").getDoubleValue();
    const bool offline = a.contains ("--offline");
    const int playBlock = juce::jmax (1, arg (a, "--block", "512").getIntValue());
    const int block = juce::jmax (512, playBlock);

    juce::VST3PluginFormat fmt;
    juce::OwnedArray<juce::PluginDescription> descs;
    fmt.findAllTypesForFile (descs, plugin.getFullPathName());
    if (descs.isEmpty())
    {
        std::cout << "プラグインが見つからない: " << plugin.getFullPathName() << "\n";
        return 1;
    }
    juce::String err;
    auto inst = fmt.createInstanceFromDescription (*descs[0], sr, block, err);
    if (inst == nullptr)
    {
        std::cout << "読み込めない: " << err << "\n";
        return 1;
    }
    std::cout << "読み込んだ: " << inst->getName() << "\n";

    if (a.contains ("--scan"))
    {
        juce::Thread::sleep ((int) (1000.0 * arg (a, "--scan", "3").getDoubleValue()));
        inst.reset();
        std::cout << "作って消した(調べるだけ)\n";
        return 0;
    }

    FakePlayHead ph;
    ph.bpm = bpm;
    inst->setPlayHead (&ph);
    inst->setNonRealtime (offline);
    inst->setPlayConfigDetails (0, 2, sr, block);
    inst->prepareToPlay (sr, block);

    // DAW がソングを開き直したつもり: 前に --save-state で書いた中身(ホストの包みごと)を渡す。
    // (ホストは VST3 の状態を自分の包みで渡すので、Link の JSON をそのまま渡しても読まれない)
    const auto loadPath = arg (a, "--load-state", "");
    if (loadPath.isNotEmpty())
    {
        juce::MemoryBlock mb;
        juce::File (loadPath).loadFileAsData (mb);
        inst->setStateInformation (mb.getData(), (int) mb.getSize());
        std::cout << "保存してあった中身を渡した: " << loadPath << " (" << mb.getSize() << " バイト)\n";
    }

    // Link がエンジンにつながり、バッファを開くのを待つ(止まった状態で回して heartbeat を出す)
    ph.playing = false;
    juce::AudioBuffer<float> buf (2, block);
    juce::MidiBuffer midi;
    const auto t0 = juce::Time::getMillisecondCounterHiRes();
    const double waitMs = 1000.0 * arg (a, "--wait", "4").getDoubleValue();
    while (juce::Time::getMillisecondCounterHiRes() - t0 < waitMs)
    {
        inst->processBlock (buf, midi);
        juce::Thread::sleep (20);
    }

    // 再生
    ph.playing = true;
    const int total = (int) (seconds * sr);
    juce::AudioBuffer<float> all (2, total);
    all.clear();
    for (int pos = 0; pos < total; pos += playBlock)
    {
        const int n = juce::jmin (playBlock, total - pos);
        juce::AudioBuffer<float> b (2, n);
        b.clear();
        ph.samples = pos;
        ph.ppq = (double) pos / sr * bpm / 60.0;
        inst->processBlock (b, midi);
        all.copyFrom (0, pos, b, 0, 0, n);
        all.copyFrom (1, pos, b, 1, 0, n);
        if (! offline)
            juce::Thread::sleep ((int) (1000.0 * n / sr)); // 実時間で回す(エンジンの下書き・本番が追いつくように)
    }
    std::cout << "ピーク " << all.getMagnitude (0, total) << "、RMS " << all.getRMSLevel (0, 0, total) << "\n";

    out.deleteFile();
    juce::WavAudioFormat wav;
    if (auto w = std::unique_ptr<juce::AudioFormatWriter> (wav.createWriterFor (new juce::FileOutputStream (out), sr, 2, 32, {}, 0)))
        w->writeFromAudioSampleBuffer (all, 0, total);
    std::cout << "書いた: " << out.getFullPathName() << "\n";

    // DAW に保存する中身(ホストの包みごと)。中に Link の JSON と音符があるか
    juce::MemoryBlock state;
    inst->getStateInformation (state);
    const auto raw = state.toString();
    std::cout << "保存の中身: " << state.getSize() << " バイト、Link の JSON " << (raw.contains ("physpiano-link/1") ? "あり" : "なし")
              << "、音符の項目 " << (raw.contains ("\"key\"") ? "あり" : "なし") << "\n";
    const auto savePath = arg (a, "--save-state", "");
    if (savePath.isNotEmpty())
    {
        juce::File (savePath).replaceWithData (state.getData(), state.getSize());
        std::cout << "保存した: " << savePath << "\n";
    }

    inst->releaseResources();
    inst.reset();
    return 0;
}
