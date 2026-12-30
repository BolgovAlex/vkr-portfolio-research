"""Пакеты без дробной части и проверки на опубликованных условиях."""

import csv
from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
from math import lcm


SERIES = ("GAP", "TERMS")
HEADER = (
    "event_id,series,issue,effective,kind,branch,source_line,signal,gap,cash,"
    "successor,ratio,special,record,announced_payment,note"
)


def _validate_terms(row, keys, lines):
    from api import stock_ratio

    series, issue, effective, kind = (row[name] for name in ("series", "issue", "effective", "kind"))
    if series not in SERIES or not issue.strip() or not row["branch"].strip():
        raise ValueError("STOP: неполный ключ ветви")
    if row["event_id"] != "|".join((series, issue, effective, kind)):
        raise ValueError("STOP: поля события не совпадают с event_id")
    try:
        day = date.fromisoformat(effective)
        line = int(row["source_line"])
    except ValueError as error:
        raise ValueError("STOP: неверная дата или номер исходной строки") from error
    if day.isoformat() != effective or day.year < 1997 or day.year > 2021 or line < 2:
        raise ValueError("STOP: дата события или номер строки вне допуска")
    key, source = (row["event_id"], row["branch"]), (series, line)
    if key in keys or source in lines:
        raise ValueError(f'STOP: повтор ветви или исходной строки {row["event_id"]}/{row["branch"]}')
    stock_ratio(row)
    keys.add(key)
    lines.add(source)


def read_terms(path):
    rows, keys, lines = [], set(), set()
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != HEADER.split(","):
            raise ValueError("STOP: заголовок terms.csv расходится с контрактом")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"STOP: нарушена форма строки terms.csv {reader.line_num}")
            _validate_terms(row, keys, lines)
            rows.append(row)
    if not rows:
        raise ValueError("UNKNOWN: реестр условий пуст")
    return rows


def fraction_maximum(ratio):
    """Максимальная дробь, первое количество и первое положительное количество."""
    if ratio is None:
        return None, None, None
    denominator = ratio.denominator
    if denominator == 1:
        return Fraction(0), 0, 1
    inverse = pow(ratio.numerator, -1, denominator)
    first = (-inverse) % denominator
    return Fraction(denominator - 1, denominator), first, first


def _identity(row):
    return {f: row[f] for f in ("series", "event_id", "issue", "effective", "kind", "branch")}


def _unknown_reason(row):
    return "VENUE_UNRESOLVED" if row["kind"] == "VENUE" else "RATIO_MISSING"


def _fraction_cash(fraction):
    if fraction is None:
        return None, "FRACTION_UNKNOWN"
    if fraction:
        return None, "RATE_UNKNOWN"
    return Fraction(0), "NO_FRACTION"


def branch_result(row):
    from api import exchange, stock_ratio

    ratio = stock_ratio(row)
    single = exchange(row, 1)
    maximum, first, first_positive = fraction_maximum(ratio)
    fractional_cash, cash_status = _fraction_cash(single["fraction"])
    if ratio is None:
        reason = _unknown_reason(row)
    else:
        reason = "ZERO_RATIO" if ratio == 0 else ""
    return dict(
        **_identity(row), source_line=int(row["source_line"]), successor=row["successor"],
        ratio=ratio, whole_per_old_share=single["whole"], fraction_per_old_share=single["fraction"],
        block=single["block"], max_fraction=maximum, first_max_quantity=first,
        first_positive_max_quantity=first_positive,
        cash_in_lieu_per_old_share=fractional_cash, fraction_cash_status=cash_status,
        status="UNKNOWN" if ratio is None else "OK", reason=reason,
    )


