
"""记录流构造（按种子生成；验收侧另有未公开的畸形构造）。

线格式（每条记录 = 12 字节头 + payload）：
  头：type(1) flags(1) 保留(2) payload 长度(u32 LE) payload 的 crc32(u32 LE)
  定长 type=1：payload 恰好 12 字节 = 编号(u32 LE) + 数值(f64 LE)
  变长 type=2：payload 12..65536 字节，前 12 字节同上，其余为可选扩展字节
"""
import random
import struct
import zlib

HDR = 12
CAP = 65536
_FIXED = struct.Struct("<BBHII")


def frame(rtype, rid, val, ext_len=0, ext_byte=0x5A):
    payload = struct.pack("<Id", rid & 0xFFFFFFFF, float(val)) + bytes([ext_byte]) * ext_len
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    return _FIXED.pack(rtype, 1 if ext_len else 0, 0, len(payload), crc) + payload


def stream(case="fixed", seed=7):
    """返回 (字节串, [(type, 编号, 数值, 扩展字节数), ...])。"""
    rnd = random.Random(seed)
    fields = []
    parts = []
    if case == "fixed":
        for i in range(24):
            val = rnd.uniform(-1.0, 1.0)
            fields.append((1, i + 1, val, 0))
            parts.append(frame(1, i + 1, val))
    elif case == "variable":
        for i in range(18):
            ext = rnd.randint(1, 40)
            val = rnd.uniform(-5.0, 5.0)
            fields.append((2, 500 + 3 * i, val, ext))
            parts.append(frame(2, 500 + 3 * i, val, ext))
    elif case == "sparseopt":
        for i in range(14):
            val = rnd.gauss(0.0, 1.0)
            fields.append((2, 4000 + i, val, 0))
            parts.append(frame(2, 4000 + i, val, 0))
    elif case == "long":
        for i in range(3):
            val = float(i + 1) * 0.5
            fields.append((2, 90 + i, val, CAP - 12))
            parts.append(frame(2, 90 + i, val, CAP - 12))
    elif case == "tiny":
        for i in range(3):
            val = 1.5 - i
            fields.append((1, 7 + i, val, 0))
            parts.append(frame(1, 7 + i, val))
    elif case == "mixed":
        for i in range(30):
            if i % 3 == 0:
                val = rnd.uniform(-1.0, 1.0)
                fields.append((1, i + 1, val, 0))
                parts.append(frame(1, i + 1, val))
            else:
                ext = rnd.randint(0, 60)
                val = rnd.expovariate(1.0)
                fields.append((2, 7000 + i, val, ext))
                parts.append(frame(2, 7000 + i, val, ext))
    elif case == "scale":
        for i, val in enumerate((1e300, -1e300, 1e-300, 5e-301, 1e300, -3e299)):
            fields.append((2, 30 + i, val, i % 4))
            parts.append(frame(2, 30 + i, val, i % 4))
    elif case == "cancel":
        for i, val in enumerate((1e16, 1.0, -1e16, 3.0, 1e16, -1e16, 1e-16)):
            fields.append((1, 40 + i, val, 0))
            parts.append(frame(1, 40 + i, val))
    elif case == "empty":
        return b"", []
    else:
        raise ValueError(case)
    return b"".join(parts), fields


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表（whole / byte / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "random":
        rnd = random.Random(seed)
        cuts = sorted(rnd.sample(range(1, n), min(k, max(n - 1, 0)))) if n > 1 else []
        out = []
        prev = 0
        for c in cuts:
            out.append(data[prev:c])
            prev = c
        out.append(data[prev:])
        return out
    raise ValueError(mode)
