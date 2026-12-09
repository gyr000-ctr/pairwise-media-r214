
import time

import cases
import core


def main():
    for case in ("mixed", "variable", "long"):
        raw, fields = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.parse(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s bytes=%d recs=%d staging=%d ms=%.3f sum=%.9f"
              % (case, len(raw), st["records"], st["staging"], dt, got["value_sum"]))
    n = 120000
    blob = []
    vals = []
    for i in range(n):
        v = (i % 97) * 0.01 - 0.5
        vals.append(v)
        blob.append(cases.frame(1, i + 1, v))
    data = b"".join(blob)
    del blob
    core.reset_stats()
    t0 = time.perf_counter()
    core.parse([data])
    dt = time.perf_counter() - t0
    print("bulk bytes=%d recs=%d ms=%.3f rec_per_s=%.0f"
          % (len(data), n, dt * 1e3, n / dt))
    print("done")


if __name__ == "__main__":
    main()
