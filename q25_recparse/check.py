
"""公开检查：只验性质、错误码、资源与吞吐（精确期望留给验收侧的隐藏构造）。"""
import math
import struct
import sys
import threading
import time
import tracemalloc
import zlib

import cases
import core

HDR = 12
CAP = 65536
REL = 1e-12
STAGING_MAX = 32768
MIN_RATE = 350000.0
_FIXED = struct.Struct("<BBHII")


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def frame(rtype, rid, val, ext_len=0, crc_delta=0):
    payload = struct.pack("<Id", rid & 0xFFFFFFFF, float(val)) + b"\x5a" * ext_len
    crc = (zlib.crc32(payload) + crc_delta) & 0xFFFFFFFF
    return _FIXED.pack(rtype, 1 if ext_len else 0, 0, len(payload), crc) + payload


def expect(fields):
    xor = 0
    for _t, rid, _val, _ext in fields:
        xor ^= rid & 0xFFFFFFFF
    return {"n": len(fields),
            "fixed": sum(1 for f in fields if f[0] == 1),
            "variable": sum(1 for f in fields if f[0] == 2),
            "value_sum": math.fsum(f[2] for f in fields),
            "id_xor": xor,
            "ext": sum(f[3] for f in fields)}


def same(got, exp):
    if not isinstance(got, dict):
        return "结果不是字典"
    for k in ("n", "fixed", "variable", "id_xor", "ext"):
        if got.get(k) != exp[k]:
            return "%s=%r 期望 %r" % (k, got.get(k), exp[k])
    if abs(got.get("value_sum", 0.0) - exp["value_sum"]) > REL * max(1.0, abs(exp["value_sum"])):
        return "value_sum=%r 期望 %r" % (got.get("value_sum"), exp["value_sum"])
    return ""


def run(parts):
    pulled = {"n": 0}

    def feed():
        for p in parts:
            pulled["n"] += 1
            yield p

    got = core.parse(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费 %d > %d" % (pulled["n"], len(parts)))
    return got


def check_stream(case, seed, modes):
    raw, fields = cases.stream(case, seed)
    exp = expect(fields)
    for mode in modes:
        if mode == "random":
            groups = [cases.split(raw, "random", seed=s, k=k) for s, k in ((1, 2), (2, 5), (3, 23))]
        else:
            groups = [cases.split(raw, mode)]
        for parts in groups:
            msg = same(run(parts), exp)
            if msg:
                fail("%s/%s %s" % (case, mode, msg))


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    # 一、五类输入：定长 / 变长 / 超长 / 可选字段缺省 / 空输入，各自三种切分
    check_stream("fixed", 7, ("whole", "byte", "random"))
    check_stream("variable", 11, ("whole", "byte", "random"))
    check_stream("sparseopt", 13, ("whole", "byte", "random"))
    check_stream("mixed", 15, ("whole", "byte", "random"))
    check_stream("long", 17, ("whole", "random"))
    if run([b""]) != {"n": 0, "fixed": 0, "variable": 0, "value_sum": 0.0,
                      "id_xor": 0, "ext": 0}:
        fail("空输入的汇总不对")
    if run([]) != run([b""]):
        fail("零片段与空片段结果不一致")

    # 二、病态数值：极端尺度与近抵消，误差不超过 1e-12
    for case in ("scale", "cancel", "mixed"):
        raw, fields = cases.stream(case, 3)
        msg = same(run([raw]), expect(fields))
        if msg:
            fail("%s %s" % (case, msg))

    # 三、任意切分等价：短流枚举全部两个切点
    raw, fields = cases.stream("tiny", 19)
    exp = expect(fields)
    n = len(raw)
    for i in range(n + 1):
        for j in range(i, n + 1):
            msg = same(run([raw[:i], raw[i:j], raw[j:]]), exp)
            if msg:
                fail("切点 (%d,%d) %s" % (i, j, msg))

    # 四、恶意构造：不崩溃、不越界、错误码确定
    good = frame(1, 1, 1.0)
    bad = [
        (40001, _FIXED.pack(1, 0, 0, 20, 0) + b"\x00" * 20),
        (40001, _FIXED.pack(9, 0, 0, 12, 0) + b"\x00" * 12),
        (40002, _FIXED.pack(2, 0, 0, 8, 0) + b"\x00" * 8),
        (40003, _FIXED.pack(2, 0, 0, 70000, 0)),
        (40004, frame(2, 5, 2.0, 4, crc_delta=1)),
    ]
    for code, chunk in bad:
        try:
            core.parse([good, chunk])
            fail("恶意构造 %d 未报错" % code)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("恶意构造错误码 %r 期望 %d" % (e.args[:1], code))
        except Exception as e:  # noqa: BLE001
            fail("恶意构造抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))

    # 五、尾部残包：声明 65536 却只给了几十字节，必须丢弃而不是越界
    trunc = frame(1, 1, 1.0) + _FIXED.pack(2, 0, 0, CAP, 0) + b"\x11" * 30
    got = core.parse([trunc])
    if got["n"] != 1:
        fail("尾部残包应被丢弃，实际 n=%d" % got["n"])

    # 六、资源：暂存与新增分配
    raw_long, _f = cases.stream("long", 5)
    core.reset_stats()
    core.parse([raw_long])
    st = core.stats()
    if st.get("staging", 0) > STAGING_MAX:
        fail("自报暂存 %d 超过 %d" % (st["staging"], STAGING_MAX))
    _r, pk = peak_of(lambda: core.parse([raw_long]))
    if pk > STAGING_MAX:
        fail("超长记录下单次调用峰值分配 %d 字节超过 %d" % (pk, STAGING_MAX))
    small = [frame(1, i, 1.0) for i in range(1000)]
    big = [frame(1, i, 1.0) for i in range(100000)]
    _r, pk_small = peak_of(lambda: core.parse(small))
    _r, pk_big = peak_of(lambda: core.parse(big))
    if pk_big > STAGING_MAX or pk_big - pk_small > 8192:
        fail("分配随记录数增长：小 %d 字节，大 %d 字节" % (pk_small, pk_big))

    # 七、吞吐
    flat = [frame(1, i, 0.5) for i in range(150000)]
    blob = [b"".join(flat)]
    best = 0.0
    for _ in range(2):
        t0 = time.perf_counter()
        core.parse(blob)
        dt = time.perf_counter() - t0
        if dt <= 0.0:
            dt = 1e-9
        rate = 150000 / dt
        if rate > best:
            best = rate
    if best < MIN_RATE:
        fail("吞吐 %.0f 条/秒 低于 %.0f" % (best, MIN_RATE))

    # 八、并发：8 线程结果与单线程逐项一致
    docs = []
    for case, seed in (("fixed", 21), ("variable", 22), ("mixed", 23), ("scale", 24)):
        raw, fields = cases.stream(case, seed)
        docs.append((raw, expect(fields)))
    single = [same(core.parse([raw]), exp) for raw, exp in docs]
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = docs[(k + r) % len(docs)]
                msg = same(core.parse([raw]), exp)
                if msg:
                    errors.append("线程 %d %s" % (k, msg))
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        fail("并发不一致: " + errors[0])
    for (raw, exp), msg in zip(docs, single):
        if msg or same(core.parse([raw]), exp):
            fail("并发后单线程复算不一致")

    # 九、工具链
    import bench
    bench.main()
    print("OK recparse")
    sys.exit(0)


if __name__ == "__main__":
    main()
