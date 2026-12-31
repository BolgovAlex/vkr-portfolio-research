"""Счетчики по фиксированной сетке и концентрация условной массы примеров"""

from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import groupby

from r130.results.astra.api import MIN_ROWS


def rounded(value, digits=8):
    if value is None:
        return "UNKNOWN"
    with localcontext() as ctx:
        ctx.prec = 44
        return f"{Decimal(value.numerator) / Decimal(value.denominator):.{digits}f}"


def mass(counts, minimum=MIN_ROWS) -> dict:
    """Равная масса месяцев, равные доли внутри месяца. Только счетчики"""
    if minimum < 1:
        raise ValueError("Нужен положительный порог включения месяцев")
    chosen = [n for n in counts if n >= minimum]
    d, total = len(chosen), sum(chosen)
    if not d:
        return dict(months=0, rows=0, narrow=None, ties=0, inverse_hhi=None,
                    retained=None, month_share=None, uniform_share=None, square_share=None)
    smallest = min(chosen)
    reciprocal = sum((Q(1, n) for n in chosen), Q())
    effective = d**2 / reciprocal
    return dict(months=d, rows=total, narrow=smallest, ties=chosen.count(smallest),
                inverse_hhi=effective, retained=effective / total,
                month_share=Q(1, d), uniform_share=Q(smallest, total),
                square_share=Q(1, smallest) / reciprocal)


def mass_row(day, end, sample, counts, past) -> dict:
    m = mass(counts)
    narrow = next((p["day"] for n, p in zip(counts, past, strict=True)
                   if n == m["narrow"]), "UNKNOWN")
    return dict(signal=day, end=end, sample=sample, good=m["months"], rows=m["rows"],
                narrow_end=narrow, narrow_rows=m["narrow"] or "UNKNOWN", ties=m["ties"],
                ess=m["inverse_hhi"], retained=m["retained"], month_share=m["month_share"],
                uniform_share=m["uniform_share"], square_share=m["square_share"])


def display(row):
    return {k: rounded(v) if v is None or isinstance(v, Q) else v for k, v in row.items()}


def coverage(ends, valid):
    """Серия и полные календарные годы относятся к правым краям"""
    if len(ends) != len(valid) or list(ends) != sorted(set(ends)):
        raise ValueError("Несовместимая шкала")
    runs, years = [], Counter()
    for ok, block in groupby(zip(ends, valid, strict=True), key=lambda x: x[1]):
        dates = [d for d, _ in block]
        if ok:
            years.update(d[:4] for d in dates)
            runs.append((len(dates), dates[0], dates[-1]))
    complete = [y for y, count in years.items() if count == 12]
    length, first, last = max(runs, key=lambda x: x[0], default=(0, "NONE", "NONE"))
    debut = runs[0][1] if runs else "NONE"
    missing = [d for d, ok in zip(ends, valid, strict=True) if not ok]
    return dict(dates=len(ends), passed=sum(valid), first_ok=debut,
                first_gap=next(iter(missing), "NONE"),
                gap_after_ok=next((d for d in missing if d > debut), "NONE"),
                longest=length, start=first, finish=last, runs=len(runs),
                years=len(complete), full_years=" ".join(complete) or "NONE")


def periods(ends, windows, current, samples):
    out = []
    for sample in samples:
        for threshold in (36, 60):
            for size in (0, 8, 16):
                mask = []
                for end in ends:
                    w = windows.get((end, sample))
                    ok = w is not None and w["good"] >= threshold
                    if size:
                        ok = ok and current[end]["v16"] >= size and not current[end]["outside_b"]
                    mask.append(ok)
                out.append(dict(sample=sample, threshold=threshold, min_current=size,
                                **coverage(ends, mask)))
    for kind in ("full", "b", "v16"):
        for size in (8, 16):
            mask = [end in current and current[end][kind] >= size for end in ends]
            out.append(dict(sample=kind.upper(), threshold="CURRENT", min_current=size,
                            **coverage(ends, mask)))
    return out
