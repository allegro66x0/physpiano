"""physpiano Link とのつなぎ(docs/app_design.md §6.1)。Engine(server.py)に混ぜて使う。

- 共有バッファ(buffer.py)に計算した音を書く(Link が attach してから)。
- 50 Hz でバッファの「Link の状態」を読む: heartbeat が 0.5 秒止まったら Link なし。playing の間はスタンドアロン再生を止め、
  画面に host を 20 Hz で送る(止まったら 1 回)。DAW の sample_rate がエンジンの fs と 0.3 秒続けて違えば、その fs で計算し直す
  (Renderer・下書き・再生を作り直す。新しい generation のファイルになる)。offline で need があればその時刻を先に計算する。
- HTTP: POST /link/attach・GET /link/status・GET /link/project・POST /link/detach・POST /app/show・
  POST /link/take(TAKE を書き始める。§6.2。中身は take.py。status には最後の TAKE の情報 take も付ける)。
  token は X-Physpiano-Token ヘッダか ?token=。Link は 1 つだけ(2 つ目の attach は 409)。
- attach で来た project は画面に project.load で渡す。そのあと 3 秒の間に画面から届く「別の id の」project.set は捨てる
  (つないだ直後の画面が、読み込む前の自分のプロジェクトを送ってきて、DAW のソングの版を上書きしないように)。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
import traceback
import uuid

from aiohttp import web

from . import ENGINE_VERSION, ROOT
from .project import ProjectError, compile_project, sample_of

LINK_HZ = 50
HOST_EVERY = 2            # LINK_HZ / 2 = 25 Hz で host を送る
PRESENT_S = 0.5           # heartbeat がこれだけ止まったら Link なし
FS_SETTLE_S = 0.3         # DAW の sample_rate がこれだけ続けて違ったら計算し直す
STALE_LINK_S = 5.0        # attach した Link が status も heartbeat もこれだけ来なければ、別の Link の attach を許す
LOAD_GUARD_S = 3.0        # project.load のあと、別の id の project.set を捨てる時間


def new_project_doc() -> dict:
    doc = json.loads((ROOT / "docs" / "schema" / "examples" / "project_min.json").read_text(encoding="utf-8"))
    doc["id"] = str(uuid.uuid4())
    doc["engine_version"] = ENGINE_VERSION
    doc["notes"] = []
    return doc


def project_digest(doc) -> bytes:
    return hashlib.md5(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode("utf-8")).digest()


# 曲の長さの上限 [秒](鳴る音符の終わり・sustain / sostenuto の点のうち、いちばん遅いもの)。
# 第1段階は変更のたびに全体を計算し直し、曲の長さぶんの配列(ペダル・響板への力・共鳴弦・下書き・本番・再生用・
# 共有バッファ)を何本も持つので、メモリは曲の長さに比例する。測った値(2026-12-05、48 kHz、音符 2 つ・ペダルを
# 踏みっぱなし): 60 秒の曲で 0.6 GB・240 秒で 2.3 GB(曲 1 秒あたり約 10 MB。起動したときの約 1.1 GB に足す)。
# 10 分で約 6 GB(+ 1.1 GB)になり、DAW といっしょに 16 GB の PC で動かせるぎりぎり。ピアノの 1 曲(1 楽章)は
# たいていこれに収まる。上限がないと、音符を遠くへ動かしただけで何十 GB も取りに行って落ちる。
# 96 kHz ではメモリは倍になる(上限は秒で決める。サンプルレートを変えただけで受けたり受けなかったりしないように)。
MAX_SONG_S = 600.0


def check_length(doc, cp):
    """曲が MAX_SONG_S より長ければ ProjectError(いちばん遅い音符かペダルの点の path)。"""
    worst = None   # (秒, path)
    for n in cp.notes:
        end = n.t + n.dur
        if end > MAX_SONG_S and (worst is None or end > worst[0]):
            worst = (end, f"/notes/{n.index}/{'beat' if n.t > MAX_SONG_S else 'len'}")
    for kind in ("sustain", "sostenuto"):     # make_plan がこの最後の点まで配列を取る(soft は取らない)
        for j, p in enumerate(doc["pedals"][kind]):
            s = cp.tempo.sec(float(p[0]))
            if s > MAX_SONG_S and (worst is None or s > worst[0]):
                worst = (s, f"/pedals/{kind}/{j}/0")
    if worst is not None:
        raise ProjectError("invalid_project",
                           f"曲が長すぎる({worst[0] / 60:.1f} 分)。{MAX_SONG_S / 60:.0f} 分までにする"
                           f"(長さに比例してメモリを使う。48 kHz で 10 分あたり約 6 GB)", worst[1])


def compile_checked(doc, fs):
    """compile_project に曲の長さの上限を足したもの(executor で呼ぶ)。プロジェクトを変える入口はみなこれを使う。"""
    cp = compile_project(doc, fs)
    check_length(doc, cp)
    return cp


class LinkMixin:
    """Engine に混ぜる。Engine の self.renderer・self.player・self.cp・self.project・self.rev・self.ws・self.fs を使う。"""

    def _link_init(self):
        self.buffers = None            # BufferManager(最初の attach で作る)
        self.link = None               # {"instance", "seen"}
        self.link_present = False
        self.link_playing = False
        self.link_state = None         # 最後に読んだ Link の状態
        self._hb_key = None
        self._hb_t = 0.0
        self._host_on = False
        self._fs_want = (None, 0.0)
        self._switching = False
        self._digests = {}             # rev → プロジェクトのハッシュ
        self._ws_state = {}            # ws → hello の状態(load_pid など)
        self._pub_lock = threading.Lock()   # 共有バッファに書く人を 1 人に(計算のスレッドと attach の executor)
        self._pub_last = None          # 最後に出たバッファ (buf, rev, segs, complete, Compiled, fs)
        self._tempo_warned = False     # テンポの点が多すぎることを今の画面に知らせた

    # --- 計算のスレッドから ---------------------------------------------------------
    def _link_publish(self, buf, rev, r=None):
        """計算のスレッド(on_buffer)から: 出たバッファを覚えて、Link がつながっていれば共有バッファに書く。
        バッファとその区間の状態は、Renderer が on_buffer を呼ぶ前にそろえて置いたものをここで写す(あとで読むと、
        次の版の途中のものと混ざる)。"""
        r = r or self.renderer
        snap = (buf, rev, list(r.buffer_segs), r.buffer_complete, r.buffer_cp, r.fs)
        with self._pub_lock:
            self._pub_last = snap
            self._link_write_locked()

    def _link_write_locked(self) -> bool:
        """_pub_lock を持って呼ぶ。最後に出たバッファを共有バッファに書く(→ 書いたか)。書く人(計算のスレッドと attach)を
        1 人にして、いつも最後に出たものを書くので、順番が入れ替わっても古いものが後から上書きしない。
        今のプロジェクトの音でなければ書かない。今の版(self.rev)より前の音なら、本番を古い本番に下げて書く。"""
        bm, snap = self.buffers, self._pub_last
        if bm is None or self.link is None or snap is None:
            return False
        buf, rev, segs, complete, cp, fs = snap
        if buf is None or cp is None or fs != self.fs or cp.project_id != self.project_id:
            return False
        if rev != self.rev:
            # 今の版より前の音(新しい版を受けて、まだその音が出ていない): 本番の印は付けない(古い本番として書く)。
            # 以前は、同じ id のプロジェクトで attach し直したとき、mark_stale_from で下げた印をここで本番に書き戻し、
            # バウンス中の DAW が前の版を本番として読みえた
            segs = [(a, b, "stale" if st == "final" else st) for a, b, st in segs]
            complete = False
        try:
            bm.publish(cp.project_id, fs, cp.tempo, buf, segs, self._digests.get(rev), complete=complete)
            return True
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return False

    def _link_initial_publish(self):
        """attach した直後: 今の音があれば書く。なければ(違うプロジェクトの音しかなければ)空のファイルとテンポ表。"""
        from .buffer import BufferManager
        if self.buffers is None:
            self.buffers = BufferManager()
        with self._pub_lock:
            if not self._link_write_locked() and self.cp is not None:
                self.buffers.init_tempo(self.cp.project_id, self.fs, self.cp.tempo)

    # --- プロジェクトを入れる(project.set と attach の共通) -----------------------------
    async def _set_project(self, doc, cp, rev, ws, load=False):
        from .project import prep_keys
        from .render import change_time
        old = self.cp
        self.project, self.cp, self.rev, self.project_id = doc, cp, rev, cp.project_id
        self._digests[rev] = project_digest(doc)
        for k in sorted(self._digests)[:-8]:
            del self._digests[k]
        if load and ws is not None:
            await self._send(ws, {"type": "project.load", "rev": rev, "project": doc})
            self._mark_loaded(ws, cp.project_id, rev)
            self._sent_tuning = None
            self._sent_preps = 0
        if ws is not None:
            if self._sent_tuning != cp.tuning_sig:
                self._sent_tuning = cp.tuning_sig
                await self._send(ws, {"type": "tuning.keys", "rev": rev, "keys": cp.keys})
            psig = (cp.preps_sig, cp.grid)
            if self._sent_preps != psig:
                # 弦ごとの仕込み(画面は TOML を読まずにこれで描く)。表か格子(pitch_grid。§8.13)が変わったときだけ
                self._sent_preps = psig
                await self._send(ws, {"type": "preps.keys", "rev": rev, **prep_keys(cp.prep_table, cp.grid)})
            for nid, err in cp.silent.items():
                await self._send(ws, err.to_msg(rev=rev))
        await self._warn_tempo(ws, doc, cp, rev)
        # 共有バッファ: 変わったところから後ろの本番を古い本番に下げる(§5)。書いている途中の publish を待つことが
        # あるので executor で(asyncio のループを止めない)
        if self.buffers is not None and old is not None and old.project_id == cp.project_id:
            t, knobs = change_time(old, cp)
            if t is not None or knobs:
                await asyncio.get_running_loop().run_in_executor(
                    None, self.buffers.mark_stale_from, 0 if (knobs or t is None) else sample_of(t, self.fs))
        self.renderer.submit(rev, cp)

    async def _warn_tempo(self, ws, doc, cp, rev):
        """テンポの点が共有バッファのテンポ表(buffer.TEMPO_MAX 点。Link の側も同じ大きさ)に入りきらないとき、画面に知らせる。
        計算はそのまま続ける(エディタの再生・書き出しは正しい)。DAW では最初の TEMPO_MAX 点のテンポ表で拍を秒にするので、
        その先の位置がずれる。以前は黙って切り捨てていた。編集のたびに送らないよう、越えたとき(と画面がつないだあと)に 1 回"""
        from .buffer import TEMPO_MAX
        tm = cp.tempo
        if len(tm.beats) <= TEMPO_MAX:
            self._tempo_warned = False
            return
        if self._tempo_warned or ws is None:
            return
        self._tempo_warned = True
        b = tm.beats[TEMPO_MAX]
        i = next((i for i, p in enumerate(doc["tempo"]) if float(p["beat"]) >= b), TEMPO_MAX)
        msg = (f"テンポの点が {len(tm.beats)} 個ある。DAW(physpiano Link)に渡せるのは {TEMPO_MAX} 個までなので、"
               f"DAW で鳴らすと {b:g} 拍から後ろの位置がずれる(エディタの再生・書き出しは正しい)。{TEMPO_MAX} 個までにする")
        print(f"  {msg}")
        await self._send(ws, {"type": "error", "code": "invalid_project", "message": msg, "path": f"/tempo/{i}", "rev": rev})

    def _mark_loaded(self, ws, project_id, rev):
        """画面に project.load を送った: その id と rev を覚える(_guard_set が読む)"""
        st = self._ws_state.get(ws)
        if st is not None:
            st["load_pid"], st["load_t"], st["load_rev"] = project_id, time.monotonic(), rev

    def _guard_set(self, ws, doc, rev=None) -> bool:
        """project.load の前に画面が送っていた project.set か(捨てる)。
        - rev が、その画面に渡した最後の load の rev 以下: id によらず捨てる。画面は load を受けるとその rev から数え直すので、
          load より後に作った版は必ずそれより大きい(以前は id だけで見ていて、同じ id の古い版が DAW のソングの版を上書きした)
        - load から LOAD_GUARD_S 秒の間に届いた、別の id の版: 捨てる(読み込む前の自分のプロジェクト)"""
        st = self._ws_state.get(ws)
        if not st:
            return False
        if rev is not None and st.get("load_rev") is not None and rev <= st["load_rev"]:
            return True
        if st.get("load_pid") is None:
            return False
        if time.monotonic() - st["load_t"] > LOAD_GUARD_S:
            st["load_pid"] = None
            return False
        if isinstance(doc, dict) and doc.get("id") == st["load_pid"]:
            st["load_pid"] = None
            return False
        return True

    async def _link_on_hello(self, ws):
        """Link がつながっている間に画面がつないだ: エンジンのプロジェクト(DAW のソングの版)を画面に渡す。
        rev を 1 つ上げるので、その rev で計算も始める(中身は同じなので前の本番がそのまま使われ、すぐ終わる)。
        以前は計算を始めず、status も export.done も来なかった"""
        if self.link is None or self.project is None:
            return
        rev = (self.rev or 0) + 1
        self.rev = rev
        self._digests[rev] = project_digest(self.project)
        await self._send(ws, {"type": "project.load", "rev": rev, "project": self.project})
        self._mark_loaded(ws, self.project_id, rev)
        if self.cp is not None:
            await self._warn_tempo(ws, self.project, self.cp, rev)
            self.renderer.submit(rev, self.cp)

    # --- HTTP -------------------------------------------------------------------
    def _token_ok(self, request) -> bool:
        return (request.headers.get("X-Physpiano-Token") or request.query.get("token")) == self.token

    def _json_err(self, status, code, message, **kw):
        return web.json_response({"error": code, "message": message, **kw}, status=status)

    async def handle_link_attach(self, request):
        if not self._token_ok(request):
            return self._json_err(403, "auth", "token が違う")
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return self._json_err(400, "bad_request", "JSON が読めない")
        inst = body.get("instance") if isinstance(body, dict) else None
        if not isinstance(inst, str) or not inst:
            return self._json_err(400, "bad_request", "instance(文字列)が要る")
        loop = asyncio.get_running_loop()
        # プロジェクトを変える入口は 1 つずつ(server.py の _proj_lock)。compile を待つ間に画面の project.set や
        # サンプルレートの切り替えが割り込むと、rev と中身が食い違う
        async with self._proj_lock:
            now = time.monotonic()
            if self.link is not None and self.link["instance"] != inst and (
                    self.link_present or now - self.link["seen"] < STALE_LINK_S):
                return self._json_err(409, "in_use", "このエンジンは別の physpiano Link が使っている(第1段階ではエンジン 1 つに Link 1 つ)")
            doc = body.get("project")
            if doc is None and self.project is None:
                doc = new_project_doc()
            if doc is not None:
                try:
                    cp = await loop.run_in_executor(None, compile_checked, doc, self.fs)
                except ProjectError as e:
                    return web.json_response(e.to_msg(), status=400)
                await self._set_project(doc, cp, (self.rev or 0) + 1, self._ready_ws(), load=True)
            self.link = {"instance": inst, "seen": now}
            await loop.run_in_executor(None, self._link_initial_publish)
            info = self.buffers.info()
            return web.json_response({"project_id": self.project_id, "rev": self.rev, "buffer": info["buffer"],
                                      "generation": info["generation"], "engine_version": ENGINE_VERSION})

    async def handle_link_status(self, request):
        if not self._token_ok(request):
            return self._json_err(403, "auth", "token が違う")
        inst = request.query.get("instance")
        attached = self.link is not None and self.link["instance"] == inst
        if attached:
            self.link["seen"] = time.monotonic()
        info = self.buffers.info() if self.buffers is not None else {"buffer": None, "generation": None}
        st = self.renderer.snapshot()
        return web.json_response({
            "project_id": self.project_id, "rev": self.rev, "buffer": info["buffer"], "generation": info["generation"],
            "sample_rate": self.fs, "editor": self.ws is not None and not self.ws.closed,
            "pending": st.pending if st.rev == self.rev else None, "eta_s": st.eta_s if st.rev == self.rev else None,
            "attached": attached, "take": dict(self.take)})

    async def handle_link_project(self, request):
        if not self._token_ok(request):
            return self._json_err(403, "auth", "token が違う")
        return web.json_response({"rev": self.rev, "project": self.project})

    async def handle_link_detach(self, request):
        if not self._token_ok(request):
            return self._json_err(403, "auth", "token が違う")
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        if self.link is not None and isinstance(body, dict) and body.get("instance") == self.link["instance"]:
            self.link = None
            self.link_present = self.link_playing = False
        return web.json_response({})

    async def handle_app_show(self, request):
        if not self._token_ok(request):
            return self._json_err(403, "auth", "token が違う")
        # 今は既定のブラウザで画面を開く(あとで pywebview の窓を前に出す)
        import webbrowser
        await asyncio.get_running_loop().run_in_executor(None, webbrowser.open, self.url)
        return web.json_response({})

    def _link_routes(self, app):
        app.router.add_post("/link/attach", self.handle_link_attach)
        app.router.add_get("/link/status", self.handle_link_status)
        app.router.add_get("/link/project", self.handle_link_project)
        app.router.add_post("/link/detach", self.handle_link_detach)
        app.router.add_post("/link/take", self.handle_link_take)   # take.py
        app.router.add_post("/app/show", self.handle_app_show)

    # --- Link の状態を読む ----------------------------------------------------------
    async def _link_pump(self):
        n = 0
        while True:
            await asyncio.sleep(1.0 / LINK_HZ)
            n += 1
            bm = self.buffers
            if bm is None:
                continue
            try:
                await self._link_tick(bm, n)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    async def _link_tick(self, bm, n):
        bm.sweep()
        got = bm.read_link()
        now = time.monotonic()
        st = got[0] if got else None
        if st is not None:
            key = (str(got[1]), st["heartbeat"])
            if key != self._hb_key:
                self._hb_key, self._hb_t = key, now
        present = st is not None and st["heartbeat"] > 0 and now - self._hb_t < PRESENT_S
        playing = present and st["playing"] == 1
        self.link_present = present
        self.link_state = st if present else None
        if present and self.link is not None:
            self.link["seen"] = now
        if playing:
            if self.player is not None and self.player.playing:
                self.player.stop()
                await self._send_transport()
            if self.cp is not None and not st["offline"]:
                self.renderer.focus_s = self.cp.tempo.sec(max(0.0, st["ppq"]))
            if n % HOST_EVERY == 0:
                await self._send_host(st, True)
            self._host_on = True
        elif self._host_on:
            await self._send_host(st, False)
            self._host_on = False
        self.link_playing = playing
        if present and st["offline"] and st["need_start_s"] >= 0:
            self.renderer.focus_s = float(st["need_start_s"])
        # DAW のサンプルレート
        sr = int(st["sample_rate"]) if present else 0
        if present and sr > 0 and sr != self.fs and not self._switching:
            if self._fs_want[0] != sr:
                self._fs_want = (sr, now)
            elif now - self._fs_want[1] >= FS_SETTLE_S:
                self._fs_want = (None, 0.0)
                self._switching = True
                self._spawn(self._switch_fs(sr), "サンプルレートの切り替え")
        elif not present or sr == self.fs:
            self._fs_want = (None, 0.0)

    async def _send_host(self, st, playing):
        if self.ws is None:
            return
        msg = {"type": "host", "playing": bool(playing)}
        if st is not None:
            msg.update(bpm=round(float(st["bpm"]), 6), ppq=round(float(st["ppq"]), 6), sample_rate=int(st["sample_rate"]))
        await self._send(self.ws, msg)

    async def _switch_fs(self, fs):
        """DAW のサンプルレートで計算し直す(Renderer・下書き・スタンドアロン再生を作り直す)。
        プロジェクトを変える入口の 1 つなので _proj_lock を持って通す。以前はロックがなく、compile を待つ間に届いた
        project.set の新しい rev で、ここで読んだ古い文書を計算した(画面の編集が消える)"""
        loop = asyncio.get_running_loop()
        old = None
        try:
            async with self._proj_lock:
                old = self.renderer
                self.fs = int(fs)
                self.renderer = self._new_renderer()   # 古い Renderer が出すバッファは、もう使わない(_on_buffer)
                if self.audio:
                    from .player import Player
                    if self.player is not None:
                        try:
                            self.player.close()
                        except Exception:  # noqa: BLE001
                            pass
                    try:
                        self.player = Player(self.fs)
                    except Exception:  # noqa: BLE001
                        self.player = None
                if self.project is not None:
                    try:
                        cp = await loop.run_in_executor(None, compile_checked, self.project, self.fs)
                    except Exception as e:  # noqa: BLE001
                        # この fs では計算できない。古い fs の Compiled は残さない(以前は残したまま新しい Renderer に
                        # 何も頼まず、音が出ないうえに書き出しが本番を永遠に待った)。cp がなければ書き出し・再生は
                        # 「プロジェクトがまだない」になり、次の project.set で計算し直す。画面には理由を送る
                        traceback.print_exc()
                        self.cp = None
                        err = e.to_msg(rev=self.rev) if isinstance(e, ProjectError) else {
                            "type": "error", "code": "internal", "rev": self.rev,
                            "message": f"サンプルレート {self.fs} Hz で計算し直せない: {type(e).__name__}: {e}"}
                        await self._send(self._ready_ws(), err)
                    else:
                        self.cp = cp
                        self.renderer.submit(self.rev, cp)
            print(f"  DAW のサンプルレート {self.fs} Hz で計算し直す")
        finally:
            self._switching = False
            if old is not None:
                # 古い計算のスレッドが止まるのを待つ(最長 5 秒)。ロックの外で待つ(その間も画面の編集を受ける)
                await loop.run_in_executor(None, old.close)
