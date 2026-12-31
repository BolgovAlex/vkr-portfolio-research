"""Один проход по сигналам и безопасная агрегация условных счетов"""

from itertools import combinations, groupby

from r134.results.sol_3.api import PAIRS, ZERO, agrees, annual_relative_bp, fraction, leg, netting, wealth


MIN_MONTHS = 5
BOOKS = tuple(sorted({book for first, second, _ in PAIRS for book in (first, second)}))
PAIR_KEYS = tuple(f"{a}/{b}" for a, b, _ in PAIRS)
SENSITIVE = ("gross", "net", "saving")


def _reason(error):
    detail = str(error).rsplit(":", 1)[-1].strip()
    return detail if detail and detail.replace("_", "").isalpha() and detail.isupper() else "INVALID_SIGNAL_INPUT"


def _navs(books):
    values = {}
    for book in BOOKS:
        try:
            value = fraction(books[book]["nav"])
            if value <= 0:
                raise ValueError("NONPOSITIVE_NAV")
            values[book] = value
        except (KeyError, ValueError):
            continue
    return values


def collect(signals, days, end, strict_end, fee):
    """Считает текущие совпадения перед чтением следующего состояния"""
    calendar = {day: nxt for day, nxt in zip(days, (*days[1:], end), strict=True)}
    rows, errors = [], []
    try:
        for day, signal in zip(days, signals, strict=True):
            job, books = signal["job"], signal["books"]
            if (job["day"], job["end"]) != (day, calendar[day]):
                raise ValueError("SIGNAL_CALENDAR_MISMATCH")
            navs = _navs(books)
            if rows:
                rows[-1]["close"] = navs
            ready = job["ready"]
            keys = job["keys"]
            data = dict(day=day, end=job["end"], ready=ready, strict=job["end"] <= strict_end,
                        own={}, pairs={}, close={})
            if type(ready) is not bool or not ready and keys:
                raise ValueError("INVALID_GATE")
            for book in BOOKS:
                try:
                    data["own"][book] = leg(keys, books[book], fee)
                    if not rows and data["own"][book].nav != 100_000:
                        raise ValueError("INITIAL_NAV_MISMATCH")
                except (KeyError, ValueError) as exc:
                    data["own"].pop(book, None)
                    errors.append(dict(day=day, book=book, reason=_reason(exc)))
            for a, b, share in PAIRS:
                pair = f"{a}/{b}"
                if a in data["own"] and b in data["own"]:
                    try:
                        data["pairs"][pair] = netting(data["own"][a], data["own"][b], share, fee)
                    except ValueError as exc:
                        errors.append(dict(day=day, pair=pair, reason=_reason(exc)))
            rows.append(data)
    except (OSError, ValueError, KeyError) as exc:
        errors.append(dict(day=days[len(rows)] if len(rows) < len(days) else None,
                           reason=f"FEED/{_reason(exc)}"))
    strict = [r for r in rows if r["strict"]]
    return rows, errors, dict(
        signals=len(rows), ready=sum(r["ready"] for r in rows), strict_signals=len(strict),
        strict_ready=sum(r["ready"] for r in strict),
        evaluated=sum(len(r["pairs"]) == len(PAIRS) for r in strict),
    )


