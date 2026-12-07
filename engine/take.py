"""TAKE(DAW のトラックへ書き出す。docs/app_design.md §6.2)。Engine(server.py)に混ぜて使う。

- 範囲: start_beat(省くと 0)〜 end_beat。end_beat を省くと、いちばん遅い音符・ペダルの終わり + 余韻
  (離鍵のあとの弦の長さ + 響板・部屋の IR の長さ。auto_end)。end_beat を渡したときはそこで切る(最後の 10 ms をフェード)。
- 本番の音が全部そろってから書く(export と同じ待ち方。server.py の _await_final)。待つ間にプロジェクトが変わったら
  新しい版を待ち、書くのはそろった版の音。take の rev はその版。サンプルレートは今のエンジンの値。
- 形式: 32 bit float の wav + BWF の bext チャンク(TimeReference = 始まりのサンプル位置。拍 0 = 0)。
  soundfile は bext を書けないので RIFF を自分で書く(write_take)。標準の wav として読める(fmt・fact・bext・data)。
- 置き場所: <take_dir>/<project-id の頭 8 文字>/<name>_bar<小節>_r<rev>_<YYYYMMDD-HHMMSS>.wav。.partial に書いてから
  名前を変える。上書きしない・消さない(DAW は元の場所のファイルを参照する)。同じ名前があれば -2 などを付ける。
- 同時に書く TAKE は 1 つ。最後の TAKE の情報(self.take)を GET /link/status と、kind: "take" の export.done に付ける。
  画面から始めても Link から始めても、画面には export.progress / export.done / export.error を送る
  (Link から始めたときの req は "link-take-<番号>")。始めた画面が切れても最後まで書く(Link の窓から使える)。
"""
from __future__ import annotations

import asyncio
import math
import os
import re
import struct
import sys
import time
import traceback
from pathlib import Path

import numpy as np
from aiohttp import web

from . import ENGINE_VERSION
from .project import bar_of_beat, sample_of

DEFAULT_NAME = "physpiano"
NAME_MAX = 64             # name の文字数の上限(Windows のパスの長さ 260 に収める)
FADE_S = 0.010            # 鳴っている途中で切るときのフェード(export と同じ)
CHUNK = 1 << 16           # 1 回に書くフレーム数(曲全体の写しを作らない)
WAVE_FORMAT_IEEE_FLOAT = 3
# ファイル名に使えない文字(Windows の禁止文字と制御文字。Mac・Linux の / も入る)
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')

# 最後の TAKE の情報(§6.2)。書いていなければ idle で、ほかは null
IDLE = {"state": "idle", "fraction": 0.0, "path": None, "rev": None, "bar": None, "start_beat": None,
        "start_s": None, "frames": None, "sample_rate": None, "error": None}


