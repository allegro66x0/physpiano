#include "SharedBuffer.h"

#include <atomic>
#include <cmath>
#include <cstring>

namespace physpiano
{

namespace
{
    // マップしたメモリの上の数を atomic に読む・書く(C++20 の atomic_ref)
    template <typename T> T loadAcquire (T* p) noexcept { return std::atomic_ref<T> (*p).load (std::memory_order_acquire); }
    template <typename T> void storeRelease (T* p, T v) noexcept { std::atomic_ref<T> (*p).store (v, std::memory_order_release); }
}

std::unique_ptr<SharedBuffer> SharedBuffer::open (const juce::File& f)
{
    if (! f.existsAsFile())
        return nullptr;
    auto m = std::make_unique<juce::MemoryMappedFile> (f, juce::MemoryMappedFile::readWrite, false);
    if (m->getData() == nullptr || m->getSize() < static_cast<std::size_t> (blockTableOffset))
        return nullptr;
    if (std::memcmp (m->getData(), "PPBF", 4) != 0)
        return nullptr;
    auto b = std::unique_ptr<SharedBuffer> (new SharedBuffer (f, std::move (m)));
    if (b->size < b->audioOffset())
        return nullptr;
    return b;
}

SharedBuffer::SharedBuffer (const juce::File& f, std::unique_ptr<juce::MemoryMappedFile> m)
    : file (f), map (std::move (m)), size (map->getSize())
{
}

std::uint32_t SharedBuffer::getSampleRate() const noexcept { return *at<std::uint32_t> (8); }
std::uint64_t SharedBuffer::getFrames() const noexcept { return *at<std::uint64_t> (16); }
std::uint64_t SharedBuffer::getGeneration() const noexcept { return *at<std::uint64_t> (32); }
std::uint32_t SharedBuffer::blockFrames() const noexcept { return juce::jmax<std::uint32_t> (1, *at<std::uint32_t> (24)); }

std::uint64_t SharedBuffer::numBlocks() const noexcept
{
    const auto bf = blockFrames();
    return (getFrames() + bf - 1) / bf;
}

std::size_t SharedBuffer::audioOffset() const noexcept
{
    const auto end = static_cast<std::size_t> (blockTableOffset) + 8 * static_cast<std::size_t> (numBlocks());
    return (end + 4095) / 4096 * 4096;
}

void SharedBuffer::writeStatus (const LinkStatus& s) noexcept
{
    auto* seq = at<std::uint32_t> (statusOffset);
    const auto v = std::atomic_ref<std::uint32_t> (*seq).load (std::memory_order_relaxed);
    storeRelease (seq, v | 1u);                      // 書く前に奇数
    std::atomic_thread_fence (std::memory_order_release);
    *at<std::uint32_t> (statusOffset + 4) = 1;       // 版
    *at<std::uint32_t> (statusOffset + 8) = s.playing ? 1u : 0u;
    *at<std::uint32_t> (statusOffset + 12) = s.offline ? 1u : 0u;
    *at<std::uint32_t> (statusOffset + 16) = s.sampleRate;
    *at<double> (statusOffset + 24) = s.ppq;
    *at<double> (statusOffset + 32) = s.bpm;
    *at<double> (statusOffset + 40) = s.wallTime;
    *at<std::uint64_t> (statusOffset + 48) = ++heartbeat;
    *at<double> (statusOffset + 56) = s.needStart;
    *at<double> (statusOffset + 64) = s.needEnd;
    std::atomic_thread_fence (std::memory_order_release);
    storeRelease (seq, (v | 1u) + 1u);               // 書いたら偶数
}

void SharedBuffer::reloadTempo() noexcept
{
    auto* hseq = at<std::uint64_t> (56);
    for (int attempt = 0; attempt < 4; ++attempt)
    {
        const auto s0 = loadAcquire (hseq);
        if ((s0 & 1u) != 0)
            continue;
        if (s0 == tempoSeq)
            return;
        const auto n = juce::jlimit<std::uint32_t> (0, maxTempoPoints, *at<std::uint32_t> (headerTempoOffset));
        std::memcpy (tempo.data(), at<double> (headerTempoOffset + 8), sizeof (double) * 3 * n);
        std::atomic_thread_fence (std::memory_order_acquire);
        if (loadAcquire (hseq) == s0)
        {
            tempoCount = static_cast<int> (n);
            tempoSeq = s0;
            return;
        }
    }
}

double SharedBuffer::beatToSeconds (double beat) noexcept
{
    reloadTempo();
    if (tempoCount <= 0)
        return beat * 0.5; // テンポ表がまだない(120 bpm とみなす)
    int g = 0;
    for (int i = 0; i < tempoCount; ++i)
        if (tempo[(size_t) i * 3] <= beat)
            g = i;
    const double b0 = tempo[(size_t) g * 3], s0 = tempo[(size_t) g * 3 + 1], bpm = tempo[(size_t) g * 3 + 2];
    return s0 + (beat - b0) * 60.0 / juce::jmax (1.0e-6, bpm);
}

ReadResult SharedBuffer::read (std::int64_t startSample, int numSamples, float* left, float* right) noexcept
{
    ReadResult r;
    const auto frames = static_cast<std::int64_t> (getFrames());
    const auto bf = static_cast<std::int64_t> (blockFrames());
    const auto* audio = at<float> (audioOffset());
    int done = 0;
    while (done < numSamples)
    {
        const auto pos = startSample + done;
        const int remainingInBlock = pos < 0 ? (int) juce::jmin<std::int64_t> (-pos, numSamples - done)
                                             : (int) (bf - (pos % bf));
        const int n = juce::jmin (numSamples - done, remainingInBlock);
        bool wrote = false;
        if (pos >= 0 && pos < frames)
        {
            const auto blk = pos / bf;
            auto* seqp = at<std::uint32_t> (blockTableOffset + (std::size_t) blk * 8);
            const auto* statep = at<std::uint8_t> (blockTableOffset + (std::size_t) blk * 8 + 4);
            const auto s0 = loadAcquire (seqp);
            const auto st = static_cast<BlockState> (*statep);
            if ((s0 & 1u) == 0 && st != BlockState::empty)
            {
                const auto avail = (int) juce::jmin<std::int64_t> (n, frames - pos);
                const float* src = audio + pos * 2;
                for (int i = 0; i < avail; ++i)
                {
                    left[done + i] = src[i * 2];
                    right[done + i] = src[i * 2 + 1];
                }
                for (int i = avail; i < n; ++i)
                    left[done + i] = right[done + i] = 0.0f;
                std::atomic_thread_fence (std::memory_order_acquire);
                if (loadAcquire (seqp) == s0)
                {
                    wrote = true;
                    if (st != BlockState::final)
                        r.allFinal = false;
                }
            }
            else
                r.allFinal = false;
        }
        if (! wrote)
            for (int i = 0; i < n; ++i)
                left[done + i] = right[done + i] = 0.0f;
        done += n;
    }
    r.ok = true;
    return r;
}

bool SharedBuffer::isFinal (std::int64_t startSample, int numSamples) noexcept
{
    const auto frames = static_cast<std::int64_t> (getFrames());
    const auto bf = static_cast<std::int64_t> (blockFrames());
    const auto first = juce::jmax<std::int64_t> (0, startSample) / bf;
    const auto last = juce::jmin<std::int64_t> (frames - 1, startSample + numSamples - 1) / bf;
    for (auto b = first; b <= last; ++b)
    {
        const auto* statep = at<std::uint8_t> (blockTableOffset + (std::size_t) b * 8 + 4);
        if (static_cast<BlockState> (*statep) != BlockState::final)
            return false;
    }
    return true;
}

} // namespace physpiano
