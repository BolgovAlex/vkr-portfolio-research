"""Сборка R162 по единственной разрешенной панели"""

import json
from math import expm1, fsum, log
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r162 import feed
from r162.results.astra import checks
from r162.results.astra.api import thresholds
from r162.results.astra.report import section


def _contrast(rows, f, s, dates=()):
    h = feed.logs(rows, "H", f, s, dates)
    m = feed.logs(rows, "M", f, s, dates)
    return tuple(x - y for x, y in zip(h, m, strict=True))


def _references(rows):
    # Сопоставимые горизонты R132 и соседние оценки при том же бюджете
    full = tuple(range(len(rows)))
    yield tuple(log(r["books"]["H"]["G"] / r["books"]["M"]["G"]) for r in rows)
    for f, s in feed.GRID:
        yield _contrast(rows, f, s)
        yield _contrast(rows, f, s, full)
        yield _contrast(rows, f, s / 10, full)
        for side in ("low", "high"):
            indices = feed.calendar(rows, "HM", f, s, feed.K, side)
            yield _contrast(rows, f, s, indices)


def _supported(v):
    return sum(abs(x) > feed.EPS for x in v) >= 5


def _annual(rows):
    base = _contrast(rows, 3, 10)
    dates = feed.calendar(rows, "HM", 3, 10, feed.K, "low")
    low = _contrast(rows, 3, 10, dates)
    # Публикуются только база и минимум основного режима
    for v in (base, low):
        if not _supported(v) or not _supported(x - feed.DELTA for x in v):
            return None
    if not _supported(a - b for a, b in zip(base, low, strict=True)):
        return None
    for ref in _references(rows):
        for v in (base, low):
            if v != ref and not _supported(a - b for a, b in zip(v, ref, strict=True)):
                return None
    return dict(base=expm1(12 * fsum(base) / len(rows)),
                low=expm1(12 * fsum(low) / len(rows)))


def _prior(rows):
    radius = checks.limit(3, 10, feed.K)
    scale = len(rows) * feed.DELTA
    result = {}
    for pair in feed.PAIRS:
        base = feed.gap(rows, pair, 3, 10)
        low, high = base - radius, base + radius
        if low >= scale:
            band = "POSITIVE"
        elif high <= -scale:
            band = "NEGATIVE"
        elif -scale < low and high < scale:
            band = "INSIDE"
        else:
            band = "UNRESOLVED"
        result[pair] = dict(strict=bool(low > feed.TIE or high < -feed.TIE), scale=band)
    return result


def main(root, out, data):
    feed.require(root.resolve() == Path(__file__).resolve().parents[5], "STOP корень")
    out.mkdir(parents=True, exist_ok=False)
    try:
        rows = feed.panel(Path(data))
        feed.require(len({str(r["day"])[:7] for r in rows}) == len(rows) == 270,
                     "STOP календарь")
        result = thresholds(rows)
        checks.verify(rows, result)
        report = dict(result=result, prior=_prior(rows), annual_hm=_annual(rows))
        page = section(report)
    except (ValueError, OSError) as exc:
        status = "UNKNOWN" if "UNKNOWN" in str(exc) else "STOP"
        report = dict(result=None, status=status)
        page = f"### {status}\n\nПолная проверка не подтверждена"
    (out / "summary.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(page.strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