def event_result(branches):
    counts = Counter(
        "unknown" if r["ratio"] is None else "zero" if r["ratio"] == 0 else "positive"
        for r in branches
    )
    blocks = [r["block"] for r in branches if r["block"] is not None]
    positive_block = lcm(*blocks) if blocks else None
    known_minimum = positive_block if blocks else 1 if counts["zero"] else None
    unknown_branches = [r["branch"] for r in branches if r["ratio"] is None]
    first = branches[0]
    return dict(
        **{f: first[f] for f in ("series", "event_id", "issue", "effective", "kind")},
        branch_count=len(branches), positive_branches=counts["positive"],
        zero_branches=counts["zero"], unknown_branches=counts["unknown"],
        known_positive_lcm=positive_block, minimum_known_branches=known_minimum,
        minimum_all_branches=None if unknown_branches else known_minimum,
        unknown_branch_names=tuple(unknown_branches),
        owner_choice="UNKNOWN" if len(branches) > 1 else "NOT_REQUIRED",
        status="UNKNOWN" if unknown_branches else "OK",
        reason=_unknown_reason(first) if unknown_branches else ("ALL_ZERO" if not blocks else ""),
    )


def _check(row, label, amount, wanted):
    from api import exchange, stock_ratio

    result = exchange(row, amount)
    if result["fraction"] != wanted or result["whole"] + result["fraction"] != amount * stock_ratio(row):
        raise ValueError(f'STOP: нарушена сверка права {row["event_id"]}/{row["branch"]}, {label}')
    cash, cash_status = _fraction_cash(result["fraction"])
    return dict(
        **_identity(row), check=label, quantity=amount, whole=result["whole"],
        fraction=result["fraction"], block=result["block"], cash_in_lieu=cash, fraction_cash_status=cash_status,
    )


def branch_checks(row, result):
    if result["block"] is None:
        return []
    ratio, block = result["ratio"], result["block"]
    unit_fraction = result["fraction_per_old_share"]
    maximum, first = result["max_fraction"], result["first_positive_max_quantity"]
    checks = [
        ("BLOCK_MINUS_ONE", block - 1, (-unit_fraction) % 1),
        ("BLOCK", block, Fraction(0)),
        ("BLOCK_PLUS_ONE", block + 1, unit_fraction),
        ("MAX_MINUS_ONE", first - 1, (maximum - unit_fraction) % 1),
        ("FIRST_POSITIVE_MAX", first, maximum),
        ("MAX_PLUS_ONE", first + 1, (maximum + unit_fraction) % 1),
    ]
    if maximum != 0 and not (0 < first < block and (ratio.numerator * first) % block == block - 1):
        raise ValueError(f'STOP: неверный первый максимум {row["event_id"]}/{row["branch"]}')
    return [_check(row, label, amount, wanted) for label, amount, wanted in checks]


def election_checks(rows, branches, event):
    block = event["minimum_all_branches"]
    if len(branches) < 2 or not event["positive_branches"] or block is None:
        return []
    checks = []
    for row, branch in zip(rows, branches, strict=True):
        unit = branch["fraction_per_old_share"]
        checks.append(_check(row, "COMMON_MINUS_ONE", block - 1, (-unit) % 1))
        checks.append(_check(row, "COMMON", block, Fraction(0)))
        checks.append(_check(row, "COMMON_PLUS_ONE", block + 1, unit))
    return checks


def analyze(rows):
    all_branches, all_events, checks = [], [], []
    grouped = defaultdict(list)
    for row in rows:
        result = branch_result(row)
        grouped[row["event_id"]].append((row, result))
        checks.extend(branch_checks(row, result))
        all_branches.append(result)
    for group in grouped.values():
        source, branches = zip(*group, strict=True)
        event = event_result(branches)
        all_events.append(event)
        checks.extend(election_checks(source, branches, event))

    by_series = {}
    for series in SERIES:
        rows = [r for r in all_branches if r["series"] == series]
        events = [e for e in all_events if e["series"] == series]
        by_series[series] = dict(
            branches=len(rows), events=len(events),
            positive_rates=sum(r["block"] is not None for r in rows),
            zero_rates=sum(r["ratio"] == 0 for r in rows),
            unknown_rates=sum(r["ratio"] is None for r in rows),
            unknown_packages=sum(e["status"] == "UNKNOWN" for e in events),
            neighbor_checks=sum(r["series"] == series for r in checks),
        )
    summary = dict(by_series=by_series, events=all_events, branches=all_branches)
    return (all_branches, all_events, checks), summary
