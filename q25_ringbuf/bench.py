
import time

import cases
import core


def main():
    for case in ("fixed", "ragged", "over"):
        bs, total = cases.batches(case, 64, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.apply(bs, 64)
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s batches=%d samples=%d alloc=%d ms=%.3f last=%s"
              % (case, len(got), total, st["alloc"], dt,
                 "%.9g" % got[-1][1] if got else "-"))
    bs = cases.ref_batches("bulk", 256)
    best = 0.0
    for _ in range(2):
        t0 = time.perf_counter()
        core.apply((iter(b) for b in bs), 256)
        dt = time.perf_counter() - t0
        rate = 614400 / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk samples=614400 samples_per_s=%.0f" % best)
    print("done")


if __name__ == "__main__":
    main()
