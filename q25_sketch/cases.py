
"""上报流构造（按种子生成；验收侧另有未公开的畸形构造）。

一条上报是 (键, 取值, 包含概率)，键取值范围 0..1023。
"""
import random

KEYS = 1024
PUBLIC = ("uniform", "skew", "single", "dup", "empty")


def items(case="uniform", seed=7, n=4000):
    """返回 (上报列表, 期望的不同键数)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return [], 0
    out = []
    if case == "uniform":
        for i in range(n):
            out.append((i % 97, rnd.uniform(-10.0, 10.0), 1.0))
    elif case == "skew":
        probs = (1e-6, 1e-4, 0.01, 0.25, 1.0)
        for i in range(n):
            out.append((i % 211, rnd.uniform(-5.0, 5.0), probs[i % len(probs)]))
    elif case == "single":
        out.append((17, 3.5, 0.125))
    elif case == "dup":
        for i in range(300):
            out.append((i % 5, float(i), 0.5))
        out.append((0, 1e6, 0.5))
    elif case == "scale":
        out.append((0, 1e300, 1.0))
        out.append((1, -1e300, 1.0))
        out.append((2, 5e299, 0.5))
        out.append((3, -5e299, 0.25))
    elif case == "cancel":
        out.append((0, 1e16, 1.0))
        out.append((1, -1e16, 1.0))
        out.append((2, 1.0, 1.0))
        out.append((3, -2.0, 1.0))
    elif case == "bulk":
        for i in range(n):
            out.append((i % KEYS, rnd.uniform(-100.0, 100.0), 0.5 if i % 3 else 1.0))
    else:
        raise ValueError(case)
    return out, len({k for k, _v, _p in out})
