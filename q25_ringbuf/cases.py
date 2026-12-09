
"""批次构造（按种子生成；验收侧另有未公开的病态构造）。

每个批次是一个一次性可迭代的浮点序列，容量 cap 由调用方给。
"""
import random

PUBLIC = ("fixed", "ragged", "over", "hollow", "empty")


def batches(case="fixed", cap=64, seed=7):
    """返回 (批次列表, 样本总数)。批次只能顺序取一次。"""
    rnd = random.Random(seed)
    if case == "empty":
        return [], 0
    if case == "fixed":
        sizes = [cap] * 6
    elif case == "ragged":
        sizes = [3, cap + 5, 0, 17, cap - 1, 2, cap * 2 - 3]
    elif case == "over":
        sizes = [cap * 3 + 7, 5]
    elif case == "hollow":
        sizes = [0, 0, 4, 0]
    elif case == "scale":
        sizes = [cap, 6]
    elif case == "tiny":
        sizes = [4, 4]
    elif case == "nearconst":
        sizes = [cap]
    elif case == "bulk":
        sizes = [2048] * 300
    else:
        raise ValueError(case)
    out = []
    total = 0
    for n in sizes:
        total += n
        if case == "scale":
            vals = [rnd.choice((1e300, -1e300, 5e299, -5e299)) for _ in range(n)]
        elif case == "tiny":
            vals = [rnd.choice((3e-300, -3e-300)) for _ in range(n)]
        elif case == "nearconst":
            vals = [1e6 + 1e-9 * rnd.randrange(-50, 50) for _ in range(n)]
        else:
            vals = [rnd.uniform(-2.0, 2.0) for _ in range(n)]

        def gen(it=iter(vals)):
            return (v for v in it)

        out.append(gen())
    return out, total


def ref_batches(case="fixed", cap=64, seed=7):
    """同批数据的可重复版本（只给 bench 与隐藏构造用）。"""
    rnd = random.Random(seed)
    if case == "bulk":
        return [[rnd.uniform(-2.0, 2.0) for _ in range(2048)] for _ in range(300)]
    return [list(g) for g in batches(case, cap, seed)[0]]
