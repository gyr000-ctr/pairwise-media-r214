"""有偏采样纠正与鲁棒统计。

每条上报是 (键, 取值, 包含概率)，键取值 0..1023；同一个键重复上报时只按首次计入。
结果给出不同键数 n、按包含概率倒数加权的均值 ht_mean、按纠正权重的中位键
median_key（累计权重首次达到总权重一半的键）、纠正权重最大的键 top_key
（同权重取小键）；空输入给出 0、0.0、-1、-1。

实现要点：
- 逐条上报只做 O(1) 校验与首见登记，不保存样本、不按条分配内存；
- 首见登记用「键 -> 代次戳」的定长数组，配合单调递增的调用代次，跨调用复用缓冲，
  无需每次清零；
- 每键先做一次「取值 / 概率」除法，与参考实现的浮点运算逐位一致；
- 汇总用 math.fsum（精确求和后一次舍入），使 1e±300 尺度与 1e16 近抵消等构造
  的相对误差不受到达顺序影响；
- 汇总按键升序遍历，中位键与最大权重键的平手规则与参考实现一致。

错误码：40001 概率非正或超过 1、40002 概率为 NaN、40003 取值为 NaN 或无穷、
40004 键越界。校验先于去重，任一上报不合法即拒绝。
"""

import threading
from array import array
from math import fsum

_KEYS = 1024

_STATS = {"calls": 0, "alloc": 0}

# 跨调用复用的定长暂存（每键 24 字节，共 24 KB）；首次使用时分配一次。
_STAMP = None      # array('Q')：该键最近一次被计入的调用代次
_WEIGHTED = None   # array('d')：取值 / 概率
_WEIGHT = None     # array('d')：1 / 概率
_GEN = 0           # 单调递增的调用代次
_LOCK = threading.Lock()


def reset_stats():
    """清零调用次数与统计缓冲分配次数（不清空已复用的暂存缓冲）。"""
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块的计数器：调用次数、统计缓冲被分配的累计次数。"""
    return dict(_STATS)


def _ensure_buffers():
    global _STAMP, _WEIGHTED, _WEIGHT
    if _STAMP is None:
        _STAMP = array("Q", [0]) * _KEYS
        _WEIGHTED = array("d", [0.0]) * _KEYS
        _WEIGHT = array("d", [0.0]) * _KEYS
        _STATS["alloc"] += 1


def summarize(items):
    """items: 上报流（只能顺序取一次）。返回 {"n", "ht_mean", "median_key", "top_key"}。"""
    global _GEN

    _STATS["calls"] += 1
    with _LOCK:
        _ensure_buffers()
        gen = _GEN + 1
        _GEN = gen
        stamp = _STAMP
        weighted = _WEIGHTED
        weight = _WEIGHT

        n = 0
        for key, val, prob in items:
            # 概率校验：NaN 先于范围，避免 NaN 逃过比较。
            if prob != prob:
                raise ValueError(40002)
            if prob <= 0.0 or prob > 1.0:
                raise ValueError(40001)
            # 取值校验：NaN 或 ±inf 都拒绝。
            if val != val or val - val != 0.0:
                raise ValueError(40003)
            if not isinstance(key, int) or key < 0 or key >= _KEYS:
                raise ValueError(40004)
            if stamp[key] == gen:
                continue  # 同键重复，只按首次计入
            stamp[key] = gen
            n += 1
            weighted[key] = val / prob
            weight[key] = 1.0 / prob

        if n == 0:
            return {"n": 0, "ht_mean": 0.0, "median_key": -1, "top_key": -1}

        # 精确求和：fsum 的结果与到达顺序无关，只受最终一次舍入影响。
        total = fsum(weighted[i] for i in range(_KEYS) if stamp[i] == gen)
        wsum = fsum(weight[i] for i in range(_KEYS) if stamp[i] == gen)

        # 中位键：按键升序累计纠正权重，首次达到总权重一半处。
        half = 0.5 * wsum
        cum = 0.0
        median_key = -1
        for i in range(_KEYS):
            if stamp[i] == gen:
                cum += weight[i]
                if cum >= half:
                    median_key = i
                    break

        # 最大纠正权重键：严格大于才替换，升序遍历使平手取小键。
        top_key = -1
        top_w = -1.0
        for i in range(_KEYS):
            if stamp[i] == gen:
                w = weight[i]
                if w > top_w:
                    top_w = w
                    top_key = i

        return {
            "n": n,
            "ht_mean": total / wsum,
            "median_key": median_key,
            "top_key": top_key,
        }
