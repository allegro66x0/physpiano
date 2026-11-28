"""ドット文字の書体を埋め込んだ CSS(docs/mockups/dotfonts.css)を作る。

試作の HTML はファイルを直接開いても動かしたい。Chrome は file:// のページから書体ファイルを読ませない(CORS)ので、
書体を data: URL にして CSS に埋め込む。エンジンが配るとき(/mockups/dotfonts.css)もこの CSS を使う。
React のエディタ(editor/)は同じ woff2 を Vite で直接読む(editor/src/styles.css)。

書体(どちらも SIL Open Font License 1.1。ライセンスは同じフォルダの OFL-*.txt):
- Doto.woff2        … github.com/google/fonts の ofl/doto/Doto[ROND,wght].ttf を woff2 にしたもの(丸いドット。軸 ROND・wght)
- DotGothic16.woff2 … github.com/google/fonts の ofl/dotgothic16/DotGothic16-Regular.ttf を woff2 にしたもの(日本語のドット)

  python docs/mockups/fonts/make_css.py
"""
import base64
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "dotfonts.css"

FACES = [
    # (family, file, weight)
    ("Doto", "Doto.woff2", "100 900"),
    ("DotGothic16", "DotGothic16.woff2", "400"),
]


def main():
    parts = [
        "/* ドット文字の書体(docs/mockups/fonts/make_css.py が作る。手で編集しない)。\n"
        "   Doto: Copyright 2024 The Doto Project Authors / DotGothic16: Copyright 2020 The DotGothic16 Project Authors。\n"
        "   どちらも SIL Open Font License 1.1(docs/mockups/fonts/OFL-*.txt)。 */\n"
    ]
    for family, name, weight in FACES:
        b64 = base64.b64encode((HERE / name).read_bytes()).decode("ascii")
        parts.append(
            f'@font-face {{ font-family: "{family}"; font-weight: {weight}; font-style: normal; font-display: block;\n'
            f'  src: url(data:font/woff2;base64,{b64}) format("woff2"); }}\n'
        )
    OUT.write_text("".join(parts), encoding="utf-8", newline="\n")
    print(f"{OUT}  {OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
