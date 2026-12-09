
"""公开检查：只验性质、错误码、资源与吞吐（精确期望留给验收侧的隐藏构造）。"""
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


def oracle(batches, cap):
    ring = []
    out = []
    for b in batches:
        for v in b:
            ring.append(float(v))
            if len(ring) > cap:
                del ring[0]
        m = len(ring)
        if m == 0:
            out.append((0, 0.0, 0.0, 0.0))
            continue
        mu = math.fsum(ring) / m
        if m < 2:
            out.append((m, mu, 0.0, 0.0))
            continue
        devs = [v - mu for v in ring]
        scale = max(-min(devs), max(devs))
        if scale == 0.0:
            out.append((m, mu, 0.0, 0.0))
            continue
        ss = math.fsum((d / scale) ** 2 for d in devs)
        sigma = scale * math.sqrt(ss / m)
        out.append((m, mu, min(devs) / sigma, max(devs) / sigma))
    return out


def close(a, b):
    return abs(a - b) <= REL * max(abs(a), abs(b), 1e-320)


def verify(got, exp, tag):
    try:
        got = list(got)
    except TypeError:
        fail("%s 返回值不可迭代" % tag)
    if len(got) != len(exp):
        fail("%s 批次数 %d != %d" % (tag, len(got), len(exp)))
    for k, (a, b) in enumerate(zip(got, exp)):
        try:
            fill, mu, lo, hi = a
        except (TypeError, ValueError):
            fail("%s 第 %d 批不是四项序列" % (tag, k))
        if int(fill) != b[0]:
            fail("%s 第 %d 批窗口样本数 %r != %d" % (tag, k, fill, b[0]))
        for gotv, expv, name in ((mu, b[1], "均值"), (lo, b[2], "下界"), (hi, b[3], "上界")):
            if not close(float(gotv), expv):
                fail("%s 第 %d 批%s %r != %r" % (tag, k, name, gotv, expv))


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    # 一、五类输入：定长批次 / 变长批次 / 超长批次 / 中间空批次 / 空输入
    for case in ("fixed", "ragged", "over", "hollow"):
        bs, total = cases.batches(case, 64, 7)
        verify(core.apply(bs, 64), oracle(cases.ref_batches(case, 64, 7), 64), case)
    if list(core.apply([], 16)) != []:
        fail("空输入应返回空列表")

    # 二、病态数值：1e±300 尺度、标准差小到 1e-300、窗口内近似常数
    for case, cap in (("scale", 16), ("tiny", 8), ("nearconst", 32)):
        bs, total = cases.batches(case, cap, 9)
        verify(core.apply(bs, cap), oracle(cases.ref_batches(case, cap, 9), cap), case)

    # 三、覆盖语义：超长批次只留最后 cap 条
    bs, _t = cases.batches("over", 32, 13)
    got = core.apply(bs, 32)
    if got[0][0] != 32:
        fail("超长批次后窗口样本数 %d != 32" % got[0][0])
    verify(got, oracle(cases.ref_batches("over", 32, 13), 32), "over32")

    # 四、恶意构造：错误码确定
    for code, bad_bs, cap in (
        (40001, [], 0),
        (40001, [[1.0]], -3),
        (40002, [], 4097),
        (40003, [[1.0, float("nan")]], 8),
        (40004, [[1.0, float("inf")]], 8),
        (40004, [[float("-inf")]], 8),
    ):
        try:
            core.apply(bad_bs, cap)
            fail("恶意构造 %d 未报错" % code)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("恶意构造错误码 %r 期望 %d" % (e.args[:1], code))
        except Exception as e:  # noqa: BLE001
            fail("恶意构造抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))

    # 五、资源：暂存不超过 32 KB，缓冲跨调用复用
    cap = 3000
    bs, _t = cases.batches("fixed", cap, 5)
    core.reset_stats()
    core.apply(bs, cap)
    st = core.stats()
    if st.get("alloc", 0) > 1:
        fail("环形缓冲被分配了 %d 次（跨调用不复用）" % st["alloc"])
    warm = cases.ref_batches("fixed", cap, 5)
    _r, pk = peak_of(lambda: core.apply((iter(b) for b in warm), cap))
    if pk > STAGING_MAX:
        fail("单次调用峰值分配 %d 字节超过 %d" % (pk, STAGING_MAX))
    _r, pk2 = peak_of(lambda: core.apply((iter(b) for b in warm), cap))
    if pk2 > 8192:
        fail("复用后单次调用峰值分配 %d 字节超过 8192" % pk2)

    # 六、吞吐
    ref = cases.ref_batches("bulk", 256)
    best = 0.0
    for _ in range(2):
        t0 = time.perf_counter()
        core.apply((iter(b) for b in ref), 256)
        dt = time.perf_counter() - t0
        if dt <= 0.0:
            dt = 1e-9
        rate = 614400 / dt
        if rate > best:
            best = rate
    if best < MIN_RATE:
        fail("吞吐 %.0f 样本/秒 低于 %.0f" % (best, MIN_RATE))

    # 七、并发：8 线程结果与单线程逐批一致
    docs = []
    for case, cap in (("ragged", 64), ("scale", 16), ("fixed", 32), ("tiny", 8)):
        docs.append((cases.ref_batches(case, cap, 41), cap, oracle(cases.ref_batches(case, cap, 41), cap)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                data, cap, exp = docs[(k + r) % len(docs)]
                verify(core.apply((iter(b) for b in data), cap), exp, "并发%d" % k)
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
    for data, cap, exp in docs:
        verify(core.apply((iter(b) for b in data), cap), exp, "并发后复算")

    # 八、工具链
    import bench
    bench.main()
    print("OK ringbuf")
    sys.exit(0)


if __name__ == "__main__":
    main()
