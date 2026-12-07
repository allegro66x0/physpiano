#include "PluginEditor.h"

namespace physpiano
{

namespace
{
    const juce::Colour paper (0xffefefed), ink (0xff111111), dim (0xff8a8a87), hair (0xffc4c4c1), red (0xffd71921);

    /** ボタン: 角ばった細い線 */
    class Look : public juce::LookAndFeel_V4
    {
    public:
        Look()
        {
            setColour (juce::TextButton::buttonColourId, paper);
            setColour (juce::TextButton::textColourOffId, ink);
            setColour (juce::TextButton::textColourOnId, paper);
        }
        void drawButtonBackground (juce::Graphics& g, juce::Button& b, const juce::Colour&, bool over, bool down) override
        {
            auto r = b.getLocalBounds().toFloat().reduced (0.5f);
            g.setColour (down ? ink : paper);
            g.fillRect (r);
            g.setColour (over || down ? ink : hair);
            g.drawRect (r, 1.0f);
        }
        juce::Font getTextButtonFont (juce::TextButton&, int) override
        {
            return juce::Font (juce::FontOptions (11.0f)).withExtraKerningFactor (0.12f);
        }
    };
}

namespace
{
    juce::WebBrowserComponent::Options webOptions()
    {
        using Opts = juce::WebBrowserComponent::Options;
        auto o = Opts {}.withKeepPageLoadedWhenBrowserIsHidden();
#if JUCE_WINDOWS
        // Windows は WebView2(Edge)。Mac は WKWebView(既定のまま)
        o = o.withBackend (Opts::Backend::webview2)
              .withWinWebView2Options (Opts::WinWebView2 {}
                                           // エディタの設定(localStorage など)はここに残る
                                           .withUserDataFolder (EngineClient::appDataDir().getChildFile ("webview"))
                                           .withBackgroundColour (paper));
#endif
        return o;
    }
}

LinkEditor::LinkEditor (LinkProcessor& p) : AudioProcessorEditor (&p), proc (p)
{
    look = std::make_unique<Look>();
    setLookAndFeel (look.get());
    addAndMakeVisible (browserButton);
    addAndMakeVisible (startButton);
    browserButton.onClick = [this] { proc.getClient().showEditor(); };
    startButton.onClick = [this] { proc.getClient().startEngine(); };
    addAndMakeVisible (takeChip);
    addAndMakeVisible (muteButton);
    muteButton.setTooltip ("LIVE: play the engine's sound. MUTED: output silence and don't wait in bounces "
                           "(use after placing a TAKE on a track, so it doesn't sound twice)");
    muteButton.onClick = [this]
    {
        proc.muted.store (! proc.muted.load());
        timerCallback();
    };
    proc.getClient().wantEngine(); // 窓を開いた: エンジンがいなければ起動する

    webAvailable = juce::WebBrowserComponent::areOptionsSupported (webOptions());
    if (! webAvailable)
        EngineClient::log ("WebView2 is not available; the editor opens in the browser only");

    setResizable (true, true);
    setResizeLimits (720, 420, 8192, 8192);
    int w = proc.editorWidth.load(), h = proc.editorHeight.load();
    if (w <= 0 || h <= 0)
    {
        // 初めて開くとき: 画面(作業領域)の 9 割くらい。エディタは広いほど見やすい
        juce::Rectangle<int> area (1600, 1000);
        if (const auto* d = juce::Desktop::getInstance().getDisplays().getPrimaryDisplay())
            area = d->userBounds.toNearestInt();
        w = juce::jmax (1280, juce::roundToInt (area.getWidth() * 0.9));
        h = juce::jmax (780, juce::roundToInt (area.getHeight() * 0.85));
    }
    setSize (w, h);
    sizeReady = true;
    startTimerHz (4);
    timerCallback();
}

LinkEditor::~LinkEditor()
{
    web.reset();
    setLookAndFeel (nullptr);
}

void LinkEditor::timerCallback()
{
    info = proc.getClient().getInfo();
    const bool startWas = startButton.isVisible();
    startButton.setVisible (! info.connected);
    browserButton.setEnabled (info.connected);
    updateWeb();
    const bool m = proc.muted.load();
    muteButton.setButtonText (m ? "MUTED" : "LIVE");
    muteButton.setColour (juce::TextButton::textColourOffId, m ? red : ink);
    takeChip.update (info, proc.getFlags().tempoMismatch.load());
    if (startWas != startButton.isVisible())
        resized();
    repaint (stripArea());
    if (web == nullptr || ! web->isVisible())
        repaint();
}

void LinkEditor::updateWeb()
{
    if (! webAvailable)
        return;
    const auto url = info.editorUrl();
    // 一度読み込んだら、つながりが一瞬切れても消さない(エディタは自分でつなぎ直す)。URL が変わったときだけ読み直す
    if (url.isEmpty() || url == loadedUrl)
        return;
    if (web == nullptr)
    {
        web = std::make_unique<juce::WebBrowserComponent> (webOptions());
        addAndMakeVisible (*web);
    }
    loadedUrl = url;
    EngineClient::log ("editor: loading in the window (port " + juce::String (info.port) + ")");
    web->goToURL (url);
    resized();
}

void LinkEditor::resized()
{
    if (sizeReady)
    {
        proc.editorWidth.store (getWidth());
        proc.editorHeight.store (getHeight());
    }

    auto strip = getLocalBounds().removeFromTop (stripHeight).reduced (8, 4);
    browserButton.setBounds (strip.removeFromRight (78));
    strip.removeFromRight (6);
    if (startButton.isVisible())
    {
        startButton.setBounds (strip.removeFromRight (104));
        strip.removeFromRight (6);
    }
    muteButton.setBounds (strip.removeFromRight (62));
    strip.removeFromRight (6);
    takeChip.setBounds (strip.removeFromRight (230));

    if (web != nullptr)
        web->setBounds (getLocalBounds().withTrimmedTop (stripHeight));
}

juce::String LinkEditor::engineText (bool& warn) const
{
    warn = false;
    if (info.checking)
        return "searching";
    if (info.starting && ! info.connected)
        return "starting the engine (" + juce::String (info.startingS) + " s)";
    warn = true;
    if (! info.engineFound)
        return "not running";
    if (! info.connected)
        return "not responding";
    if (info.otherLinkActive)
        return "used by another Link";
    warn = false;
    if (! info.attached)
        return "connecting";
    return juce::String ("connected")
           + (info.pending > 0 ? " · rendering " + juce::String (info.pending)
                                     + (info.etaS >= 0 ? " (" + juce::String (info.etaS, 1) + "s)" : "")
                               : "");
}

void LinkEditor::paint (juce::Graphics& g)
{
    g.fillAll (paper);
    const auto& f = proc.getFlags();
    const auto host = proc.getHostSampleRate();

    // ---- 上の帯: PHYSPIANO LINK ●  状態 ----
    auto strip = stripArea();
    g.setColour (hair);
    g.fillRect (strip.removeFromBottom (1));
    strip = strip.reduced (10, 0);
    g.setColour (ink);
    g.setFont (juce::Font (juce::FontOptions (11.5f, juce::Font::bold)).withExtraKerningFactor (0.12f));
    const juce::String title ("PHYSPIANO LINK");
    const auto tw = (int) std::ceil (juce::GlyphArrangement::getStringWidth (g.getCurrentFont(), title));
    g.drawText (title, strip.removeFromLeft (tw + 2), juce::Justification::centredLeft);
    g.setColour (red);
    g.fillEllipse ((float) strip.getX() + 5.0f, (float) strip.getCentreY() - 2.5f, 5.0f, 5.0f);
    strip.removeFromLeft (20);

    bool warn = false;
    auto status = engineText (warn);
    if (f.sampleRateMismatch.load())
    {
        status << "  ·  SR DAW " << juce::String (host, 0) << " / engine " << juce::String ((int) info.sampleRate);
        warn = true;
    }
    if (f.tempoMismatch.load())
    {
        status << "  ·  TEMPO DAW " << juce::String (f.hostBpm.load(), 2) << " / project " << juce::String (f.projectBpm.load(), 2);
        warn = true;
    }
    if (f.bounceTimeout.load())
    {
        status << "  ·  BOUNCE timed out";
        warn = true;
    }
    if (info.error.isNotEmpty())
    {
        status << "  ·  " << info.error;
        warn = true;
    }
    const int right = takeChip.getX() - 10;
    g.setColour (warn ? red : dim);
    g.setFont (juce::Font (juce::FontOptions (11.0f)).withExtraKerningFactor (0.04f));
    g.drawText (status, strip.withRight (juce::jmax (strip.getX(), right)), juce::Justification::centredLeft, true);

    if (web != nullptr && web->isVisible())
        return;

    // ---- エディタがまだ出ていない間: 状態の表 ----
    auto r = getLocalBounds().withTrimmedTop (stripHeight).reduced (24, 20);
    auto row = [&] (const juce::String& label, const juce::String& value, bool bad)
    {
        auto line = r.removeFromTop (20);
        g.setFont (juce::Font (juce::FontOptions (10.5f)).withExtraKerningFactor (0.14f));
        g.setColour (dim);
        g.drawText (label, line.removeFromLeft (110), juce::Justification::centredLeft);
        g.setFont (juce::Font (juce::FontOptions (12.0f)));
        g.setColour (bad ? red : ink);
        g.drawText (value, line, juce::Justification::centredLeft, true);
    };
    bool engineWarn = false;
    row ("ENGINE", engineText (engineWarn), engineWarn);
    row ("PROJECT", info.projectId.isNotEmpty() ? info.projectId.substring (0, 8) + " · rev " + juce::String (info.rev) : "-", false);
    row ("SAMPLE RATE", host > 0 ? juce::String (host, 0) + " Hz" : "-", f.sampleRateMismatch.load());
    row ("POSITION", f.playing.load() ? "playing · beat " + juce::String (f.ppq.load(), 2) : "stopped", false);
    r.removeFromTop (10);
    g.setColour (dim);
    g.setFont (juce::Font (juce::FontOptions (11.0f)));
    g.drawText (webAvailable ? "The editor appears here once the engine is connected."
                             : "WebView2 is not available. Use BROWSER to open the editor.",
                r.removeFromTop (18), juce::Justification::centredLeft, true);
}

// ---------------------------------------------------------------------------- TAKE のチップ

void TakeChip::update (const EngineInfo& info, bool warn)
{
    const auto before = std::make_tuple (take.state, take.fraction, take.rev, currentRev, connected, tempoWarn, take.path);
    connected = info.connected && info.attached;
    take = info.take;
    currentRev = info.rev;
    tempoWarn = warn;
    if (take.state != "idle")
        requestedMs = -1.0e9; // エンジンが動き始めた(か終わった)
    setTooltip (take.state == "error" ? "TAKE failed: " + take.error
                : take.state == "done" ? "Drag to a track in the DAW. Right-click: show in folder / copy path / export again"
                                         + juce::String (isOld() ? ". OLD: the project changed after this take (click to export again)" : "")
                                       : "Export the song as a wav to drag into a DAW track (Ctrl+Shift+E in the editor)");
    if (before != std::make_tuple (take.state, take.fraction, take.rev, currentRev, connected, tempoWarn, take.path))
        repaint();
}

void TakeChip::start()
{
    if (! connected || take.state == "rendering")
        return;
    requestedMs = juce::Time::getMillisecondCounterHiRes();
    proc.getClient().startTake (proc.getTrackName());
    repaint();
}

void TakeChip::paint (juce::Graphics& g)
{
    auto r = getLocalBounds().toFloat().reduced (0.5f);
    const bool waiting = juce::Time::getMillisecondCounterHiRes() - requestedMs < 3000.0;
    const bool rendering = take.state == "rendering" || waiting;
    const bool done = take.state == "done" && ! waiting;
    const bool bad = take.state == "error" && ! waiting;

    g.setColour (paper);
    g.fillRect (r);
    if (rendering)
    {
        g.setColour (hair);
        g.fillRect (r.withWidth (r.getWidth() * (float) juce::jlimit (0.0, 1.0, take.state == "rendering" ? take.fraction : 0.0)));
    }
    g.setColour (bad ? red : (isMouseOver() || dragging) ? ink : hair);
    g.drawRect (r, 1.0f);

    auto t = getLocalBounds().reduced (8, 0);
    juce::String text;
    if (rendering)
        text = take.state == "rendering" ? "TAKE " + juce::String (juce::roundToInt (take.fraction * 100.0)) + "%" : "TAKE ...";
    else if (done)
    {
        // つかむところ(3 本の線)
        g.setColour (ink);
        const float x = (float) t.getX(), cy = (float) t.getCentreY();
        for (int i = -1; i <= 1; ++i)
            g.fillRect (x, cy + (float) i * 3.0f - 0.5f, 8.0f, 1.0f);
        t.removeFromLeft (14);
        const auto s = juce::roundToInt (take.seconds());
        text = "TAKE r" + juce::String (take.rev) + " · BAR " + juce::String (juce::jmax (1, take.bar)) + " · "
               + juce::String (s / 60) + ":" + juce::String (s % 60).paddedLeft ('0', 2);
    }
    else
        text = "EXPORT TAKE";

    if (tempoWarn && done)
    {
        g.setColour (red);
        g.fillEllipse ((float) t.getRight() - 5.0f, (float) t.getCentreY() - 2.5f, 5.0f, 5.0f);
        t.removeFromRight (10);
    }
    if (isOld())
    {
        g.setColour (red);
        g.setFont (juce::Font (juce::FontOptions (10.5f, juce::Font::bold)).withExtraKerningFactor (0.12f));
        g.drawText ("OLD", t.removeFromRight (28), juce::Justification::centredRight);
    }
    g.setColour (! connected ? dim : bad ? red : ink);
    g.setFont (juce::Font (juce::FontOptions (11.0f)).withExtraKerningFactor (0.08f));
    g.drawText (text, t, done ? juce::Justification::centredLeft : juce::Justification::centred, true);
}

void TakeChip::mouseDown (const juce::MouseEvent& e)
{
    dragging = false;
    if (e.mods.isPopupMenu())
        showMenu();
}

void TakeChip::mouseDrag (const juce::MouseEvent& e)
{
    // 4 px 動いたら、書き出した wav を OS のドラッグ&ドロップで出す(WebView の外から。§6.2)
    if (dragging || e.mods.isPopupMenu() || e.getDistanceFromDragStart() < 4 || ! canDrag())
        return;
    dragging = true;
    repaint();
    juce::DragAndDropContainer::performExternalDragDropOfFiles ({ take.path }, false, this,
                                                                [safe = juce::Component::SafePointer<TakeChip> (this)]
                                                                {
                                                                    if (safe != nullptr)
                                                                    {
                                                                        safe->dragging = false;
                                                                        safe->repaint();
                                                                    }
                                                                });
}

void TakeChip::mouseUp (const juce::MouseEvent& e)
{
    if (e.mods.isPopupMenu() || dragging || e.getDistanceFromDragStart() >= 4)
        return;
    // 押しただけ: まだないか失敗したなら書く。古い(OLD)なら書き直す。できていて新しければ何もしない(ドラッグで使う)
    if (take.state == "idle" || take.state == "error" || isOld())
        start();
}

void TakeChip::showMenu()
{
    juce::PopupMenu m;
    const bool has = juce::File (take.path).existsAsFile();
#if JUCE_MAC
    m.addItem (1, "Show in Finder", has);
#else
    m.addItem (1, "Show in Explorer", has);
#endif
    m.addItem (2, "Copy path", take.path.isNotEmpty());
    m.addSeparator();
    m.addItem (3, "Export again", connected && take.state != "rendering");
    m.showMenuAsync (juce::PopupMenu::Options().withTargetComponent (this),
                     [safe = juce::Component::SafePointer<TakeChip> (this)] (int id)
                     {
                         if (safe == nullptr)
                             return;
                         if (id == 1)
                             juce::File (safe->take.path).revealToUser();
                         else if (id == 2)
                             juce::SystemClipboard::copyTextToClipboard (safe->take.path);
                         else if (id == 3)
                             safe->start();
                     });
}

} // namespace physpiano
