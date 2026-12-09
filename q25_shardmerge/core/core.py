
"""多分片部分和合并（现象：分片权重跨度一大，合并结果与全精度求和对不上）。

分片是 {"acc": 逐分量部分和, "w": 权重}；合并结果是逐分量的 Σacc / Σw。
错误码：40001 权重非正或为 NaN、40002 分量个数不一致、40003 分量为 NaN 或无穷、
40004 分片数超过 65536。分片列表为空时返回空序列。
"""

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块的计数器：调用次数、工作缓冲被分配的累计次数。"""
    return dict(_STATS)


def merge(shards):
    """返回逐分量合并结果（可与 float 序列互比的序列）。"""
    raise NotImplementedError
