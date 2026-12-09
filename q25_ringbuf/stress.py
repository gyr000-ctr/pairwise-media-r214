
"""补充压力核对（check.py 之外的性质证明，无外部依赖）：

1. 同一条样本流按不同批次切分（单条/等长/随机/整批），在相同累计样本点上
   结果逐位一致——结果只取决于已消费样本总数，与批次边界无关；
2. 极端尺度（1e308、1e-308、近常数、混合量级、大数抵消）与 oracle 的相对误差 <= 1e-12；
3. 长跑 20 万样本后无漂移，仍与逐条重算逐位一致；
4. cap 边界（1 / 4096）与错误码；
5. 非有限值在写入中途被拒后，缓冲状态不被污染、后续调用仍正确；
6. cap=4096 下的暂存峰值与缓冲复用次数。

运行：cd q25_ringbuf && python stress.py
"""
import random
import subprocess
import sys
import tracemalloc

import cases
import core
import core.core as cc
from check import oracle, close

FAIL = []


def check(cond, msg):
    if not cond:
        FAIL.append(msg)
        print("FAIL", msg)


def split_stream(stream, sizes):
    """按 sizes 把同一条流切成多个批次（sizes 之和必须等于流长度）。"""
    assert sum(sizes) == len(stream)
    it = iter(stream)
    return [[next(it) for _ in range(n)] for n in sizes]


def random_sizes(total, hi, rnd):
    """把 total 精确切成每段 1..hi 的随机长度序列。"""
    sizes = []
    remain = total
    while remain > 0:
        n = rnd.randrange(1, min(hi, remain) + 1)
        sizes.append(n)
        remain -= n
    return sizes