class ExportFail(Exception):
    """書き出し(export・TAKE)の失敗。画面には export.error(code・message)、Link には take の error で知らせる。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ----------------------------------------------------------------------------
# 名前・範囲
# ----------------------------------------------------------------------------
def safe_name(name) -> str:
    """Link が渡したトラック名 → ファイル名に使える形。使えない文字は _、前後の空白は取る。空・省いたときは physpiano。
    頭の . は _(Mac・Linux で隠しファイルにならないように)。長すぎる名前は NAME_MAX 文字まで"""
    if not isinstance(name, str):
        return DEFAULT_NAME
    s = _BAD.sub("_", name).strip()
    if s.startswith("."):
        s = "_" + s[1:]
    s = s[:NAME_MAX].rstrip()
    return s or DEFAULT_NAME


def take_stem(name, bar: int, rev: int, when) -> str:
    """<name>_bar<小節>_r<rev>_<YYYYMMDD-HHMMSS>(拡張子なし)。when は time.localtime() の値"""
    return f"{safe_name(name)}_bar{int(bar)}_r{int(rev)}_{time.strftime('%Y%m%d-%H%M%S', when)}"


def auto_end(cp, fs: int, strings_end: int) -> int:
    """end_beat を省いたときの終わり [サンプル]: いちばん遅い音符・ペダル(sustain・sostenuto)の終わり + 余韻
    (ダンパーが降りてからの弦の長さ release_len_s + 響板・部屋の IR の長さ ir_len)。
    strings_end(Plan.strings_end: 弦を計算した終わり)とも比べる。ペダルを踏んだまま終わる音・ダンパーより長い音は
    ダンパーが降りないので、弦は −90 dB まで(free_len_s)鳴る。それを途中で切らないため"""
    from .render import ir_len, release_len_s
    rel = int(release_len_s(cp.tone) * fs)
    last_pedal = max([t for t, _ in cp.sustain + cp.sostenuto] + [0.0])
    end = max(int(strings_end), sample_of(cp.end_sec(), fs) + rel, sample_of(last_pedal, fs) + rel)
    return end + ir_len(cp, fs)


# ----------------------------------------------------------------------------
# BWF の wav
# ----------------------------------------------------------------------------
def _fixed(s: str, n: int) -> bytes:
    """bext の固定長の文字の欄(ASCII。足りなければ NUL で埋める)"""
    b = s.encode("ascii", "replace")[:n]
    return b + bytes(n - len(b))


def bext_chunk(time_reference: int, when, fs: int, description: str = "", originator_ref: str = "") -> bytes:
    """bext チャンクの中身(EBU Tech 3285 の 602 バイト + CodingHistory。偶数の長さ)。
    TimeReference は始まりのサンプル位置(64 bit。拍 0 = 0)。Version 1 にして、Version 2 の音量の欄(予備の頭 10 バイト)は書かない"""
    tr = int(time_reference)
    body = (_fixed(description, 256)                       # Description
            + _fixed("physpiano", 32)                       # Originator
            + _fixed(originator_ref, 32)                    # OriginatorReference
            + time.strftime("%Y-%m-%d", when).encode("ascii")   # OriginationDate
            + time.strftime("%H:%M:%S", when).encode("ascii")   # OriginationTime
            + struct.pack("<IIH", tr & 0xFFFFFFFF, (tr >> 32) & 0xFFFFFFFF, 1)   # TimeReference の下位・上位、Version
            + bytes(64)                                     # UMID(使わない)
            + bytes(190))                                   # 予備
    assert len(body) == 602
    hist = f"A=PCM,F={int(fs)},W=32,M=stereo,T=physpiano engine {ENGINE_VERSION} (IEEE float)\r\n".encode("ascii")
    if len(hist) % 2:
        hist += b"\0"
    return body + hist


def _open_partial(folder: Path, stem: str):
    """書いている途中のファイル(<stem>.wav.partial)を新しく作って開く。落ちた前の .partial があれば別の名前にする
    (ほかのファイルは開き直さない・切り詰めない)"""
    for k in range(1, 1000):
        p = folder / (f"{stem}.wav.partial" if k == 1 else f"{stem}.wav.{k}.partial")
        try:
            return p, open(p, "xb")
        except FileExistsError:
            continue
    raise FileExistsError(f"{folder / stem}.wav.partial が多すぎる")


def _rename_no_clobber(src: Path, dst: Path):
    """src を dst に名前を変える。dst があれば FileExistsError(上書きしない)"""
    if os.name == "nt":
        os.rename(src, dst)   # Windows の rename は、行き先があれば FileExistsError
        return
    try:
        os.link(src, dst)     # 行き先があれば FileExistsError。POSIX の rename は黙って上書きするので使わない
    except FileExistsError:
        raise
    except OSError:
        # ハードリンクを作れないファイルシステム(exFAT など): 確かめてから rename(その間に同じ名前が作られることはまずない)
        if os.path.lexists(dst):
            raise FileExistsError(str(dst)) from None
        os.rename(src, dst)
        return
    os.unlink(src)


def _place(partial: Path, folder: Path, stem: str) -> Path:
    """書き終えた .partial を <stem>.wav に(あれば <stem>-2.wav、-3 …)。→ 置いた場所"""
    for k in range(1, 1000):
        dst = folder / (f"{stem}.wav" if k == 1 else f"{stem}-{k}.wav")
        if os.path.lexists(dst):
            continue
        try:
            _rename_no_clobber(partial, dst)
            return dst
        except FileExistsError:
            continue
    raise FileExistsError(f"{folder / stem}.wav と同じ名前が多すぎる")


def write_take(folder, stem: str, y, a: int, b: int, fs: int, description: str = "", originator_ref: str = "",
               when=None) -> Path:
    """y(ステレオ float32。拍 0 = サンプル 0 の本番)の [a, b) を BWF の wav にする → 置いた場所。
    y より先は無音で埋める。b が y の途中なら最後の 10 ms をフェード(export と同じ)。bext の TimeReference = a。
    .partial に書いてから名前を変える(同じ名前があれば -2 など)。失敗したら自分の .partial は消して例外を出す。"""
    a, b, fs = int(a), int(b), int(fs)
    frames = b - a
    if frames <= 0 or a < 0:
        raise ValueError(f"書く範囲が空({a}〜{b})")
    when = when if when is not None else time.localtime()
    fmt = struct.pack("<HHIIHHH", WAVE_FORMAT_IEEE_FLOAT, 2, fs, fs * 8, 8, 32, 0)   # cbSize = 0(PCM でない形式は 18 バイト)
    bext = bext_chunk(a, when, fs, description, originator_ref)
    head = (b"fmt " + struct.pack("<I", len(fmt)) + fmt
            + b"bext" + struct.pack("<I", len(bext)) + bext
            + b"fact" + struct.pack("<II", 4, frames))       # PCM でない形式には fact(フレーム数)が要る
    data_bytes = frames * 8
    riff = 4 + len(head) + 8 + data_bytes
    if riff > 0xFFFFFFFF:
        # RIFF の大きさは 32 bit(RF64 はまだ書かない。192 kHz のステレオで約 46 分)
        raise ValueError(f"wav が 4 GB を越える({data_bytes / 2 ** 30:.1f} GB)。範囲を短くする")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    partial, f = _open_partial(folder, stem)
    try:
        with f:
            f.write(b"RIFF" + struct.pack("<I", riff) + b"WAVE" + head + b"data" + struct.pack("<I", data_bytes))
            n = len(y)
            nf = min(frames, int(FADE_S * fs)) if b < n else 0
            ramp = np.linspace(1.0, 0.0, nf, dtype=np.float32)[:, None]
            f0 = b - nf   # ここからフェード
            for i in range(a, b, CHUNK):
                j = min(b, i + CHUNK)
                blk = np.zeros((j - i, 2), np.float32)
                m = min(j, n)
                if m > i:
                    blk[:m - i] = y[i:m]
                if nf and j > f0:
                    k = max(i, f0)
                    blk[k - i:] *= ramp[k - f0:j - f0]
                f.write(blk.astype("<f4", copy=False).tobytes())
            f.flush()
            os.fsync(f.fileno())   # 名前を変える前に中身をディスクへ(DAW が読むのは名前を変えたあと)
        return _place(partial, folder, stem)
    except BaseException:
        try:
            partial.unlink()
        except OSError:
            pass
        raise


# ----------------------------------------------------------------------------
# エンジンの仕事(Engine に混ぜる)
# ----------------------------------------------------------------------------
class TakeMixin:
    """Engine に混ぜる。Engine の self.cp・self._spawn・self._send・self._ready_ws・self._await_final、
    LinkMixin の self.link・self._token_ok・self._json_err を使う。"""

    def _take_init(self, take_dir):
        self.take_dir = Path(take_dir)
        self.take = dict(IDLE)   # 最後の TAKE の情報(§6.2)
        self._take_n = 0         # Link から始めた TAKE の通し番号(req の "link-take-<番号>")

    @staticmethod
    def _take_args(name, sb, eb):
        """要求の name・start_beat・end_beat を確かめる → (name, start_beat, end_beat)。形が違えば ExportFail(bad_request)"""
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)   # noqa: E731
        if name is not None and not isinstance(name, str):
            raise ExportFail("bad_request", "name は文字列(省くと physpiano)")
        sb = 0.0 if sb is None else sb
        if not num(sb) or sb < 0:
            raise ExportFail("bad_request", "start_beat は 0 以上の数")
        if eb is not None and (not num(eb) or eb <= sb):
            raise ExportFail("bad_request", "end_beat は start_beat より後の数(省くと曲の終わり + 余韻まで)")
        return name, float(sb), None if eb is None else float(eb)

    def _take_begin(self, req, name, sb, eb, ws=None):
        """TAKE を始める(待たない)。書いている途中なら ExportFail(busy)、プロジェクトがなければ ExportFail(bad_request)。
        状態はここで rendering にする(返事のすぐあとに読んだ /link/status でも rendering に見えるように。await を挟まないので
        2 つの要求が同時に来ても、始まるのは 1 つだけ)"""
        if self.take["state"] == "rendering":
            raise ExportFail("busy", "TAKE を書いている途中(同時に書く TAKE は 1 つ)")
        if self.cp is None:
            raise ExportFail("bad_request", "プロジェクトがまだない(先に project.set)")
        self.take = {**IDLE, "state": "rendering", "start_beat": sb}
        self._spawn(self._take_run(req, name, sb, eb, ws), "TAKE")

    async def _export_take(self, ws, msg):
        """画面の export(kind: "take")。始めたら、あとは export.progress / export.done / export.error で返す"""
        req = msg.get("req")
        try:
            if msg.get("kind") != "take":
                raise ExportFail("bad_request", f"export の kind は \"take\" か省く(いまは {msg.get('kind')!r})")
            if req is None:
                raise ExportFail("bad_request", "export には req が要る")
            name, sb, eb = self._take_args(None, msg.get("start_beat"), msg.get("end_beat"))
            self._take_begin(req, name, sb, eb, ws)
        except ExportFail as e:
            await self._send(ws, {"type": "export.error", "req": req, "code": e.code, "message": e.message})

    async def handle_link_take(self, request):
        """POST /link/take {instance, name?, start_beat?, end_beat?} → {}。書いている途中なら 409 {"error": "busy"}。
        ほかの Link がつながっていれば 409 in_use、形が違えば 400"""
        if not self._token_ok(request):
            return self._json_err(403, "auth", "token が違う")
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return self._json_err(400, "bad_request", "JSON が読めない")
        if not isinstance(body, dict):
            return self._json_err(400, "bad_request", "JSON のオブジェクトを送る")
        inst = body.get("instance")
        if not isinstance(inst, str) or not inst:
            return self._json_err(400, "bad_request", "instance(文字列)が要る")
        if self.link is not None and self.link["instance"] != inst:
            return self._json_err(409, "in_use", "このエンジンは別の physpiano Link が使っている")
        if self.link is not None:
            self.link["seen"] = time.monotonic()
        try:
            name, sb, eb = self._take_args(body.get("name"), body.get("start_beat"), body.get("end_beat"))
            self._take_begin(f"link-take-{self._take_n + 1}", name, sb, eb)
        except ExportFail as e:
            return self._json_err(409 if e.code == "busy" else 400, e.code, e.message)
        self._take_n += 1
        return web.json_response({})

    async def _take_send(self, ws, msg):
        """画面に送る: 始めた画面の接続(画面から始めたとき)と、今の画面(Link から始めたとき・画面がつなぎ直したとき)"""
        sent = []
        for w in (ws, self._ready_ws()):
            if w is not None and w not in sent:
                sent.append(w)
                await self._send(w, msg)

    async def _take_run(self, req, name, sb, eb, ws):
        try:
            await self._take_write(req, name, sb, eb, ws)
        except asyncio.CancelledError:
            self.take = {**self.take, "state": "error", "error": "エンジンが止まった"}
            raise
        except ExportFail as e:
            await self._take_fail(req, ws, e.code, e.message)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            await self._take_fail(req, ws, "internal", f"TAKE を書けなかった: {type(e).__name__}: {e}")

    async def _take_fail(self, req, ws, code, message):
        self.take = {**self.take, "state": "error", "error": message}
        print(f"physpiano engine: TAKE を書けなかった({code}): {message}", file=sys.stderr)
        await self._take_send(ws, {"type": "export.error", "req": req, "code": code, "message": message})

    async def _take_write(self, req, name, sb, eb, ws):
        async def progress(frac):
            self.take["fraction"] = frac
            await self._take_send(ws, {"type": "export.progress", "req": req, "fraction": frac})

        # 本番がそろうまで待つ(export と同じ。待つ間に版が変わったら新しい版を待つ)。始めた画面が切れても待つ
        fin = await self._await_final(progress)
        cp, fs, y, rev = fin.cp, fin.fs, fin.y, fin.rev
        loop = asyncio.get_running_loop()
        a = sample_of(cp.tempo.sec(sb), fs)
        if eb is None:
            se = fin.strings_end if fin.strings_end is not None else len(y)
            b = await loop.run_in_executor(None, auto_end, cp, fs, se)
            if b <= a:
                raise ExportFail("bad_request", f"start_beat({sb:g})が曲の終わり + 余韻より後")
        else:
            b = sample_of(cp.tempo.sec(eb), fs)
            if b <= a:
                raise ExportFail("bad_request", "end_beat は start_beat より後")   # 同じサンプルに丸まったとき
        bar = bar_of_beat(fin.doc["meter"], sb)
        when = time.localtime()
        pid8 = _BAD.sub("_", cp.project_id[:8]).strip(" .") or "project"
        stem = take_stem(name, bar, rev, when)
        desc = f"physpiano take: project {pid8} r{rev} bar {bar}"
        ref = f"physpiano {pid8} r{rev}"
        path = await loop.run_in_executor(None, lambda: write_take(self.take_dir / pid8, stem, y, a, b, fs,
                                                                    description=desc, originator_ref=ref, when=when))
        self.take = {"state": "done", "fraction": 1.0, "path": str(path), "rev": rev, "bar": bar, "start_beat": sb,
                     "start_s": a / fs, "frames": b - a, "sample_rate": fs, "error": None}
        print(f"  TAKE: {path}(r{rev}・{bar} 小節目から・{(b - a) / fs:.1f} 秒)")
        await self._take_send(ws, {"type": "export.progress", "req": req, "fraction": 1.0})
        await self._take_send(ws, {"type": "export.done", "req": req, "path": str(path), "take": dict(self.take)})
