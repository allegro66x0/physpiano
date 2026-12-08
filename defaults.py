"""エンジンの既定(プロジェクトで省いたときに使う版など)。値を書くのはここだけ。

起動したとき(import したとき)に、それぞれのモジュールの名前にコピーされる:
    TONE_VERSION → params.TONE_VERSION      BOARD   → body.BOARD
    NONLINEAR    → strings.NONLINEAR        STRETCH → tuning.DEFAULT_STRETCH
実行中に変えて試すとき(聴き比べ・テスト・legacy_defaults.pin())は、今までどおり右側のモジュールの名前に書く。
ここを実行中に書き換えても効かない。

保存したプロジェクトは、版を省くと読んだときのエンジンの既定で鳴る(engine/project.py の read_tone・read_board)ので、
既定を変えると、版を書いていないプロジェクトの音も変わる。既定を変えるときに一緒に直すもの:
- editor/src/model/instrument.ts の CHOICES の def と、docs/schema/project.schema.json の tone の default
  (どちらもここと同じ値。editor の instrument.test.ts と tests_defaults.py が突き合わせる)
- engine/__init__.py の ENGINE_VERSION。engine/render.py の CAL_GAIN は既定の音で測り直して、変えるかを決める(CAL_GAIN は
  全部の版にかかるので、変えると版を書いて保存したプロジェクトの大きさも変わる。0.5.0 では変えていない)
- golden/default_sound.json(聴いて確かめてから python tests_golden.py --update)。選べる版の音は変わらないので
  golden/versions.json の今ある組はそのまま(新しい版を選べるようにしたら、その組だけ増える)
- tests_defaults.py の値の確認、docs/DEVELOPMENT.md の「音色のつまみ」の表
"""
TONE_VERSION = 7          # 音色の版(params.TONE_PRESETS。2026-12-08 から)
BOARD = "v10"             # 響板の版(body.BOARD_SPECS。2026-12-08 から)
NONLINEAR = "physical3"   # 弦の非線形(strings.nonlinear_config。2026-12-04 から)
STRETCH = 1.0             # ストレッチ調律の強さ(tuning.stretched。0 でなし。2026-11-27 から)
