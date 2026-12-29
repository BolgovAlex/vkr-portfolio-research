"""Ширина истории PRC по месячным счетчикам R108."""

from datetime import date
from fractions import Fraction
from itertools import product

EXCHANGES = (1, 2, 3)
SIZES = ("SMALL", "MID", "LARGE", "UNKNOWN")
HORIZONS = (25, 35, 40, 50)
THRESHOLDS = (1000, 2000, 3000)
CALENDAR = tuple(f"{year}-{month:02d}" for year in range(1972, 2022) for month in range(1, 13))
ALL: tuple[str, str] = ("ALL", "ALL")
KNOWN_SIZE: tuple[str, str] = ("ALL", "KNOWN")
GROUPS = tuple(product(EXCHANGES, SIZES))
SCOPES = (ALL, KNOWN_SIZE, *((e, "ALL") for e in EXCHANGES), *(("ALL", s) for s in SIZES), *GROUPS)

COUNTS = ("n", "positive", "negative", "zero", "blank", "full", "signed", "gap1", "gap2_5", "gap6plus")
GROUP_COLUMNS = ("years", "exchange", "size", "months", "n", "positive", "full", "signed", "gap1", "gap2_5", "gap6plus")
BOUND_FIELDS = (
    "signal_gap1_lower", "signal_gap1_upper", "quote_gap1_overlap_lower", "quote_gap1_overlap_upper",
    "signal_quote_gain_lower", "signal_quote_gain_upper", "signed_plus_strict_gap1_lower", "signed_plus_strict_gap1_upper",
)
ANALYSIS_FIELDS = (
    *COUNTS, "deficit", "signal_deficit", "history_deficit", "quote_gain", "strict_one_gap_cap", *BOUND_FIELDS,
)


def _count(name, value):
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError(f"STOP недопустимый счетчик {name}")
    return value


def _sum_known(values):
    parts = tuple(values)
    return sum(parts) if all(part is not None for part in parts) else None


def _difference(left, right):
    return left - right if left is not None and right is not None else None


def _partition(total, parts, label):
    if total is None:
        return
    parts = tuple(parts)
    known = [part for part in parts if part is not None]
    subtotal = sum(known)
    if subtotal > total or (len(known) == len(parts) and subtotal != total):
        raise ValueError(f"STOP несогласованное разбиение {label}")


def _nested(small, large, label):
    if small is not None and large is not None and small > large:
        raise ValueError(f"STOP нарушена вложенность {label}")


def _overlap(total, left, right):
    if None in (total, left, right):
        return None, None
    return max(0, left + right - total), min(left, right)


def decompose(counts):
    """Точные части дефицита и границы пересечений в одной корзине на дату."""
    cell = {name: _count(name, counts.get(name)) for name in COUNTS}
    n, positive, negative, zero, blank, full, signed, gap1, gap2_5, gap6plus = cell.values()
    _partition(n, (positive, negative, zero, blank), "знаков PRC")
    _partition(n, (full, gap1, gap2_5, gap6plus), "полноты 253 сессий")
    _nested(full, positive, "full в positive")
    _nested(full, signed, "full в signed")
    _nested(signed, n, "signed в n")
    _nested(signed, _sum_known((positive, negative)), "signed в PRC ненулевых на сигнале")

    deficit = _difference(n, full)
    signal_deficit = _difference(n, positive)
    history_deficit = _difference(positive, full)
    quote_gain = _difference(signed, full)
    signal_lower, signal_upper = _overlap(deficit, gap1, signal_deficit)
    overlap_lower, overlap_upper = _overlap(deficit, gap1, quote_gain)
    # В signed с неположительным PRC на сигнале могут войти только отрицательные PRC
    quote_signal_lower, quote_signal_upper = _overlap(_sum_known((history_deficit, negative)), negative, quote_gain)
    return {
        **cell, "deficit": deficit, "signal_deficit": signal_deficit, "history_deficit": history_deficit,
        "quote_gain": quote_gain, "strict_one_gap_cap": _sum_known((full, gap1)),
        "signal_gap1_lower": signal_lower, "signal_gap1_upper": signal_upper,
        "quote_gap1_overlap_lower": overlap_lower, "quote_gap1_overlap_upper": overlap_upper,
        "signal_quote_gain_lower": quote_signal_lower, "signal_quote_gain_upper": quote_signal_upper,
        "signed_plus_strict_gap1_lower": _sum_known((signed, _difference(gap1, overlap_upper))),
        "signed_plus_strict_gap1_upper": _sum_known((signed, _difference(gap1, overlap_lower))),
    }


def _source_counts(record):
    if record is None or record.get("status") in (None, "", "UNKNOWN"):
        return {}
    if record["status"] != "OK":
        raise ValueError("STOP недопустимый статус входного среза")
    return record


