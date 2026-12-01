# 音づくりの下調べ(2026-12-01)

理想の音を固めるための材料。先行事例・オープンなエンジン・論文・参考になるピアノの音を、サブエージェント 3 つで Web を調べてまとめた。
ファイルは何もダウンロードしていない。「未確認」とあるものは、使う前に原典で確かめる。

1. [理想の音の決め方(聴き比べの 8 つの軸)](#1-理想の音の決め方聴き比べの-8-つの軸)
2. [参考になるピアノの音](#2-参考になるピアノの音)
3. [先行事例から借りられること](#3-先行事例から借りられること)
4. [論文と、使える値](#4-論文と使える値)
5. [physpiano と照らし合わせた候補](#5-physpiano-と照らし合わせた候補)

---

## 1. 理想の音の決め方(聴き比べの 8 つの軸)

「理想の 1 点」を決めるのではなく、軸ごとに好みの位置(−3〜+3)を決め、その周りを調整幅として残す。

- 聴く音: A0・C2・C4・C6 と短い和音、強さ pp・mf・ff。音量(LUFS)をそろえ、できれば誰が鳴らしたか伏せて聴く
- 同じピアノ・同じ音でマイクだけ変えられる bitKlavier Grand(§2)が、近い↔遠い の比較にいちばん便利
- Pianoteq の試用版はつまみを動かして「軸どおりに感じ方が変わるか」を確かめる道具になる(8 音が鳴らない・20 分ごとに再起動)

| # | 軸 | 左の例 | 右の例 | physpiano で効くところ(今あるもの / ないもの) |
|---|---|---|---|---|
| 1 | 暗い ↔ 明るい | Iowa の Steinway B の mf、NI Noire(Felt) | Salamander の ff、NI The Grandeur | 整音・ハンマーの硬さ(K_H, alpha_H)・打弦位置・明るさ |
| 2 | 近い ↔ ホール | bitKlavier の Lip / Piano Bar | bitKlavier の House ORTF / Wide | 部屋・wet・蓋・width(マイク位置そのものは**ない**) |
| 3 | 短い ↔ 長い余韻 | Upright KW、Spitfire LABS Soft Piano | bitKlavier(Steinway D)の低音、Ivory D | 余韻の長さ(sustain)・弦の損失・響板 |
| 4 | 澄んだユニゾン ↔ うなる | Hewitt の Bach(Fazioli) | Köln Concert(極端な例) | 調律の狂い(mistune)・二段減衰(prompt) |
| 5 | 雑音が少ない ↔ 多い | Salamander のリリース音を 0 にしたもの | Nils Frahm《Felt》、Noire | 響板への打撃(knock / thump)はある。鍵の底・ダンパー・ペダルの音は**ない** |
| 6 | フェルト・アップライト ↔ コンサートグランド | 《Felt》、Upright KW | bitKlavier の Steinway D、ショパンコンクール | 弦の硬さ(inharm)・響板の版。アップライトの体は**ない** |
| 7 | 柔らかい ↔ 硬いアタック | Noire Pure、Shigeru Kawai SK-EX | Grandeur、Fazioli | ハンマーの重さ・整音・フェルトのヒステリシス(beta_H。版 4 では 0) |
| 8 | 締まった低音 ↔ ふくらむ低音 | Upright KW の低音 | Schiff の Schubert(Bösendorfer)、Pianoteq の 280VC | 低音のふくらみ(warmth)・弦の非線形(縦振動)・響板の低いモード |

ほかに **共鳴(ペダルを踏む / 踏まない)**: Piano in 162 にペダルあり・なしの両方のサンプルがある。physpiano では共鳴・共鳴弦。

**ショパンコンクール**(2021・2025 年)は、同じホールで Steinway・Yamaha CFX・Fazioli F278・Shigeru Kawai(2025 は Bechstein も)が
弾かれていて、メーカーの違いを同じ条件で聴ける。
https://www.chopincompetition.pl/en/newsroom/pianos-at-the-19th-chopin-competition?id=35

---

## 2. 参考になるピアノの音

### 解析・フィットにも使えるもの(無料・ライセンスが開いている)

| 音源 | ピアノ | マイク | 強さの段 | リリース音・ペダル | ライセンス |
|---|---|---|---|---|---|
| **bitKlavier Grand**(Princeton)★ | Steinway D(ホール、蓋全開) | ステレオ **9 位置**(House ORTF / Wide、Stage、Tail、Lip、Piano Bar、KU100 の奏者位置 ほか) | **16** | あり | **CC BY 4.0** |
| **Salamander Grand V3** | Yamaha C5 | AB、弦の上 約 12 cm | **16** | 弦共鳴・ハンマーのリリース音・ペダル音 | **CC BY 3.0** |
| Accurate-Salamander | 上の調律・強さを整え直した版 | 同上 | 同上 | 同上 | CC BY |
| Iowa MIS Piano | Steinway B | 弦の上 8 インチに 2 本 | pp / mf / ff | — | 明記なし(freely available) |
| Piano in 162 | Steinway B | 近接 + ホール | 5(ラウンドロビン 2) | **ペダルあり・なし両方** | 無料(公式の条文は未確認) |
| Upright Piano KW | Kawai アップライト | — | 2 | — | **CC0** |
| VCSL Keys | Steinway B とアップライト各種 | — | 2〜3 | — | **CC0** |

- bitKlavier: https://datacommons.princeton.edu/discovery/catalog/doi-10-34770-r75s-9j74 (マイク位置ごとに別の DOI)
- Salamander: https://github.com/sfzinstruments/SalamanderGrandPiano / Accurate-Salamander: https://www.ir.isas.jaxa.jp/~cyamauch/AccurateSalamander/
- Iowa: https://theremin.music.uiowa.edu/MISpiano.html / Piano in 162: https://sfzinstruments.github.io/pianos/in_162
- Upright KW: https://freepats.zenvoid.org/Piano/acoustic-grand-piano.html / VCSL: https://versilian-studios.com/vcsl-keys/
- 一覧: https://sfzinstruments.github.io/pianos
- 研究用のデータセット(どれも NC = 非商用): MAPS(単音の ISOL あり)、MAESTRO(Disklavier の演奏 約 200 時間)、SMD(ペダル情報つき)。
  単音のフィットは bitKlavier か Salamander、MAPS ISOL は補助。

CC BY は、解析して値を合わせるのは問題ない。サンプルそのものをリポジトリに入れたり配ったりはしない。

### 聴くだけのもの(商用)

- **Pianoteq 9**(物理モデル)https://www.modartt.com/pianoteq_instruments — 試用版でつまみを動かして試せる。Scala 対応
- **Garritan Abbey Road CFX** — Yamaha CFX、近接〜ホールの 3 位置
- **NI The Grandeur**(Steinway D、明るく押し出しが強い)/ **NI Noire**(Nils Frahm の CFX、Felt と Pure、メカの音が聞こえる)
- **Synthogy Ivory 3 German D / American D**(クラシック寄りのコンサートの音)
- **Spitfire LABS**(無料): Autograph Grand(Yamaha C6)、Soft Piano(アップライト)

### プリペアド・微分音

- Cage《Sonatas and Interludes》: Aleck Karis(Bridge。定番)、Boris Berman(Naxos)、Maro Ajemian(Cage 本人の監修)
- プリペアドの音源: Hauschka Composer Toolkit(有料)、Pianobook の The Sneaky Piano / Prepared Toy Piano、Preparato Piano Free
- 微分音: Ives《3 つの四分音の小品》・Wyschnegradsky(2 台ピアノ)、Kyle Gann《Hyperchromatica》(1 オクターブ 33 音の Disklavier 3 台)、
  La Monte Young《The Well-Tuned Piano》(純正律)、Ben Johnston《Sonata for Microtonal Piano》、Noah Jordan《The Devil》(15-EDO)。
  19・31-EDO の生ピアノのアルバムは見つからなかった

### 音の方向を示す録音

- Fazioli F278: Angela Hewitt の Bach(Hyperion)— Steinway より輝く
- Bösendorfer: Schiff の Schubert(Decca)— 歌う、ウィーン的
- Köln Concert: 小さく状態の悪い Bösendorfer — 細い高音・弱い低音・狂った調律の見本(反面教師)
- Nils Frahm《Felt》: フェルトピアノの原型

---

## 3. 先行事例から借りられること

### 商用

- **Pianoteq**(特許 US7915515B2。2006 年の出願なので今の製品と同じとは限らない): 弦と響板を 1 つの系として固有値問題を解き、
  部分音ごとの周波数・減衰を出してから、減衰する正弦波の和で鳴らす。ユーザーのつまみの体系がいちばん参考になる:
  - 調律: Unison width / balance、Octave stretching、**Direct sound duration**(二段減衰の速い段の長さ)
  - 整音: Hammer hardness(p / mf / f の 3 段)、**Spectrum profile**(1〜8 倍音のレベル)、Hammer noise
  - 設計: Soundboard impedance / cutoff / Q / slope、String length、Strike point、Duplex scale、**Blooming energy / inertia**
  - アクション: Damper position、Damping duration、**Last damper**(ダンパーのない最高音域)、Key release / damper / pedal noise
  - **Condition**(経年。乱数のシードつき)、マイク位置。Pro 版は 22 個のつまみを鍵ごとに描ける
  - 評判: 共鳴・余韻はサンプルより生きている。アタックと音色そのものは劣る、既定の共鳴が強すぎて金属的、と言われる
- **Roland V-Piano**: 3 本の弦を別々に計算。Unison Tune・Hammer Hardness・Cross Resonance は鍵ごとに描ける(乱数のカーブも)
- **Kawai Virtual Technician**: Hammer Delay(pp でハンマーが遅れて届く)、Fall-back Noise(鍵が戻る音)、Damper Noise、Topboard —
  弦の外側の「機構の音」のつまみの例
- **Viscount Physis**: Bank らのモード合成(横と縦の振動、phantom 倍音)。つまみが 100 以上あり「変な音になりやすい・わかりにくい」と言われる
  → つまみを増やすときの反面教師

### オープンソース

| 名前 | 方式 | ライセンス | 借りるところ |
|---|---|---|---|
| Csound **prepiano**(Bilbao・ffitch、DAFx 2006) | 有限差分の硬い弦 × 複数 | LGPL | 仕込みを **rattle**(位置・質量比・振動数・長さ)と **rubber**(位置・質量比・振動数・損失)の 2 種で表す形 |
| SuperCollider **OteyPiano** / qiano / FigBug/piano | 導波管 + Stulov か Bank のハンマー | GPL | 弦の半径・長さを最小・最大とシグモイドの形で鍵盤全体に配るつまみの作り方(**コードは持ち込まない**) |
| Ducceschi・Bilbao(ENOC 2022、JSV 2022) | 幾何学的に厳密な非線形弦 + 接触を 1 つの補助変数で安定に解く | 論文 | 張力の揺れ・縦振動・仕込みの衝突をまとめて安定に解く |
| Chabassier・Duruflé・Joly(Inria) | ハンマー〜弦〜響板〜空気を連成、エネルギー保存 | Montjoie は LGPL(ピアノのコードは未確認) | ハンマーのシャンクのしなり(低音のアタック) |
| Bank の **parfilt** | 極を固定した並列 2 次フィルタを測った応答に合わせる | MATLAB | 響板の放射の補正 |
| Faust の piano.dsp | commuted waveguide | MIT 系 | 軽い参照程度 |

---

## 4. 論文と、使える値

### 最初に読む 8 本

1. **Chabassier & Duruflé, "Physical parameters for piano modeling", INRIA 技術報告 2012**(HAL: hal-00688679)
   — 響板・空気・ハンマー・弦(巻線 / 裸線)のパラメータ一式(Steinway D 系)。初期値の出どころにいちばん使える
2. **Chabassier, Chaigne, Joly, JASA 134(1) 648–665 (2013)** / ESAIM:M2AN 2014(doi:10.1051/m2an/2013136)
   — 非線形の弦と駒・響板の結合を、エネルギーを保ったまま組む
3. **Stulov, JASA 97 2577 (1995)**(doi:10.1121/1.411912)/ **Acta Acustica 91 1086 (2005)**
   — ヒステリシスのあるフェルトと、鍵盤全体のハンマーの値の式。「フェルトを硬くすると腰高」と低音のアタックの手がかり
4. **Ege, Boutillon, Rébillat, JSV 332 1288 (2013)**(arXiv:1212.2323)/ **Ege & Boutillon, ISMA 2010**(arXiv:1210.5688)
   — 響板を「質量 M・モード密度 n(f)・損失 η(f)・1.1 kHz の切り替わり」だけで安く作る。非線形は ff でも −40 dB で、線形のモードで足りる
5. **Bensa, Bilbao, Kronland-Martinet, Smith, JASA 114 1095 (2003)**(doi:10.1121/1.1587146)
   — 安定な損失項と、実測から当てはめた損失・硬さの鍵盤全体の法則
6. **Weinreich, "Coupled piano strings", JASA 62 1474 (1977)**(doi:10.1121/1.381677)— 二段減衰・aftersound・una corda・偏波
7. **Bank & Sujbert, JASA 117 2268 (2005)** + **Bank & Lehtonen, JASA-EL 128 EL117 (2010)**
   — phantom 倍音のでき方(横→縦の一方向で足りる)と、聞こえる範囲(C5 まで。A3 より上は微妙)
8. **Galembo ほか, Acta Acustica 90 528 (2004)** + **Goebl, Bresin, Fujinaga, JASA (2014)**
   — 低音の音色は inharmonicity より**スペクトルの帯域**(= ハンマーの接触時間)で決まる。タッチの違い(鍵の機械の音)は聞き分けられる

総説: **Bank & Chabassier, "Model-based digital pianos", IEEE SPM 36(1) 2019**(https://hal-univ-pau.archives-ouvertes.fr/hal-01894219)

そのほか: Chaigne & Askenfelt 1994 I・II(FDTD の弦の原典)、Hall & Askenfelt 1988、Boutillon 1988、Giordano 1998(響板の実測)、
Giordano 2015(inharmonicity から Railsback のストレッチを予測。doi:10.1121/1.4931439)、
Jaatinen & Pätynen 2022(Steinway D の全弦の inharmonicity 実測。DOI は要確認)。
ダンパーと弦の接触・離鍵の音を正面から扱った査読論文は見つからなかった(特許だけ)。

### 使える値

- **ハンマーの鍵盤全体の式**(Stulov 2005 → Stulov & Kartofelev 2009 の式 (9)。n = 鍵の番号 1〜88):
  - 質量 m = 11.074 − 0.074n + 10⁻⁴n² [g](低音 約 11 g → 高音 約 5.3 g)
  - p = 3.7 + 0.015n(ヒステリシスのモデルでの値。単純なべき乗の p とは別もの)
  - Q0 = 183·exp(0.045n) [N/mm^p]、τ = 2.72 − 0.02n + 9×10⁻⁵n² [μs]
  - ε = 0.9894 + 8.8×10⁻⁵n² — **このままだと n ≳ 12 で 1 を超えるので誤植の疑い。2005 年の原典で照合が要る**
- **低音のハンマーが弦に触れている時間**(同 2009、n = 1〜10): 0.5 m/s で 約 2.4 ms、1 m/s で 約 1.6 ms、3 m/s で 約 0.85 ms。
  低音のハンマーは弦より軽く、フェルトの弾性だけで離れる
- **p の範囲**(Russell): 静的に測ると使い古し 2.2〜3.5・新品 1.5〜2.8、動的に測ると低音 約 2 → 高音 約 4
- **響板**: 非線形は ff で 約 −40 dB、一様な板 → リブの間に閉じ込められる波 の切り替わり 約 1〜1.1 kHz
- **縦振動の聞こえる範囲**: C5 まで、A3 より上は微妙 — 今の「A3 まで全量、A4 からなし」(§8.6)と合っている

---

## 5. physpiano と照らし合わせた候補

決めたことではなく、聴き比べのあとで選ぶための一覧。

| 候補 | 根拠 | 今の physpiano | 効く軸 |
|---|---|---|---|
| A. フェルトのヒステリシスを鍵盤全体の式で入れ直す | Stulov 1995/2005 | `beta_H` は実装済みだが版 4 で 0。硬くすると腰高になる問題が残っている | 1・7・8 |
| B. 低音のアタックを接触時間で詰める | Galembo 2004、Stulov & Kartofelev 2009 | 複弦を打つ時刻のずれ 0.15 ms で三味線っぽさを消した | 7・8 |
| C. 鍵の底・ダンパー・ペダル・鍵が戻る音 | Goebl 2014、Kawai / Pianoteq / Roland のつまみ | 響板への打撃(knock / thump)だけある | 5 |
| D. 響板を M・n(f)・η(f) で作り、実測の応答で補正 | Ege & Boutillon、Bank parfilt | 響板 v3(モード合成)。色づけが難しかった | 3・6・8 |
| E. 鍵盤全体のカーブ + 鍵ごとの上書き の 2 層のつまみ | Pianoteq、Roland、OteyPiano | 整音だけ鍵ごとの折れ線 | 全部(調整幅) |
| F. Direct sound duration・Blooming・Spectrum profile・Last damper・Condition に当たるつまみ | Pianoteq | 二段減衰(prompt)・調律の狂い(mistune と seed)が近い | 3・4・8 |
| G. 非線形の弦を補助変数の安定な解き方に置き換え、仕込みの衝突もまとめる | Ducceschi & Bilbao 2022 | 張力の揺れ + 縦振動(重み 0.1)、仕込みは別 | 8・プリペアド |
| H. inharmonicity からストレッチを計算で出す | Giordano 2015、Jaatinen 2022 | ストレッチ調律 強さ 1 | 微分音とも関係 |
| I. bitKlavier / Salamander に部分音ごとの T60・強さごとの明るさを合わせる測定の道具 | §2 | **作った**: `ruler.py`(使い方と最初の結果は [ruler.md](ruler.md)) | 全部(合っているかの物差し) |
| J. マイクの位置(近い↔遠い)のつまみ | bitKlavier の 9 位置、CFX | 部屋・wet・蓋・width | 2 |

おすすめの順: まず **§1 の 8 つの軸で好みの位置を決める** → その位置に近い無料の音源(bitKlavier か Salamander)を目標にして
**I(物差し)** を作る → 軸ごとに A〜J から効くものを選ぶ。

---

## 6. 高音の打鍵音(ノック)の調査(2026-12-01)

「高音の打撃が白色雑音っぽい・大きい・こもる」と聴いたので、サブエージェントで調べた(Gemini は `agy` がこの PC に
見つからず使えなかった)。本文を読めていない文献は「未確認」。

- **ノックは白色雑音ではない**: 響板の低いモード(約 90 Hz〜数百 Hz)とハンマー・フレームの共振で色の付いた、減衰する響き。
  録音から倍音とノックを分ける方法(倍音ごとのピーキングフィルタ)で、ノックの主なピークは約 90 Hz(響板の最低次)
  (Cella, AES 128th Convention 2010, https://www.carminecella.com/research/hammer_extract_AES.pdf)
- **高音で目立つ**: 打鍵の "attack thump" は特に高音で聞こえ、ハンマーの速さで決まる(Askenfelt 1993、SMAC'93。
  Goebl ら JASA 118(2) 2005 経由、本文は未確認)。弦の振動だけだと「はじいた弦」になりピアノらしさがない
  (Askenfelt & Jansson、https://www.speech.kth.se/music/5_lectures/askenflt/pianist.html)
- **出どころ**: ハンマーの力がアクション・筐体を通って響板を揺らす。高音の弦の力は周波数が高く響板の低いモードを
  揺らせない(Bank 2000 が Chaigne & Askenfelt 1994 を引く)。ハンマーとシャンクの共振 約 260 Hz が A4 より上で
  ノックの一部として聞こえる(Conklin、https://www.speech.kth.se/music/5_lectures/conklin/thehammers.html)。
  高音の音質はノックと弦の音の時間の関係で決まり、ノックはフレームで色付けされる(Galembo, SMAC'03 要旨のみ)
- **合成**: 響板への入力を **F_S + g·F_H**(弦の力 + ハンマーの力の g 倍、g = 0.2)。音域の色と強さへの依存は
  ハンマーの接触から自然に出る。以前のモデルは「高音が clean すぎる」と言われ、これで大きく改善
  (Bank, "Physics-Based Sound Synthesis of the Piano", 修士論文 2000 §5.4.4、https://home.mit.bme.hu/~bank/thesis/)。
  中高音の特徴的なノックには響板 IR が約 0.45 s 要る(Bank, Zambon, Fontana, IEEE TASLP 18(4) 2010)
- **知覚**: 打鍵ノイズを残すとタッチの違いを聞き分けられ、消すと聞き分けられない(Goebl ら ISMA 2004、
  https://ofai.at/papers/oefai-tr-2004-02.pdf)。高音の「澄み」を直接測った研究は見つからなかった
- **録音(Salamander)の分析**(ref_lab と同じ音): 高音のノックのスペクトルには決まった周波数の山がある
  (C6・C7・C8 に共通して 330・390・453・500・542・593・1409・1475・1567 Hz など。平均律の高さに近いものが多く、
  ほかの弦の共鳴の可能性)。C8 は physpiano より山が鋭い(スペクトルの平坦さ 0.14 対 0.32)

physpiano への反映: 文献の F_S + g·F_H(ハンマーの力を響板へ)や共振の束も試したが、聴くと「硬い板を叩いたよう・
金属っぽい」だった。録音 2 つの打鍵音を調べ直すと、ノイズは左右の相関が小さく(弦とは別の場所から広がって鳴る)、帯域の
重心が音の高さとともに上がる、決まった山のない短い響きだったので、それを響板を通さない別の経路で足した(`body.V4_ACTION`。
経緯は ruler.md)。ダンパーのない高音弦の共鳴(Bank 2000 の残る課題)はまだ入れていない。
