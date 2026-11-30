// 共有バッファ(docs/app_design.md §6.1)。エンジンが書いた音を読み、Link の状態(DAW の再生位置など)を書く。
// 開く・閉じるはリアルタイムでないスレッドで。read / writeStatus はオーディオのスレッドから呼んでよい
// (メモリを確保しない・待たない。バウンス中の待ちだけは呼ぶ側が決める)。

#pragma once

#include <juce_core/juce_core.h>

#include <array>
#include <atomic>
#include <cstdint>
#include <memory>

namespace physpiano
{

/** ブロックの状態(§5) */
enum class BlockState : std::uint8_t { empty = 0, draft = 1, final = 2, stale = 3 };

struct LinkStatus
{
    bool playing = false;
    bool offline = false;
    std::uint32_t sampleRate = 0;
    double ppq = 0.0;
    double bpm = 0.0;
    double wallTime = 0.0;
    double needStart = -1.0;
    double needEnd = -1.0;
};

/** バッファを読んだ結果 */
struct ReadResult
{
    bool ok = false;          // 音を書けた(一部が無音でも)
    bool allFinal = true;     // 読んだブロックがすべて本番
    bool sampleRateMismatch = false;
};

class SharedBuffer
{
public:
    static constexpr int headerTempoOffset = 64;
    static constexpr int maxTempoPoints = 256;
    static constexpr int statusOffset = 7168;
    static constexpr int blockTableOffset = 8192;

    /** ファイルを開く(読み書き)。だめなら nullptr */
    static std::unique_ptr<SharedBuffer> open (const juce::File& file);

    const juce::File& getFile() const noexcept { return file; }
    std::uint32_t getSampleRate() const noexcept;
    std::uint64_t getFrames() const noexcept;
    std::uint64_t getGeneration() const noexcept;

    /** Link の状態を書く(seqlock)。heartbeat はここで +1 */
    void writeStatus (const LinkStatus& s) noexcept;

    /** 拍 → 秒(テンポ表。表を読み直すのは header_seq が変わったときだけ) */
    double beatToSeconds (double beat) noexcept;

    /** startSample から numSamples だけ out(2ch)に書く。無いところ・空のブロック・読み途中のブロックは無音 */
    ReadResult read (std::int64_t startSample, int numSamples, float* left, float* right) noexcept;

    /** その区間のブロックがすべて本番か(バウンスの待ちに使う) */
    bool isFinal (std::int64_t startSample, int numSamples) noexcept;

private:
    explicit SharedBuffer (const juce::File& f, std::unique_ptr<juce::MemoryMappedFile> m);

    template <typename T> T* at (std::size_t offset) const noexcept
    {
        return reinterpret_cast<T*> (static_cast<char*> (map->getData()) + offset);
    }
    std::uint32_t blockFrames() const noexcept;
    std::uint64_t numBlocks() const noexcept;
    std::size_t audioOffset() const noexcept;
    void reloadTempo() noexcept;

    juce::File file;
    std::unique_ptr<juce::MemoryMappedFile> map;
    std::size_t size = 0;
    std::uint64_t heartbeat = 0;

    // テンポ表の写し(オーディオのスレッドだけが触る)
    std::uint64_t tempoSeq = ~0ull;
    int tempoCount = 0;
    std::array<double, maxTempoPoints * 3> tempo {};
};

} // namespace physpiano