def _management_month(signal):
    if not signal:
        raise ValueError("UNKNOWN дата сигнала")
    try:
        session = date.fromisoformat(signal)
    except (TypeError, ValueError) as error:
        raise ValueError("STOP неверная дата сигнала") from error
    if session.isoformat() != signal:
        raise ValueError("STOP неверный формат даты сигнала")
    next_year = session.year + (session.month == 12)
    return f"{next_year}-{session.month % 12 + 1:02d}"


def _unique(table, key, record):
    if key in table:
        raise ValueError("STOP дубликат ключа даты или корзины")
    table[key] = record


def _sum_cells(cells):
    return {field: _sum_known(cell[field] for cell in cells) for field in ANALYSIS_FIELDS}


def prepare(month_rows, group_rows):
    """Совместить описи по дате сигнала, сохранив отсутствующие корзины как UNKNOWN."""
    months, groups = {}, {}
    for row in month_rows:
        month = row.get("return_month")
        if month not in CALENDAR:
            raise ValueError("STOP месяц управления вне шкалы R108")
        if row.get("signal") and _management_month(row["signal"]) != month:
            raise ValueError("STOP месяц управления расходится с сигналом")
        _unique(months, month, row)
    for row in group_rows:
        month = _management_month(row.get("signal"))
        key = (row.get("exchange"), row.get("size"))
        if month not in CALENDAR or key not in GROUPS or type(key[0]) is not int:
            raise ValueError("STOP группа вне описи R108")
        _unique(groups, (month, *key), row)

    prepared = []
    for month in CALENDAR:
        month_row = months.get(month)
        signal = month_row.get("signal") if month_row else None
        source = _source_counts(month_row) if signal else {}
        market = decompose(source)
        cells = {}
        for exchange, size in GROUPS:
            record = groups.get((month, exchange, size))
            if record and signal and record["signal"] != signal:
                raise ValueError("STOP дата сигнала группы расходится с общим срезом")
            counts = decompose(_source_counts(record) if source else {})
            if size != "UNKNOWN":
                _partition(counts["n"], (counts["positive"],), "известного размера по positive")
                for name in ("negative", "zero", "blank"):
                    _nested(counts[name], 0, "неположительный PRC при известном размере")
            cells[exchange, size] = counts

        for field in COUNTS:
            _partition(market[field], (cell[field] for cell in cells.values()), "корзин и общего среза")
        for exchange in EXCHANGES:
            exchange_total = _count(f"ex{exchange}", source.get(f"ex{exchange}"))
            _partition(exchange_total, (cells[exchange, s]["n"] for s in SIZES), "корзин и площадки")

        scopes = dict(cells)
        scopes[KNOWN_SIZE] = _sum_cells([cell for (_, size), cell in cells.items() if size != "UNKNOWN"])
        for exchange in EXCHANGES:
            scopes[exchange, "ALL"] = _sum_cells([cells[exchange, size] for size in SIZES])
        for size in SIZES:
            scopes["ALL", size] = _sum_cells([cells[exchange, size] for exchange in EXCHANGES])
        # Из помесячных пересечений корзин следуют более узкие границы, чем из общего итога
        market.update({name: _sum_known(cell[name] for cell in cells.values()) for name in BOUND_FIELDS})
        scopes[ALL] = market
        prepared.append({"return_month": month, "signal": signal, "scopes": scopes})
    return prepared


def _ratio(numerator, denominator):
    return str(Fraction(numerator, denominator)) if numerator is not None and denominator else None


def aggregate(rows, scope, market=None):
    """Суммы по месяцам и доли с собственными знаменателями корзины."""
    cells = [row["scopes"][scope] for row in rows]
    totals = _sum_cells(cells)
    complete = sum(all(cell[name] is not None for name in COUNTS) for cell in cells)
    return {
        "exchange": scope[0], "size": scope[1], "months": len(rows), "observed_months": complete,
        "status": "OK" if complete == len(rows) else "UNKNOWN",
        "bounds_status": "OK" if all(totals[name] is not None for name in BOUND_FIELDS) else "UNKNOWN",
        **totals,
        "positive_rate_exact": _ratio(totals["positive"], totals["n"]),
        "full_rate_exact": _ratio(totals["full"], totals["n"]),
        "signed_rate_exact": _ratio(totals["signed"], totals["n"]),
        "deficit_share_exact": _ratio(totals["deficit"], market["deficit"]) if market is not None else None,
        "quote_gain_share_exact": _ratio(totals["quote_gain"], market["quote_gain"]) if market is not None else None,
    }


def _venue_gains(row, scope):
    size = "ALL" if scope == ALL else "KNOWN"
    gains = []
    for exchange in EXCHANGES:
        if size == "ALL":
            gains.append(row["scopes"][exchange, "ALL"]["quote_gain"])
        else:
            gains.append(_sum_known(row["scopes"][exchange, s]["quote_gain"] for s in SIZES if s != "UNKNOWN"))
    return gains


