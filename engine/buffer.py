"""共有オーディオバッファ(docs/app_design.md §5・§6.1)。エンジン → Link。

`%LOCALAPPDATA%\\physpiano\\buffers\\<エンジン>\\<project-id>.<generation>.ppbuf` をメモリマップして書く。数はリトルエンディアン。

    0     char[4]  PPBF
    4     u32      版(1)
    8     u32      sample_rate
    12    u32      channels(2)
    16    u64      frames(容量)
    24    u32      block_frames(1024)
    28    u32      予備
    32    u64      generation
    40    u8[16]   プロジェクトのハッシュ(md5)
    56    u64      header_seq(テンポ表の seqlock。書く前に奇数、書いたら偶数)
    64    u32 点の数 + u32 予備 + (f64 拍, f64 秒, f64 bpm) × 最大 256   テンポ表
    7168  Link の状態(Link が書く。下の LINK_FMT)
    8192  ブロックごと 8 バイト: u32 seq(seqlock)+ u8 状態(0 空・1 下書き・2 本番・3 古い本番)+ 予備 3
    8192 + 8 × n_blocks を 4096 の倍数に切り上げた位置から  f32[frames × 2](左右交互)

書き方: ブロックの seq を奇数にする → 音 → 状態 → seq を偶数に(64 ブロックずつ)。Link は seq を読んでから音を読み、
もう一度 seq を読んで同じ偶数なら使う(違えばそのブロックは無音)。テンポ表も header_seq で同じように。
書くのは、ファイルにあるものと音か状態が違うブロックだけ(テンポ表・ハッシュも違うときだけ)。変わらないブロックの seq は
動かないので、再生中の Link が読んでいるブロックは途切れない。

ロックは 2 つ: 書く人(計算のスレッドの publish・attach の最初の書き込み・mark_stale_from)を 1 人にする wlock と、
今のファイル・古いファイルの並びを守る lock。lock はすぐ放すので、asyncio のループから 50 Hz で呼ぶ read_link や
info・sweep は、大きいファイルを書いている途中でも待たない。

大きさが足りなくなった・サンプルレート・プロジェクトが変わったら、generation を増やした新しいファイルを作る(Windows では
マップ中のファイルの大きさを変えられないため)。古いファイルは 3 秒後にマップを外して消す。Link がまだマップしていて消せなければ、
あとで(1 秒ごと・次のエンジンの起動時)消し直す。

エンジンごとのフォルダ: `buffers/<pid>-<乱数>/` に書き、`buffers/<pid>-<乱数>.lock` に排他ロック(Windows は
msvcrt.locking、Mac・Linux は flock)をプロセスが生きている間かけておく。起動したエンジンは、ロックが取れるフォルダ
(終わった・落ちたエンジンのもの)だけを片付け、ロックが取れないフォルダ(動いているエンジンのもの)には触らない。
ファイルは新しい名前でだけ作る(すでにあれば次の generation)。以前はフォルダが 1 つで、2 つ目のエンジンが 1 つ目の
使用中のファイルを消しにいき、generation の番号が重なると同じ名前のファイルを "wb" で開いて切り詰めた
(Mac ではそのファイルをマップしている DAW・エンジンが SIGBUS で落ちうる)。Link はファイルの場所を HTTP で受け取るので、
フォルダが分かれても変わらない。
"""
from __future__ import annotations

import mmap
import os
import re
import secrets
import struct
import sys
import threading
import time
from pathlib import Path

import numpy as np

MAGIC = b"PPBF"
VERSION = 1
CHANNELS = 2
BLOCK = 1024
TEMPO_OFF = 64
TEMPO_MAX = 256
LINK_OFF = 7168
LINK_SIZE = 256
STATES_OFF = 8192
WRITE_CHUNK = 64            # 一度に seq を奇数にするブロックの数
RETIRE_S = 3.0              # 古いファイルのマップを外すまで
MIN_SECONDS = 60.0          # 最初に取る長さ
GROW = 1.25                 # 足りなくなったら、要る長さのこの倍
LOCK_SUFFIX = ".lock"       # エンジンのフォルダの印(このファイルに排他ロックをかける)

