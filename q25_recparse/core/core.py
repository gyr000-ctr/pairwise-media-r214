
"""混合记录流的流式解析（现象：按网络分片切开后条目时多时少、汇总对不上）。

线格式与错误码表见 cases.py 的模块说明；错误码 40001 类型与长度矛盾、
40002 声明长度小于最小 payload、40003 超过 65536 字节上限、40004 crc32 不符，
同一记录命中多条时按 40001、40002、40003、40004 的顺序取第一条报出。
输入结束时不足一条完整记录的尾部字节直接丢弃，不报错。

实现要点：
- 纯流式状态机，payload 永不整体落地：memoryview 零拷贝切片喂 zlib.crc32，
  跨片段时暂存区只持有不完整的 12 字节头与 payload 前 12 字节（峰值 24B）。
- 数值求和用增量 Shewchuk partials（与 math.fsum 同算法），partials 长度有界，
  不随记录数增长，病态尺度/近抵消下结果与整序列 fsum 一致。
"""
import math
import struct
import zlib

HDR = 12
CAP = 65536
_FIXED = struct.Struct("<BBHII")
_PAY = struct.Struct("<Id")

_STATS = {"bytes": 0, "staging": 0, "records": 0}

# 状态机相位
PHASE_HDR = 0
PHASE_PAY = 1


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["records"] = 0


def stats():
    """返回本模块的计数器：已消费字节数、暂存区峰值字节数、已提交记录数。"""
    return dict(_STATS)


def parse(chunks):
    """chunks: 可迭代的字节片段（任意切分）。

    返回 {"n", "fixed", "variable", "value_sum", "id_xor", "ext"}：
    记录条数、定长条数、变长条数、数值之和、编号异或、扩展字节总数。
    """
    n = 0
    fixed = 0
    variable = 0
    id_xor = 0
    ext_total = 0
    partials = []  # Shewchuk 非重叠部分和，长度有界，O(1) 内存

    # 跨片段状态：hbuf 累积不完整的头（<=12B），pref 累积 payload 前 12B
    hbuf = bytearray()
    pref = bytearray()
    phase = PHASE_HDR
    rtype = 0
    plen = 0
    pleft = 0
    crc = 0
    crc_exp = 0
    staging_peak = 0
    bytes_in = 0

    for chunk in chunks:
        if not chunk:
            continue
        bytes_in += len(chunk)
        mv = memoryview(chunk)
        L = len(chunk)
        i = 0
        while i < L:
            if phase == PHASE_HDR:
                # 快路径：头完整落在当前片段内，零拷贝直接解
                if not hbuf and L - i >= HDR:
                    rtype, _flags, _res, plen, crc_exp = _FIXED.unpack_from(mv, i)
                    if rtype != 1 and rtype != 2:
                        raise ValueError(40001)
                    if rtype == 1 and plen != HDR:
                        raise ValueError(40001)
                    if plen < HDR:
                        raise ValueError(40002)
                    if plen > CAP:
                        raise ValueError(40003)
                    i += HDR
                    pleft = plen
                    crc = 0
                    phase = PHASE_PAY
                    continue
                # 慢路径：头跨片段，hbuf 补齐到 12 字节
                take = HDR - len(hbuf)
                avail = L - i
                if take > avail:
                    take = avail
                hbuf += mv[i:i + take]
                i += take
                if len(hbuf) < HDR:
                    cur = len(hbuf) + len(pref)
                    if cur > staging_peak:
                        staging_peak = cur
                    continue
                rtype, _flags, _res, plen, crc_exp = _FIXED.unpack(hbuf)
                if rtype != 1 and rtype != 2:
                    raise ValueError(40001)
                if rtype == 1 and plen != HDR:
                    raise ValueError(40001)
                if plen < HDR:
                    raise ValueError(40002)
                if plen > CAP:
                    raise ValueError(40003)
                cur = len(hbuf) + len(pref)
                if cur > staging_peak:
                    staging_peak = cur
                pleft = plen
                crc = 0
                phase = PHASE_PAY
            else:
                # 快路径：整条 payload 连续落在当前片段内，view 直接喂 crc
                if not pref and L - i >= plen:
                    end = i + plen
                    if zlib.crc32(mv[i:end]) != crc_exp:
                        raise ValueError(40004)
                    rid, val = _PAY.unpack_from(mv, i)
                    i = end
                else:
                    # 慢路径：payload 跨片段；先凑齐前 12 字节（rid+val）
                    if len(pref) < HDR:
                        take = HDR - len(pref)
                        avail = L - i
                        if take > avail:
                            take = avail
                        if take > pleft:
                            take = pleft
                        pref += mv[i:i + take]
                        crc = zlib.crc32(mv[i:i + take], crc)
                        i += take
                        pleft -= take
                    else:
                        take = pleft
                        avail = L - i
                        if take > avail:
                            take = avail
                        crc = zlib.crc32(mv[i:i + take], crc)
                        i += take
                        pleft -= take
                    cur = len(hbuf) + len(pref)
                    if cur > staging_peak:
                        staging_peak = cur
                    if pleft:
                        continue  # 等下一片，残尾在流结束时静默丢弃
                    if crc != crc_exp:
                        raise ValueError(40004)
                    rid, val = _PAY.unpack(pref)

                # 提交一条完整记录
                if rtype == 1:
                    fixed += 1
                else:
                    variable += 1
                ext_total += plen - HDR
                id_xor ^= rid
                n += 1

                # 增量 Shewchuk 求和（与 math.fsum 同算法，partials 有界）
                x = val
                pi = 0
                for y in partials:
                    if abs(x) < abs(y):
                        x, y = y, x
                    hi = x + y
                    lo = y - (hi - x)
                    if lo:
                        partials[pi] = lo
                        pi += 1
                    x = hi
                partials[pi:] = [x]

                hbuf = bytearray()
                pref = bytearray()
                phase = PHASE_HDR

    _STATS["bytes"] += bytes_in
    _STATS["records"] += n
    if staging_peak > _STATS["staging"]:
        _STATS["staging"] = staging_peak
    return {
        "n": n,
        "fixed": fixed,
        "variable": variable,
        "value_sum": math.fsum(partials),
        "id_xor": id_xor,
        "ext": ext_total,
    }
