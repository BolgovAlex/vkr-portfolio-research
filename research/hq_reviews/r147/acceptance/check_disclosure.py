"""Опора общей публикации по вложениям, расходам и доступной выручке"""

from itertools import combinations
import json
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r147 import feed
from r147.results.sol_3.api import funding


def columns(s):
    clip, ray = s["clip"], s["ray"]
    extra = clip["stock"] - ray["stock"]
    paid = feed.pair(s, 100)
    moved = feed.point(s, clip["q"], 100)
    common = [
        ray["stock"],
        extra,
        clip["cost"] - ray["cost"],
        paid["clip"]["stock"] - paid["ray"]["stock"],
        moved["cost"] - clip["cost"],
    ]
    if s["book"] != "B":
        common.append(paid["clip"]["cost"] - paid["ray"]["cost"])
    gaps = []
    for pct in (0, 50):
        r = funding(s, pct)
        gaps.append(r["clip_stock"] - r["ray_stock"] - extra)
    return common, gaps


def check(rows):
    by_book = []
    for book in feed.BOOKS:
        active = [
            columns({k: v for k, v in row.items() if k != "r"})
            for row in rows
            if row["book"] == book and row["ready"]
        ]
        feed.require(len(active) == 205, "Календарь")
        vals, delta = zip(*active, strict=True)
        by_book.append((np.asarray(vals, dtype=float), np.asarray(delta, dtype=float)))
    cash = sum(d for _, d in by_book)
    m = np.column_stack([np.ones(205), *(x for x, _ in by_book), cash])
    support = min(
        np.count_nonzero(np.abs(m[:, i] - m[:, j]) > 1e-10)
        for i, j in combinations(range(m.shape[1]), 2)
    )
    feed.require(support >= 5, "Разности")
    norm = m / np.linalg.norm(m, axis=0)
    parts = [np.arange(i, 205, 8) for i in range(8)]
    count = 0
    for blocks in combinations(parts, 4):
        s = np.linalg.svd(norm[np.concatenate(blocks)], compute_uv=False)
        feed.require(s[-1] > 1e-9, "Совместная опора")
        count += 1
    return dict(months=len(m), columns=m.shape[1], full_rank_subsets=count)


if __name__ == "__main__":
    print(
        json.dumps(check(tuple(feed.walk(Path(sys.argv[1])))), indent=2, sort_keys=True)
    )
