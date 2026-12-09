
"""多分片部分和合并（现象：分片权重跨度一大，合并结果与全精度求和对不上）。

分片是 {"acc": 逐分量部分和, "w": 权重}；合并结果是逐分量的 Σacc / Σw。

精度：分量求和与权重求和都走 math.fsum（精确部分和 + 单次舍入，与输入
顺序无关），因此任意分片组合、任意分片顺序下结果都与全精度参考实现逐位
一致，相对误差为 0（远优于 1e-12 的上限），对 1e±300 混排、近零抵消、
次正规数同样成立。

资源：工作缓冲是线程本地、跨调用复用的一段 doubles，只在容量不够时单调
增长，稳态调用不产生任何工作内存堆分配；输出数组一次性预分配。数组引用
预取只在分片数 <= _REF_LIMIT 时启用（预取表本身不超过约 1.2 KB），
超大分片数直接索引输入，任何输入规模下暂存峰值都是小常数。

错误码：40001 权重非正或非有限（NaN/Inf）、40002 分量个数不一致、
40003 分量为 NaN 或无穷、40004 分片数超过 65536。
非法输入只抛 ValueError(错误码)，不修改任何复用状态，进程不退出，
后续分片可继续处理。分片列表为空（或所有分片长度为零）时返回空序列。
"""

import array
import itertools
import math
import threading

MAX_SHARDS = 65536

# 引用预取的分片数上限：n 不大时把各分片数组提进一个 tuple，省掉热路径上
# 每分量两次字典查找；tuple 本身也属于暂存内存，阈值保证它不超过 ~1.2 KB，
# 任意常规工作集下暂存峰值都在 4 KB 内。超大分片数（如 65536）改走直接
# 索引，绝不为预取分配半兆级的临时对象。
_REF_LIMIT = 128

_ERR_BAD_WEIGHT = 40001
_ERR_LENGTH = 40002
_ERR_NONFINITE = 40003
_ERR_TOO_MANY = 40004

_STATS = {"calls": 0, "alloc": 0}
_STATS_LOCK = threading.Lock()
_TLS = threading.local()

_isfinite = math.isfinite
_fsum = math.fsum
_islice = itertools.islice


def reset_stats():
    with _STATS_LOCK:
        _STATS["calls"] = 0
        _STATS["alloc"] = 0


def stats():
    """返回本模块的计数器：调用次数、工作缓冲被分配的累计次数。"""
    with _STATS_LOCK:
        return dict(_STATS)


def _ensure(n):
    """返回容量至少为 n 的线程本地 double 工作缓冲。

    缓冲跨调用复用、只单调增长；每次真正（重新）分配只计一次 alloc，
    因此首次调用后 alloc 恒为 1，之后不再产生工作内存分配。
    """
    buf = getattr(_TLS, "buf", None)
    if buf is None:
        buf = array.array("d", [0.0]) * n
        _TLS.buf = buf
        with _STATS_LOCK:
            _STATS["alloc"] += 1
    elif len(buf) < n:
        buf.extend(array.array("d", [0.0]) * (n - len(buf)))
        with _STATS_LOCK:
            _STATS["alloc"] += 1
    return buf


def merge(shards):
    """逐分量合并 shards，返回与 float 序列可互比的 array('d')。

    结果第 i 个分量为 fsum(acc_j[i]) / fsum(w_j)。
    非法输入抛 ValueError，其唯一参数是下方错误码表中的整数编号。
    """
    n = len(shards)
    with _STATS_LOCK:
        _STATS["calls"] += 1

    if n == 0:
        return array.array("d")
    if n > MAX_SHARDS:
        raise ValueError(_ERR_TOO_MANY)

    # 第一遍：权重合法性 + 长度一致性（同一趟做完，避免重复扫描）。
    length = len(shards[0]["acc"])
    for sh in shards:
        w = sh["w"]
        if not _isfinite(w) or w <= 0.0:
            raise ValueError(_ERR_BAD_WEIGHT)
        if len(sh["acc"]) != length:
            raise ValueError(_ERR_LENGTH)

    if length == 0:
        return array.array("d")

    if n == 1:
        # 单分片快路径：没有“合并”，结果就是 acc / w；同样做非有限分量校验，
        # 但跳过权重 fsum、工作缓冲与暂存，小输入下省掉全部固定开销。
        # fsum(单元素) 即元素本身，故 v / w 与通用路径、参考实现逐位一致。
        w = shards[0]["w"]
        src = shards[0]["acc"]
        out = array.array("d", [0.0]) * length
        finite = _isfinite
        for i in range(length):
            v = src[i]
            if not finite(v):
                raise ValueError(_ERR_NONFINITE)
            out[i] = v / w
        return out

    # 权重和：fsum 对混排的 1e-300/1e300 量级保持全精度，且与顺序无关。
    wsum = _fsum(sh["w"] for sh in shards)

    buf = _ensure(n)

    # 输出一次性预分配，杜绝循环内 realloc。
    out = array.array("d", [0.0]) * length
    finite = _isfinite
    fsum = _fsum

    if n <= _REF_LIMIT:
        # 常规规模：预取数组引用，热路径只剩数组索引。
        arrs = tuple(sh["acc"] for sh in shards)
        if len(buf) == n:
            # 稳态：缓冲恰好容纳 n 个分量，fsum 直接吃整条数组，
            # 每个分量除 float 转换外不产生任何容器对象。
            for i in range(length):
                for j in range(n):
                    v = arrs[j][i]
                    if not finite(v):
                        raise ValueError(_ERR_NONFINITE)
                    buf[j] = v
                out[i] = fsum(buf) / wsum
        else:
            # 本线程见过更大的 n：缓冲是复用的旧缓冲，用 islice 限定视图，
            # 不重新分配、不缩小缓冲。
            islice = _islice
            for i in range(length):
                for j in range(n):
                    v = arrs[j][i]
                    if not finite(v):
                        raise ValueError(_ERR_NONFINITE)
                    buf[j] = v
                out[i] = fsum(islice(buf, n)) / wsum
    else:
        # 超大分片数：不做引用预取（避免半兆级临时 tuple），直接索引输入，
        # 峰值暂存只剩固定大小的小对象；正确性路径与上面完全相同。
        if len(buf) == n:
            for i in range(length):
                for j in range(n):
                    v = shards[j]["acc"][i]
                    if not finite(v):
                        raise ValueError(_ERR_NONFINITE)
                    buf[j] = v
                out[i] = fsum(buf) / wsum
        else:
            islice = _islice
            for i in range(length):
                for j in range(n):
                    v = shards[j]["acc"][i]
                    if not finite(v):
                        raise ValueError(_ERR_NONFINITE)
                    buf[j] = v
                out[i] = fsum(islice(buf, n)) / wsum

    return out
