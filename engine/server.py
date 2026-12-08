"""エンジンのサーバー(docs/app_design.md §1・§4)。127.0.0.1 で HTTP + WebSocket(aiohttp)。

- 起動時に空いているポート(候補 47110 から順に、なければ OS に任せる)と token を決め、
  `%LOCALAPPDATA%\\physpiano\\engine.json` に {port, pid, token} を書く(終わるときに消す)。
- `ws://127.0.0.1:<port>/ws?token=<token>`: token と Origin(同じオリジン。Origin のない接続 = Link などの
  ブラウザでないもの)を確かめる。開発用に --allow-origin で足せる(例 http://localhost:5173)。
  HTTP の Host も 127.0.0.1 / localhost に限る(DNS リバインディング対策)。
- `editor/dist` があれば静的ファイルとして配る。画面は `/?port=…&token=…`(起動したときに表示する URL・Link の窓・
  /app/show が開く)。token なしの `/` は使い方のページを返し、token は渡さない(token が正しく port が違うときだけ直した URL へ)。
- 1 本の接続 = 1 つのプロジェクト。画面が 2 つつながったら後から来たほうを優先し、前の接続には
  `error: replaced` を送って切る。切れてもキャッシュは残す。

受けるメッセージ(§4.1): hello・project.set・view・transport.play・transport.stop・audition・audition.stop・export
(kind: "take" は DAW のトラックに置く用の TAKE。§6.2。take.py)。
link.* の WebSocket のメッセージは使わない(Link は共有バッファ + HTTP。§6.1。linkapi.py)→ bad_request。
送るメッセージ(§4.2): hello.ok・tuning.keys・status(§4.3。rev が変わった最初は full、そのあとは変わった音符だけ。
多くても 5 Hz)・transport(再生中は 20 Hz)・export.progress / export.done / export.error・error。
"""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlencode

from aiohttp import WSMsgType, web

from . import ENGINE_VERSION, PROTOCOL, ROOT, state_dir
from .linkapi import LinkMixin, compile_checked
from .project import ProjectError, make_tuning, sample_of, tuning_keys
from .take import ExportFail, TakeMixin

STATUS_HZ = 5
TRANSPORT_HZ = 20
DEFAULT_PORT = 47110




def documents_dir() -> Path:
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:  # CSIDL_PERSONAL
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def pick_port(host="127.0.0.1", start=DEFAULT_PORT, tries=20) -> int:
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


class Final(NamedTuple):
    """そろった本番(_await_final の戻り値)。どれも同じ版のもの"""
    y: object            # ステレオ float32(拍 0 = サンプル 0)
    cp: object           # その版の Compiled
    rev: int
    fs: int
    doc: dict            # その版のプロジェクト
    strings_end: int | None   # その版の弦の音の終わり [サンプル](render.Plan.strings_end)


