"""Ширина помесячной панели и границы при условном сопоставлении."""

from datetime import date
from fractions import Fraction
from itertools import groupby

DEPTHS = (1, 12, 61, 62)
THRESHOLDS = (500, 1000, 2000, 3000, 5000)
HORIZONS = (25, 35, 40, 50)
SCOPES = ("WHOLE_WINDOW", "FULL_CALENDAR_MASK")
DEPTH_FIELDS = tuple(f"n{depth}" for depth in DEPTHS)
COUNT_FIELDS = (*DEPTH_FIELDS, "members", "x60", "mask")
FIRST_SIGNAL_INDEX = 1971 * 12 + 11
DECISIONS = 600


def _integer(name, number):
    if number is not None and (type(number) is not int or number < 0):
        raise ValueError(f"STOP {name} должен быть неотрицательным целым")
    return number


def match_bounds(panel_count, members, x60):
    """Границы для месяца при не более одном ключе панели на строку ресурса."""
    panel_count = _integer("panel_count", panel_count)
    members = _integer("members", members)
    x60 = _integer("x60", x60)
    if x60 is not None and members is not None and x60 > members:
        raise ValueError("STOP X60 превышает полный список")
    return {
        "outside_lower": max(0, panel_count - members) if panel_count is not None and members is not None else None,
        "outside_upper": panel_count,
        "price_deficit_lower": max(0, panel_count - x60) if panel_count is not None and x60 is not None else None,
        "price_deficit_upper": panel_count,
    }


def _index(ym):
    if ym in (None, ""):
        raise ValueError("UNKNOWN месяц сигнала ym")
    if type(ym) is not str or len(ym) != 6 or not ym.isascii() or not ym.isdigit():
        raise ValueError("STOP месяц сигнала должен иметь вид YYYYMM")
    year, month = int(ym[:4]), int(ym[-2:])
    if not 1 <= month <= 12:
        raise ValueError(f"STOP неверный месяц сигнала {ym}")
    return year * 12 + month - 1


def _date_labels(index):
    year, month = divmod(index, 12)
    next_year, next_month = divmod(index + 1, 12)
    return f"{year:04d}{month + 1:02d}", f"{next_year:04d}-{next_month + 1:02d}"


def _one_month(index, raw):
    ym, return_month = _date_labels(index)
    signal = raw.get("signal") or None
    if signal is not None:
        if not isinstance(signal, str):
            raise ValueError(f"STOP нестроковая дата сигнала {ym}")
        try:
            day = date.fromisoformat(signal)
        except ValueError as error:
            raise ValueError(f"STOP неверная дата сигнала {ym}") from error
        if day.isoformat() != signal or signal[:7].replace("-", "") != ym:
            raise ValueError(f"STOP дата сигнала вне месяца {ym}")
    if raw.get("return_month") not in (None, "", return_month):
        raise ValueError(f"STOP неверный следующий месяц {ym}")
    values = {name: _integer(name, raw.get(name)) for name in COUNT_FIELDS}
    measured = [values[name] for name in DEPTH_FIELDS if values[name] is not None]
    if measured != sorted(measured, reverse=True):
        raise ValueError(f"STOP нарушена вложенность длин присутствия {ym}")
    if values["mask"] not in (0, 1, None):
        raise ValueError(f"STOP неверная календарная маска {ym}")
    result = {"ym": ym, "signal": signal, "return_month": return_month, **values}
    for size in DEPTHS:
        bounds = match_bounds(values[f"n{size}"], values["members"], values["x60"])
        for field, amount in bounds.items():
            result[f"{field}_{size}"] = amount
    result["status"] = "KNOWN" if signal is not None and all(x is not None for x in values.values()) else "UNKNOWN"
    return result


def aligned_months(rows):
    """Проверить ось данных и оставить пропущенные месяцы неизвестными."""
    reported = {}
    last = FIRST_SIGNAL_INDEX - 1
    end = FIRST_SIGNAL_INDEX + DECISIONS
    for raw in rows:
        index = _index(raw.get("ym"))
        if not FIRST_SIGNAL_INDEX <= index < end:
            raise ValueError("STOP сигнал вне согласованного периода")
        if index <= last:
            raise ValueError(f"STOP нарушен порядок или повтор сигнала {raw['ym']}")
        reported[index] = raw
        last = index
    return [_one_month(index, reported.get(index, {})) for index in range(FIRST_SIGNAL_INDEX, end)]


def _sum_known(values):
    parts = list(values)
    return None if any(part is None for part in parts) else sum(parts)


def _min_known(values):
    parts = list(values)
    return min(parts) if parts and all(part is not None for part in parts) else None


def _ratio(numerator, denominator):
    return str(Fraction(numerator, denominator)) if numerator is not None and denominator else None


def _scope(rows, use_mask):
    if not use_mask:
        return rows, 0
    return [row for row in rows if row["mask"] == 1], sum(row["mask"] is None for row in rows)