def accepted_controls(rows, accepted, strict_end, full_end):
    """Сверяет опубликованные контроли, после последнего распоряжения загружает конечный NAV"""
    by_end = {r["end"]: r for r in rows}
    checks, errors = {}, []
    seen = []
    for horizon, edge in (("strict", strict_end), ("flat", full_end)):
        if edge not in by_end:
            checks[horizon] = dict.fromkeys(BOOKS, "UNKNOWN")
            continue
        period = [r for r in rows if r["end"] <= edge]
        reference = accepted[horizon]
        checks[horizon] = {}
        for book in BOOKS:
            status = "MATCH"
            try:
                official = reference["books"][book]
                nav = fraction(official["nav"])
                if official["last"] != edge or len(period) != official["months"] or nav <= 0:
                    raise ValueError("ACCEPTED_HORIZON_MISMATCH")
                if horizon == "flat":
                    by_end[edge]["close"][book] = nav
                own = [r["own"][book] for r in period if book in r["own"]]
                if book not in by_end[edge]["close"] or len(own) != len(period):
                    status = "UNKNOWN"
                else:
                    if not agrees(by_end[edge]["close"][book], nav, rel_tol=fraction("1e-9")):
                        raise ValueError("ACCEPTED_NAV_MISMATCH")
                    fees = sum((x.fee_usd for x in own), ZERO)
                    if not agrees(fees, fraction(official["fees"]), abs_tol=fraction("1e-7")):
                        raise ValueError("ACCEPTED_FEES_MISMATCH")
                    seen.append(abs(fees - fraction(official["fees"])))
            except (KeyError, ValueError) as exc:
                status = "STOP"
                errors.append(dict(day=edge, book=book, reason=f"CONTROL/{_reason(exc)}"))
            checks[horizon][book] = status
    return checks, errors, max(seen, default=None)


def _enough(count):
    return count == 0 or count >= MIN_MONTHS


def safe_group(rows):
    """Позволяет денежное раскрытие только на широких группах"""
    if not rows or any(len(row["pairs"]) != len(PAIRS) for row in rows):
        return False
    if not _enough(sum(row["ready"] for row in rows)):
        return False
    for field in SENSITIVE:
        for pair in PAIR_KEYS:
            if not _enough(sum(bool(getattr(row["pairs"][pair], field)) for row in rows)):
                return False
        for left, right in combinations(PAIR_KEYS, 2):
            if not _enough(sum(getattr(row["pairs"][left], field) != getattr(row["pairs"][right], field)
                               for row in rows)):
                return False
    return True


def _calendar_parts(rows):
    return [list(group) for _, group in groupby(rows, lambda r: (r["strict"], r["end"][:4]))]


def groups(rows):
    """Укрупняет только раскрытие, сохраняя исходные расчетные годы и границу STRICT"""
    buckets = []
    for _, phase in groupby(_calendar_parts(rows), lambda part: part[0]["strict"]):
        accepted = []
        pending = []
        for part in phase:
            pending.extend(part)
            if safe_group(pending):
                accepted.append(pending)
                pending = []
        if pending:
            while accepted and not safe_group(pending):
                pending = accepted.pop() + pending
            accepted.append(pending)
        buckets.extend(accepted)
    return buckets


def _fmt(number, places=2):
    if number is None:
        return None
    unit = 10 ** places
    digits = round(abs(number) * unit)
    sign = "-" if number < 0 and digits else ""
    return f"{sign}{digits // unit}.{digits % unit:0{places}d}"


def _flow(rows, pair, disclose):
    plans = [row["pairs"][pair] for row in rows if pair in row["pairs"]]
    status = ("UNKNOWN" if len(plans) != len(rows) else "OK" if disclose else "WITHHELD_SMALL_GROUP")
    values = {"gross_usd": "gross", "net_usd": "net", "crossed_one_side_usd": "crossed",
              "unchanged_exit_usd": "exit_usd", "commission_before_usd": "commission_before",
              "commission_after_usd": "commission_after", "saving_usd": "saving"}
    return dict(
        months=len(rows), evaluated_months=len(plans), crossed_months=sum(p.crossed > 0 for p in plans),
        crossed_keys=sum(p.crossed_keys for p in plans), status=status,
        **{k: _fmt(sum((getattr(p, field) for p in plans), ZERO)) if status == "OK" else None
           for k, field in values.items()},
    )


def _capital(rows, pair, a, b, alpha, disclose):
    if not disclose or not rows or any(pair not in r["pairs"] for r in rows):
        return None
    terminal = rows[-1]["close"]
    if a not in terminal or b not in terminal:
        return None
    saving = sum((row["pairs"][pair].saving for row in rows), ZERO)
    return wealth(terminal[a], terminal[b], alpha, saving), saving


