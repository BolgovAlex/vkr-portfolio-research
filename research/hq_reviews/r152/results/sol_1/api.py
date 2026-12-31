"""Два порядка замены компонент прогноза L"""

from math import fsum, isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r152 import feed


def has_stock(row, basket):
    return row["ready"] and any(weight != 0 for weight in row["w"][basket])


def components(stats):
    v = stats["v"]
    mean = feed.loss(stats["mu"])
    return mean, v - mean


def split_month(h, b, observed_loss):
    if not all(isfinite(f["v"]) and f["v"] > 0 for f in (h, b)):
        return None
    mh, jh = components(h)
    mb, jb = components(b)
    mean_first, spread_first = mb + jh, mh + jb
    if not all(isfinite(v) and v > 0 for v in (mean_first, spread_first)):
        return None
    s0, s1, sm, sj = (feed.score(v, observed_loss) for v in (h["v"], b["v"], mean_first, spread_first))
    if not all(isfinite(s) for s in (s0, s1, sm, sj)):
        return None
    return (fsum((sm - s0, s1 - sj)) / 2, fsum((sj - s0, s1 - sm)) / 2)


def split(rows):
    parts = []
    for row in rows:
        if not has_stock(row, "E"):
            continue
        h, b = (row["stats"]["E"][law] for law in feed.LAWS)
        contribution = split_month(h, b, feed.loss(row["y"]["E"]))
        if contribution is None:
            return None
        parts.append(contribution)
    if not parts:
        return None
    mean, dispersion = zip(*parts, strict=True)
    return dict(mean_part=fsum(mean) / len(parts), dispersion_part=fsum(dispersion) / len(parts))
