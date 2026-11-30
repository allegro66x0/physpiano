# physpiano Link: DAW のトラックに挿す薄いプラグイン(docs/app_design.md §6・§6.1)。Windows は VST3、Mac は VST3 と AU。
# エンジンが共有バッファに書いた音を、DAW の再生位置に合わせて出す。プロジェクトは DAW のソングに保存する。
#
# Windows: cmake -S link -B link/build -G "Visual Studio 18 2026" -A x64
#          cmake --build link/build --config Release --target PhyspianoLink_VST3
#          → link/build/PhyspianoLink_artefacts/Release/VST3/physpiano Link.vst3
# Mac:     cmake -S link -B link/build -DCMAKE_BUILD_TYPE=Release && cmake --build link/build --target PhyspianoLink_All -j 8
#          → ~/Library/Audio/Plug-Ins/VST3 と Components に写る(COPY_PLUGIN_AFTER_BUILD)
# (tools/install_windows.ps1・tools/install_mac.sh がこれをする)
#
# JUCE は AGPLv3 で使う(ソースを公開する)。-DJUCE_DIR=... があればそれを、なければ(Windows は C:/JUCE を探してから)
# GitHub から JUCE 8.0.14 を取ってくる。

cmake_minimum_required(VERSION 3.22)
project(PhyspianoLink VERSION 0.1.0 LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")

if(NOT JUCE_DIR AND WIN32 AND EXISTS "C:/JUCE/CMakeLists.txt")
    set(JUCE_DIR "C:/JUCE")
endif()
set(JUCE_DIR "${JUCE_DIR}" CACHE PATH "JUCE の場所(空なら GitHub から取ってくる)")

if(WIN32)
    # 窓の中にエディタを出すのに WebView2 の SDK(NuGet の Microsoft.Web.WebView2)が要る。
    # link/third_party/ に展開しておく(git には入れない。tools/install_windows.ps1 が取ってくる)。ローダーは静的リンクなので DLL は配らなくてよい
    set(JUCE_WEBVIEW2_PACKAGE_LOCATION "${CMAKE_CURRENT_SOURCE_DIR}/third_party" CACHE PATH "WebView2 SDK を展開した場所")
endif()

if(JUCE_DIR)
    add_subdirectory(${JUCE_DIR} JUCE)
else()
    include(FetchContent)
    FetchContent_Declare(JUCE
        GIT_REPOSITORY https://github.com/juce-framework/JUCE.git
        GIT_TAG 8.0.14
        GIT_SHALLOW TRUE)
    FetchContent_MakeAvailable(JUCE)
endif()

if(APPLE)
    set(link_formats VST3 AU)
    set(link_copy TRUE)        # ~/Library/Audio/Plug-Ins に写す(管理者の権限は要らない)
    set(link_webview2)
else()
    set(link_formats VST3)
    set(link_copy FALSE)       # Windows の VST3 の場所は管理者の権限が要るので、インストールの手順で写す
    set(link_webview2 NEEDS_WEBVIEW2 TRUE)
endif()

juce_add_plugin(PhyspianoLink
    COMPANY_NAME "physpiano"
    COMPANY_WEBSITE "https://github.com/allegro66x0/physpiano"
    BUNDLE_ID "io.github.allegro66x0.physpiano.link"
    PLUGIN_MANUFACTURER_CODE Phpn
    PLUGIN_CODE PpLk
    FORMATS ${link_formats}
    PRODUCT_NAME "physpiano Link"
    DESCRIPTION "physpiano のエンジンが作った音を DAW の再生位置に合わせて出す"
    IS_SYNTH TRUE
    NEEDS_MIDI_INPUT FALSE
    NEEDS_MIDI_OUTPUT FALSE
    IS_MIDI_EFFECT FALSE
    EDITOR_WANTS_KEYBOARD_FOCUS TRUE
    ${link_webview2}
    COPY_PLUGIN_AFTER_BUILD ${link_copy}
    VST3_CATEGORIES Instrument Synth
    AU_MAIN_TYPE kAudioUnitType_MusicDevice)

target_sources(PhyspianoLink PRIVATE
    Source/PluginProcessor.cpp
    Source/PluginEditor.cpp
    Source/SharedBuffer.cpp
    Source/EngineClient.cpp)

target_compile_definitions(PhyspianoLink PUBLIC
    JUCE_WEB_BROWSER=1
    $<$<BOOL:${WIN32}>:JUCE_USE_WIN_WEBVIEW2_WITH_STATIC_LINKING=1>
    JUCE_USE_CURL=0
    JUCE_VST3_CAN_REPLACE_VST2=0
    JUCE_STRICT_REFCOUNTEDPOINTER=1)

# ソースは UTF-8(日本語のコメントがある)。MSVC は既定で Shift-JIS として読むので /utf-8 を付ける
if(MSVC)
    target_compile_options(PhyspianoLink PRIVATE /utf-8)
endif()

target_link_libraries(PhyspianoLink
    PRIVATE
        juce::juce_audio_utils
        juce::juce_audio_processors
        juce::juce_gui_basics
        juce::juce_gui_extra
        juce::juce_core
    PUBLIC
        juce::juce_recommended_config_flags
        juce::juce_recommended_warning_flags)

# 確かめる用の小さい VST3 ホスト(DAW なしで Link を動かして wav に書く)。Tools/LinkHost.cpp
juce_add_console_app(LinkHost PRODUCT_NAME "LinkHost")
target_sources(LinkHost PRIVATE Tools/LinkHost.cpp)
target_compile_definitions(LinkHost PRIVATE JUCE_PLUGINHOST_VST3=1 JUCE_WEB_BROWSER=0 JUCE_USE_CURL=0)
if(MSVC)
    target_compile_options(LinkHost PRIVATE /utf-8)
endif()
target_link_libraries(LinkHost PRIVATE juce::juce_audio_processors juce::juce_audio_formats juce::juce_audio_utils
    PUBLIC juce::juce_recommended_config_flags)