def _capital_columns(capital):
    data, saving = capital if capital else ({}, None)
    return dict(
        cumulative_saving_usd=_fmt(saving),
        separate_final_usd=_fmt(data.get("separate")),
        combined_final_usd=_fmt(data.get("combined")),
        difference_from_separate_usd=_fmt(saving),
    )


def summarize(rows, checks):
    strict = [r for r in rows if r["strict"]]
    late = [r for r in rows if not r["strict"]]
    split = groups(rows)
    stats, counts, periods = {}, [], []
    periods_by_day = {row["day"]: (period[0]["end"], period[-1]["end"]) for period in split for row in period}
    phases_safe = all(safe_group(period) for period in split)
    for a, b, alpha in PAIRS:
        pair = f"{a}/{b}"
        years = []
        for part in _calendar_parts(rows):
            flow = _flow(part, pair, False)
            first, last = periods_by_day[part[0]["day"]]
            years.append(dict(
                pair=pair, year=part[0]["end"][:4], phase="STRICT" if part[0]["strict"] else "FLAT_LATE",
                first_end=part[0]["end"], last_end=part[-1]["end"],
                months=flow["months"], evaluated_months=flow["evaluated_months"],
                crossed_months=flow["crossed_months"], crossed_keys=flow["crossed_keys"],
                monetary_period_first_end=first, monetary_period_last_end=last,
            ))
        counts.extend(years)
        prefix = []
        last_public = True
        for part in split:
            prefix.extend(part)
            safe = safe_group(part)
            last_public = last_public and safe
            flow = _flow(part, pair, safe)
            cap = _capital(prefix, pair, a, b, alpha, last_public)
            periods.append(dict(pair=pair, phase="STRICT" if part[0]["strict"] else "FLAT_LATE",
                                first_end=part[0]["end"], last_end=part[-1]["end"], **flow,
                                **_capital_columns(cap)))
        totals = dict(alpha=str(alpha), late=_flow(late, pair, safe_group(late)))
        for name, period, money_ok in (("strict", strict, safe_group(strict)),
                                       ("flat", rows, bool(late) and phases_safe)):
            ok = money_ok and all(checks.get(name, {}).get(k) == "MATCH" for k in (a, b))
            setup = _capital(period, pair, a, b, alpha, ok)
            flow = _flow(period, pair, ok)
            outcome = dict(**flow, **_capital_columns(setup))
            if setup:
                c, _ = setup
                n = len(period)
                gross = sum((r["pairs"][pair].gross for r in period), ZERO)
                cut = sum((2 * r["pairs"][pair].crossed for r in period), ZERO)
                outcome.update(
                    avoided_turnover_pct=_fmt(cut / gross * 100, 4) if gross else None,
                    first_final_usd=_fmt(c["first"]), best_final_usd=_fmt(c["best"]),
                    difference_from_best_usd=_fmt(c["excess_over_best"]),
                    beats_best=c["excess_over_best"] > 0,
                    saving_to_tie_best_usd=_fmt(c["saving_to_tie_best"]),
                    annual_vs_first_bp=_fmt(annual_relative_bp(c["combined"] / c["first"], n), 4),
                    annual_vs_best_bp=_fmt(annual_relative_bp(c["combined"] / c["best"], n), 4),
                    annual_vs_separate_bp=_fmt(annual_relative_bp(c["combined"] / c["separate"], n), 4),
                    annual_floor_vs_first_bp=_fmt(annual_relative_bp(c["floor_vs_first"], n), 4),
                    annual_floor_vs_best_bp=_fmt(annual_relative_bp(c["floor_vs_best"], n), 4),
                )
            elif any(checks.get(name, {}).get(k) != "MATCH" for k in (a, b)):
                outcome["status"] = "STOP" if "STOP" in checks.get(name, {}).values() else "UNKNOWN"
            totals[name] = outcome
        stats[pair] = totals
    return counts, periods, stats
