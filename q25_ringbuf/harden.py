"""边缘加固对拍：fsum 不可替代场景、并发竞争、异常类型、cap 边界。"""
import math
import threading
import random

import core
from check import oracle, close

rnd = random.Random(7)
fails = []


def ck(cond, msg):
    if not cond:
        fails.append(msg)
        print("FAIL", msg)


# 1) fsum 护城河：1e300 大值成对抵消，真实和来自残留的小值。
#    Kahan/Neumaier 会丢小值得 0，本实现必须与 oracle 一致。
vals = []
for _ in range(400):
    vals.append(1e300)
    vals.append(-1e300)
vals.extend([1.0, 2.0, 3.0])          # 真实均值由这三个小值决定
random.Random(1).shuffle(vals)
got = core.apply([vals], len(vals))[0]
exp = oracle([vals], len(vals))[0]
print("fsum-guard got mu=%.6g exp mu=%.6g" % (got[1], exp[1]))
ck(close(got[1], exp[1]), "跨尺度抵消场景均值丢失（fsum 护城河失效）")
ck(got[0] == exp[0], "样本数不符")

# 2) 并发：16 线程各跑不同容量/数据，结果与 oracle 一致且互不串扰
errs = []
barrier = threading.Barrier(16)


def worker(k):
    try:
        barrier.wait()
        cap = (k * 37) % 2048 + 1
        data = [[rnd.uniform(-1e3, 1e3) for _ in range(rnd.randrange(1, 100))]
                for _ in range(20)]
        g = core.apply((iter(b) for b in data), cap)
        e = oracle(data, cap)
        for a, b in zip(g, e):
            if a[0] != b[0] or not all(
                    x == y or close(x, y) for x, y in zip(a[1:], b[1:])):
                errs.append("thread %d mismatch" % k)
                return
    except Exception as ex:  # noqa: BLE001
        errs.append("thread %d raised %r" % (k, ex))


ts = [threading.Thread(target=worker, args=(k,)) for k in range(16)]
for t in ts:
    t.start()
for t in ts:
    t.join()
ck(not errs, "并发错误: " + (errs[0] if errs else ""))

# 3) 异常类型严格为 ValueError 且 args[0] 为整数错误码
for kwargs, code in [
    (dict(batches=[], cap=0), 40001),
    (dict(batches=[], cap=-1), 40001),
    (dict(batches=[], cap=4097), 40002),
    (dict(batches=[[float("nan")]], cap=4), 40003),
    (dict(batches=[[float("inf")]], cap=4), 40004),
    (dict(batches=[[float("-inf")]], cap=4), 40004),
]:
    try:
        core.apply(**kwargs)
        ck(False, "未拒绝 %s" % kwargs)
    except ValueError as e:
        ck(type(e) is ValueError and e.args == (code,),
           "异常/错误码错误: %r" % (e.args,))
    except Exception as e:  # noqa: BLE001
        ck(False, "抛了非 ValueError: %r" % type(e).__name__)

# 4) cap 边界：1 与 4096 均可正常工作
ck(core.apply([[5.0]], 1) == [(1, 5.0, 0.0, 0.0)], "cap=1")
big = [[rnd.uniform(-1, 1) for _ in range(4096)]]
r = core.apply(big, 4096)[0]
e = oracle(big, 4096)[0]
ck(r[0] == 4096 and all(close(a, b) for a, b in zip(r[1:], e[1:])), "cap=4096")

# 5) 空窗口 / 单样本 / 常数窗口的零上下界语义
ck(core.apply([[]], 8) == [(0, 0.0, 0.0, 0.0)], "空批")
ck(core.apply([[3.0, 3.0, 3.0]], 8)[0][2:] == (0.0, 0.0), "常数窗口上下界应为 0")

# 6) 输入为非 float（int/str 混合）：int 可转，非法类型应抛原生异常而非崩溃
ck(core.apply([[1, 2, 3]], 4)[0][1] == 2.0, "int 样本应被接受为 float")
try:
    core.apply([["x"]], 4)
    ck(False, "字符串样本未报错")
except (ValueError, TypeError):
    pass

print("HARDEN", "OK" if not fails else "FAIL %d" % len(fails))
raise SystemExit(1 if fails else 0)