class Engine(LinkMixin, TakeMixin):
    """サーバー1つ分の状態(計算・再生・接続)。Link とのつなぎは LinkMixin(linkapi.py)、TAKE は TakeMixin(take.py)。"""

    def __init__(self, fs=None, audio=True, port=None, static_dir=None, allow_origins=(), export_dir=None,
                 write_state=True, string_cache_bytes=1 << 30, take_dir=None):
        from .player import Player
        self.audio = audio
        dev_fs = Player.default_samplerate() if audio else None
        self.fs = int(fs or dev_fs or 44100)
        self.port = port
        self.token = secrets.token_urlsafe(24)
        self.static_dir = Path(static_dir) if static_dir else ROOT / "editor" / "dist"
        self.allow_origins = set(allow_origins)
        self.export_dir = Path(export_dir) if export_dir else documents_dir() / "physpiano" / "exports"
        # TAKE の置き場所(§6.2)。export_dir だけ渡したとき(テスト)は、その中に置く(本物の書類フォルダに書かない)
        self._take_init(Path(take_dir) if take_dir else self.export_dir / "takes" if export_dir
                        else documents_dir() / "physpiano" / "takes")
        self.write_state = write_state
        self.string_cache_bytes = string_cache_bytes
        self.loop: asyncio.AbstractEventLoop | None = None
        self.renderer = self._new_renderer()
        self.player = Player(self.fs) if audio else None
        self.ws: web.WebSocketResponse | None = None   # 今の画面の接続
        self.conns: set = set()
        self.project = None        # 最後に受けた project(dict)
        self.cp = None             # その Compiled
        self.rev = None
        self.project_id = None
        # プロジェクトを変える入口(画面の project.set・Link の attach・画面の hello・サンプルレートの切り替え)を 1 つずつ通す。
        # どれも compile を await する間にほかの入口が割り込めるので、以前は _switch_fs が await から戻ったあと、
        # その間に届いた新しい版の rev で古い文書を計算した
        self._proj_lock = asyncio.Lock()
        self._sent_tuning = None   # 最後に送った tuning.keys の中身
        self._sent_preps = 0       # 最後に送った preps.keys の仕込み表(0 = まだ送っていない)
        self._last_status = {}     # ws → (rev, notes, coverage, pending)
        self._aud_seq = 0          # 試聴の通し番号(届いた順)
        self._aud_cut = 0          # この番号までの試聴は鳴らさない(audition.stop を受けた)
        self._aud_key = {}         # 鍵 → その鍵の最後の試聴の番号
        # 試聴の計算は専用のスレッドで 1 つずつ(final と下書きで別。final の計算中も下書きの試聴はすぐ鳴る)。
        # 以前は既定の executor に出していたので、final を連打すると要らなくなったものまで並んで計算し、同じ executor を
        # 使う compile・mark_stale_from などが待たされた
        self._aud_pool = {True: ThreadPoolExecutor(1, thread_name_prefix="audition-final"),
                          False: ThreadPoolExecutor(1, thread_name_prefix="audition")}
        self._bg: set = set()      # 待たない仕事の task(_spawn)
        self.runner = None
        self.state_path = state_dir() / "engine.json"
        self._link_init()

    def _new_renderer(self):
        """今の fs の Renderer。on_buffer にはどの Renderer からかを付ける(サンプルレートを切り替えたあと、
        閉じる途中の古い Renderer が出したバッファを新しい再生・共有バッファに入れないため)"""
        from .render import Renderer
        r = Renderer(self.fs, string_cache_bytes=self.string_cache_bytes)
        r.on_buffer = lambda buf, rev: self._on_buffer(buf, rev, r)
        r.on_error = lambda msg: self._on_render_error(msg, r)
        return r

    # --- 計算のスレッドから -------------------------------------------------------
    def _on_buffer(self, buf, rev, r=None):
        if r is not None and r is not self.renderer:
            return   # 作り直す前の Renderer(サンプルレートが違う)
        if self.player is not None:
            self.player.set_buffer(buf)
        self._link_publish(buf, rev, r)   # Link がつながっていれば共有バッファにも

    def _on_render_error(self, msg, r=None):
        if r is not None and r is not self.renderer:
            # 閉じる途中の古い Renderer(サンプルレートを切り替えた)の失敗は、今の音とは関係ないので画面には送らない
            print(f"physpiano engine: 作り直す前の Renderer の失敗(画面には送らない): {msg.get('message')}", file=sys.stderr)
            return
        if self.loop is not None:
            self.loop.call_soon_threadsafe(lambda: self._spawn(self._send_all(msg), "render_error を送る"))

    # --- 待たない仕事・定期の仕事 -----------------------------------------------------
    def _spawn(self, coro, name):
        """待たない仕事(書き出し・試聴・サンプルレートの切り替え・送るだけのもの)を task にする。task の参照を持っておき
        (asyncio は弱い参照しか持たないので、終わる前に消えることがある)、例外で終わったら記録する(以前は黙って消えた)。"""
        t = asyncio.ensure_future(coro)
        self._bg.add(t)

        def done(t):
            self._bg.discard(t)
            if not t.cancelled() and t.exception() is not None:
                print(f"physpiano engine: {name} が例外で終わった", file=sys.stderr)
                traceback.print_exception(t.exception())

        t.add_done_callback(done)
        return t

    async def _keep_running(self, name, fn):
        """定期の仕事(status・transport・Link の状態)を回し続ける。例外で抜けたら記録して 1 秒後に作り直す。
        以前は 1 回の例外でその task が黙って止まり、status も transport も二度と送られなかった。"""
        while True:
            try:
                await fn()
                return
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                print(f"physpiano engine: 定期の仕事 {name} が例外で止まった。1 秒後に作り直す", file=sys.stderr)
                traceback.print_exc()
                await asyncio.sleep(1.0)

    # --- 送る ---------------------------------------------------------------------
    async def _send(self, ws, msg):
        if ws is None or ws.closed:
            return
        try:
            await ws.send_str(json.dumps(msg, ensure_ascii=False))
        except (ConnectionResetError, RuntimeError):
            pass

    async def _send_all(self, msg):
        for ws in list(self.conns):
            await self._send(ws, msg)

    # --- HTTP ---------------------------------------------------------------------
    def _host_ok(self, request) -> bool:
        host = (request.host or "").split(":")[0].strip("[]").lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def _origin_ok(self, request) -> bool:
        origin = request.headers.get("Origin")
        if origin is None:
            return True   # ブラウザでない(Link・テスト)
        same = {f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"}
        return origin in same or origin in self.allow_origins

    @web.middleware
    async def _guard(self, request, handler):
        if not self._host_ok(request):
            return web.Response(status=403, text="Host が違う")
        return await handler(request)

    def _usage_page(self, status=200):
        """token なし・違う token で画面(/・/mockups/)を開いたときの使い方。token は渡さない。
        違う token(403)は、たいていエンジンが起動し直して token が変わったあと、前の画面を読み込み直したもの
        (エディタは「読み込み直す」を勧める)。そのときは、開き直す場所が分かるように先に書く"""
        restarted = ("この URL の token は、今動いているエンジンのものではない(エンジンが起動し直すと token が変わる)。\n"
                     "下のどちらかから開き直す(このページを読み込み直しても戻らない)。\n\n") if status == 403 else ""
        return web.Response(status=status, content_type="text/plain", charset="utf-8", text=(
            f"physpiano engine {ENGINE_VERSION}\n\n"
            + restarted +
            "エディタは token の付いた URL で開く:\n"
            "- エンジンを起動したときに表示される「画面: http://127.0.0.1:<port>/?port=…&token=…」\n"
            "- DAW では physpiano Link の窓(上の BROWSER のボタンで、ふつうのブラウザでも開ける)\n\n"
            "token は、同じ PC のほかのプログラムがエンジンを勝手に使わないための鍵なので、ここでは渡さない。\n"))

    def _page_query(self, request, path):
        """画面のページの token と port を確かめる。→ None(そのまま配る)か、返す Response。
        token がない・違う: 使い方のページ(以前は token 付きの URL にリダイレクトしていたので、同じ PC のほかのプロセスが
        / を開くだけで token を取れた)。token が正しくて port がない・違う: port を直した URL へ(ほかの項目は残す)"""
        q = request.query
        tok = q.get("token")
        if tok is None:
            return self._usage_page()
        if not secrets.compare_digest(tok.encode("utf-8"), self.token.encode("utf-8")):
            return self._usage_page(403)
        if q.get("port") != str(self.port):
            qq = dict(q)
            qq["port"] = str(self.port)
            raise web.HTTPFound(f"{path}?{urlencode(qq)}")
        return None

    async def handle_root(self, request):
        bad = self._page_query(request, "/")
        if bad is not None:
            return bad
        index = self.static_dir / "index.html"
        if index.is_file():
            return web.FileResponse(index)
        return web.Response(text=f"physpiano engine {ENGINE_VERSION}(editor/dist がないので画面は配っていない)\n",
                            content_type="text/plain", charset="utf-8")

    async def handle_static(self, request):
        rel = request.match_info["path"]
        base = self.static_dir.resolve()
        p = (base / rel).resolve()
        if not str(p).startswith(str(base)) or not p.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(p)

    async def handle_mockup(self, request):
        """docs/mockups/ の画面の試作(例 /mockups/instrument.html)。/ と同じく port・token の付いた URL で開く。"""
        name = request.match_info["name"]
        bad = self._page_query(request, f"/mockups/{name}")
        if bad is not None:
            return bad
        base = (ROOT / "docs" / "mockups").resolve()
        p = (base / name).resolve()
        if p.parent != base or not p.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(p)

    async def handle_preps(self, request):
        """preps/ の仕込み表(画面の「仕込み」で選ぶ例)。token が要る。
        /preps/index.json → [{file, name, category, description, summary}]、/preps/<名前>.toml → 中身(そのまま)。
        /preps/objects.json → 物体のプリセットの一覧(prep_table.objects_json)"""
        if request.query.get("token") != self.token:
            return web.Response(status=403, text="token が違う")
        name = request.match_info["name"]
        base = (ROOT / "preps").resolve()
        if name == "objects.json":
            from prep_table import objects_json
            return web.json_response(objects_json())
        if name == "index.json":
            from prep_table import load_prep_table
            out = []
            for p in sorted(base.glob("*.toml")):
                try:
                    t = load_prep_table(p)
                    out.append({"file": p.name, "name": t.name, "category": t.category, "description": t.description,
                                "summary": t.summary_text or t.summary()})
                except Exception as e:  # noqa: BLE001
                    out.append({"file": p.name, "name": p.stem, "category": "basic", "description": f"読めない: {e}",
                                "summary": ""})
            return web.json_response(out)
        p = (base / name).resolve()
        if p.parent != base or p.suffix != ".toml" or not p.is_file():
            raise web.HTTPNotFound()
        return web.Response(text=p.read_text(encoding="utf-8"), content_type="text/plain", charset="utf-8")

    # --- WebSocket ----------------------------------------------------------------
    async def handle_ws(self, request):
        if request.query.get("token") != self.token:
            return web.Response(status=403, text="token が違う")
        if not self._origin_ok(request):
            return web.Response(status=403, text="Origin が違う")
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=64 << 20)
        await ws.prepare(request)
        self.conns.add(ws)
        state = {"hello": False, "client": None, "load_pid": None, "load_t": 0.0}
        self._ws_state[ws] = state
        try:
            async for m in ws:
                if m.type != WSMsgType.TEXT:
                    if m.type == WSMsgType.ERROR:
                        break
                    continue
                try:
                    msg = json.loads(m.data)
                    if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
                        raise ValueError("{\"type\": ...} のオブジェクトでない")
                except ValueError as e:
                    await self._send(ws, {"type": "error", "code": "bad_request", "message": f"JSON が読めない: {e}"})
                    continue
                try:
                    await self.dispatch(ws, state, msg)
                except Exception as e:  # noqa: BLE001
                    traceback.print_exc()
                    err = {"type": "error", "code": "internal", "message": f"{type(e).__name__}: {e}"}
                    if "req" in msg:
                        err["req"] = msg["req"]
                    await self._send(ws, err)
        finally:
            self.conns.discard(ws)
            self._ws_state.pop(ws, None)
            self._last_status.pop(ws, None)
            if self.ws is ws:
                self.ws = None
        return ws

    async def dispatch(self, ws, state, msg):
        t = msg["type"]
        req = {"req": msg["req"]} if "req" in msg else {}
        if t == "hello":
            return await self.on_hello(ws, state, msg)
        if not state["hello"]:
            return await self._send(ws, {"type": "error", "code": "bad_request", "message": "最初に hello を送る", **req})
        if t == "project.set":
            return await self.on_project_set(ws, msg)
        if t == "view":
            sb, eb = msg.get("start_beat"), msg.get("end_beat")
            if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (sb, eb)):
                return await self._bad(ws, "view には start_beat・end_beat(数)が要る", req)
            if not (self.player is not None and self.player.playing) and self.cp is not None:
                self.renderer.focus_s = self.cp.tempo.sec(max(0.0, float(sb)))
            return
        if t == "transport.play":
            return await self.on_play(ws, msg, req)
        if t == "transport.stop":
            if self.player is not None:
                self.player.stop()
            return await self._send_transport(ws)
        if t == "audition":
            return await self.on_audition(ws, msg, req)
        if t == "audition.stop":
            self._aud_cut = self._aud_seq   # 計算中の試聴は、できても鳴らさない
            if self.player is not None:
                self.player.audition_stop()
            return
        if t == "export":
            self._spawn(self.on_export(ws, msg), "export")
            return
        if t.startswith("link."):
            return await self._bad(ws, f"{t} は使わない(physpiano Link は共有バッファ + HTTP。§6.1)", req)
        return await self._bad(ws, f"知らない type: {t}", req)

    async def _bad(self, ws, message, req=None):
        await self._send(ws, {"type": "error", "code": "bad_request", "message": message, **(req or {})})

    async def on_hello(self, ws, state, msg):
        if msg.get("protocol") != PROTOCOL:
            return await self._bad(ws, f"protocol は {PROTOCOL}(いまは {msg.get('protocol')!r})")
        client = msg.get("client")
        if client not in ("editor", "link"):
            return await self._bad(ws, "client は \"editor\" か \"link\"")
        state["hello"] = True
        state["client"] = client
        if client == "editor":
            old, self.ws = self.ws, ws
            if old is not None and old is not ws and not old.closed:
                await self._send(old, {"type": "error", "code": "replaced", "message": "別の画面が接続した"})
                await old.close()
        async with self._proj_lock:   # _link_on_hello が rev を上げる(ほかの入口と同じく 1 つずつ)
            # 新しい画面には、次の project.set で仕込み・テンポの点の多すぎも送り直す(ロックの中で戻す。外で戻すと、
            # ロックを待つ間に入った attach などが、まだ hello.ok を送っていないこの画面のつもりで印を付け直す)
            self._sent_preps = 0
            self._tempo_warned = False
            pid = self.project_id if self.project_id is not None else msg.get("project_id")
            await self._send(ws, {"type": "hello.ok", "engine_version": ENGINE_VERSION, "protocol": PROTOCOL,
                                  "project_id": pid, "sample_rate": self.fs})
            state["ready"] = True   # hello.ok を送った(ほかの入口がこの画面に project.load などを送ってよい)
            # 接続したときの鍵の表(プロジェクトがまだなければ 12 平均律)
            keys = self.cp.keys if self.cp is not None else tuning_keys(make_tuning(None, fs=self.fs))
            await self._send(ws, {"type": "tuning.keys", "rev": self.rev if self.rev is not None else 0, "keys": keys})
            if ws is self.ws:
                self._last_status.pop(ws, None)
                await self._link_on_hello(ws)   # Link がつながっていれば、DAW のソングの版を画面に渡す

    def _ready_ws(self):
        """今の画面の接続。まだ hello.ok を送っていなければ None(hello がロックを待っている間に、ほかの入口が
        project.load などを hello.ok より先に送らないように)"""
        ws = self.ws
        if ws is None or ws.closed or not self._ws_state.get(ws, {}).get("ready"):
            return None
        return ws

    async def on_project_set(self, ws, msg):
        rev, doc = msg.get("rev"), msg.get("project")
        if not isinstance(rev, int) or isinstance(rev, bool):
            return await self._bad(ws, "project.set の rev は整数")
        if ws is not self.ws:
            if self.ws is None:
                self.ws = ws
            else:
                return await self._bad(ws, "project.set を送れるのは最後に hello した画面だけ")
        # compile を待つ間に attach・サンプルレートの切り替えが割り込まないように、入口のロックを持ったまま入れ替える
        # (fs もこの間は変わらない)
        async with self._proj_lock:
            if ws is not self.ws:
                return   # ロックを待つ間に別の画面が hello した(この画面は replaced。後から来た画面を優先する)
            if self._guard_set(ws, doc, rev):
                return   # project.load より前に画面が送っていたプロジェクト(DAW のソングの版を守る)
            try:
                cp = await asyncio.get_running_loop().run_in_executor(None, compile_checked, doc, self.fs)
            except ProjectError as e:
                return await self._send(ws, e.to_msg(rev=rev))
            await self._set_project(doc, cp, rev, ws)

    async def on_play(self, ws, msg, req):
        beat = msg.get("beat", 0.0)
        if not isinstance(beat, (int, float)) or isinstance(beat, bool) or beat < 0:
            return await self._bad(ws, "transport.play の beat は 0 以上の数", req)
        if self.link_playing:
            return await self._send(ws, {"type": "error", "code": "host_playing",
                                         "message": "DAW が再生している(physpiano Link)。DAW のほうで止めてから", **req})
        if self.player is None:
            return await self._send(ws, {"type": "error", "code": "internal", "message": "音声の出力をしない設定で起動している(--no-audio)", **req})
        tm = self.cp.tempo if self.cp is not None else None
        pos = sample_of(tm.sec(float(beat)), self.fs) if tm else sample_of(float(beat) * 0.5, self.fs)
        if self.cp is not None:
            self.renderer.focus_s = tm.sec(float(beat))
        try:
            self.player.play(pos)
        except Exception as e:  # noqa: BLE001
            return await self._send(ws, {"type": "error", "code": "internal", "message": f"音声の出力装置が開けない: {e}", **req})
        await self._send_transport(ws)

    async def on_audition(self, ws, msg, req):
        key, cents, vel, len_s = msg.get("key"), msg.get("cents", 0.0), msg.get("vel", 80), msg.get("len_s", 0.8)
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
        if not (isinstance(key, int) and not isinstance(key, bool) and 21 <= key <= 108 and num(cents)
                and isinstance(vel, int) and 1 <= vel <= 127 and num(len_s) and len_s > 0):
            return await self._bad(ws, "audition は key(21〜108)・cents・vel(1〜127)・len_s(> 0)", req)
        if self.player is None:
            return await self._send(ws, {"type": "error", "code": "internal", "message": "音声の出力をしない設定で起動している(--no-audio)", **req})
        cp = self.cp
        if cp is not None and key not in cp.key_f0:
            return await self._send(ws, {"type": "error", "code": "tuning_error", "message": f"鍵 {key} は音律で鳴らない", **req})
        # 計算はスレッドに出して、ここでは待たない。final(仕込んだ音)は低音で数秒かかり、以前はその間 WebSocket の受信が
        # 止まって audition.stop・transport.stop も次の試聴も効かなかった
        self._aud_seq += 1
        seq = self._aud_seq
        self._aud_key[key] = seq
        self._spawn(self._audition(ws, req, seq, msg.get("final") is True, cp, key, float(cents), int(vel),
                                   float(min(len_s, 30.0))), "audition")

    def _audition_live(self, seq, key, final) -> bool:
        """試聴 seq の音ができたとき、まだ鳴らしてよいか。audition.stop のあと・同じ鍵の新しい試聴のあとは鳴らさない。
        final は計算が長いので、ほかの鍵でも新しい試聴が来ていれば鳴らさない(数秒後に前の音が鳴りださないように)"""
        if seq <= self._aud_cut or self._aud_key.get(key) != seq:
            return False
        return not final or seq == self._aud_seq

    async def _audition(self, ws, req, seq, final, cp, key, cents, vel, len_s):
        r = self.renderer
        # final: true = 仕込んだ音(本物の弦をその場で計算。2 回目からはキャッシュ)。なければ下書き
        fn = r.audition_final if final else r.audition_audio
        def run():
            # 始める前に確かめる: 順番を待つ間に新しい試聴・stop が来ていれば計算しない(連打したとき、間のものは飛ばす)
            if not self._audition_live(seq, key, final):
                return None
            return fn(cp, key, cents, vel, len_s)

        try:
            y = await asyncio.get_running_loop().run_in_executor(self._aud_pool[final], run)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return await self._send(ws, {"type": "error", "code": "internal",
                                         "message": f"試聴の音を作れない: {type(e).__name__}: {e}", **req})
        if y is None or r is not self.renderer or not self._audition_live(seq, key, final):
            return   # 鳴らない鍵・サンプルレートが変わった・新しい試聴か stop が来た
        player = self.player
        if player is None:
            return
        try:
            player.audition(key, y)
        except Exception as e:  # noqa: BLE001
            await self._send(ws, {"type": "error", "code": "internal", "message": f"音声の出力装置が開けない: {e}", **req})

    async def on_export(self, ws, msg):
        """書き出し(待たない task)。どこで失敗しても export.error(internal)で返す。以前は例外が出ると何も返さずに
        task が黙って終わり、画面は書き出し中のまま止まった。kind があれば TAKE(§6.2。take.py)。"""
        try:
            if msg.get("kind") is not None:
                return await self._export_take(ws, msg)
            await self._export(ws, msg)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            await self._send(ws, {"type": "export.error", "req": msg.get("req"), "code": "internal",
                                  "message": f"書き出しに失敗した: {type(e).__name__}: {e}"})

    async def _export(self, ws, msg):
        req = msg.get("req")
        sb, eb = msg.get("start_beat", 0.0), msg.get("end_beat")
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
        if req is None or not num(sb) or (eb is not None and not num(eb)) or sb < 0:
            return await self._send(ws, {"type": "export.error", "req": req, "code": "bad_request",
                                         "message": "export には req・start_beat・end_beat が要る"})
        if self.cp is None:
            return await self._send(ws, {"type": "export.error", "req": req, "code": "bad_request",
                                         "message": "プロジェクトがまだない(先に project.set)"})

        async def progress(frac):
            await self._send(ws, {"type": "export.progress", "req": req, "fraction": frac})

        try:
            fin = await self._await_final(progress, alive=lambda: not ws.closed)   # 画面が切れたら待ち続けない
        except ExportFail as e:
            return await self._send(ws, {"type": "export.error", "req": req, "code": e.code, "message": e.message})
        if fin is None:
            return
        y, cp, fs = fin.y, fin.cp, fin.fs
        a = sample_of(cp.tempo.sec(float(sb)), fs)
        b = len(y) if eb is None else sample_of(cp.tempo.sec(float(eb)), fs)
        if b <= a:
            return await self._send(ws, {"type": "export.error", "req": req, "code": "bad_request",
                                         "message": "end_beat は start_beat より後"})
        # 送られた範囲(画面は 0 〜 最後の音の終わり + 4 拍)に、残響の尾(IR の長さ)を足して書く(§8.5)
        import numpy as np
        from .render import ir_len
        b += ir_len(cp, fs)
        seg = np.zeros((b - a, 2), np.float32)
        m = max(0, min(b, len(y)) - a)
        seg[:m] = y[a:a + m]
        if b < len(y):   # まだ鳴っている途中で切るときは 10 ms でフェード
            nf = min(len(seg), int(0.010 * fs))
            seg[-nf:] *= np.linspace(1.0, 0.0, nf, dtype=np.float32)[:, None]
        try:
            self.export_dir.mkdir(parents=True, exist_ok=True)
            name = f"{cp.project_id[:8]}_{time.strftime('%Y%m%d-%H%M%S')}.wav"
            path = self.export_dir / name
            from scipy.io import wavfile
            await asyncio.get_running_loop().run_in_executor(None, wavfile.write, str(path), fs, seg)
        except Exception as e:  # noqa: BLE001
            return await self._send(ws, {"type": "export.error", "req": req, "code": "internal", "message": str(e)})
        await self._send(ws, {"type": "export.progress", "req": req, "fraction": 1.0})
        await self._send(ws, {"type": "export.done", "req": req, "path": str(path)})

    async def _await_final(self, progress, alive=None) -> Final | None:
        """今の版の本番がそろうのを待つ(export と TAKE の共通)。待つ間にプロジェクトが変わったら、新しい版を待ち直す
        (書くのは、そろったときの最新の版の音。そろったあとに来た版は次の書き出しで)。サンプルレートを切り替えたら
        新しい Renderer を待つ(古いものは本番を出さない)。
        progress(fraction): 進み具合(0〜0.99)を知らせる。alive(): False になったら待つのをやめて None。
        → Final(どれも同じ版のもの。await を挟まずに読む)。計算に失敗した版・プロジェクトがないときは ExportFail。"""
        total = None
        while True:
            if alive is not None and not alive():
                return None
            if self.cp is None:
                # サンプルレートを切り替えて計算し直せなかった(_switch_fs)。以前は来ない本番を待ち続けた
                raise ExportFail("bad_request", "プロジェクトがない(サンプルレートを切り替えて計算し直せなかった。"
                                                "編集すると計算し直す)")
            r = self.renderer
            rev = self.rev
            y = r.final_for(rev)
            if y is not None and rev == self.rev:
                end = r.final_end
                return Final(y, self.cp, rev, self.fs, self.project,
                             end[1] if end is not None and end[0] == rev else None)
            if r.failed is not None and r.failed[0] == rev:
                raise ExportFail("render_error", r.failed[1])
            st = r.snapshot()
            if st.rev == rev:
                total = max(total or 0, st.pending)
                frac = 0.0 if not total else max(0.0, min(0.99, 1 - st.pending / total))
                await progress(round(frac, 3))
            await asyncio.sleep(0.25)

    # --- 定期的に送るもの ------------------------------------------------------------
    async def _status_pump(self):
        while True:
            await asyncio.sleep(1.0 / STATUS_HZ)
            ws = self.ws
            if ws is None or ws.closed:
                continue
            st = self.renderer.snapshot()
            if st.rev is None or st.rev != self.rev:
                continue
            last = self._last_status.get(ws)
            if last is not None and last[0] == st.rev:
                diff = {k: v for k, v in st.notes.items() if last[1].get(k) != v}
                if not diff and last[2] == st.coverage and last[3] == st.pending:
                    continue
                msg = {"type": "status", "rev": st.rev, "full": False, "notes": diff, "coverage": st.coverage,
                       "pending": st.pending, "eta_s": st.eta_s}
            else:
                msg = {"type": "status", "rev": st.rev, "full": True, "notes": st.notes, "coverage": st.coverage,
                       "pending": st.pending, "eta_s": st.eta_s}
            self._last_status[ws] = (st.rev, st.notes, st.coverage, st.pending)
            await self._send(ws, msg)

    async def _send_transport(self, ws=None):
        p = self.player
        if p is None:
            return
        pos, now = p.position()
        tm = self.cp.tempo if self.cp is not None else None
        beat = tm.beat(pos / self.fs) if tm else pos / self.fs * 2.0
        msg = {"type": "transport", "beat": round(beat, 6), "playing": bool(p.playing), "engine_time": round(now, 6),
               "latency_s": round(p.latency_s, 4)}
        if ws is None:
            await self._send(self.ws, msg)
        else:
            await self._send(ws, msg)

    async def _transport_pump(self):
        was = False
        while True:
            await asyncio.sleep(1.0 / TRANSPORT_HZ)
            p = self.player
            if p is None:
                continue
            if p.playing:
                if self.cp is not None:
                    self.renderer.focus_s = p.position()[0] / self.fs
                await self._send_transport()
                was = True
            elif was:
                await self._send_transport()   # 止まった(最後まで再生した)ことを知らせる
                was = False

    # --- 起動・終了 ----------------------------------------------------------------
    def make_app(self) -> web.Application:
        app = web.Application(middlewares=[self._guard], client_max_size=64 << 20)
        app.router.add_get("/ws", self.handle_ws)
        app.router.add_get("/", self.handle_root)
        app.router.add_get("/mockups/{name}", self.handle_mockup)
        app.router.add_get("/preps/{name}", self.handle_preps)
        self._link_routes(app)
        if self.static_dir.is_dir():
            app.router.add_get("/{path:.+}", self.handle_static)
        return app

    async def start(self, host="127.0.0.1"):
        self.loop = asyncio.get_running_loop()
        if self.port is None:
            self.port = pick_port(host)
        self.runner = web.AppRunner(self.make_app(), access_log=None)
        await self.runner.setup()
        site = web.TCPSite(self.runner, host, self.port)
        await site.start()
        if self.port == 0:
            self.port = site._server.sockets[0].getsockname()[1]
        if self.write_state:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps({"port": self.port, "pid": os.getpid(), "token": self.token}),
                                       encoding="utf-8")
        self._tasks = [asyncio.ensure_future(self._keep_running("status", self._status_pump)),
                       asyncio.ensure_future(self._keep_running("transport", self._transport_pump)),
                       asyncio.ensure_future(self._keep_running("link", self._link_pump))]

    async def stop(self):
        for t in getattr(self, "_tasks", []) + list(self._bg):
            t.cancel()
        for pool in self._aud_pool.values():
            pool.shutdown(wait=False, cancel_futures=True)
        for ws in list(self.conns):
            await ws.close()
        if self.runner is not None:
            await self.runner.cleanup()
        if self.player is not None:
            self.player.close()
        self.renderer.close()
        if self.buffers is not None:
            self.buffers.close()
        if self.write_state:
            try:
                d = json.loads(self.state_path.read_text(encoding="utf-8"))
                if d.get("pid") == os.getpid():
                    self.state_path.unlink()
            except Exception:
                pass

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/?port={self.port}&token={self.token}"


