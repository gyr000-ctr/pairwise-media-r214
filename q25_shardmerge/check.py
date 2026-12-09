
"""公开检查：只验性质、错误码、资源与吞吐（精确期望留给验收侧的隐藏构造）。"""
import array
import math
import sys
import threading
import time
import tracemalloc

import cases
import core

REL = 1e-12
STAGING_MAX = 32768
MIN_RATE = 2000000.0


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def exact(shards):
    if not shards:
        return []
    L = len(shards[0]["acc"])
    wsum = math.fsum(float(sh["w"]) for sh in shards)
    out = []
    for i in range(L):
        out.append(math.fsum(float(sh["acc"][i]) for sh in shards) / wsum)
    return out


def close(a, b):
    if a != a and b != b:
        return True
    return abs(a - b) <= REL * max(abs(a), abs(b), 1e-320)


def verify(got, exp, tag):
    try:
        vals = list(got)
    except TypeError:
        fail("%s 返回值不可迭代" % tag)
    if len(vals) != len(exp):
        fail("%s 长度 %d != %d" % (tag, len(vals), len(exp)))
    for a, b in zip(vals, exp):
        if not close(float(a), float(b)):
            fail("%s 分量 %r != %r" % (tag, a, b))


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    # 一、五类输入：等权 / 权重悬殊 / 单分片 / 1024 分量 / 空输入
    for case in ("equal", "skew", "single", "wide"):
        sh, L = cases.shards(case, 7)
        verify(core.merge(sh), exact(sh), case)

    # 二、病态尺度：1e±300、近抵消、权重小到 1e-300
    for case in ("scale", "cancel", "tinyw"):
        sh, L = cases.shards(case, 9)
        verify(core.merge(sh), exact(sh), case)
        rev = list(reversed(sh))
        verify(core.merge(rev), exact(sh), case + "/逆序")

    # 三、空输入与零长度
    if list(core.merge([])) != []:
        fail("空分片列表应返回空结果")
    if list(core.merge([{"acc": array.array("d"), "w": 1.0}])) != []:
        fail("零分量应返回空结果")

    # 四、恶意构造：错误码确定
    ok = [{"acc": array.array("d", [1.0, 2.0]), "w": 1.0}]
    bad = [
        (40001, [{"acc": array.array("d", [1.0, 2.0]), "w": 0.0}]),
        (40001, [{"acc": array.array("d", [1.0, 2.0]), "w": -1.0}]),
        (40002, [{"acc": array.array("d", [1.0, 2.0]), "w": 1.0},
                 {"acc": array.array("d", [1.0]), "w": 1.0}]),
        (40003, [{"acc": array.array("d", [1.0, float("nan")]), "w": 1.0}]),
        (40003, [{"acc": array.array("d", [float("inf"), 1.0]), "w": 1.0}]),
        (40004, [{"acc": array.array("d", [1.0]), "w": 1.0}] * 65537),
    ]
    for code, bad_shards in bad:
        try:
            core.merge(bad_shards)
            fail("恶意分片 %d 未报错" % code)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("恶意分片错误码 %r 期望 %d" % (e.args[:1], code))
        except Exception as e:  # noqa: BLE001
            fail("恶意分片抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    if len(list(core.merge(ok))) != 2:
        fail("正常分片被拒")

    # 五、资源：暂存不超过 32 KB，缓冲跨调用复用
    sh, L = cases.shards("wide", 5)
    core.reset_stats()
    core.merge(sh)
    st = core.stats()
    if st.get("alloc", 0) > 1:
        fail("工作缓冲被分配了 %d 次（跨调用不复用）" % st["alloc"])
    _r, pk = peak_of(lambda: core.merge(sh))
    if pk > STAGING_MAX:
        fail("单次调用峰值分配 %d 字节超过 %d" % (pk, STAGING_MAX))
    _r, pk2 = peak_of(lambda: core.merge(sh))
    if pk2 > 16384:
        fail("复用后单次调用峰值分配 %d 字节超过 16384" % pk2)

    # 六、吞吐
    best = 0.0
    elems = len(sh) * L
    for _ in range(3):
        t0 = time.perf_counter()
        core.merge(sh)
        dt = time.perf_counter() - t0
        if dt <= 0.0:
            dt = 1e-9
        rate = elems / dt
        if rate > best:
            best = rate
    if best < MIN_RATE:
        fail("吞吐 %.0f 分量/秒 低于 %.0f" % (best, MIN_RATE))

    # 七、并发：8 线程结果与单线程逐分量一致
    docs = []
    for case in ("equal", "skew", "cancel", "scale"):
        sh2, _L = cases.shards(case, 31)
        docs.append((sh2, exact(sh2)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                sh2, exp = docs[(k + r) % len(docs)]
                verify(core.merge(sh2), exp, "并发%d" % k)
        except SystemExit:
            errors.append("线程 %d 断言失败" % k)
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        fail("并发不一致: " + errors[0])
    for sh2, exp in docs:
        verify(core.merge(sh2), exp, "并发后复算")

    # 八、工具链
    import bench
    bench.main()
    print("OK shardmerge")
    sys.exit(0)


if __name__ == "__main__":
    main()