def period_statistics(rows, depth, scope):
    selected, unknown_mask = _scope(rows, scope == "FULL_CALENDAR_MASK")
    depth_field = f"n{depth}"
    fields = {
        "pairs": depth_field, "members_pairs": "members", "x60_resource_pairs": "x60",
        "outside_lower": f"outside_lower_{depth}", "outside_upper": f"outside_upper_{depth}",
        "price_deficit_lower": f"price_deficit_lower_{depth}", "price_deficit_upper": f"price_deficit_upper_{depth}",
    }
    totals = {
        label: _sum_known(row[name] for row in selected) if not unknown_mask else None
        for label, name in fields.items()
    }
    minimum = _min_known(row[depth_field] for row in selected) if not unknown_mask else None
    min_return_month = None
    if minimum is not None:
        min_return_month = next(row["return_month"] for row in selected if row[depth_field] == minimum)
    pairs, deficit = totals["pairs"], totals["price_deficit_lower"]
    max_compatible_price_matches = pairs - deficit if pairs is not None and deficit is not None else None
    return {
        "depth": depth, "scope": scope, "expected_months": len(rows),
        "months": len(selected) if not unknown_mask else None,
        "first_return_month": selected[0]["return_month"] if selected and not unknown_mask else None,
        "last_return_month": selected[-1]["return_month"] if selected and not unknown_mask else None,
        "observed_scope_months": len(selected), "unknown_mask_months": unknown_mask,
        "months_with_panel_count": sum(row[depth_field] is not None for row in selected),
        **totals, "minimum": minimum, "minimum_return_month": min_return_month,
        "max_compatible_price_matches": max_compatible_price_matches,
        "max_compatible_price_match_share_exact": _ratio(max_compatible_price_matches, pairs),
        "outside_lower_share_exact": _ratio(totals["outside_lower"], pairs),
        "status": "KNOWN" if not unknown_mask and all(value is not None for value in totals.values()) else "UNKNOWN",
    }


def duration(rows, depth, threshold, scope):
    """Проверенный непрерывный конец по месяцам управления."""
    if not rows:
        raise ValueError("UNKNOWN пустая календарная шкала")
    depth_field = f"n{depth}"
    suffix = 0
    failure = None
    reason = "WINDOW_BOUNDARY"
    for row in reversed(rows):
        if scope == "FULL_CALENDAR_MASK" and row["mask"] != 1:
            reason = "UNKNOWN_MASK" if row["mask"] is None else "OUTSIDE_FULL_MASK"
        elif row[depth_field] is None:
            reason = "UNKNOWN_COUNT"
        elif row[depth_field] < threshold:
            reason = "BELOW_THRESHOLD"
        else:
            suffix += 1
            continue
        failure = row
        break
    end_year, end_month = map(int, rows[-1]["return_month"].split("-"))
    incomplete_year_months = end_month % 12
    full_years = max(0, (suffix - incomplete_year_months) // 12)
    last_year = end_year - int(incomplete_year_months > 0)
    return {
        "depth": depth, "threshold": threshold, "scope": scope,
        "qualifying_months_to_end": suffix, "full_calendar_years_to_end": full_years,
        "first_full_year": last_year - full_years + 1 if full_years else None,
        "last_full_year": last_year if full_years else None,
        "last_examined_month": rows[-1]["return_month"],
        "first_break_return_month": failure["return_month"] if failure is not None else None,
        "first_break_signal": failure["signal"] if failure is not None else None,
        "first_break_count": failure[depth_field] if failure is not None else None,
        "first_break_reason": reason,
        "duration_status": "UNKNOWN" if reason.startswith("UNKNOWN") else "KNOWN_WITHIN_WINDOW",
    }


def history_cost(rows, from_depth, to_depth, scope):
    selected, unknown_mask = _scope(rows, scope == "FULL_CALENDAR_MASK")
    before_key, after_key = f"n{from_depth}", f"n{to_depth}"
    known = [row for row in selected if row[before_key] is not None and row[after_key] is not None]
    complete = not unknown_mask and len(known) == len(selected)
    before = _sum_known(row[before_key] for row in selected) if complete else None
    after = _sum_known(row[after_key] for row in selected) if complete else None
    lost = before - after if before is not None and after is not None else None
    greatest = max(known, key=lambda row: row[before_key] - row[after_key], default=None) if complete else None
    return {
        "from_depth": from_depth, "to_depth": to_depth, "scope": scope,
        "months": len(selected) if not unknown_mask else None,
        "months_with_both_counts": len(known),
        "pairs_before": before, "pairs_after": after, "lost_pairs": lost,
        "lost_share_exact": _ratio(lost, before),
        "minimum_before": _min_known(row[before_key] for row in selected) if complete else None,
        "minimum_after": _min_known(row[after_key] for row in selected) if complete else None,
        "months_losing_pairs": sum(row[before_key] != row[after_key] for row in known) if complete else None,
        "greatest_month_loss": greatest[before_key] - greatest[after_key] if greatest is not None else None,
        "greatest_loss_signal": greatest["signal"] if greatest is not None else None,
        "status": "KNOWN" if complete else "UNKNOWN",
    }


def annual_statistics(rows):
    result = []
    for year, group in groupby(rows, key=lambda row: row["return_month"][:4]):
        months = list(group)
        for depth in DEPTHS:
            result.append({"year": int(year), **period_statistics(months, depth, "WHOLE_WINDOW")})
    return result


def horizon_outputs(rows):
    bounds, lengths, losses = [], [], []
    for years in HORIZONS:
        segment = rows[-12 * years:]
        for scope in SCOPES:
            for depth in DEPTHS:
                bounds.append({"years": years, **period_statistics(segment, depth, scope)})
                for threshold in THRESHOLDS:
                    lengths.append({"years": years, **duration(segment, depth, threshold, scope)})
            for before, after in ((12, 61), (61, 62)):
                losses.append({"years": years, **history_cost(segment, before, after, scope)})
    return bounds, lengths, losses