def write_install_json():
    """%LOCALAPPDATA%/physpiano/install.json(Link がエンジンを起動するときの方法。§6.1)がなければ、開発用に
    「この python で、このリポジトリの直下から python -m engine --headless」を書く。あれば触らない(インストーラが書いたもの)。"""
    p = state_dir() / "install.json"
    if p.exists():
        return p, False
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"command": [sys.executable, "-m", "engine", "--headless"], "cwd": str(ROOT)},
                            ensure_ascii=False, indent=1), encoding="utf-8")
    return p, True


async def serve(headless=False, idle_exit=0.0, **kw):
    eng = Engine(**kw)
    await eng.start()
    ip, wrote = write_install_json()
    from . import threads
    print(f"physpiano engine {ENGINE_VERSION}  fs={eng.fs}  threads={threads.count()}")
    print(f"  画面: {eng.url}")
    print(f"  楽器の画面の試作: http://127.0.0.1:{eng.port}/mockups/instrument.html?port={eng.port}&token={eng.token}")
    print(f"  ws:   ws://127.0.0.1:{eng.port}/ws?token={eng.token}")
    print(f"  状態: {eng.state_path}")
    print(f"  Link の起動のしかた: {ip}{'(開発用に書いた)' if wrote else ''}")
    if headless:
        print("  (--headless: physpiano Link から起動。画面は DAW の Link の窓か上の URL で)")
    if not eng.static_dir.is_dir():
        print(f"  (画面のファイル {eng.static_dir} がないので配らない)")
    if idle_exit > 0:
        print(f"  Link も画面もいない状態が {idle_exit:.0f} 秒続いたら終わる")
    last_busy = time.monotonic()   # 起動した時から数える(Link は数秒で attach する)
    try:
        while True:
            await asyncio.sleep(2.0 if idle_exit > 0 else 3600)
            if idle_exit <= 0:
                continue
            now = time.monotonic()
            if eng.conns or (eng.link is not None and now - eng.link["seen"] < 5.0):
                last_busy = now
            if now - last_busy > idle_exit:
                print(f"physpiano engine: Link も画面も {now - last_busy:.0f} 秒いないので終わる")
                break
    finally:
        await eng.stop()
