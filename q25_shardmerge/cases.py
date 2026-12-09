
"""分片构造（按种子生成；验收侧另有未公开的病态构造）。

一个分片是 {"acc": 逐分量部分和序列, "w": 该分片的权重}。
"""
import array
import random

PUBLIC = ("equal", "skew", "single", "wide", "empty")


def _arr(vals):
    return array.array("d", vals)


def shards(case="equal", seed=7):
    """返回 (分片列表, 分量个数)。空输入返回 ([], 0)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return [], 0
    if case == "equal":
        L, ns, lo, hi = 6, 4, -1.0, 1.0
    elif case == "skew":
        L, ns, lo, hi = 5, 6, -2.0, 2.0
    elif case == "single":
        L, ns, lo, hi = 8, 1, -3.0, 3.0
    elif case == "wide":
        L, ns, lo, hi = 1024, 64, -1.0, 1.0
    elif case == "scale":
        L, ns, lo, hi = 4, 5, -1.0, 1.0
    elif case == "cancel":
        L, ns, lo, hi = 3, 4, -1.0, 1.0
    elif case == "tinyw":
        L, ns, lo, hi = 3, 4, -1.0, 1.0
    else:
        raise ValueError(case)
    out = []
    for k in range(ns):
        if case == "equal":
            acc = _arr(rnd.uniform(lo, hi) for _ in range(L))
            w = 4.0
        elif case == "skew":
            w = (1e-12, 1.0, 1e6, 3.0, 1e12, 0.5)[k % 6]
            acc = _arr(rnd.uniform(lo, hi) * w for _ in range(L))
        elif case == "single":
            acc = _arr(rnd.uniform(lo, hi) for _ in range(L))
            w = 2.5
        elif case == "wide":
            acc = _arr(rnd.uniform(lo, hi) for _ in range(L))
            w = 1.0 + 0.25 * (k % 5)
        elif case == "scale":
            sign = 1.0 if k % 2 == 0 else -1.0
            acc = _arr([sign * 1e300, -sign * 1e300, sign * 5e299, sign * 1e-300])
            w = 1.0 if k % 2 == 0 else 2.0
        elif case == "cancel":
            acc = _arr([1e16, 1e16, -1e16]) if k % 2 else _arr([-1e16, 1.0, 1e16])
            w = 1.0
        else:
            acc = _arr([1e-300, -1e-300, 3e-300])
            w = 1e-300 * (k + 1)
        out.append({"acc": acc, "w": float(w)})
    return out, L
