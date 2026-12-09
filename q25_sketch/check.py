
"""公开检查：只验性质、错误码、资源与吞吐（精确期望留给验收侧的隐藏构造）。"""
import math
import sys
import threading
import time
import tracemalloc

import cases
import core

KEYS = 1024
REL = 1e-12
STAGING_MAX = 32768
MIN_RATE = 2000000.0


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def oracle(items):
    first = {}
    for key, val, p in items:
        if key not in first:
            first[key] = (float(val), float(p))
    if not first:
        return {"n": 0, "ht_mean": 0.0, "median_key": -1, "top_key": -1}
    ks = sorted(first)
    total = math.fsum(first[k][0] / first[k][1] for k in ks)
    wsum = math.fsum(1.0 / first[k][1] for k in ks)
    half = 0.5 * wsum
    cum = 0.0
    med = ks[-1]
    for k in ks:
        cum += 1.0 / first[k][1]
        if cum >= half:
            med = k
            break
    top = ks[0]
    tw = -1.0
    for k in ks:
        w = 1.0 / first[k][1]
        if w > tw:
            tw = w
            top = k
    return {"n": len(ks), "ht_mean": total / wsum, "median_key": med, "top_key": top}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("n", "median_key", "top_key"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    if abs(got.get("ht_mean", 0.0) - exp["ht_mean"]) > REL * max(1.0, abs(exp["ht_mean"])):
        fail("%s ht_mean=%r 期望 %r" % (tag, got.get("ht_mean"), exp["ht_mean"]))


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    # 一、五类输入：等概率 / 概率悬殊 / 单条 / 同键重复 / 空输入
    for case in ("uniform", "skew", "single", "dup"):
        it, keys = cases.items(case, 7)
        verify(core.summarize(iter(it)), oracle(it), case)
    empty = core.summarize(iter([]))
    verify(empty, {"n": 0, "ht_mean": 0.0, "median_key": -1, "top_key": -1}, "empty")

    # 二、病态数值：1e±300 尺度、1e16 与 -1e16 近抵消
    for case in ("scale", "cancel"):
        it, keys = cases.items(case, 9)
        verify(core.summarize(iter(it)), oracle(it), case)

    # 三、同键重复只按首次计入
    it = [(3, 1.0, 1.0), (3, 1e9, 1.0), (4, 2.0, 0.5)]
    verify(core.summarize(iter(it)), oracle(it), "dup-first")

    # 四、恶意构造：错误码确定
    for code, bad in (
        (40001, [(0, 1.0, 0.0)]),
        (40001, [(0, 1.0, -0.5)]),
        (40001, [(0, 1.0, 1.5)]),
        (40002, [(0, 1.0, float("nan"))]),
        (40003, [(0, float("nan"), 1.0)]),
        (40003, [(0, float("inf"), 1.0)]),
        (40004, [(1024, 1.0, 1.0)]),
        (40004, [(-1, 1.0, 1.0)]),
    ):
        try:
            core.summarize(iter(bad))
            fail("恶意上报 %d 未报错" % code)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("恶意上报错误码 %r 期望 %d" % (e.args[:1], code))
        except Exception as e:  # noqa: BLE001
            fail("恶意上报抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))

    # 五、资源：暂存不超过 32 KB，缓冲跨调用复用
    it, _k = cases.items("bulk", 5, 200000)
    core.reset_stats()
    core.summarize(iter(it))
    st = core.stats()
    if st.get("alloc", 0) > 1:
        fail("统计缓冲被分配了 %d 次（跨调用不复用）" % st["alloc"])
    _r, pk = peak_of(lambda: core.summarize(iter(it)))
    if pk > STAGING_MAX:
        fail("单次调用峰值分配 %d 字节超过 %d" % (pk, STAGING_MAX))
    _r, pk2 = peak_of(lambda: core.summarize(iter(it)))
    if pk2 > 8192:
        fail("复用后单次调用峰值分配 %d 字节超过 8192" % pk2)

    # 六、吞吐
    best = 0.0
    for _ in range(2):
        t0 = time.perf_counter()
        core.summarize(iter(it))
        dt = time.perf_counter() - t0
        if dt <= 0.0:
            dt = 1e-9
        rate = len(it) / dt
        if rate > best:
            best = rate
    if best < MIN_RATE:
        fail("吞吐 %.0f 条/秒 低于 %.0f" % (best, MIN_RATE))

    # 七、并发：8 线程结果与单线程逐项一致
    docs = []
    for case in ("uniform", "skew", "dup", "cancel"):
        it2, _k = cases.items(case, 41)
        docs.append((it2, oracle(it2)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                it2, exp = docs[(k + r) % len(docs)]
                verify(core.summarize(iter(it2)), exp, "并发%d" % k)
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
    for it2, exp in docs:
        verify(core.summarize(iter(it2)), exp, "并发后复算")

    # 八、工具链
    import bench
    bench.main()
    print("OK sketch")
    sys.exit(0)


if __name__ == "__main__":
    main()
