# physpiano の開発メモ

研究用のスクリプト(`piano.py` まわり)・音色のつまみ・エンジンの中身。使う人向けの説明は [README](../README.md) と [INSTALL](../INSTALL.md)、
画面とエンジンと Link の設計は [app_design.md](app_design.md)。

## 研究用のスクリプトだけ使う

```
git clone https://github.com/allegro66x0/physpiano.git
cd physpiano
python -m pip install -r requirements.txt
python demo.py        # 初回は numba のコンパイルで数十秒かかる
```

MIDI ファイルはリポジトリに入れていない(例: アラベスクは手元の `arabesq1.mid` を使う)。

差分法(FDTD)で、硬い弦 + 非線形フェルトのハンマーを解いて鳴らす。
ゆくゆくは微分音・プリペアドピアノ的な、実験的なピアノ派生音源にする。

```
python demo.py   # out/ に wav を書き出す
python check.py  # 音程・倍音・減衰の数値チェック
```

## 中身(piano.py)

| 部品 | 方式 |
|---|---|
| 弦 | 硬い弦の波動方程式 + 周波数依存の減衰(Bilbao の陽解法)。安定条件ぎりぎりの格子 |
| 音程 | 離散系の固有振動数を解析的に計算して γ を補正 → どの f0 でも ±1 セント以内 |
| ハンマー | 質量 + フェルト F = K·x^α。接触力は離散勾配で陰的に解く(エネルギー的に安定) |
| プリペアド | `Prep`: 地面へのばね・ダンパー(ゴム)、質量(重り)、遊びのある質量(ボルトのビビり) |
| 複弦・駒 | 音域で1〜3本、わずかにデチューン。全弦が共有の駒(質量・ばね・抵抗)につながり、うなりと二段階の減衰が出る |
| 響板 | モード合成(55 Hz〜、0.05 個/Hz)+ 放射効率 + 筐体・蓋の反射 + 部屋(RT60 約 1.3 s)、ステレオ |

## 音色のつまみ