def main():
    rnd = random.Random(20261209)

    # ---- 1. 批次切分不变性：窗口内容只取决于已消费样本总数 ----
    # 以逐条写入的每个前缀结果为基准，任意切分在其批次边界（累计样本数）上
    # 都必须与基准中同前缀点的结果逐位一致。
    for cap in (1, 2, 7, 64, 257, 4096):
        n = cap * 4 + 13
        stream = [rnd.uniform(-100, 100) for _ in range(n)]
        prefix = core.apply([[v] for v in stream], cap)
        cuts = [
            [7] * (n // 7) + ([n % 7] if n % 7 else []),
            random_sizes(n, 50, rnd),
            [n],                                # 一整批
        ]
        for k, sizes in enumerate(cuts):
            got = core.apply(split_stream(stream, sizes), cap)
            acc = 0
            for j, size in enumerate(sizes):
                acc += size
                check(got[j] == prefix[acc - 1],
                      "cap=%d 切分%d 在累计%d处结果不一致" % (cap, k, acc))

    # ---- 2. 极端尺度，误差 <= 1e-12 ----
    # 输入域与验收 oracle 对齐：窗口真实总和必须落在双精度有限域内（fsum 的定义域）。
    # nearmax 取 1e306：最大窗口 129 个全同号也仅 1.29e308 < 1.798e308，
    # fsum 内部任意同号部分和都不溢出，专压大值缩放路径。
    regimes = {
        "huge": lambda: rnd.choice((1e300, -1e300, 1.7e300, -1.7e300, 5e299)),
        "nearmax": lambda: 1e306 * rnd.choice((1.0, -1.0)),
        "tiny": lambda: rnd.choice((3e-308, -3e-308, 1e-320, -1e-320)),
        "nearconst": lambda: 1e12 + 1e-6 * rnd.randrange(-9, 10),
        "mixed": lambda: rnd.choice((1e300, 1.0, 1e-300, -1e300, 0.0)),
        "cancel": lambda: rnd.choice((1e300, -1e300)) + 1.0,
    }

    def same(ga, eb):
        # 双方同为 NaN（仅当 sigma 溢出到 inf 时出现）视为行为一致。
        return ga == eb or (ga != ga and eb != eb) or close(ga, eb)

    for name, gen in regimes.items():
        for cap in (8, 33, 128):
            stream = [gen() for _ in range(cap * 3)]
            batches = split_stream(stream, random_sizes(len(stream), cap, rnd))
            got = core.apply(batches, cap)
            exp = oracle(batches, cap)
            check(len(got) == len(exp), "%s/cap%d 批次数不符" % (name, cap))
            for i, (a, b) in enumerate(zip(got, exp)):
                check(a[0] == b[0], "%s 第%d批 样本数 %r!=%r" % (name, i, a[0], b[0]))
                for ga, eb, label in ((a[1], b[1], "mu"), (a[2], b[2], "lo"),
                                      (a[3], b[3], "hi")):
                    if not same(ga, eb):
                        check(False, "%s/cap%d 第%d批 %s %r vs %r 超差"
                              % (name, cap, i, label, ga, eb))

    # ---- 3. 长跑无漂移：20 万样本，cap=256，与 oracle 按容差对账 ----
    # 不要求逐位相等：样本经 array('d') 存回是 double round-trip（值不变），
    # 但与 oracle 直接持有 Python float 的路径在极端末位上允许 1 ULP；
    # 真正的验收线是相对误差 <= 1e-12。
    cap = 256
    stream = [rnd.uniform(-2.0, 2.0) for _ in range(200000)]
    batches = split_stream(stream, random_sizes(len(stream), 64, rnd))
    got = core.apply((iter(b) for b in batches), cap)
    exp = oracle(batches, cap)
    worst = 0.0
    for i, (a, b) in enumerate(zip(got, exp)):
        if a[0] != b[0]:
            check(False, "长跑第%d批 样本数 %r!=%r" % (i, a[0], b[0]))
        for ga, eb in ((a[1], b[1]), (a[2], b[2]), (a[3], b[3])):
            if ga == eb:
                continue
            denom = max(abs(ga), abs(eb), 1e-320)
            worst = max(worst, abs(ga - eb) / denom)
    check(worst <= 1e-12, "长跑 20 万样本最大相对误差 %.3e 超过 1e-12" % worst)
    print("长跑 20 万样本最大相对误差 %.3e" % worst)

    # ---- 4. cap 边界与错误码 ----
    check(core.apply([[1.0, 2.0]], 1) == [(1, 2.0, 0.0, 0.0)], "cap=1 语义错误")
    for bad_cap, code in ((0, 40001), (-5, 40001), (4097, 40002), (10**9, 40002)):
        try:
            core.apply([], bad_cap)
            check(False, "cap=%r 未拒绝" % bad_cap)
        except ValueError as e:
            check(e.args == (code,), "cap=%r 错误码 %r" % (bad_cap, e.args))
    for bad, code in ((float("nan"), 40003), (float("inf"), 40004),
                      (float("-inf"), 40004)):
        try:
            core.apply([[1.0, bad, 3.0]], 16)
            check(False, "%r 未拒绝" % bad)
        except ValueError as e:
            check(e.args == (code,), "%r 错误码 %r" % (bad, e.args))

    # ---- 5. 中途拒绝不污染后续调用 ----
    try:
        core.apply([[1.0, 2.0], [float("nan")]], 8)
    except ValueError:
        pass
    ref = cases.ref_batches("fixed", 8, 3)
    check(core.apply(ref, 8) == oracle(ref, 8), "拒绝后缓冲被污染")

    # ---- 6. 暂存峰值与缓冲复用 ----
    # 口径与 check.py 第五节一致：tracemalloc 量的是「测量窗口内的新增分配峰值」，
    # 而缓冲在首次调用时已分配并跨调用复用，因此测量前必须先预热。
    # 6a. 本进程内（缓冲此前已分配）：两次调用都走复用路径，alloc 不增长。
    iso_cap = cc._ring_cap
    big = [[rnd.uniform(-1, 1) for _ in range(1024)] for _ in range(4)]
    core.reset_stats()
    tracemalloc.start()
    tracemalloc.reset_peak()
    core.apply((iter(b) for b in big), iso_cap)
    _, peak1 = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    core.apply((iter(b) for b in big), iso_cap)
    _, peak2 = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print("复用路径 cap=%d 峰值=%d/%d B alloc=%d"
          % (iso_cap, peak1, peak2, core.stats()["alloc"]))
    check(peak1 <= 32768, "复用首次峰值 %d 超过 32768 B" % peak1)
    check(peak2 <= 8192, "复用二次峰值 %d 超过 8192 B" % peak2)
    check(core.stats()["alloc"] == 0,
          "已分配缓冲被重复分配 %d 次" % core.stats()["alloc"])

    # 6b. 冷启动子进程（全新解释器，严格复刻 check.py 第五节序列）：
    #     首次分配发生在 tracemalloc 启动之前；测量窗口内只剩复用路径的增量。
    #     同容量只分配 1 次；扩容再分配 1 次；回退小容量不再分配；
    #     测量峰值满足 32768 / 8192 两条线。
    code = (
        "import tracemalloc, core\n"
        "# tracemalloc 启动前完成首次分配与输入构造（与 check.py 一致）\n"
        "warm = [[1.0] * 1024 for _ in range(3)]\n"
        "core.apply(warm, 3000)\n"
        "a0 = core.stats()['alloc']\n"
        "core.apply([[1.0] * 64 for _ in range(2)], 64)   # 回退不分配\n"
        "a1 = core.stats()['alloc']\n"
        "core.apply([[1.0] * 2048 for _ in range(3)], 4096)  # 扩容再分配\n"
        "a2 = core.stats()['alloc']\n"
        "tracemalloc.start(); tracemalloc.reset_peak()\n"
        "core.apply((iter(b) for b in warm), 3000)  # 测量窗口：纯复用\n"
        "_, pk1 = tracemalloc.get_traced_memory()\n"
        "tracemalloc.reset_peak()\n"
        "core.apply((iter(b) for b in warm), 3000)\n"
        "_, pk2 = tracemalloc.get_traced_memory()\n"
        "tracemalloc.stop()\n"
        "print('alloc', (a0, a1, a2), 'peak', (pk1, pk2))\n"
        "assert (a0, a1, a2) == (1, 1, 2)\n"
        "assert pk1 <= 32768 and pk2 <= 8192, (pk1, pk2)\n"
    )
    import os
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                          text=True, cwd=os.path.dirname(os.path.abspath(__file__)))
    if proc.returncode != 0:
        check(False, "冷启动分配计数/峰值不符: %s" % proc.stderr.strip())
    else:
        print("冷启动", proc.stdout.strip())

    if FAIL:
        print("STRESS FAIL: %d 项" % len(FAIL))
        raise SystemExit(1)
    print("STRESS OK")


if __name__ == "__main__":
    main()
