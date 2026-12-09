
"""有偏采样纠正与鲁棒统计（现象：采样概率越不均，估计偏得越远，重复上报还会再偏一次）。

每条上报是 (键, 取值, 包含概率)，键取值 0..1023；同一个键重复上报时只按首次计入。
结果要给出不同键数、按包含概率倒数加权的均值、按纠正权重的中位键（累计权重首次达到
总权重一半的键）、纠正权重最大的键（同权重取小键）；空输入给出 0、0.0、-1、-1。
错误码：40001 概率非正或超过 1、40002 概率为 NaN、40003 取值为 NaN 或无穷、40004 键越界。
"""

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块的计数器：调用次数、统计缓冲被分配的累计次数。"""
    return dict(_STATS)


def summarize(items):
    """items: 上报流（只能顺序取一次）。返回 {"n", "ht_mean", "median_key", "top_key"}。"""
    raise NotImplementedError
