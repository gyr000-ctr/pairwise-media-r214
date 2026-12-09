
import time

import cases
import core


def main():
    for case in ("uniform", "skew", "dup"):
        it, keys = cases.items(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.summarize(iter(it))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s items=%d keys=%d alloc=%d ms=%.3f mean=%.9g med=%d top=%d"
              % (case, len(it), keys, st["alloc"], dt, got["ht_mean"],
                 got["median_key"], got["top_key"]))
    it, _k = cases.items("bulk", 12, 200000)
    best = 0.0
    for _ in range(2):
        t0 = time.perf_counter()
        core.summarize(iter(it))
        dt = time.perf_counter() - t0
        rate = len(it) / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk items=%d items_per_s=%.0f" % (len(it), best))
    print("done")


if __name__ == "__main__":
    main()