EMPTY, DRAFT, FINAL, STALE = 0, 1, 2, 3
STATE_OF = {"empty": EMPTY, "draft": DRAFT, "final": FINAL, "stale": STALE}

HEADER_FMT = "<4sIIIQIIQ16sQ"           # 0〜64
LINK_FMT = "<6I3dQ2d"                    # 7168〜7240: seq, 版, playing, offline, sample_rate, 予備, ppq, bpm, wall, heartbeat, need_start, need_end
LINK_FIELDS = ("seq", "version", "playing", "offline", "sample_rate", "reserved", "ppq", "bpm", "wall_time",
               "heartbeat", "need_start_s", "need_end_s")
STATE_DTYPE = np.dtype([("seq", "<u4"), ("state", "u1"), ("pad", "u1", (3,))])

assert struct.calcsize(HEADER_FMT) == 64
assert struct.calcsize(LINK_FMT) == 72


def buffers_dir() -> Path:
    from . import state_dir
    return state_dir() / "buffers"


def layout(frames: int) -> tuple[int, int, int, int]:
    """容量 frames(以上)→ (frames, n_blocks, 音の位置, ファイルの大きさ)。frames はブロックの倍数に切り上げる。"""
    n_blocks = max(1, -(-int(frames) // BLOCK))
    cap = n_blocks * BLOCK
    audio_off = -(-(STATES_OFF + 8 * n_blocks) // 4096) * 4096
    return cap, n_blocks, audio_off, audio_off + cap * CHANNELS * 4


def _try_lock(fd: int) -> bool:
    """開いたファイル fd に排他ロックをかける(待たない)。取れたら True。ロックはプロセスが終われば OS が外すので、
    落ちたエンジンのロックは残らない。Windows は msvcrt.locking(先頭の 1 バイト)、Mac・Linux は flock。"""
    try:
        if sys.platform == "win32":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fd: int):
    try:
        if sys.platform == "win32":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def _owns(fd: int, lp: Path) -> bool:
    """作った印 lp(開いた fd)のロックを取り、それがまだ lp の場所にある同じファイルか(片付けにきたほかのエンジンに
    消されていないか)。True なら、このエンジンのもの。"""
    try:
        return _try_lock(fd) and lp.exists() and os.path.samestat(os.fstat(fd), os.stat(lp))
    except OSError:
        return False


def _remove_dead_lock(lp: Path) -> bool:
    """印 lp を持つエンジンがいなければ、印を消して True。動いている(か、印を作ったばかりでまだロックを取る前の)
    エンジンのものなら False(そのフォルダには触らない)。
    Mac・Linux はロックを持ったまま消す(そのあとにロックを取ったエンジンは _owns で印が消えたと分かり、別の名前に)。
    Windows は開いているファイルを消せないので、ロックを外して閉じてから消し、消せなければ(ほかに開いている人 =
    印を作ったばかりのエンジンがいる)生きているとみなす。以前はロックを外してから消し、消せなくても死んでいると
    みなしたので、その隙にロックを取って動きだしたエンジンのフォルダを片付けうった"""
    try:
        fd = os.open(lp, os.O_RDWR)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        if not _try_lock(fd):
            return False
        try:
            os.unlink(lp)
            return True
        except OSError:
            pass
        _unlock(fd)
    finally:
        os.close(fd)
    try:
        os.unlink(lp)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _runs(idx: np.ndarray) -> list[tuple[int, int]]:
    """昇順の番号の並び → 続いている区間 [(最初, 最後 + 1), ...]"""
    if not len(idx):
        return []
    cut = np.flatnonzero(np.diff(idx) != 1) + 1
    starts = np.concatenate([[0], cut])
    ends = np.concatenate([cut, [len(idx)]])
    return [(int(idx[s]), int(idx[e - 1]) + 1) for s, e in zip(starts, ends)]


def _name(project_id: str, generation: int) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(project_id))[:80] or "project"
    return f"{safe}.{generation}.ppbuf"


class SharedBuffer:
    """1 つの .ppbuf ファイル(1 つの generation)。"""

    def __init__(self, path: Path, project_id: str, fs: int, frames: int, generation: int):
        self.path = Path(path)
        self.project_id = project_id
        self.fs = int(fs)
        self.generation = int(generation)
        self.frames, self.n_blocks, self.audio_off, size = layout(frames)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 新しい名前でだけ作る("xb"。あれば FileExistsError)。あるファイルを "wb" で開くと切り詰めてしまい、
        # それをマップしている Link・ほかのエンジンが(Mac では SIGBUS で)落ちる
        with open(self.path, "xb") as f:
            f.truncate(size)
        self._f = open(self.path, "r+b")
        self.mm = mmap.mmap(self._f.fileno(), size)
        struct.pack_into(HEADER_FMT, self.mm, 0, MAGIC, VERSION, self.fs, CHANNELS, self.frames, BLOCK, 0,
                         self.generation, b"\0" * 16, 0)
        struct.pack_into("<II", self.mm, TEMPO_OFF, 0, 0)
        self.states = np.ndarray((self.n_blocks,), STATE_DTYPE, buffer=self.mm, offset=STATES_OFF)
        self.audio = np.ndarray((self.frames, CHANNELS), "<f4", buffer=self.mm, offset=self.audio_off)
        self.closed = False

    # --- エンジンが書く ----------------------------------------------------------
    def set_hash(self, digest: bytes):
        h = (bytes(digest) + b"\0" * 16)[:16]
        if self.mm[40:56] != h:
            self.mm[40:56] = h

    def write_tempo(self, beats, secs, bpms) -> bool:
        """テンポ表を書く(→ 書いたか)。今の表と同じなら書かない(header_seq を動かさず、Link に読み直させない)。
        入るのは TEMPO_MAX 点まで(ファイルの形と Link の側の大きさで決まっている)。越えた分は書けないので、
        プロジェクトを受けたときに画面に知らせる(linkapi._warn_tempo)。"""
        n = min(len(beats), TEMPO_MAX)
        arr = np.empty((n, 3), "<f8")
        if n:
            arr[:, 0], arr[:, 1], arr[:, 2] = beats[:n], secs[:n], bpms[:n]
        data = struct.pack("<II", n, 0) + arr.tobytes()
        if self.mm[TEMPO_OFF:TEMPO_OFF + len(data)] == data:
            return False
        seq = struct.unpack_from("<Q", self.mm, 56)[0]
        seq = seq + 1 if seq % 2 == 0 else seq + 2     # 奇数(書いている)
        struct.pack_into("<Q", self.mm, 56, seq)
        self.mm[TEMPO_OFF:TEMPO_OFF + len(data)] = data
        struct.pack_into("<Q", self.mm, 56, seq + 1)   # 偶数(書き終えた)
        return True

    def write(self, buf: np.ndarray, segs, complete: bool = False) -> int:
        """buf(ステレオ float32)を頭から書き、segs [(a, b, 状態の名前), ...](サンプル)でブロックの状態を決める。
        buf より後ろのブロックは、complete(その版の本番がそろった)なら本番(無音)、そうでなければ空(0)にする。
        以前はいつも空にしていたので、曲の終わりより先までバウンスすると、Link がブロックごとに 30 秒待って止まった。

        書くのは、ファイルにあるものと音か状態が違うブロックだけ(→ 書いたブロックの数)。以前は毎回ファイル全体
        (5 分の曲で 100 MB を超える)を書き直し、そのたびに全部のブロックが「書いている途中(seq が奇数)」を通ったので、
        再生中の Link が読むブロックも無音になって途切れた。比べるのはファイルの中身そのもの(前に何を書いたかを
        別に覚えないので、食い違わない)。"""
        buf = np.asarray(buf, np.float32)
        n = min(len(buf), self.frames)
        # ブロックにかかる区間の状態を集める。本番(2)はブロック全体が本番のときだけ(バウンスはそれを待つので)。
        # 混ざっていれば 下書き > 古い本番 > (本番 + 空 = 古い本番) > 空
        has = np.zeros((4, self.n_blocks), bool)
        for a, b, st in segs:
            v = STATE_OF.get(st, EMPTY)
            ia, ib = max(0, int(a) // BLOCK), min(self.n_blocks, -(-int(b) // BLOCK))
            if ib > ia:
                has[v, ia:ib] = True
        state = np.full(self.n_blocks, EMPTY, "u1")
        state[has[FINAL] & ~has[EMPTY] & ~has[DRAFT] & ~has[STALE]] = FINAL
        state[has[FINAL] & has[EMPTY] & ~has[DRAFT] & ~has[STALE]] = STALE
        state[has[STALE] & ~has[DRAFT]] = STALE
        state[has[DRAFT]] = DRAFT
        nb_data = -(-n // BLOCK)
        state[nb_data:] = FINAL if complete else EMPTY
        seqs, sts = self.states["seq"], self.states["state"]
        written = 0
        for i0 in range(0, self.n_blocks, WRITE_CHUNK):
            i1 = min(self.n_blocks, i0 + WRITE_CHUNK)
            a, b = i0 * BLOCK, i1 * BLOCK                       # frames はブロックの倍数
            m = max(0, min(b, n) - a)
            # 変わったブロックを探す(音: buf と、buf より後ろは 0 と比べる。状態: 今の状態と比べる)
            cur = self.audio[a:b]
            ne = np.empty(b - a, bool)
            if m:
                ne[:m] = (cur[:m] != buf[a:a + m]).any(axis=1)
            if m < b - a:
                ne[m:] = (cur[m:] != 0.0).any(axis=1)
            idx = np.flatnonzero(ne.reshape(i1 - i0, BLOCK).any(axis=1) | (sts[i0:i1] != state[i0:i1])) + i0
            if not len(idx):
                continue
            seqs[idx] = seqs[idx] | 1                           # 奇数 = 書いている(変わるブロックだけ)
            for ba, bb in _runs(idx):
                sa, se = ba * BLOCK, bb * BLOCK
                k = max(0, min(se, n) - sa)
                if k:
                    self.audio[sa:sa + k] = buf[sa:sa + k]
                if sa + k < se:
                    self.audio[sa + k:se] = 0.0
            sts[idx] = state[idx]
            seqs[idx] = seqs[idx] + 1                           # 偶数 = 書き終えた
            written += len(idx)
        return written

    def mark_stale_from(self, sample: int):
        """sample から後ろの本番(2)を古い本番(3)に下げる(project.set を受けた直後。§5)。"""
        i0 = max(0, int(sample) // BLOCK)
        st = self.states["state"][i0:]
        idx = np.nonzero(st == FINAL)[0] + i0
        if len(idx):
            self.states["state"][idx] = STALE

    # --- Link が書いたものを読む ------------------------------------------------------
    def read_link(self) -> dict | None:
        for _ in range(4):
            s1 = struct.unpack_from("<I", self.mm, LINK_OFF)[0]
            if s1 % 2:
                continue
            vals = struct.unpack_from(LINK_FMT, self.mm, LINK_OFF)
            s2 = struct.unpack_from("<I", self.mm, LINK_OFF)[0]
            if s1 == s2:
                return dict(zip(LINK_FIELDS, vals))
        return None

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.states = None
        self.audio = None
        try:
            self.mm.close()
        except BufferError:
            pass
        self._f.close()


class BufferManager:
    """今の .ppbuf(と、外す前の古いもの)を持つ。計算のスレッドと HTTP・状態を読むループの両方から使う。

    wlock: 中身を書く人を 1 人にする(publish・ensure・mark_stale_from・close)。書いている間ずっと持つ。
    lock: cur・retired・leftovers を守る。すぐ放す。read_link・info・sweep はこちらだけ取るので、書いている途中でも待たない。
    書くのは cur だけで、cur を替える(古いものを retired に回す)のは wlock を持つ ensure だけなので、sweep が閉じる
    retired のファイルを誰かが書いていることはない。"""

    def __init__(self, directory: Path | None = None):
        self.root = Path(directory) if directory else buffers_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.wlock = threading.RLock()
        self.cur: SharedBuffer | None = None
        self.retired: list[tuple[SharedBuffer, float]] = []
        self.leftovers: list[Path] = []     # 消せなかったファイル(あとで消し直す)
        self.dead_dirs: list[Path] = []     # 終わったエンジンのフォルダ(中身を消し終えたら消す)
        self.generation = 0
        self._lock_fd, self.dir = self._claim()
        self._collect_dead()                # 前に動いたエンジンの残り(Link がまだ開いていれば消せないので、あとで)
        self._last_sweep = 0.0
        self.sweep(force=True)

    def _claim(self) -> tuple[int, Path]:
        """このエンジンだけのフォルダ root/<pid>-<乱数>/ と、その印 root/<同じ名前>.lock を作ってロックする。
        印はフォルダより先に作ってロックするので、ほかのエンジンからフォルダが見えるときには必ずロックがかかっている。
        片付けにきたほかのエンジンに先にロックを取られた・印を消されたら、別の名前でやり直す。"""
        for _ in range(20):
            tag = f"{os.getpid()}-{secrets.token_hex(4)}"
            lp = self.root / (tag + LOCK_SUFFIX)
            try:
                fd = os.open(lp, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o644)
            except FileExistsError:
                continue
            try:
                if _owns(fd, lp):
                    d = self.root / tag
                    d.mkdir()
                    return fd, d
            except OSError:
                pass
            os.close(fd)
        raise RuntimeError(f"共有バッファのフォルダを {self.root} に作れない")

    def _collect_dead(self):
        """終わった・落ちたエンジンの残りを片付けの対象にする(このあと sweep が消す)。印のロックが取れないフォルダは
        動いているエンジンのものなので触らない。root の直下の .ppbuf は、フォルダを分ける前の版のエンジンの残り。"""
        self.leftovers += list(self.root.glob("*.ppbuf"))
        try:
            names = {p.name[:-len(LOCK_SUFFIX)] for p in self.root.glob("*" + LOCK_SUFFIX)}
            names |= {p.name for p in self.root.iterdir() if p.is_dir()}
        except OSError:
            return
        for tag in sorted(names):
            d, lp = self.root / tag, self.root / (tag + LOCK_SUFFIX)
            if d == self.dir:
                continue
            if not _remove_dead_lock(lp):
                continue                        # 動いているエンジンのもの
            if d.is_dir():
                self.leftovers += list(d.glob("*.ppbuf"))
                self.dead_dirs.append(d)

    def ensure(self, project_id: str, fs: int, frames: int) -> SharedBuffer:
        """そのプロジェクト・fs で frames 以上入るファイル(なければ次の generation を作る)。"""
        with self.wlock:
            c = self.cur
            if c is not None and c.project_id == project_id and c.fs == int(fs) and c.frames >= frames:
                return c
            want = max(int(frames * GROW), int(MIN_SECONDS * fs))
            for _ in range(1000):
                self.generation += 1
                try:
                    nb = SharedBuffer(self.dir / _name(project_id, self.generation), project_id, fs, want,
                                      self.generation)
                    break
                except FileExistsError:
                    continue                    # 同じ名前が残っている(消せなかった古いもの)→ 次の番号
            else:
                raise RuntimeError(f"共有バッファのファイルを {self.dir} に作れない")
            with self.lock:
                if c is not None:
                    self.retired.append((c, time.monotonic()))
                self.cur = nb
            return nb

    def init_tempo(self, project_id: str, fs: int, tempo, frames: int = 0) -> SharedBuffer:
        """音がまだないとき(attach の直後): ファイルを用意してテンポ表だけ書く。"""
        with self.wlock:
            sb = self.ensure(project_id, fs, max(int(frames), int(MIN_SECONDS * fs)))
            sb.write_tempo(tempo.beats, tempo.secs, tempo.bpms)
            return sb

    def publish(self, project_id: str, fs: int, tempo, buf: np.ndarray, segs, digest: bytes | None = None,
                complete: bool = False):
        """計算した音を書く(tempo は project.TempoMap)。complete はその版の本番がそろったか(SharedBuffer.write)。
        変わったブロックだけを書く。lock は持たない(read_link・info を待たせない)。"""
        with self.wlock:
            sb = self.ensure(project_id, fs, len(buf))
            sb.write_tempo(tempo.beats, tempo.secs, tempo.bpms)
            if digest is not None:
                sb.set_hash(digest)
            sb.write(buf, segs, complete)
            return sb

    def mark_stale_from(self, sample: int):
        """書いている途中の publish を待つことがあるので、asyncio のループからは executor で呼ぶ。"""
        with self.wlock:
            if self.cur is not None:
                self.cur.mark_stale_from(sample)

    def read_link(self) -> tuple[dict, Path] | None:
        """Link の状態。今のファイルと、外す前の古いファイル(Link が開き直す前)の両方を見て、heartbeat の大きいほう。"""
        with self.lock:
            best = None
            for sb in [self.cur] + [r[0] for r in self.retired]:
                if sb is None or sb.closed:
                    continue
                st = sb.read_link()
                if st is not None and (best is None or st["heartbeat"] > best[0]["heartbeat"]):
                    best = (st, sb.path)
            return best

    def sweep(self, force=False):
        """外す時刻を過ぎた古いファイルのマップを外して消す。消せなかったものはあとで消し直す。"""
        now = time.monotonic()
        if not force and now - self._last_sweep < 1.0:
            return
        self._last_sweep = now
        with self.lock:
            keep = []
            for sb, t in self.retired:
                if now - t >= RETIRE_S:
                    sb.close()
                    self.leftovers.append(sb.path)
                else:
                    keep.append((sb, t))
            self.retired = keep
            cur = self.cur.path if self.cur is not None else None
            left = []
            for p in self.leftovers:
                if p == cur:
                    continue
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    left.append(p)     # Link がまだ開いている
            self.leftovers = left
            dirs = []
            for d in self.dead_dirs:
                try:
                    d.rmdir()
                except FileNotFoundError:
                    pass
                except OSError:
                    dirs.append(d)     # まだファイルが残っている
            self.dead_dirs = dirs

    def info(self) -> dict:
        with self.lock:
            c = self.cur
            return {"buffer": str(c.path) if c else None, "generation": c.generation if c else None,
                    "sample_rate": c.fs if c else None}

    def close(self):
        """自分のファイルとフォルダを消し、印のロックを外して消す(Link がまだマップしていて消せないファイルは、
        次に起動したエンジンが片付ける)。"""
        with self.wlock, self.lock:
            for sb in [self.cur] + [r[0] for r in self.retired]:
                if sb is not None:
                    sb.close()
                    try:
                        sb.path.unlink(missing_ok=True)
                    except OSError:
                        pass
            self.cur = None
            self.retired = []
            if self._lock_fd is None:
                return
            try:
                self.dir.rmdir()
            except OSError:
                pass
            fd, self._lock_fd = self._lock_fd, None
            _unlock(fd)
            os.close(fd)
            try:
                (self.root / (self.dir.name + LOCK_SUFFIX)).unlink()
            except OSError:
                pass
