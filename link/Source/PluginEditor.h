// Link の窓。エンジンにつながったら、エンジンが配っているエディタ(editor/dist)を窓の中に出す(WebView2)。
// 上の細い帯に状態(エンジン・サンプルレート・テンポのずれ)、TAKE のチップ(DAW のトラックへドラッグで渡す。§6.2)、
// LIVE / MUTED、「BROWSER」(ふつうのブラウザで開く)。
// まだつながっていない間・WebView2 が使えないときは、状態の表と「START ENGINE」を出す。
// 見た目はエディタと同じ(モノクロ + 赤 1 色、角ばった細い線、短い英語の大文字)。

#pragma once

#include "PluginProcessor.h"

#include <juce_gui_extra/juce_gui_extra.h>

namespace physpiano
{

/** TAKE のチップ(docs/app_design.md §6.2)。EXPORT TAKE → 進み具合 → つかんで DAW のトラックへドラッグ(版が古ければ OLD) */
class TakeChip : public juce::Component, public juce::SettableTooltipClient
{
public:
    explicit TakeChip (LinkProcessor& p) : proc (p) {}

    /** 0.25 秒ごとに窓から: エンジンの状態と、テンポがずれている警告 */
    void update (const EngineInfo& info, bool tempoWarn);

    void paint (juce::Graphics&) override;
    void mouseDown (const juce::MouseEvent&) override;
    void mouseDrag (const juce::MouseEvent&) override;
    void mouseUp (const juce::MouseEvent&) override;

private:
    bool isOld() const { return take.state == "done" && currentRev >= 0 && take.rev != currentRev; }
    bool canDrag() const { return take.state == "done" && juce::File (take.path).existsAsFile(); }
    void start();
    void showMenu();

    LinkProcessor& proc;
    TakeInfo take;
    juce::int64 currentRev = -1;
    bool connected = false, tempoWarn = false;
    double requestedMs = -1.0e9; // 押した時刻(エンジンの状態が変わるまで「TAKE …」と出す)
    bool dragging = false;
};

class LinkEditor : public juce::AudioProcessorEditor, private juce::Timer
{
public:
    explicit LinkEditor (LinkProcessor&);
    ~LinkEditor() override;

    void paint (juce::Graphics&) override;
    void resized() override;

private:
    void timerCallback() override;
    /** つながったらエディタを読み込む。エンジンが起動し直して URL(port・token)が変わったら読み直す */
    void updateWeb();
    juce::String engineText (bool& warn) const;
    juce::Rectangle<int> stripArea() const { return getLocalBounds().removeFromTop (stripHeight); }

    static constexpr int stripHeight = 28;

    LinkProcessor& proc;
    juce::TextButton browserButton { "BROWSER" };
    juce::TextButton startButton { "START ENGINE" };
    juce::TextButton muteButton { "LIVE" };
    TakeChip takeChip { proc };
    juce::TooltipWindow tooltips { this, 400 };
    std::unique_ptr<juce::LookAndFeel_V4> look;
    std::unique_ptr<juce::WebBrowserComponent> web;
    bool webAvailable = true;
    juce::String loadedUrl;
    bool sizeReady = false;      // 最初の setSize が済んだ(それまでの resized で大きさを覚えない)
    EngineInfo info;

    JUCE_DECLARE_NON_COPYABLE_WITH_LEAK_DETECTOR (LinkEditor)
};

} // namespace physpiano
