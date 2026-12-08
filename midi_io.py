"""MIDI ファイルを読む(寛容な自前パーサー)。

mido では読めない、少し崩れたファイル(トラック先頭のランニングステータスなど)も読めるようにしてある。

    notes, pedal = read_midi("song.mid", start=0.0, end=20.0)
    notes : [(開始 [s], MIDI ノート番号, ベロシティ 1〜127, 長さ [s]), ...]
    pedal : [(時刻 [s], 値 0〜1), ...]   CC64(サスティンペダル)
    read_midi(..., with_soft=True) なら CC67(ソフトペダル)も返す
    read_midi(..., with_sostenuto=True) なら CC66(ソステヌートペダル)も返す(並びは notes, pedal, [soft,] [sostenuto])
"""
from __future__ import annotations

import struct


def _varlen(d, i):
    v = 0
    while True:
        b = d[i]
        i += 1
        v = (v << 7) | (b & 0x7F)
        if not b & 0x80:
            return v, i


def _events(d):
    """(tick, kind, data) を全トラックから集める。

    途中で切れたファイルは、読めたところまで使う: トラックの見出し(MTrk)がもう見つからなければそこで終わり、
    トラックの長さがファイルより長ければファイルの終わりまで、イベントの途中で切れていればそのイベントの前まで。
    以前は見出しをファイルの終わりより先まで探し続けて、無限ループになった。
    ヘッダーが切れている・トラックが 1 つも読めないときは ValueError。"""
    if d[:4] != b"MThd":
        raise ValueError("MIDI ファイルではない")
    if len(d) < 14:
        raise ValueError("MIDI ファイルが途中で切れている(ヘッダー)")
    _, ntr, div = struct.unpack(">HHH", d[8:14])
    i = 8 + struct.unpack(">I", d[4:8])[0]
    ev = []
    n_read = 0
    for _ in range(ntr):
        i = d.find(b"MTrk", i)   # ゴミがあれば読み飛ばす
        if i < 0 or i + 8 > len(d):
            break                # 見出しがない(ファイルが切れている)。読めたトラックだけ使う
        L = struct.unpack(">I", d[i + 4:i + 8])[0]
        j, end = i + 8, min(i + 8 + L, len(d))
        n_read += 1
        tick = 0
        status = 0x90  # 先頭のランニングステータスは note on とみなす
        while j < end:
            try:
                dt, j = _varlen(d, j)
                b = d[j]
                if b == 0xFF:  # メタイベント
                    typ = d[j + 1]
                    ln, j = _varlen(d, j + 2)
                    if j + ln > len(d):
                        break    # メタイベントの途中で切れている
                    if typ == 0x51:
                        ev.append((tick + dt, "tempo", int.from_bytes(d[j:j + 3], "big")))
                    j += ln
                    tick += dt
                    continue
                if b in (0xF0, 0xF7):  # SysEx
                    ln, j = _varlen(d, j + 1)
                    j += ln
                    tick += dt
                    continue
                st = status
                if b & 0x80:
                    st = b
                    j += 1
                hi = st & 0xF0
                nbytes = 1 if hi in (0xC0, 0xD0) else 2
                if j + nbytes > len(d):
                    break        # イベントの途中で切れている
                data = d[j:j + nbytes]
            except IndexError:
                break            # 長さ・見出しの途中で切れている
            j += nbytes
            tick += dt
            status = st
            if hi == 0x90 and data[1] > 0:
                ev.append((tick, "on", (status & 0x0F, data[0], data[1])))
            elif hi == 0x80 or (hi == 0x90 and data[1] == 0):
                ev.append((tick, "off", (status & 0x0F, data[0])))
            elif hi == 0xB0 and data[0] == 64:
                ev.append((tick, "pedal", data[1] / 127.0))
            elif hi == 0xB0 and data[0] == 67:
                ev.append((tick, "soft", data[1] / 127.0))
            elif hi == 0xB0 and data[0] == 66:
                ev.append((tick, "sostenuto", data[1] / 127.0))
        i = end
    if ntr and not n_read:
        raise ValueError("MIDI ファイルが途中で切れている(トラックが 1 つも読めない)")
    return div, sorted(ev, key=lambda e: (e[0], e[1] != "tempo", e[1] == "on"))


def read_midi(path, start=0.0, end=None, with_soft=False, with_sostenuto=False):
    """with_soft=True なら (notes, pedal, soft) を返す(soft は CC67 ソフトペダル)。
    with_sostenuto=True なら最後に sostenuto(CC66 ソステヌートペダル)を足す。
    両方なら (notes, pedal, soft, sostenuto)。"""
    d = open(path, "rb").read()
    div, ev = _events(d)
    tempo = 500000  # μs / 拍
    t = 0.0
    last = 0
    on = {}
    notes, pedal, soft, sostenuto = [], [], [], []
    for tick, kind, data in ev:
        t += (tick - last) * tempo / 1e6 / div
        last = tick
        if kind == "tempo":
            tempo = data
        elif kind == "on":
            ch, nn, vel = data
            on[(ch, nn)] = (t, vel)
        elif kind == "off":
            key = (data[0], data[1])
            if key in on:
                s, vel = on.pop(key)
                notes.append((s, data[1], vel, t - s))
        elif kind == "pedal":
            pedal.append((t, data))
        elif kind == "soft":
            soft.append((t, data))
        elif kind == "sostenuto":
            sostenuto.append((t, data))
    notes.sort()
    if end is None:
        end = max((s + du for s, _, _, du in notes), default=0.0)
    notes = [(s - start, n, v, du) for s, n, v, du in notes if start <= s < end]
    def clip(evs):
        # 区間の頭の状態を引き継ぐ
        v0 = 0.0
        for tp, v in evs:
            if tp <= start:
                v0 = v
        return [(0.0, v0)] + [(tp - start, v) for tp, v in evs if start < tp < end]

    out = (notes, clip(pedal))
    if with_soft:
        out += (clip(soft),)
    if with_sostenuto:
        out += (clip(sostenuto),)
    return out


def velocity_to_speed(vel, lo=0.6, hi=5.5):
    """MIDI ベロシティ(1〜127)→ ハンマーの速さ [m/s]。対数でつなぐ(pp 0.6 〜 ff 5.5)。
    lo, hi: ベロシティ 0 と 127 のときの速さ [m/s](タッチの幅のつまみ。狭くすると強弱の差が小さくなる)。"""
    import math
    x = max(1, min(127, vel)) / 127.0
    return lo * math.exp(math.log(hi / lo) * x)