| どこ | つまみ | 効き方 |
|---|---|---|
| `NoteParams(f0, voicing=0.0)` | 整音 | 範囲 −1.5〜+1.5、既定 0(文献どおり)。+ で明るく(+1 で中高音のフェルト ×10、高い倍音の T60 ×1.6)、− で柔らかく(−1 でフェルト ×1/10、高い倍音の T60 ×0.5)。低音ほど控えめに効く |
| `to_audio(..., warmth_db=)`(省くと `body.WARMTH_DB`) | 低音のふくらみ | 100〜300 Hz を持ち上げる量 [dB](既定 3) |
| `to_audio(..., brightness=, wet=, room_size=, lid=, width=)` | 響板・部屋 | 1 kHz より上の傾き、残響の量、部屋の大きさ、蓋、ステレオ幅 |
| `NoteParams(f0, mistune=, mistune_seed=)` / `render_performance(..., tone={"mistune": 2})` / `render_midi.py --mistune 2` / エディタの `instrument.mistune` | 調律の狂い | 0 = 調律したて(複弦のずれ 0.3 倍)、1 = ふつう(既定、以前と同じ)、2 = しばらく調律していない、3〜4 = ホンキートンク。1 より上は複弦のずれが広がり、鍵ごと・弦ごとの決まった乱数のずれが乗る(`strings.string_cents`)。種(`mistune_seed`)でピアノの個体を変える。共鳴弦も同じずれ。聴き比べは `python mistune_lab.py`(`out/tone_lab/mistune/`)、確認は `python tests_mistune.py` |
| `NoteParams(f0, sustain=, detune=, prompt=, strike=, inharm=, hammer_mass=, T60_release=)` / `render_performance(..., tone={...})` | 候補(聴き比べ中) | 余韻の長さ・ユニゾンのずれ・二段減衰の初期の速さ・打弦位置・弦の硬さ(B)・ハンマーの重さの倍率と、ダンパーの T60。既定値なら出力は前とビット単位で同じ(`python tests_tone_knobs.py`)。共鳴弦には効かない |
| `params.TONE_VERSION`(1〜7、既定 7。既定の値は `defaults.py`)/ `NoteParams(f0, tone=, loss2=, hammer2=, hammer_pos2=, beta_H=, strike_spread=, sym_tune2=, hammer_treble5=, two_stage5=, two_stage6=, mid_felt=, inharm_iowa=, remeasure7=, …)` / `render_performance(..., tone={"tone": 1})` / エディタの `instrument.tone.version` | 音色の版 | どれも画面で選べる。7(既定。2026-12-08 から)= 6 のうち UAD Ravel を測って決めた値を Iowa・Salamander だけで測り直した値に(`remeasure7`。違うのは中高音の弦の硬さの C5 と、二段減衰の初期の A#3 だけ。[ravel_free_audit.md](ravel_free_audit.md))。6(12-04〜12-08 の既定)= 5 + 弦ごとの B のばらつき 6 % → 1.5 %・高音の二段減衰をゆるやかに(`two_stage6`)・中音域のフェルト 0.6 倍(`mid_felt`)・低音〜中低音の弦の硬さ B を Steinway B(Iowa)に(`inharm_iowa`)([ruler.md](ruler.md)「版 6」)。5(12-01〜12-04 の既定)= 4 + 高音のフェルト(`hammer_treble5`)+ 音域ごとの二段減衰と高音の狭いユニゾン(`two_stage5`)+ 中高音の弦の硬さ(`inharm5`)・弦ごとの B のばらつき・高い倍音の T60 2 倍。4(11-27〜12-01 の既定)= 弦の減衰の直し + 打弦位置 1/8.6 + 複弦を打つ時刻のずれ 0.15 ms(アタックのピック感を消す) + 共鳴弦の減衰と倍音の周波数の直し。1 = 以前の音(ビット単位で同じ)、2 = 減衰 + ハンマー(フェルトを硬く。腰高になる)、3 = 2 + 時刻のずれ。1つずつ上書きもできる。測定は `python bass_strings.py`・`python balance.py`(`out/tone_lab/balance/`)、確認は `python tests_tone_version.py`・`python tests_versions.py` |
| `body.BOARD`(既定 "v10"。既定の値は `defaults.py`)/ `to_audio(..., board=)` / `render_performance(..., board=)` / エディタの `instrument.tone.board` | 響板の版 | 画面で選べるのは v10・v8・v4・v3・v2・v1(`docs/schema` の enum)。v10(既定。2026-12-08 から)= v4 + Iowa・Salamander だけから作った伝わり方の補正(`V10_FIX`。E5 から上の 1 音ずつの補正は v8 と同じ Iowa の `V6_FIX`)+ 鍵ごとの大きさの整音(`EVEN_DB_V10`。v10 で測り直した表)+ 高音のローパスの C7 を測り直した値に([ruler.md](ruler.md)「響板の補正の作り直し」)。v8(12-04〜12-08 の既定)= v4 + 録音から決めた伝わり方の補正を音域で切り替え(A4 までは v7 = UAD Ravel、E5 から v6m = Iowa の中高域)+ 鍵ごとの大きさの整音。v4(12-01〜12-04 の既定)= v3 の高域の持ち上げを弱め、鍵の底の音・アクションのノイズ・離鍵の音を足したもの([ruler.md](ruler.md))。v3 = モードの山谷と減衰を実物に寄せ、高域の持ち上げと中低音の「ドン」はなし。v1 = 以前の響板、v2 = v3 + 高域の持ち上げ(腰高)。v5・v6・v6m・v7・v9 は候補(画面では選べない。`body.BOARD_SPECS`) |
| `strings.NONLINEAR`(既定 "physical3"。既定の値は `defaults.py`)/ `render_performance(..., nonlinear=)` / `Note.nonlinear` / エディタの `instrument.tone.nonlinear` | 弦の非線形 | 張力の揺れ(ピッチグライド)と縦振動(ファントム倍音)。画面で選べるのは physical3・physical・soft・off・tension・long・both。"physical3"(既定。2026-12-04 から)= 縦の重みは物理どおりの 1、音域の弱め方は `strings.LONG_FADE_PHYS3`(録音に合わせた弱め方の A♯2〜G♯3 を 0.6 倍。A4 から上は縦なし)。"physical"(12-02〜12-04 の既定)= 重み 1、弱め方は `strings.LONG_FADE_SOFT`(A3 まで全量、A3〜A4 で弱めて A4 から上はなし。中高音で縦のモードがピッチのブレたノイズに聞こえたため。聴き比べは `python long_c5_lab.py` → `out/long_c5/`)。"soft"(11-27〜12-02 の既定)= 縦の重み 0.1。"off"(False)= 以前どおりオフ、"tension" / "long" / "both" / `strings.Nonlinear(...)`。弦の計算は 2〜3 倍遅くなる |
| `velocity_to_speed(vel, lo=0.6, hi=5.5)` | タッチの幅 | pp と ff のハンマーの速さ [m/s] |
| `render_performance(..., resonance=1.0)` | 共鳴弦 | ペダルを踏んだときの共鳴の強さ(物理どおり = 1、0 で共鳴なし) |
| `render_performance(..., soft=[(t, 0〜1)])` / `Note(una_corda=)` | ソフトペダル | 打つ弦が減り(3本→2本、2本弦は1本を浅く)、フェルトの柔らかい面で打つ。MIDI の CC67。`render_midi.py --soft 1` で固定 |
| `render_performance(..., sostenuto=[(t, 0〜1)])` | ソステヌートペダル | 踏んだ瞬間に押さえている鍵だけダンパーを上げたまま保持(0.5 以上で踏んでいる)。あとから弾いた鍵はふつうに止まる。離すと、もう押さえていない(かつサスティンも上がっている)鍵のダンパーが降りる。サスティンだけで上がっていた弦はつかまない。MIDI の CC66(`render_midi.py --no-sostenuto` で無効)。確認と例の wav は `python tests_sostenuto.py [--wav]`(`out/sostenuto/`) |

## ファイル

| ファイル | 中身 |
|---|---|
| params.py | 音ごとのパラメータ(ハンマー・弦質量・B・T60。f0 の連続関数) |
| defaults.py | エンジンの既定(音色の版・響板の版・弦の非線形・ストレッチ)。値を書くのはここだけ(起動時に params・body・strings・tuning の名前にコピーする。実行中に変えて試すときはそちらに書く)。既定を変えるときに一緒に直すものの一覧つき |
| strings.py | 複弦の FDTD、ハンマー・プリペアドとの接触、駒の連成。出力 = 駒の力 [N] |
| body.py | 響板(モード合成)・筐体・蓋・部屋。to_audio はステレオを返す(`warmth_db=` で低音のふくらみ) |
| action.py | 打鍵・離鍵の音の部品(アクションのノイズ・鍵の底の音・離鍵の音)の中身。版の中身(spec)→ 音・駒の力の列。版から spec を選ぶこと・キャッシュ・足す位置は body(`action_noise` などと `add_note_parts`)。部品を足す手順は action.py の先頭 |
| analyze.py | 音色の数値チェック(`--tag v2 --ref v1` で比較図) |
| v5_lab.py | 以前(音色の版 4・響板 v3)と今(版 5・響板 v4)の聴き比べ(`out/tone_lab/v5/`) |
| ref_lab.py | 参考の録音(Salamander)と今の physpiano を同じ音・同じ強さで並べる(`out/tone_lab/ref/`。録音は [ruler.md](ruler.md) の手順で落とす。`--source ravel` で手元の音源の書き出しと) |
| ref_midi.py | 手元の音源で鳴らしてもらう MIDI を書き(`write`)、書き出した WAV を単音・曲に切り分ける(ruler.py・ref_lab.py の `--source`) |
| ruler.py | 音の物差し。physpiano の単音と参考のピアノの録音(Salamander)を同じ測り方で測って比べる。使い方は [ruler.md](ruler.md)、確認は `python tests_ruler.py` |
| listen.py | 聴き比べ(`out/ab/index.html`)。legacy/piano_v1.py は凍結した v1 |
| tone_lab.py | 音色のつまみの候補の聴き比べ。`python tone_lab.py` で試し弾き 4 種 × 候補ごとの値を `out/tone_lab/` に書き、`out/tone_lab/index.html` を開いて聴く(数値の目安つき。`--only sustain,detune` で一部だけ) |
| sympathetic.py | 共鳴弦(弾いていない弦を倍音ごとの共振器で表し、駒と双方向に結合)。出力はペダルで増えた分だけ |
| perform.py | 演奏(音の並び + サスティンペダル)を書き出す。`Note(t, f0, vel, dur)`、ペダルは (時刻, 0〜1) |
| midi_io.py / render_midi.py | MIDI(ノート + CC64・CC66・CC67)を読んで書き出す。`python render_midi.py song.mid out.wav --start 0 --end 20` |
| tuning.py | Scala の音律(.scl)と鍵盤の割り当て(.kbm)→ 鍵ごとの周波数。`scales/` に例(12・19・24 平均律、1/4 コンマ・ミーントーン、5 限界の純正律、A4 = 440 Hz の .kbm)。確認は `python tests_tuning.py` |
| stretch_lab.py / tests_stretch.py | ストレッチ調律の測定・聴き比べ(`out/stretch/report.md`)/ 確認 |
| prep_table.py | プリペアドピアノの仕込み表(TOML)→ 鍵ごとの `Prep`。`preps/` に例。確認は `python tests_prep_table.py` |
| tests_speed.py | 高速化の前後で音が変わっていないことの確認と、前後の時間 |
| tests_versions.py / golden/versions.json | 選べる版(響板 v10・v8〜v1・音色の版 7〜1・弦の非線形 7 種、以前の既定の組)の音のゴールデン。保存したプロジェクトが指す版が前と同じ音で鳴ることを、エンジンの書き出しで 1 つずつ比べる(tests_golden.py と同じ数・同じ幅。版はすべて明示するので、既定を上げても変わらない。35 秒ほど)。**選べる版の音をわざと変えたら、聴いて確かめてから `python tests_versions.py --update`** |
| tools/snapshot.py | 整理(音を変えないつもりの変更)の前後で、音がビット単位で同じかを見る。`python tools/snapshot.py save before` → 変更 → `python tools/snapshot.py compare before`(out/snapshot/ に書く。同じ PC で比べる。選べる版と候補の版を、エンジンの書き出し・試聴・下書き、響板の部品ごと、perform で。1 分ほど) |
| tools/run_tests.py | テストをまとめて回す(CI と同じもの + CI に入っていないもの。`--ci`・`--editor`・名前で選ぶ)。出力は UTF-8、かかった時間つき |
| bass_measure.py / bass_strings.py | 低音の倍音ごとの T60・倍音レベル・アタックの帯域の測り方 / 音色の版の聴き比べ(`out/bass_strings/`)と report.md |
| tests_tone_version.py | 音色の版: 既定が版を足す前(3fe7ce3)とビット単位で同じこと、切り替え、版 2・3 の音程・単調な減衰・アタック |
| tests_defaults.py / legacy_defaults.py | 今の既定(版 7・響板 v10・非線形 physical3・ストレッチ 1)の確認 / 以前の既定に戻す `pin()`(以前のコミットとビット単位で比べるテストが頭で呼ぶ) |
| tests_golden.py / golden/default_sound.json | 今の既定の音のゴールデン: エンジンの書き出しで A0〜C8 の pp・ff、ペダルの和音、仕込みの 1 音を鳴らし、音量の時間変化・帯域・左右の相関を比べる(幅つき。7 秒ほど)。**既定の音をわざと変えたら、聴いて確かめてから `python tests_golden.py --update`** |

## 音律(Scala)

```
python render_midi.py song.mid out.wav --scl scales/19edo.scl
python render_midi.py song.mid out.wav --scl scales/ji_5limit.scl --kbm scales/a440.kbm
```

- 鍵の周波数と、共鳴弦の並び(88 鍵 = MIDI 21〜108 のうち鳴る鍵)の両方が音律に合う。ペダルを踏むと、その音律の弦が共鳴する。
- `.kbm` なしなら MIDI 60 = 261.6256 Hz(12 平均律の C4)を 0 段目にして、1鍵 = 1段で並べる(Surge と同じ)。
  12 音の音律を A4 = 440 Hz に合わせたいときは `scales/a440.kbm`。
- `.kbm` で 'x' にした鍵と、16〜5000 Hz の外になる鍵は鳴らさない(とばした数を表示する)。
- Python から: `tu = load_tuning("x.scl", "y.kbm")` → `tu.hz(69)`、共鳴弦は `render_performance(..., string_f0s=render_midi.string_f0s_for(tu))`。

### ストレッチ調律

弦の倍音はインハーモニシティで高めにずれるので、12 平均律の基音ぴったりだと、和音の中で上の音の基音と下の音の倍音がずれてうなる
(とくに低音のオクターブと高音域)。調律師と同じく、オクターブを B に合わせて広げる(`tuning.Stretch`)。

```
python render_midi.py song.mid out.wav                        # 既定で 12 平均律 A4 = 440 Hz にストレッチ 1
python render_midi.py song.mid out.wav --stretch 0            # ストレッチなし
python render_midi.py song.mid out.wav --stretch 0.5 --scl scales/19edo.scl
python stretch_lab.py      # ずれ・うなりの表と聴き比べ(out/stretch/、report.md)
python tests_stretch.py    # 確認
```

- 強さ 0(なし。以前とビット単位で同じ)〜 1(計算どおり。**既定**、`tuning.DEFAULT_STRETCH`。エディタではプロジェクトの `instrument.stretch`)。周波数のゆがみ f → f·2^(c(f)/1200) なので Scala の音律にもかかり、
  基準の鍵(A4 = 440 Hz など)は動かない。共鳴弦の並びも同じストレッチになる。
- オクターブの合わせ方(`rule="mix"`): 低音(C2 以下)は 6:3、C3 は 4:2、C4〜C5 は 4:2 と 2:1 の折衷、C6 から上は 2:1。
  倍音は弦の差分法の格子の固有振動数(書き出した音と 0.1 セント以内)から計算する。
- 強さ 1 のカーブ: A0 −11、C2 −4、C4 −1、C6 +3、C7 +8、C8 +21 セント。実物の Railsback カーブ(A0 で −20〜−30)より
  低音が浅いのは、この弦の低音の B が小さい(A2 で 1.0e-4)ため。
- Python から: `tu = tuning.stretched(tu, 1.0)`(`inharm=` は `NoteParams.inharm` と同じ値に、`fs=` は書き出しの fs に)。

## プリペアドの仕込み表

実物のプリペアドピアノと同じく、鍵ごとに「どこに・何を挟むか」を表に書いて仕込み、あとはふつうに弾く。

```
python render_midi.py song.mid out.wav --prep preps/cage_mid.toml [--scl scales/19edo.scl]
python prep_table.py preps/cage_mid.toml   # 表の中身を鍵ごとに一覧(引数なしでプリセットの一覧)
python prep_table.py --objects-json         # 物体のプリセットの一覧 preps/objects.json を書き出す(画面が読む。PRESETS を変えたら)
python tests_prep_strings.py                # 弦ごとの指定・objects.json・全部の表・仕込んだ音の試聴の確認
```

```toml
name = "ケージ風"
category = "piece"                                 # basic(一般的)/ piece(有名曲風)/ sample(音のサンプル)。省くと basic
summary = "中音域にボルトとゴム"                   # 一覧に出す短い説明(省略可)
presets.loose = { base = "bolt", gap = 6e-5 }      # 自分のプリセット(省略可)
prep = [
  { keys = "D3", object = "bolt", pos = 0.15 },    # pos = 弦の長さに対する割合 x/L(0 = 鍵盤側、1 = 駒)
  { keys = ["F3", 60, "A2-C3"], object = "rubber" },  # 省いた値はプリセットのまま
  { keys = "G4", object = "screw", mass = 6e-3 },  # パラメータを書けば上書き
  { keys = "C4", object = "rubber", strings = [1, 2] },  # 弦を選ぶ(1 から。省くと全弦)
]
```

- 鍵: MIDI 番号、音名(C4 = 60、F#3、Bb2)、範囲(C2-B2、両端を含む)、そのリスト。1つの鍵に何行当たっても全部付く。
- セント付きの鍵(微分音の弦。`docs/app_design.md` §8.13): 音名のあとは `C4+50`・`C4-50`・`D#4+31.6`(`¢`・`c` を付けてもよい)、
  番号のあとは単位が要る(`61-50¢`・`61+50c`。単位のない `61-50` は今までどおり範囲)。範囲の両端にセントは付けない。
  1 行はその高さに一番近い弦に付く: プロジェクトに `pitch_grid`(24・19 平均律など)があれば格子の高さ 1 つ = 弦 1 本、
  なければ一番近い鍵(ちょうど真ん中なら下の鍵。`C4+50` は C4)。12 平均律用の表(セントなし)は 19 平均律でも近い弦に付く。
  確認は `python tests_micro_strings.py`。
- 物体: ゴム(K, R)・重り(mass, Kc, Rc, alpha)・ボルト(+ gap)。プリセットは rubber / rubber_soft / rubber_hard / felt / weight(= screw)/ screw_light / screw_heavy / bolt / bolt_loose / washer / nut(ナット)/ paper_clip(クリップ)/ eraser(消しゴム)/ weather_strip(すき間テープ)/ coin(硬貨)/ harmonic(指で軽く触れる。1/2・1/3 に置くとハーモニクス)。単位は `params.Prep` と同じ。一覧は `preps/objects.json`(日本語の短い名前 label つき)。
- 物体は鍵に付く(周波数ではない)。`--scl` で音律を変えても、同じ鍵に同じものが同じ x/L に挟まる。
- `strings = [2, 3]` で弦を指定する(1 から、低くずらした弦から順。`Prep.strings` → `strings.render_note` がその弦にだけ置く)。弦の本数は A0〜D#1 が 1 本、E1〜F2 が 2 本、F#2 から上が 3 本(`params.n_strings_for`)。本数より大きい番号は無視して、読み込むと注意が出る。全弦(省く・"all")の表は以前とビット単位で同じ音。
- 書き間違い(知らない種類・項目、範囲外の位置や値)はファイル名と何番目の仕込みかを付けたエラーになる。書式の詳細は `prep_table.py` の docstring。
- `preps/` のプリセット(エディタの PREP のタブ・楽器のタブの「Prep」で選ぶ。エンジンが `/preps/index.json` に category つきで並べる):
  - basic(一般的): `basic_rubber_mute`(全鍵ゴム)・`basic_bolt_buzz`(中音域ボルト)・`basic_gamelan_screws`(ネジでガムラン風)・`basic_felt_mute`(フェルトで消音)・`basic_harmonics`(ハーモニクス)・`bass_weights`(低音に重り)・`muted_treble`(高音の消音 + ワッシャー)
  - piece(有名曲風): `piece_bacchanale_style`(ケージ「バッカナール」風)・`piece_sonatas_style`(「ソナタとインターリュード」風)・`piece_perilous_night_style`(「危険な夜」風)・`piece_hauschka_style`(Hauschka 風)・`cage_mid`(ケージ風・中音域)。**どれも音域・物体・弦の選び方の傾向をまねた近似で、楽譜の仕込み表の写しではない**(著作権が切れていないため)
  - sample(音のサンプル。順に弾いて聴き比べる): `sample_bolt_gap`(ボルトの遊び 10〜300 µm)・`sample_rubber_position`(ゴムの位置 0.05〜0.5)・`sample_mass`(重り 0.5〜15 g)・`sample_objects`(物体の一覧。白鍵に 1 種類ずつ)
- エディタの試聴で仕込んだ音を聴くときは `audition` に `"final": true` を付ける(エンジンがその鍵の弦をその場で計算する。下書きには仕込みが入らないため)。

## エディタ用のエンジン(`python -m engine`)

エディタの画面(`editor/`)とつなぐサーバー。設計は `docs/app_design.md`、取り決めは `docs/schema/`。

```
python -m engine                       # 127.0.0.1:47110(空いていなければ次、だめなら OS が選ぶ)で HTTP + WebSocket
python -m engine --fs 48000 --threads 8 --no-audio --allow-origin http://127.0.0.1:5173
python tests_engine.py [--bench]       # 確認(と速さ)
python tests_bend.py [--bench]         # ピッチベンド(project.bend)の確認(と速さ)
python -m engine --headless            # physpiano Link が起動するとき(画面は開かない)
python tests_link.py                   # Link とのつなぎ(共有バッファ・HTTP)の確認
python tools/fake_link.py [--seconds 4] [--sr 48000] [--offline] [--project p.json] [--out out/fake_link.wav]
                                       # 偽の Link: DAW なしで共有バッファを読んで wav に
```

- 起動すると画面の URL(`http://127.0.0.1:<port>/?port=…&token=…`)を表示し(token なしの `/` は使い方のページで、
  token は渡さない。同じ PC のほかのプロセスに token を取られないように)、
  `%LOCALAPPDATA%\physpiano\engine.json` に `{port, pid, token}` を書く。`editor/dist` があれば画面も配る
  (`cd editor && npm run build`)。Vite の開発サーバーからつなぐときは `--allow-origin` でその Origin を許す。
- プロジェクト(`project.set`)を受けるたびに全体を計算し直す(第1段階)。音ごとの弦はキャッシュするので、
  音を動かしただけ・つまみを変えただけでは弦を計算し直さない。本番ができるまでは下書きの音で鳴らす。
- 楽器の画面の試作(`docs/mockups/instrument.html`)もエンジンが配る: 起動時に表示する
  `http://127.0.0.1:<port>/mockups/instrument.html?port=…&token=…` を開くとエンジンにつながり、試聴・試し弾き・つまみが
  本番の音になる(ファイルを直接開いたときは WebAudio の仮の音)。
- 仕込み表: エンジンが `preps/` を `/preps/index.json`・`/preps/<名前>.toml` で配り(token が要る)、`project.set` の
  `preparations` を読んだら鍵ごとの物体を `preps.keys` で画面に送る(画面は TOML を読まない)。
- 弦の音色のつまみはプロジェクトの `instrument.tone`(`hammer_mass`・`damper_t60`・`sustain`・`prompt`・`strike`・`inharm`・`long`。
  省くと既定)。共鳴弦には効かない。`long` は縦振動の強さの倍率(A4 より下だけに効く。0 でなし)。
- 音量は正規化しない: `gain_db = 0` で C4・vel 100 の単音のピークが −12 dBFS(`engine/render.py` の `CAL_GAIN`)。
- wav の書き出し(`export`)は 32 bit float で `Documents\physpiano\exports\` に書く。
- スレッドの総数は `--threads`(既定 コア数 − 2)。numba の並列もこの数。プロセスの優先度は下げる。
- **physpiano Link とのつなぎ**(`docs/app_design.md` §6.1。`engine/linkapi.py`・`engine/buffer.py`):
  - Link が `POST /link/attach` してから、計算した音を共有バッファ
    `%LOCALAPPDATA%\physpiano\buffers\<pid>-<乱数>\<project-id>.<generation>.ppbuf`(エンジンごとのフォルダ)にも書く(下書き 1・本番 2・古い本番 3・空 0 の
    ブロックごとの状態つき)。`project.set` を受けたら、変わったところから後ろの本番を古い本番に下げる。
  - 50 Hz でバッファの「Link の状態」(7168〜)を読む。heartbeat が 0.5 秒止まったら Link なし。Link が再生中はスタンドアロン再生を
    止め(`transport.play` は `error: host_playing`)、画面に `host` を 20 Hz ほどで送る。DAW のサンプルレートが 0.3 秒続けて違えば、
    その周波数で計算し直す(新しい generation のファイル)。バウンス中(offline)は need の時刻を先に計算する。
  - HTTP: `POST /link/attach`・`GET /link/status`・`GET /link/project`・`POST /link/detach`・`POST /app/show`
    (token は `X-Physpiano-Token` か `?token=`)。Link は 1 つだけ(2 つ目は 409)。attach で来たプロジェクトは画面に
    `project.load` で渡し、そのあと 3 秒の間に画面から届く別の id の `project.set` は捨てる(DAW のソングの版を守る)。
    Link がつながっている間に画面がつないだときも、エンジンのプロジェクトを `project.load` で渡す。
  - 起動したとき `%LOCALAPPDATA%\physpiano\install.json`(Link がエンジンを起動する方法)がなければ、開発用に
    「この python でこのリポジトリから `python -m engine --headless`」を書く(あれば触らない。インストーラが書く)。
  - 古いバッファのファイルは 3 秒後にマップを外して消す。Link がまだ開いていて消せなければ、1 秒ごと・次の起動時に消し直す。

| ファイル | 中身 |
|---|---|
| engine/project.py | プロジェクトの検査(JSON Pointer の path 付きのエラー)、拍 → 秒、ペダル、重なり、音律・仕込み・整音 |
| engine/render.py | 書き出し(音ごとの弦のキャッシュ → 共鳴弦 → 響板・部屋)、計算のスレッド、status の中身 |
| engine/draft.py | 下書き(鍵 × 強さ 5 段 × 4 秒の力) |
| engine/player.py / server.py | スタンドアロン再生(sounddevice)/ HTTP + WebSocket(aiohttp) |
| engine/buffer.py / linkapi.py | Link との共有バッファ(.ppbuf)/ Link の HTTP・状態の読み取り・サンプルレートの切り替え |
| tools/fake_link.py | 偽の Link(DAW なしで共有バッファを読む。突き合わせ用) |

## 書き出しの速さ

和音の進行 + 旋律 + 踏み替えのサスティンペダル(37 音・14.8 s)を 16 スレッドの PC で書き出した時間(numba のコンパイルは除く):

| | 弦(37 音) | 共鳴弦 | 響板・部屋 | 合計 |
|---|---|---|---|---|
| 前 | 3.3 s | 9.3 s | 0.2 s | 12.9 s |
| 後 | 0.2 s | 0.7 s | 0.2 s | 1.2 s(約 11 倍) |

- 共鳴弦(`sympathetic.py`): ブロックの頭で計算するモードを連続した配列に詰め直して SIMD で回す(fastmath)。
  さらに 64 サンプルのブロックごとに「入力なしの応答 + インパルス応答のたたみ込み」に分け、
  モードを組に分けて全スレッドで解く(`_run_coupled_par`。「実際」と「全部ダンパーが降りた状態」の2回ぶんを同時に)
- 弦(`strings.py`): 時間によらない係数を先に作り、配列はコピーせず入れ替える。割り算を逆数の掛け算にする
  (ボルトのビビりのように当たったり離れたりする物体があるときは、丸めのずれが育つので割り算のまま)
- 音ごとの弦の計算はスレッドで並べる(`perform.WORKERS`、既定は CPU の数。足す順番は変えない)
- 音は変わらない: `python tests_speed.py` が、高速化する前の関数で計算したものと比べる
  (相対 RMS 誤差 約 2e-11。丸めの順番が変わるだけで、間引きなどの近似は入れていない)

## 次にやること(候補)

- [ ] E5 より上の二段階減衰・高音域の倍音(いまは基音ばかり)
- [ ] 8 kHz より上の「空気感」(いま急に落ちている)
- [ ] 水平方向の偏波(弦の振れる向きが2つ)
- [ ] 弦と駒の結合をエネルギー的に安定な形に(いまは陽的)

- [x] 1音を2〜3本の弦にして、わずかにずらす(うなり・二段階の減衰)— strings.py
- [x] 響板をちゃんと作る(モード合成)+ 筐体・蓋・部屋・ステレオ — body.py
- [x] サスティンペダル・共鳴弦 — sympathetic.py / perform.py
- [x] ソフトペダル(una corda)— strings.render_note(una_corda=)
- [x] ソステヌートペダル — perform.render_performance(sostenuto=) / MIDI の CC66
- [ ] 弦の材質・長さ・張力を直接いじれる「ありえないピアノ」パラメータ
- [x] Scala(.scl / .kbm)で音律を読み込む(共鳴弦の並びも音律に合わせる)— tuning.py
- [x] プリペアドの仕込み表(鍵ごとに物体を仕込む)— prep_table.py
- [ ] 複弦の弦ごとに違う物体を挟む(仕込み表の strings はもう書ける。strings.render_note の対応待ち)
- [x] DAW で使う(physpiano Link。JUCE の VST3・AU が共有バッファの音を再生位置に合わせて出す)— link/
- [ ] リアルタイム化(弾いた鍵がその場で鳴る。今は書いた音符を先に計算して流す)
