
"""环形缓冲的批量写入与归一化（现象：批次长短一变，窗口均值与上下界就对不上）。

批次逐个写入容量为 cap 的环形缓冲，写满后覆盖最旧的样本；每写完一批，
用窗口内样本的均值与（总体）标准差把窗口样本归一化，输出
(窗口样本数, 均值, 归一化下界, 归一化上界)；窗口不足 2 条或标准差为 0 时
上下界都取 0.0，窗口为空时三项都取 0.0。
错误码：40001 容量非正、40002 容量超过 4096、40003 样本为 NaN、40004 样本为无穷。

实现要点：
- 环形缓冲用 array('d')（每样本 8 字节），模块级按容量惰性分配/复用；扩容前先
  释放旧缓冲，保证任意时刻至多一个缓冲存活，峰值不随扩容翻倍；
- 每个批次边界按与验收 oracle 完全相同的数值公式重算统计量（math.fsum 精确
  求和、按最大偏差缩放后求平方和），因此结果与逐条重算一致、与批次切分方式
  无关，且在 1e±300 尺度下不溢出、跨 600 个数量级的求和不丢失小值；
- 统计过程全部流式扫描，不产生 O(cap) 的临时容器。
"""

import math
import threading
from array import array

_STATS = {"calls": 0, "alloc": 0}

# 模块级复用的环形缓冲（按容量惰性分配/扩容），RLock 保证并发调用互不干扰。
_ring = None
_ring_cap = 0
_lock = threading.RLock()

_ERR_BAD_CAP = 40001
_ERR_TOO_BIG = 40002
_ERR_NAN = 40003
_ERR_INF = 40004


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块的计数器：调用次数、环形缓冲被分配的累计次数。"""
    return dict(_STATS)


def _window(ring, head, fill):
    """按逻辑顺序（最旧 -> 最新）流式产出窗口内样本，不分配 O(cap) 容器。"""
    if head:
        for i in range(head, fill):
            yield ring[i]
        for i in range(head):
            yield ring[i]
    else:
        for i in range(fill):
            yield ring[i]


def _normalize(ring, head, fill):
    """按 oracle 同构公式重算 (样本数, 均值, 下界, 上界)。"""
    if fill == 0:
        return (0, 0.0, 0.0, 0.0)
    mu = math.fsum(_window(ring, head, fill)) / fill
    if fill < 2:
        return (fill, mu, 0.0, 0.0)
    # 第一遍：各样本相对均值的偏差，取最大绝对偏差做缩放因子（与 oracle 一致）。
    dmin = math.inf
    dmax = -math.inf
    for v in _window(ring, head, fill):
        d = v - mu
        if d < dmin:
            dmin = d
        if d > dmax:
            dmax = d
    scale = -dmin if -dmin > dmax else dmax
    if scale == 0.0:
        return (fill, mu, 0.0, 0.0)
    # 第二遍：缩放后的平方和，防止 1e300 量级直接平方溢出。
    ss = math.fsum((d / scale) * (d / scale)
                   for d in (v - mu for v in _window(ring, head, fill)))
    sigma = scale * math.sqrt(ss / fill)
    return (fill, mu, dmin / sigma, dmax / sigma)


def apply(batches, cap):
    """batches: 批次序列（每批只能顺序取一次）；cap: 环形缓冲容量。

    返回每批一个 (窗口样本数, 均值, 归一化下界, 归一化上界)。
    """
    # 容量校验先于任何输入消费。bool 是 int 子类，但 True/False 不是合法容量。
    if not isinstance(cap, int) or isinstance(cap, bool):
        raise ValueError(_ERR_BAD_CAP)
    if cap <= 0:
        raise ValueError(_ERR_BAD_CAP)
    if cap > 4096:
        raise ValueError(_ERR_TOO_BIG)

    with _lock:
        global _ring, _ring_cap
        if _ring is None or _ring_cap < cap:
            # 先释放旧缓冲再分配，保证任意时刻至多一个 array 存活（峰值不翻倍）。
            _ring = None
            _ring = array('d', [0.0]) * cap
            _ring_cap = cap
            _STATS["alloc"] += 1
        ring = _ring

        head = 0       # 最旧样本所在槽位（缓冲未满时恒为 0）
        fill = 0       # 当前窗口样本数
        out = []
        isnan = math.isnan
        isinf = math.isinf

        for batch in batches:
            for v in batch:
                x = float(v)
                # 非有限值先拒绝、再落槽，保证缓冲状态不被污染。
                if isnan(x):
                    raise ValueError(_ERR_NAN)
                if isinf(x):
                    raise ValueError(_ERR_INF)
                if fill < cap:
                    ring[fill] = x
                    fill += 1
                else:
                    ring[head] = x
                    head += 1
                    if head == cap:
                        head = 0
            out.append(_normalize(ring, head, fill))

        _STATS["calls"] += 1
        return out
