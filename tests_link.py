"""physpiano Link とのつなぎ(docs/app_design.md §6.1)の確認。

    python tests_link.py            # 全部
    python tests_link.py server     # 名前に server を含むものだけ

共有バッファの形(位置・大きさ・seqlock)、書いた音が読める、generation の切り替えと古いファイルの片付け、Link の状態の読み取り、
HTTP(attach / status / project / detach / 409 / token)、host_playing と host、サンプルレートを変えたときの作り直し、
attach したプロジェクトを画面の古い project.set から守る、偽の Link(tools/fake_link.py)で読んで無音でないこと・バウンス、
TAKE(§6.2。POST /link/take・GET /link/status の take の移り変わり・409 busy・画面への export.done)。
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import struct
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "tools"))

from engine import threads  # noqa: E402

threads.configure(None, lower_priority=False)

import numpy as np  # noqa: E402

from engine import buffer as B  # noqa: E402
from engine.project import TempoMap  # noqa: E402

EX = HERE / "docs" / "schema" / "examples"


def load(name):
    return json.loads((EX / name).read_text(encoding="utf-8"))


def small_project(pid="11111111-1111-4111-8111-111111111111"):
    d = load("project_min.json")
    d["id"] = pid
    d["notes"] = [
        {"id": "a", "beat": 0.0, "len": 1.0, "key": 60, "cents": 0.0, "vel": 90},
        {"id": "b", "beat": 1.0, "len": 1.0, "key": 64, "cents": 0.0, "vel": 80},
        {"id": "c", "beat": 2.0, "len": 2.0, "key": 67, "cents": 0.0, "vel": 85},
    ]
    return d


# ----------------------------------------------------------------------------
# バッファのファイル
# ----------------------------------------------------------------------------
def test_layout():
    tmp = Path(tempfile.mkdtemp(prefix="ppbuf_"))
    cap, nb, aoff, size = B.layout(5000)
    assert cap == 5 * 1024 and nb == 5 and aoff == 12288 and size == aoff + cap * 8
    sb = B.SharedBuffer(tmp / "x.1.ppbuf", "pid", 48000, 5000, 7)
    mm = sb.mm
    h = struct.unpack_from(B.HEADER_FMT, mm, 0)
    assert h[0] == b"PPBF" and h[1] == 1 and h[2] == 48000 and h[3] == 2 and h[4] == cap and h[5] == 1024 and h[7] == 7
    assert len(mm) == size
    # テンポ表: 64 に個数、72 から (拍, 秒, bpm)、header_seq は偶数
    tm = TempoMap([{"beat": 0, "bpm": 120}, {"beat": 4, "bpm": 60}])
    sb.write_tempo(tm.beats, tm.secs, tm.bpms)
    assert struct.unpack_from("<Q", mm, 56)[0] % 2 == 0 and struct.unpack_from("<Q", mm, 56)[0] > 0
    assert struct.unpack_from("<I", mm, 64)[0] == 2
    assert struct.unpack_from("<3d", mm, 72 + 24) == (4.0, 2.0, 60.0)
    # 音と状態
    buf = np.random.default_rng(0).standard_normal((3000, 2)).astype(np.float32)
    sb.write(buf, [(0, 1500, "final"), (1500, 3000, "draft")])
    st = np.ndarray((nb,), B.STATE_DTYPE, buffer=mm, offset=8192)
    assert list(st["state"]) == [B.FINAL, B.DRAFT, B.DRAFT, B.EMPTY, B.EMPTY]   # 2 番目のブロックは本番と下書きが混ざる → 下書き
    assert all(int(x) % 2 == 0 for x in st["seq"]) and all(int(x) > 0 for x in st["seq"][:3])
    assert list(st["seq"][3:]) == [0, 0]       # 空・無音のままのブロックは書かない(seq も動かない)
    au = np.ndarray((cap, 2), "<f4", buffer=mm, offset=aoff)
    assert np.array_equal(au[:3000], buf) and not np.any(au[3000:])
    sb.mark_stale_from(0)
    assert list(st["state"][:2]) == [B.STALE, B.DRAFT]
    # 本番 + 空 のブロックは古い本番(バウンスは本番を待つ)
    sb.write(buf[:1500], [(0, 1500, "final"), (1500, 2048, "empty")])
    assert list(st["state"][:2]) == [B.FINAL, B.STALE]
    # その版の本番がそろった(complete): データより後ろのブロックも本番(無音)。バウンスが曲の終わりの先で待たない
    sb.write(buf[:1500], [(0, 1500, "final")], complete=True)
    assert list(st["state"]) == [B.FINAL] * nb and not np.any(au[1500:])
    sb.write(buf[:1500], [(0, 1500, "final")])
    assert list(st["state"]) == [B.FINAL, B.FINAL, B.EMPTY, B.EMPTY, B.EMPTY]
    # Link の状態の場所: 何も書かれていなければ全部 0
    ls = sb.read_link()
    assert ls["heartbeat"] == 0 and ls["playing"] == 0
    struct.pack_into(B.LINK_FMT, mm, B.LINK_OFF, 4, 1, 1, 0, 48000, 0, 3.5, 120.0, 1.0, 42, -1.0, -1.0)
    ls = sb.read_link()
    assert ls["ppq"] == 3.5 and ls["heartbeat"] == 42 and ls["sample_rate"] == 48000 and ls["playing"] == 1
    struct.pack_into("<I", mm, B.LINK_OFF, 5)      # 書いている途中(奇数)なら読めない
    assert sb.read_link() is None
    del st, au, mm
    sb.close()


def test_generation():
    tmp = Path(tempfile.mkdtemp(prefix="ppbuf_"))
    old_retire = B.RETIRE_S
    B.RETIRE_S = 0.0
    try:
        bm = B.BufferManager(tmp)
        tm = TempoMap([{"beat": 0, "bpm": 120}])
        a = bm.publish("p1", 44100, tm, np.ones((1000, 2), np.float32), [(0, 1000, "final")])
        assert a.generation == 1 and a.frames >= int(B.MIN_SECONDS * 44100)
        same = bm.publish("p1", 44100, tm, np.ones((2000, 2), np.float32), [(0, 2000, "draft")])
        assert same is a                                              # 入るなら同じファイル
        big = bm.publish("p1", 44100, tm, np.ones((a.frames + 10, 2), np.float32), [(0, a.frames + 10, "final")])
        assert big.generation == 2 and big.frames >= int((a.frames + 10) * B.GROW) - 1024
        r48 = bm.publish("p1", 48000, tm, np.ones((10, 2), np.float32), [(0, 10, "final")])
        assert r48.generation == 3 and r48.fs == 48000                 # サンプルレートが変わったら新しいファイル
        other = bm.publish("p2", 48000, tm, np.ones((10, 2), np.float32), [(0, 10, "final")])
        assert other.generation == 4 and other.path.name.startswith("p2.")
        assert other.path.parent == bm.dir and bm.dir.parent == tmp        # エンジンごとのフォルダ
        bm.sweep(force=True)
        assert sorted(p.name for p in tmp.rglob("*.ppbuf")) == ["p2.4.ppbuf"]  # 古いものはマップを外して消す
        bm.close()
        assert not list(tmp.iterdir())                                   # 終わるときにファイル・フォルダ・印を消す
        # 前に動いて終わった(落ちた)エンジンの残り: 起動したら消す。直下の .ppbuf(前の版のエンジン)も消す
        (tmp / "p9.7.ppbuf").write_bytes(b"x")
        (tmp / "123-dead").mkdir()
        (tmp / "123-dead" / "p9.3.ppbuf").write_bytes(b"x")
        (tmp / "123-dead.lock").write_bytes(b"")                          # ロックしているプロセスはいない
        bm2 = B.BufferManager(tmp)
        assert sorted(p.name for p in tmp.iterdir()) == sorted([bm2.dir.name, bm2.dir.name + ".lock"])  # 並びは OS による
        bm2.close()
    finally:
        B.RETIRE_S = old_retire


def test_two_engines_keep_their_files():
    """エンジンが 2 つ動いても(同じ buffers のフォルダ)、互いの使用中のファイルを切り詰めない・消さない。
    以前は 2 つ目が起動時に 1 つ目の使用中のファイルを消しにいき(Mac では消える)、generation の番号が重なると同じ名前の
    ファイルを "wb" で開いて切り詰めた(Mac ではマップしている DAW・エンジンが SIGBUS で落ちうる。Windows では書けずに例外)"""
    tmp = Path(tempfile.mkdtemp(prefix="ppbuf_"))
    tm = TempoMap([{"beat": 0, "bpm": 120}])
    a = B.BufferManager(tmp)
    b = c = None
    try:
        sa = a.publish("p", 44100, tm, np.full((1000, 2), 0.25, np.float32), [(0, 1000, "final")])
        size_a = sa.path.stat().st_size
        b = B.BufferManager(tmp)                                       # 2 つ目のエンジン
        b.sweep(force=True)
        assert sa.path.is_file() and sa.path.stat().st_size == size_a
        sb = b.publish("p", 44100, tm, np.full((1000, 2), -0.5, np.float32), [(0, 1000, "final")])
        size_b = sb.path.stat().st_size
        assert sb.path != sa.path
        # 1 つ目が大きくなって次の generation を作る → 2 つ目のファイルには触らない
        big = np.full((sa.frames + 10, 2), 0.125, np.float32)
        sa2 = a.publish("p", 44100, tm, big, [(0, len(big), "final")])
        assert sa2.path != sb.path and sb.path.stat().st_size == size_b
        assert np.all(sb.audio[:1000] == -0.5) and np.all(sa2.audio[:len(big)] == 0.125)
        a.sweep(force=True)
        b.sweep(force=True)
        assert sb.path.is_file() and sa2.path.is_file()
        # 3 つ目が起動して終わる: 動いているエンジンのファイルは消さない
        c = B.BufferManager(tmp)
        c.close()
        assert sb.path.is_file() and sa2.path.is_file()
        b.close()                                                      # 終わるときは自分のファイルだけ消す
        assert not sb.path.exists() and sa2.path.is_file()
    finally:
        for m in (a, b, c):
            if m is not None:
                m.close()


def test_cleanup_races_with_new_engine():
    """片付けにきたエンジン(_remove_dead_lock)と、印を作ったばかりでまだロックを取る前のエンジン(_claim)がぶつかっても、
    「片付ける側が死んでいるとみなす」と「作った側が自分のものとして使う」が両方起きない。動いているエンジンの印は消さない。
    以前はロックを外してから印を消し、消せなくても(Windows)死んでいるとみなしたので、その隙にロックを取って
    フォルダを作ったエンジンのフォルダを片付けうった"""
    tmp = Path(tempfile.mkdtemp(prefix="ppbuf_"))
    # 動いているエンジン: 触らない
    live = B.BufferManager(tmp)
    lp_live = tmp / (live.dir.name + B.LOCK_SUFFIX)
    assert not B._remove_dead_lock(lp_live) and lp_live.is_file()
    live.close()
    # 印を作ったばかり(開いているがまだロックしていない)のエンジンとぶつかる
    lp = tmp / ("999-race" + B.LOCK_SUFFIX)
    fd = os.open(lp, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        dead = B._remove_dead_lock(lp)          # 片付ける側
        owns = B._owns(fd, lp)                  # 作った側がロックを取って確かめる
        assert not (dead and owns), (dead, owns)
        assert dead or owns                     # どちらかには決まる(Windows は owns、Mac・Linux は dead)
    finally:
        os.close(fd)
    # 終わったエンジンの印(誰も開いていない): 消す
    lp2 = tmp / ("998-dead" + B.LOCK_SUFFIX)
    lp2.write_bytes(b"")
    assert B._remove_dead_lock(lp2) and not lp2.exists()
    assert B._remove_dead_lock(tmp / ("997-none" + B.LOCK_SUFFIX))   # 印がない = 持ち主はいない


def test_publish_writes_only_changed_blocks():
    """同じものを書き直しても、ブロックの seq もテンポ表の header_seq も動かない(再生中の Link が読んでいるブロックが
    「書いている途中」を通らない)。音か状態が変わったブロックだけを書く。以前は毎回ファイル全体を書き直した"""
    tmp = Path(tempfile.mkdtemp(prefix="ppbuf_"))
    bm = B.BufferManager(tmp)
    try:
        tm = TempoMap([{"beat": 0, "bpm": 120}, {"beat": 8, "bpm": 90}])
        buf = np.random.default_rng(1).standard_normal((10 * B.BLOCK + 100, 2)).astype(np.float32)
        sb = bm.publish("p", 44100, tm, buf, [(0, len(buf), "draft")])
        seq0 = sb.states["seq"].copy()
        h0 = struct.unpack_from("<Q", sb.mm, 56)[0]
        assert np.array_equal(sb.audio[:len(buf)], buf) and not np.any(sb.audio[len(buf):])
        assert sb.write(buf, [(0, len(buf), "draft")]) == 0                   # 同じ → 1 ブロックも書かない
        bm.publish("p", 44100, tm, buf, [(0, len(buf), "draft")])
        assert np.array_equal(sb.states["seq"], seq0) and struct.unpack_from("<Q", sb.mm, 56)[0] == h0
        # 1 サンプル変える → そのブロックだけ
        buf2 = buf.copy()
        buf2[3 * B.BLOCK + 5, 1] += 0.5
        bm.publish("p", 44100, tm, buf2, [(0, len(buf2), "draft")])
        assert list(np.flatnonzero(sb.states["seq"] != seq0)) == [3] and int(sb.states["seq"][3]) == int(seq0[3]) + 2
        assert np.array_equal(sb.audio[:len(buf2)], buf2)
        # 状態だけ変わる(下書き → 本番。complete で後ろも本番の無音)→ 音はそのまま
        seq1 = sb.states["seq"].copy()
        bm.publish("p", 44100, tm, buf2, [(0, len(buf2), "final")], complete=True)
        assert set(sb.states["state"]) == {B.FINAL} and np.array_equal(sb.audio[:len(buf2)], buf2)
        assert np.all(sb.states["seq"] == seq1 + 2) and np.all(sb.states["seq"] % 2 == 0)
        # 短くなった → 後ろのブロックは 0 に。前の 2 ブロックは変わらないので書かない
        seq2 = sb.states["seq"].copy()
        bm.publish("p", 44100, tm, buf2[:2 * B.BLOCK], [(0, 2 * B.BLOCK, "final")], complete=True)
        assert not np.any(sb.audio[2 * B.BLOCK:]) and np.array_equal(sb.audio[:2 * B.BLOCK], buf2[:2 * B.BLOCK])
        assert np.array_equal(sb.states["seq"][:2], seq2[:2])
        assert list(np.flatnonzero(sb.states["seq"] != seq2)) == list(range(2, 11))   # 音のあったブロックだけ
        # テンポが変わったら header_seq が進む
        bm.publish("p", 44100, TempoMap([{"beat": 0, "bpm": 100}]), buf2[:2 * B.BLOCK], [(0, 2 * B.BLOCK, "final")])
        assert struct.unpack_from("<Q", sb.mm, 56)[0] == h0 + 2 and struct.unpack_from("<I", sb.mm, 64)[0] == 1
    finally:
        bm.close()


def test_publish_does_not_block_readers():
    """共有バッファを書いている間も、Link の状態を読む read_link(asyncio のループから 50 Hz)・info・sweep は待たない。
    以前は publish がロックを持ったままファイル全体を書き、read_link が同じロックで待ってループが止まった"""
    import threading
    tmp = Path(tempfile.mkdtemp(prefix="ppbuf_"))
    bm = B.BufferManager(tmp)
    real = B.SharedBuffer.write
    started = threading.Event()

    def slow(self, *a, **k):
        started.set()
        time.sleep(1.0)            # 大きいファイルを書いているつもり
        return real(self, *a, **k)

    tm = TempoMap([{"beat": 0, "bpm": 120}])
    bm.publish("p", 44100, tm, np.zeros((10, 2), np.float32), [(0, 10, "final")])
    B.SharedBuffer.write = slow
    try:
        th = threading.Thread(target=bm.publish, args=("p", 44100, tm, np.ones((10, 2), np.float32), [(0, 10, "final")]))
        th.start()
        assert started.wait(5)
        t0 = time.perf_counter()
        bm.read_link()
        bm.info()
        bm.sweep(force=True)
        dt = time.perf_counter() - t0
        th.join()
        assert dt < 0.2, dt
    finally:
        B.SharedBuffer.write = real
        bm.close()


def test_read_link_prefers_live_file():
    """generation が変わってすぐは、Link はまだ古いファイルに書いている → heartbeat の大きいほうを読む"""
    tmp = Path(tempfile.mkdtemp(prefix="ppbuf_"))
    bm = B.BufferManager(tmp)
    tm = TempoMap([{"beat": 0, "bpm": 120}])
    a = bm.publish("p", 44100, tm, np.zeros((10, 2), np.float32), [(0, 10, "final")])
    struct.pack_into(B.LINK_FMT, a.mm, B.LINK_OFF, 2, 1, 1, 0, 44100, 0, 1.0, 120.0, 0.0, 99, -1.0, -1.0)
    bm.publish("p", 48000, tm, np.zeros((10, 2), np.float32), [(0, 10, "final")])
    st, path = bm.read_link()
    assert st["heartbeat"] == 99 and path == a.path
    bm.close()


# ----------------------------------------------------------------------------
# サーバー
# ----------------------------------------------------------------------------
class _Client:
    def __init__(self, ws):
        self.ws = ws
        self.got = []

    async def send(self, **m):
        await self.ws.send_str(json.dumps(m, ensure_ascii=False))

    async def recv_until(self, pred, timeout=300):
        t0 = time.time()
        while time.time() - t0 < timeout:
            m = await asyncio.wait_for(self.ws.receive_json(), timeout=timeout)
            self.got.append(m)
            if pred(m):
                return m
        raise TimeoutError


async def _wait_final(c, rev):
    await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == rev and m["pending"] == 0
                       and m["coverage"] and all(x[2] in ("final", "empty") for x in m["coverage"]))


def test_server_link():
    asyncio.run(_test_server_link())


async def _test_server_link():
    import aiohttp
    from engine.server import Engine
    from fake_link import FakeLink
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_link_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    loop = asyncio.get_running_loop()
    run = lambda f, *a, **k: loop.run_in_executor(None, lambda: f(*a, **k))   # noqa: E731
    fl = fl2 = None
    try:
        base = f"http://127.0.0.1:{eng.port}"
        H = {"X-Physpiano-Token": eng.token}
        async with aiohttp.ClientSession() as s:
            # token
            async with s.post(f"{base}/link/attach", json={"instance": "x", "project": None}) as r:
                assert r.status == 403
            async with s.get(f"{base}/link/project?token=wrong") as r:
                assert r.status == 403
            # 画面: hello → 小さいプロジェクト
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            await c.recv_until(lambda m: m["type"] == "hello.ok")
            p1 = small_project()
            await c.send(type="project.set", rev=1, project=p1)
            await _wait_final(c, 1)

            # attach(project なし)→ 今のプロジェクト。バッファができて、今の本番が書いてある
            fl = FakeLink(tmp / "physpiano" / "engine.json")
            r = await run(fl.attach, None)
            assert r["project_id"] == p1["id"] and r["rev"] == 1 and r["buffer"] and Path(r["buffer"]).is_file()
            assert r["engine_version"]
            st = await run(fl.status)
            assert st["attached"] is True and st["editor"] is True and st["sample_rate"] == eng.fs
            assert set(st) >= {"project_id", "rev", "buffer", "generation", "sample_rate", "editor", "pending", "eta_s", "attached"}
            pr = await run(fl.project)
            assert pr["rev"] == 1 and pr["project"]["id"] == p1["id"]
            # 2 つ目の Link は 409
            fl2 = FakeLink(tmp / "physpiano" / "engine.json")
            async with s.post(f"{base}/link/attach", json={"instance": fl2.instance, "project": None}, headers=H) as r2:
                assert r2.status == 409 and (await r2.json())["error"] == "in_use"

            # 偽の Link で 2 秒読む → 無音でない
            y, sr = await run(fl.play, 2.0, realtime=False)
            assert sr == eng.fs and float(np.max(np.abs(y))) > 1e-3
            # 読んだところは本番
            assert set(fl.block_states(0, int(2.0 * sr))) == {B.FINAL}

            # 再生中(heartbeat + playing)→ host が来て、スタンドアロン再生は host_playing
            fl.fields.update(playing=1, ppq=2.0, bpm=120.0, sample_rate=eng.fs)
            fl.start_heartbeat()
            m = await c.recv_until(lambda m: m["type"] == "host" and m["playing"])
            assert abs(m["ppq"] - 2.0) < 1e-9 and m["sample_rate"] == eng.fs
            await c.send(type="transport.play", beat=0)
            m = await c.recv_until(lambda m: m["type"] == "error")
            assert m["code"] == "host_playing"
            fl.fields["playing"] = 0
            m = await c.recv_until(lambda m: m["type"] == "host" and not m["playing"])

            # 画面の編集 → 変わったところから後ろの本番は古い本番(3)に下がり、また本番になる
            p2 = copy.deepcopy(p1)
            p2["notes"][2]["vel"] = 60
            await c.send(type="project.set", rev=2, project=p2)
            await _wait_final(c, 2)
            await asyncio.sleep(0.3)
            assert set(fl.block_states(0, int(2.0 * eng.fs))) == {B.FINAL}

            # DAW が 48 kHz → エンジンが 48 kHz で計算し直す(新しい generation)
            fs0 = eng.fs
            new_sr = 48000 if fs0 != 48000 else 44100
            gen0 = fl.hdr["generation"]
            fl.fields.update(sample_rate=new_sr)
            st = await run(fl.follow, new_sr, 120.0)
            assert eng.fs == new_sr and st["sample_rate"] == new_sr and fl.hdr["generation"] > gen0
            y, sr = await run(fl.play, 1.5, sr=new_sr, offline=True)     # バウンス: 本番を待って読む
            assert sr == new_sr and float(np.max(np.abs(y))) > 1e-3
            assert set(fl.block_states(0, int(1.5 * sr))) == {B.FINAL}

            # DAW のソングから読んだプロジェクトで attach し直す → 画面に project.load。そのすぐあとの古い id の project.set は捨てる
            p3 = small_project("22222222-2222-4222-8222-222222222222")
            r = await run(fl.attach, p3)
            assert r["project_id"] == p3["id"] and r["rev"] == eng.rev
            m = await c.recv_until(lambda m: m["type"] == "project.load")
            assert m["project"]["id"] == p3["id"] and m["rev"] == r["rev"]
            await c.send(type="project.set", rev=99, project=p2)       # 読み込む前の(古い id の)版
            await asyncio.sleep(0.5)
            assert eng.project_id == p3["id"]
            p3b = copy.deepcopy(p3)
            p3b["notes"][0]["vel"] = 70
            await c.send(type="project.set", rev=r["rev"] + 1, project=p3b)   # 読み込んだあとの編集は通る
            await asyncio.sleep(0.5)
            assert eng.project["notes"][0]["vel"] == 70 and eng.rev == r["rev"] + 1
            pr = await run(fl.project)
            assert pr["project"]["notes"][0]["vel"] == 70

            # detach
            await run(fl.detach)
            st = await run(fl.status)
            assert st["attached"] is False
            fl.fields["playing"] = 0
            await ws.close()
    finally:
        if fl is not None:
            fl.close()
        if fl2 is not None:
            fl2.close()
        await eng.stop()


def test_new_editor_gets_link_project():
    """Link がつながっている間に画面がつなぐ → エンジンのプロジェクト(DAW のソングの版)が画面に project.load で行き、
    画面がすぐ送ってくる自分の(別の id の)project.set では上書きされない"""
    asyncio.run(_test_new_editor())


async def _test_new_editor():
    import aiohttp
    from engine.server import Engine
    from fake_link import FakeLink
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_link_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    loop = asyncio.get_running_loop()
    fl = FakeLink(tmp / "physpiano" / "engine.json")
    try:
        p = small_project("33333333-3333-4333-8333-333333333333")
        r = await loop.run_in_executor(None, fl.attach, p)
        assert r["project_id"] == p["id"]
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            mine = small_project("44444444-4444-4444-8444-444444444444")
            await c.send(type="project.set", rev=1, project=mine)      # 画面は hello のすぐあとに自分のものを送る
            m = await c.recv_until(lambda m: m["type"] == "project.load")
            assert m["project"]["id"] == p["id"]
            await asyncio.sleep(0.5)
            assert eng.project_id == p["id"]
            await ws.close()
    finally:
        fl.close()
        await eng.stop()


def test_editor_after_link_gets_final_and_export():
    """Link がつながっている間に画面がつなぐ(DAW の窓でエディタを開く道筋)→ project.load の rev の本番の status が届き、
    書き出しが終わる(以前は load で rev だけ上げて計算を始めず、status も export.done も永遠に来なかった)"""
    asyncio.run(_test_editor_after_link())


async def _test_editor_after_link():
    import aiohttp
    from engine.server import Engine
    from fake_link import FakeLink
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_link_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    loop = asyncio.get_running_loop()
    fl = FakeLink(tmp / "physpiano" / "engine.json")
    try:
        p = small_project("55555555-5555-4555-8555-555555555555")
        await loop.run_in_executor(None, fl.attach, p)
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            m = await c.recv_until(lambda m: m["type"] == "project.load", timeout=60)
            rev = m["rev"]
            await asyncio.wait_for(_wait_final(c, rev), timeout=120)
            await c.send(type="export", req=7, start_beat=0.0, end_beat=4.0)
            done = await c.recv_until(lambda m: m["type"] in ("export.done", "export.error") and m.get("req") == 7,
                                      timeout=120)
            assert done["type"] == "export.done", done
            await ws.close()
    finally:
        fl.close()
        await eng.stop()


def test_bounce_past_end_is_final():
    """本番ができたら、共有バッファの容量の終わりまで全部のブロックが本番になる(曲の終わりより先も無音の本番)。
    音符のないプロジェクトも同じ。以前はデータより後ろ・音符のない版が空のままで、Link のバウンスがブロックごとに 30 秒待った"""
    asyncio.run(_test_past_end())


async def _test_past_end():
    from engine.server import Engine
    from fake_link import FakeLink
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_link_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    loop = asyncio.get_running_loop()
    fl = FakeLink(tmp / "physpiano" / "engine.json")

    async def all_final():
        t0 = time.time()
        while time.time() - t0 < 120:
            if eng.renderer.final_for(eng.rev) is not None and eng.renderer.buffer_complete:
                await asyncio.sleep(0.3)
                cur = eng.buffers.cur
                fl.open(cur.path)                                      # Link と同じくファイルを開いて状態を読む
                if set(fl.block_states(0, cur.frames)) == {B.FINAL}:
                    return cur.frames
            await asyncio.sleep(0.2)
        fl.open(eng.buffers.cur.path)
        raise TimeoutError(sorted(set(fl.block_states(0, eng.buffers.cur.frames))))

    try:
        p = small_project("77777777-7777-4777-8777-777777777777")     # 4 拍(約 2 秒)の音、容量は 60 秒
        await loop.run_in_executor(None, fl.attach, p)
        cap = await all_final()
        assert cap >= int(30 * eng.fs)
        empty = small_project("77777777-7777-4777-8777-777777777777")
        empty["notes"] = []                                            # 音符のない版
        await loop.run_in_executor(None, fl.attach, empty)
        await all_final()
    finally:
        fl.close()
        await eng.stop()


def test_stale_set_after_load_is_dropped():
    """project.load のあとに、同じ id で rev が load 以下の project.set(画面が load を受ける前に送っていた古い版)が
    届いても捨てる。rev は戻らず、DAW のソングの版が上書きされない。load より新しい rev の set は通る"""
    asyncio.run(_test_stale_set())


async def _test_stale_set():
    import aiohttp
    from engine.server import Engine
    from fake_link import FakeLink
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_link_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    loop = asyncio.get_running_loop()
    fl = FakeLink(tmp / "physpiano" / "engine.json")
    try:
        p = small_project("66666666-6666-4666-8666-666666666666")
        await loop.run_in_executor(None, fl.attach, p)
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            m = await c.recv_until(lambda m: m["type"] == "project.load", timeout=60)
            rev = m["rev"]
            stale = json.loads(json.dumps(p))
            stale["notes"] = stale["notes"][:1]                      # 同じ id の古い版(音符 1 つ)
            await c.send(type="project.set", rev=rev, project=stale)
            await asyncio.sleep(0.5)
            assert eng.rev == rev and len(eng.project["notes"]) == len(p["notes"]), (eng.rev, len(eng.project["notes"]))
            newer = json.loads(json.dumps(p))
            newer["notes"] = newer["notes"][:2]                      # load を受けたあとの編集
            await c.send(type="project.set", rev=rev + 1, project=newer)
            await asyncio.sleep(0.5)
            assert eng.rev == rev + 1 and len(eng.project["notes"]) == 2, (eng.rev, len(eng.project["notes"]))
            await ws.close()
    finally:
        fl.close()
        await eng.stop()


def test_fs_switch_during_set():
    """サンプルレートを切り替える計算(_switch_fs)が compile を待っている間に画面の新しい版が届いても、
    最後に計算するのは新しい版の中身。以前はプロジェクトを変える入口(set・attach・hello・fs)が 1 つずつでなく、
    _switch_fs が await から戻ると、切り替えを始めたときの古い文書を新しい rev として計算した(画面の編集が消える)"""
    asyncio.run(_test_fs_switch_during_set())


async def _test_fs_switch_during_set():
    import aiohttp
    from engine import linkapi
    from engine.server import Engine
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_link_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    real = linkapi.compile_project

    def slow(doc, fs):
        time.sleep(1.0)            # 切り替えの compile に時間がかかったつもり(大きいプロジェクト・混んだ CPU)
        return real(doc, fs)

    try:
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            await c.recv_until(lambda m: m["type"] == "hello.ok")
            p1 = small_project()
            await c.send(type="project.set", rev=1, project=p1)
            await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 1)
            new_fs = 48000 if eng.fs != 48000 else 44100
            linkapi.compile_project = slow
            eng._switching = True                                      # _link_tick が切り替えを始めるときと同じ
            sw = asyncio.ensure_future(eng._switch_fs(new_fs))
            await asyncio.sleep(0.3)                                   # _switch_fs は compile を待っている
            p2 = copy.deepcopy(p1)
            p2["notes"] = p2["notes"][:1]                              # 画面の編集(音符 1 つ)
            await c.send(type="project.set", rev=2, project=p2)
            await sw
            t0 = time.time()
            while eng.rev != 2 and time.time() - t0 < 10:
                await asyncio.sleep(0.05)
            assert eng.rev == 2 and len(eng.project["notes"]) == 1, (eng.rev, len(eng.project["notes"]))
            assert eng.fs == new_fs and eng.renderer.fs == new_fs
            assert len(eng.cp.notes) == 1, len(eng.cp.notes)           # 今の版の Compiled
            rev, cp, _ = eng.renderer._latest                          # 最後に計算を頼んだもの
            assert rev == 2 and len(cp.notes) == 1, (rev, len(cp.notes))
            await ws.close()
    finally:
        linkapi.compile_project = real
        await eng.stop()


def test_fs_switch_old_renderer_and_failure():
    """サンプルレートを切り替えたあと、閉じる途中の古い Renderer の失敗(render_error)は画面に送らない。
    切り替えた fs で compile できなければ、画面に理由を送り、古い fs の Compiled を残さない(書き出しは待ち続けずに
    export.error)。以前は古い Renderer の失敗が今の版の render_error として届き、compile の失敗では Compiled が古いまま
    新しい Renderer に何も頼まず、書き出しが本番を永遠に待った"""
    asyncio.run(_test_fs_switch_failures())


async def _test_fs_switch_failures():
    import aiohttp
    from engine import linkapi
    from engine.project import ProjectError
    from engine.server import Engine
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_link_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    real = linkapi.compile_project
    try:
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            await c.recv_until(lambda m: m["type"] == "hello.ok")
            await c.send(type="project.set", rev=1, project=small_project())
            await c.recv_until(lambda m: m["type"] == "status" and m["rev"] == 1)
            fs0 = eng.fs
            fs1 = 48000 if fs0 != 48000 else 44100
            old = eng.renderer
            eng._switching = True
            await eng._switch_fs(fs1)
            n0 = len(c.got)
            old.on_error({"type": "error", "code": "render_error", "message": "古い Renderer の失敗", "rev": 1})
            eng.renderer.on_error({"type": "error", "code": "render_error", "message": "今の Renderer の失敗", "rev": 1})
            m = await c.recv_until(lambda m: m["type"] == "error")
            assert m["message"] == "今の Renderer の失敗", m
            assert not any(x.get("message") == "古い Renderer の失敗" for x in c.got[n0:])
            # 次の切り替えでは compile できない
            def fail(doc, fs):
                if fs == fs0:
                    raise ProjectError("tuning_error", "この fs では作れないつもり", "/tuning")
                return real(doc, fs)
            linkapi.compile_project = fail
            eng._switching = True
            await eng._switch_fs(fs0)
            m = await c.recv_until(lambda m: m["type"] == "error" and m.get("path") == "/tuning", timeout=10)
            assert eng.fs == fs0 and eng.cp is None
            await c.send(type="export", req="x", start_beat=0.0, end_beat=4.0)
            m = await c.recv_until(lambda m: m["type"] in ("export.error", "export.done"), timeout=10)
            assert m["type"] == "export.error", m
            await ws.close()
    finally:
        linkapi.compile_project = real
        await eng.stop()


def test_reattach_keeps_stale_marks():
    """同じ id で中身の違うプロジェクトで attach し直したとき(DAW の元に戻す・保存した版を開き直す)、新しい版の音が
    出るまで、前の版の音は本番(2)ではなく古い本番(3)のまま。以前は attach の最初の書き込みが、mark_stale_from で
    下げた印を前の版の本番で書き戻し、バウンス中の DAW が前の版を本番として読みえた"""
    asyncio.run(_test_reattach_stale())


async def _test_reattach_stale():
    from engine.server import Engine
    from fake_link import FakeLink
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_link_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    loop = asyncio.get_running_loop()
    fl = FakeLink(tmp / "physpiano" / "engine.json")
    try:
        p = small_project("99999999-9999-4999-8999-999999999999")
        await loop.run_in_executor(None, fl.attach, p)
        t0 = time.time()
        while not (eng.renderer.final_for(eng.rev) is not None and eng.renderer.buffer_complete):
            assert time.time() - t0 < 120
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.3)
        fl.open(eng.buffers.cur.path)
        assert set(fl.block_states(0, eng.buffers.cur.frames)) == {B.FINAL}
        eng.renderer.submit = lambda rev, cp: None                     # 新しい版の音がまだ出ていないところで止める
        p2 = copy.deepcopy(p)
        p2["notes"][0]["vel"] = 40                                     # 頭から変わる
        await loop.run_in_executor(None, fl.attach, p2)
        fl.open(eng.buffers.cur.path)
        st = set(fl.block_states(0, eng.buffers.cur.frames))
        assert B.FINAL not in st, st
    finally:
        fl.close()
        await eng.stop()


def test_hello_and_set_wait_their_turn():
    """プロジェクトを変える入口のロックを待っている間に画面が入れ替わっても、
    (A) attach がロックを持っている間に hello した新しい画面には、hello.ok より先に project.load などが行かない
    (B) 古い画面の project.set がロックを待つ間に新しい画面が hello したら、古い画面の版は入れない(後から来た画面を優先)。
    以前は self.ws の入れ替え・確認がロックの外で、(A) は hello.ok の前に project.load が届き、(B) は replaced になった
    画面の版が入った"""
    asyncio.run(_test_hello_and_set_wait())


async def _test_hello_and_set_wait():
    import aiohttp
    from engine import linkapi
    from engine.server import Engine
    from fake_link import FakeLink
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_link_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", static_dir=tmp / "nodist")
    await eng.start()
    loop = asyncio.get_running_loop()
    real = linkapi.compile_project
    fl = FakeLink(tmp / "physpiano" / "engine.json")

    async def drain(ws, got):
        try:
            async for m in ws:
                if m.type == aiohttp.WSMsgType.TEXT:
                    got.append(json.loads(m.data))
        except Exception:  # noqa: BLE001
            pass

    try:
        base = f"http://127.0.0.1:{eng.port}"
        async with aiohttp.ClientSession() as s:
            # (B) 古い画面 ws1 の project.set がロックを待つ間に、新しい画面 ws2 が hello する
            ws1 = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            got1 = []
            await ws1.send_str(json.dumps({"type": "hello", "client": "editor", "protocol": 1, "project_id": None}))
            t1 = asyncio.ensure_future(drain(ws1, got1))
            await asyncio.sleep(0.3)
            await eng._proj_lock.acquire()                              # ほかの入口が計算しているつもり
            await ws1.send_str(json.dumps({"type": "project.set", "rev": 5, "project": small_project()}))
            await asyncio.sleep(0.3)
            ws2 = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            got2 = []
            t2 = asyncio.ensure_future(drain(ws2, got2))
            await ws2.send_str(json.dumps({"type": "hello", "client": "editor", "protocol": 1, "project_id": None}))
            await asyncio.sleep(0.5)
            eng._proj_lock.release()
            await asyncio.sleep(0.8)
            assert any(m["type"] == "error" and m.get("code") == "replaced" for m in got1), got1
            assert eng.rev != 5 and eng.project is None, (eng.rev, eng.project and eng.project["id"])
            assert got2 and got2[0]["type"] == "hello.ok", got2
            # (A) attach がロックを持って compile している間に、新しい画面 ws3 が hello する
            linkapi.compile_project = lambda doc, fs: (time.sleep(1.0), real(doc, fs))[1]
            p = small_project("88888888-8888-4888-8888-888888888888")
            att = loop.run_in_executor(None, fl.attach, p)
            await asyncio.sleep(0.3)
            ws3 = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            got3 = []
            t3 = asyncio.ensure_future(drain(ws3, got3))
            await ws3.send_str(json.dumps({"type": "hello", "client": "editor", "protocol": 1, "project_id": None}))
            await att
            t0 = time.time()
            while not any(m["type"] == "project.load" for m in got3) and time.time() - t0 < 10:
                await asyncio.sleep(0.05)
            types = [m["type"] for m in got3]
            assert types and types[0] == "hello.ok", types
            load = next(m for m in got3 if m["type"] == "project.load")
            assert load["project"]["id"] == p["id"] and load["rev"] == eng.rev
            for w in (ws1, ws2, ws3):
                await w.close()
            for t in (t1, t2, t3):
                t.cancel()
    finally:
        linkapi.compile_project = real
        fl.close()
        await eng.stop()


def test_link_take():
    """TAKE(§6.2)を Link から: GET /link/status の take が idle → rendering → done と移り、POST /link/take は {}、
    書いている途中は 409 busy(画面の export kind: "take" も busy)。Link から始めても画面に export.progress / export.done
    (req は link-take-<番号>、take 付き)が届く。name のファイル名に使えない文字は _、同じ名前でも上書きしない。
    待つ間にプロジェクトが変わったら新しい版を待って書き、take の rev はその版(export と同じ)"""
    asyncio.run(_test_link_take())


async def _test_link_take():
    import aiohttp
    import soundfile as sf
    from engine import take as T
    from engine.project import sample_of
    from engine.server import Engine
    from fake_link import FakeLink
    tmp = Path(tempfile.mkdtemp(prefix="physpiano_link_"))
    os.environ["PHYSPIANO_HOME"] = str(tmp / "physpiano")
    eng = Engine(audio=False, port=0, export_dir=tmp / "exports", take_dir=tmp / "takes", static_dir=tmp / "nodist")
    await eng.start()
    loop = asyncio.get_running_loop()
    run = lambda f, *a, **k: loop.run_in_executor(None, lambda: f(*a, **k))   # noqa: E731
    real_write = T.write_take
    fl = None
    try:
        base = f"http://127.0.0.1:{eng.port}"
        H = {"X-Physpiano-Token": eng.token}
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{base}/ws?token={eng.token}", headers={"Origin": base})
            c = _Client(ws)
            await c.send(type="hello", client="editor", protocol=1, project_id=None)
            await c.recv_until(lambda m: m["type"] == "hello.ok")
            p = small_project("99999999-9999-4999-8999-999999999999")
            fl = FakeLink(tmp / "physpiano" / "engine.json")
            await run(fl.attach, p)
            m = await c.recv_until(lambda m: m["type"] == "project.load")
            await _wait_final(c, m["rev"])
            st = await run(fl.status)
            assert st["take"] == {"state": "idle", "fraction": 0.0, "path": None, "rev": None, "bar": None,
                                  "start_beat": None, "start_s": None, "frames": None, "sample_rate": None,
                                  "error": None}, st["take"]

            async def post(body, headers=H):
                async with s.post(f"{base}/link/take", json=body, headers=headers) as r:
                    return r.status, await r.json()

            async def until_done():
                t0 = time.time()
                while time.time() - t0 < 120:
                    tk = (await run(fl.status))["take"]
                    if tk["state"] in ("done", "error"):
                        return tk
                    await asyncio.sleep(0.1)
                raise TimeoutError

            # 形の違う要求・ほかの Link・token
            assert (await post({"instance": fl.instance}, headers={}))[0] == 403
            for bad in ({"name": "x"}, {"instance": fl.instance, "start_beat": -1}, {"instance": fl.instance, "name": 5},
                        {"instance": fl.instance, "start_beat": 2, "end_beat": 2}):
                code, j = await post(bad)
                assert code == 400 and j["error"] == "bad_request", (bad, code, j)
            code, j = await post({"instance": "other-link"})
            assert code == 409 and j["error"] == "in_use", (code, j)
            assert (await run(fl.status))["take"]["state"] == "idle"

            # 書くのを 1 秒遅らせて、書いている途中を見る
            def slow(*a, **k):
                time.sleep(1.0)
                return real_write(*a, **k)

            T.write_take = slow
            code, j = await post({"instance": fl.instance, "name": "Grand Piano: L/R"})
            assert code == 200 and j == {}, (code, j)
            tk = (await run(fl.status))["take"]
            assert tk["state"] == "rendering" and tk["path"] is None and tk["start_beat"] == 0.0, tk
            code, j = await post({"instance": fl.instance})
            assert code == 409 and j["error"] == "busy", (code, j)
            await c.send(type="export", req="e9", kind="take", start_beat=0.0)
            m = await c.recv_until(lambda m: m["type"] == "export.error" and m.get("req") == "e9")
            assert m["code"] == "busy", m
            done = await c.recv_until(lambda m: m["type"] in ("export.done", "export.error") and m.get("req") == "link-take-1")
            assert done["type"] == "export.done", done
            assert any(x["type"] == "export.progress" and x["req"] == "link-take-1" for x in c.got)
            T.write_take = real_write
            tk = (await run(fl.status))["take"]
            assert tk == done["take"] and done["path"] == tk["path"], (tk, done)
            assert tk["state"] == "done" and tk["fraction"] == 1.0 and tk["rev"] == eng.rev and tk["bar"] == 1
            assert tk["sample_rate"] == eng.fs and tk["error"] is None
            path1 = Path(tk["path"])
            assert path1.parent == tmp / "takes" / p["id"][:8] and path1.name.startswith("Grand Piano_ L_R_bar1_r"), path1
            x, sr = sf.read(str(path1), dtype="float32", always_2d=True)
            assert len(x) == tk["frames"] and sr == eng.fs and float(np.max(np.abs(x))) > 1e-3

            # 2 回目: 拍 4(4/4 の 2 小節目)から。前の TAKE は消さない
            code, _ = await post({"instance": fl.instance, "name": "Grand Piano: L/R", "start_beat": 4.0})
            assert code == 200
            tk2 = await until_done()
            assert tk2["state"] == "done" and tk2["bar"] == 2 and tk2["path"] != str(path1), tk2
            assert path1.is_file() and Path(tk2["path"]).is_file()
            await c.recv_until(lambda m: m["type"] == "export.done" and m.get("req") == "link-take-2")

            # 待つ間にプロジェクトが変わる: つまみだけの変更は 0.3 秒待ってから計算するので、その間に TAKE を始め、
            # もう一度変える → TAKE は最後の版を待って書く
            rev0 = eng.rev
            p2 = copy.deepcopy(p)
            p2["instrument"]["room"]["wet"] = 0.5
            await c.send(type="project.set", rev=rev0 + 1, project=p2)
            t0 = time.time()
            while eng.rev != rev0 + 1 and time.time() - t0 < 10:
                await asyncio.sleep(0.01)
            assert eng.rev == rev0 + 1
            code, _ = await post({"instance": fl.instance, "end_beat": 4.0})
            assert code == 200
            p3 = copy.deepcopy(p2)
            p3["instrument"]["room"]["wet"] = 0.6
            await c.send(type="project.set", rev=rev0 + 2, project=p3)
            tk3 = await until_done()
            assert tk3["state"] == "done" and tk3["rev"] == rev0 + 2, (tk3, eng.rev)
            x, _ = sf.read(tk3["path"], dtype="float32", always_2d=True)
            fin = eng.renderer.final_for(rev0 + 2)
            nf = int(0.010 * eng.fs)
            assert len(x) == sample_of(eng.cp.tempo.sec(4.0), eng.fs) and np.array_equal(x[:-nf], fin[:len(x) - nf])
            # そのあと画面で編集 → Link の rev と take の rev が違う(Link は OLD と出す)
            p4 = copy.deepcopy(p3)
            p4["notes"][0]["vel"] = 50
            await c.send(type="project.set", rev=rev0 + 3, project=p4)
            await asyncio.sleep(0.3)
            st = await run(fl.status)
            assert st["rev"] == rev0 + 3 and st["take"]["rev"] == rev0 + 2
            assert not list((tmp / "takes").rglob("*.partial"))
            await ws.close()
    finally:
        T.write_take = real_write
        if fl is not None:
            fl.close()
        await eng.stop()


def test_write_install_on_ascii_stdout():
    """英語の Windows で出力がパイプのとき(Python は cp1252 で書く)も、python -m engine が日本語の print で落ちない。
    tools/install_windows.ps1 の --write-install(GitHub の windows-latest で落ちていた)と、--help の説明"""
    import subprocess
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, PYTHONIOENCODING="cp1252", PHYSPIANO_HOME=str(Path(tmp) / "physpiano"))
        for args in (["--write-install"], ["--help"]):
            r = subprocess.run([sys.executable, "-m", "engine", *args], cwd=HERE, env=env,
                               capture_output=True, timeout=60)
            assert r.returncode == 0, (args, r.stderr.decode("cp1252", "replace")[-800:])
            assert b"\\u" in r.stdout, args          # 日本語は \uXXXX になって出る
        d = json.loads((Path(tmp) / "physpiano" / "install.json").read_text(encoding="utf-8"))
        assert d["command"][1:] == ["-m", "engine", "--headless"] and Path(d["cwd"]) == HERE


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    for name, fn in list(globals().items()):
        if name.startswith("test_") and (not args or any(a in name for a in args)):
            t = time.time()
            fn()
            print(f"ok  {name}  ({time.time() - t:.1f} s)")
