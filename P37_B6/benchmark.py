"""Fixed synthetic sizes. Times and tracemalloc peaks are environment-specific."""
import csv
import gc
import sys
import tracemalloc
from fractions import Fraction as Q
from time import perf_counter_ns

from component import masks, solve, unique


def sample(n, distinct):
    rows = []
    size = n if distinct else 8
    for i in range(n):
        c = Q(i % size + 1, size + 1)
        height = 3 + c/4
        slope = 4 + c/4
        rows.append((i, ((height-slope*c, slope), (height+slope*c, -slope))))
    return rows


def measure(n, distinct):
    rows = sample(n, distinct)
    different = len(unique([line for _, terms in rows for line in masks(terms)]))
    assert different == 3*(n if distinct else 8)
    gc.collect()
    start = perf_counter_ns()
    ans = solve(rows, complete=True)
    elapsed = perf_counter_ns()-start
    gc.collect()
    tracemalloc.start()
    try:
        again = solve(rows, complete=True)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert ans == again and ans.stats["K"] == 2*n
    assert ans.stats["leaves"] == (n if distinct else 8) + 1
    assert ans.winner[1] is False and ans.witness is not None
    return dict(family="distinct" if distinct else "repeat8", different=different,
                **ans.stats, index=ans.winner[0], left=ans.left, closed=int(ans.closed),
                elapsed_ns=elapsed, peak_bytes=peak)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    writer = None
    for distinct in (False, True):
        for size in (64, 256, 1024, 4096):
            row = measure(size, distinct)
            if writer is None:
                writer = csv.DictWriter(sys.stdout, fieldnames=row, lineterminator="\n")
                writer.writeheader()
            writer.writerow(row)
            sys.stdout.flush()
