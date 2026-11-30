// Link の窓。エンジンにつながったら、エンジンが配っているエディタ(editor/dist)を窓の中に出す(WebView2)。
// 上の細い帯に状態(エンジン・サンプルレート・テンポのずれ)と「BROWSER」(ふつうのブラウザで開く)。
// まだつながっていない間・WebView2 が使えないときは、状態の表と「START ENGINE」を出す。
// 見た目はエディタと同じ(モノクロ + 赤 1 色、角ばった細い線、短い英語の大文字)。

#pragma once

#include "PluginProcessor.h"

#include <juce_gui_extra/juce_gui_extra.h>

namespace physpiano
{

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
    std::unique_ptr<juce::LookAndFeel_V4> look;
    std::unique_ptr<juce::WebBrowserComponent> web;
    bool webAvailable = true;
    juce::String loadedUrl;
    bool sizeReady = false;      // 最初の setSize が済んだ(それまでの resized で大きさを覚えない)
    EngineInfo info;

    JUCE_DECLARE_NON_COPYABLE_WITH_LEAK_DETECTOR (LinkEditor)
};

} // namespace physpiano