def threshold_effect(rows, scope, threshold):
    """Месяцы смены результата и вклад котировочных оценок по площадкам."""
    cells = [row["scopes"][scope] for row in rows]
    widths = [(cell["full"], cell["signed"]) for cell in cells]
    changed = [
        row for row, (full, signed) in zip(rows, widths, strict=True)
        if full is not None and signed is not None and full < threshold <= signed
    ]
    unknown = sum(None in pair for pair in widths)
    possible = sum((full is None or full < threshold) and (signed is None or signed >= threshold)
                   for full, signed in widths)
    full_pass = sum(full is not None and full >= threshold for full, _ in widths)
    signed_pass = sum(signed is not None and signed >= threshold for _, signed in widths)
    result = {
        "scope": scope[1], "threshold": threshold, "months": len(rows), "unknown_comparison_months": unknown,
        "full_pass_observed": full_pass, "signed_pass_observed": signed_pass,
        "switch_months_lower": len(changed), "switch_months_upper": possible,
        "status": "OK" if not unknown else "UNKNOWN",
    }
    per_site = list(zip(*(_venue_gains(row, scope) for row in changed))) if changed else [()] * len(EXCHANGES)
    for exchange, gains in zip(EXCHANGES, per_site, strict=True):
        prefix = f"ex{exchange}_"
        result[prefix + "gain_on_switches_observed"] = _sum_known(gains)
        if None in gains:
            result[prefix + "alone_bridges_observed"] = None
            result[prefix + "necessary_on_switches_observed"] = None
        else:
            result[prefix + "alone_bridges_observed"] = sum(
                row["scopes"][scope]["full"] + gain >= threshold for row, gain in zip(changed, gains, strict=True)
            )
            result[prefix + "necessary_on_switches_observed"] = sum(
                row["scopes"][scope]["signed"] - gain < threshold for row, gain in zip(changed, gains, strict=True)
            )
    return result


def monthly_view(rows, scope):
    output = []
    for row in rows:
        cell = row["scopes"][scope]
        full, signed = cell["full"], cell["signed"]
        output.append({
            "return_month": row["return_month"], "signal": row["signal"], "scope": scope[1], **cell,
            **{f"ex{exchange}_quote_gain": gain for exchange, gain in zip(EXCHANGES, _venue_gains(row, scope), strict=True)},
            **{
                f"switch_{width}": int(full < width <= signed) if full is not None and signed is not None else None
                for width in THRESHOLDS
            },
        })
    return output


def peaks(monthly, limit=5):
    """Крупнейшие приросты с явным числом неизвестных месяцев."""
    available = [row for row in monthly if row["quote_gain"] is not None]
    ranked = sorted(available, key=lambda row: (-row["quote_gain"], row["return_month"]))
    return [
        {
            "rank": rank, "unknown_months": len(monthly) - len(available),
            **{name: row[name] for name in ("scope", "return_month", "signal", "full", "signed", "quote_gain")},
            **{f"ex{e}_quote_gain": row[f"ex{e}_quote_gain"] for e in EXCHANGES},
        }
        for rank, row in enumerate(ranked[:limit], 1)
    ]


def analyze(month_rows, group_rows):
    """Рассчитать отчетные таблицы из двух рядов типизированных записей R108."""
    rows = prepare(month_rows, group_rows)
    breakdown, annual, thresholds, peak_rows = [], [], [], []
    monthly = {scope: monthly_view(rows, scope) for scope in (ALL, KNOWN_SIZE)}
    for start in range(0, len(rows), 12):
        year = rows[start]["return_month"][:4]
        block = rows[start:start + 12]
        market = aggregate(block, ALL)
        for group in GROUPS:
            annual.append({"year": int(year), **aggregate(block, group, market)})
    for years in HORIZONS:
        block = rows[-years * 12:]
        market = aggregate(block, ALL)
        for scope in SCOPES:
            breakdown.append({"years": years, **aggregate(block, scope, market)})
        for scope in (ALL, KNOWN_SIZE):
            for threshold in THRESHOLDS:
                thresholds.append({"years": years, **threshold_effect(block, scope, threshold)})
            peak_rows.extend({"years": years, **row} for row in peaks(monthly[scope][-years * 12:]))
    return {
        "groups": [{name: row[name] for name in GROUP_COLUMNS} for row in breakdown
                   if (row["exchange"], row["size"]) in GROUPS],
        "annual": annual, "breakdown": breakdown,
        "monthly": [row for scope in (ALL, KNOWN_SIZE) for row in monthly[scope]],
        "thresholds": thresholds, "peaks": peak_rows,
    }
