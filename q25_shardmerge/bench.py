
import time

import cases
import core


def main():
    for case in ("equal", "skew", "wide"):
        sh, L = cases.shards(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.merge(sh)
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s shards=%d width=%d calls=%d alloc=%d ms=%.4f first=%.9g"
              % (case, len(sh), L, st["calls"], st["alloc"], dt,
                 list(got)[0] if len(got) else 0.0))
    sh, L = cases.shards("wide", 12)
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.merge(sh)
        dt = time.perf_counter() - t0
        rate = (len(sh) * L) / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk elems=%d elems_per_s=%.0f" % (len(sh) * L, best))
    print("done")


if __name__ == "__main__":
    main()
