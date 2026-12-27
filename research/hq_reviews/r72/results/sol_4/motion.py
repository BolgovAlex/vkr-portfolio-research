"""Ошибка округления относительного изменения между смежными закрытиями"""

from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
from statistics import median


BP = 10_000
REGIMES = ("source", "0", "1", "2")
BANDS = ("<50", "50-<100", ">=100")
PRICE_FIELDS = dict(zip(REGIMES, ("source_cents", "m0_cents", "m1_cents", "m2_cents")))


def _day(value):
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"Недопустимый формат даты {value}")
    return value


def _calendar(layout):
    sessions = defaultdict(list)
    for row in layout["sessions"]:
        sessions[_day(row["signal"])].append(_day(row["date"]))

    windows = {}
    counts = {}
    previous_end = None
    for row in layout["windows"]:
        signal = _day(row["signal"])
        days = sessions.get(signal, [])
        if (
            signal in windows
            or (previous_end is not None and signal != previous_end)
            or not days
            or days != sorted(set(days))
            or days[0] <= signal
            or days[0] != row["execution"]
            or days[-1] != row["end"]
            or len(days) != int(row["sessions"])
        ):
            raise ValueError(f"Несогласованный календарь окна {signal}")
        windows[signal] = (signal, *days)
        counts[signal] = int(row["known"])
        if counts[signal] <= 0:
            raise ValueError(f"Пустой состав окна {signal}")
        previous_end = days[-1]
    if not windows or windows.keys() != sessions.keys():
        raise ValueError("Разные множества сигналов и окон")
    return windows, counts


def _scales(rows, dates):
    expected = {(regime, day) for regime in REGIMES[1:] for day in dates}
    scales = {}
    for row in rows:
        key = row["regime"], row["date"]
        if key not in expected or key in scales:
            raise ValueError(f"Лишний или повторный ключ шкалы {key}")
        value = row["scale"]
        numerator, _, denominator = value.partition("/")
        digits = numerator + denominator
        if not digits.isascii() or not digits.isdecimal() or value.endswith("/"):
            raise ValueError(f"Несогласованный формат шкалы {key}")
        factor = Fraction(value)
        if factor <= 0:
            raise ValueError(f"Неположительная шкала {key}")
        scales[key] = factor
    if scales.keys() != expected:
        raise ValueError("Неполная шкала смежных переходов")
    scales.update({("source", day): Fraction(1) for day in dates})
    return scales


def _positive_cents(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or int(value) <= 0:
        raise ValueError(f"Недопустимая цена в центах {value!r}")
    return int(value)


def _index_prices(rows, windows, counts, scales):
    phase_by_day = {
        (signal, day): "signal" if day == signal else "close"
        for signal, days in windows.items()
        for day in days
    }
    prices = defaultdict(dict)
    issues = defaultdict(set)
    for row in rows:
        phase = row["phase"]
        if phase in ("execution", "conditional_close"):
            continue
        signal, day, issue = row["signal"], row["date"], row["security_id"]
        key = (signal, day)
        if not issue or key not in phase_by_day or phase != phase_by_day[key] or issue in prices[key]:
            raise ValueError(f"Несогласованный ключ ценового ряда {phase}/{signal}/{day}/{issue}")
        amounts = {regime: row[field] for regime, field in PRICE_FIELDS.items()}
        status = row["status"]
        if status == "UNKNOWN" and all(value == "" for value in amounts.values()):
            point = None
        elif status == "OK":
            point = {regime: _positive_cents(value) for regime, value in amounts.items()}
            for regime in REGIMES[1:]:
                if point[regime] != round(point["source"] * scales[regime, day]):
                    raise ValueError(f"Расходится округление цены {phase}/{signal}/{day}/{issue}/{regime}")
        else:
            raise ValueError(f"Несогласованный статус цены {phase}/{signal}/{day}/{issue}")
        prices[key][issue] = point
        issues[signal].add(issue)
    for signal, expected in counts.items():
        if len(issues[signal]) != expected:
            raise ValueError(f"Число известных выпусков расходится с окном {signal}")
    return prices, issues


def _band(cents):
    if cents < 5_000:
        return BANDS[0]
    if cents < 10_000:
        return BANDS[1]
    return BANDS[2]


def _movement(regime, signal, first, last, issue, first_prices, last_prices, scales):
    first_source, last_source = first_prices["source"], last_prices["source"]
    first_selected, last_selected = first_prices[regime], last_prices[regime]
    first_smooth = first_source * scales[regime, first]
    last_smooth = last_source * scales[regime, last]
    rounded_change = BP * (Fraction(last_selected, first_selected) - 1)
    smooth_change = BP * (last_smooth / first_smooth - 1)
    start_component = BP * last_smooth * (Fraction(1, first_selected) - 1 / first_smooth)
    end_component = BP * (last_selected - last_smooth) / first_selected
    return {
        "regime": regime,
        "signal": signal,
        "first_date": first,
        "last_date": last,
        "security_id": issue,
        "band_usd": _band(first_source),
        "first_source_cents": first_source,
        "last_source_cents": last_source,
        "first_selected_cents": first_selected,
        "last_selected_cents": last_selected,
        "rounded_change_bp": rounded_change,
        "smooth_change_bp": smooth_change,
        "error_bp": rounded_change - smooth_change,
        "start_component_bp": start_component,
        "end_component_bp": end_component,
    }


def _abs_error(sample):
    return abs(sample["error_bp"])


def _aggregate(scope, regime, band, samples):
    values = {
        "abs_error": [_abs_error(sample) for sample in samples],
        "abs_start": [abs(sample["start_component_bp"]) for sample in samples],
        "abs_end": [abs(sample["end_component_bp"]) for sample in samples],
        "sum_abs_components": [
            abs(sample["start_component_bp"]) + abs(sample["end_component_bp"]) for sample in samples
        ],
    }
    result = {"scope": scope, "regime": regime, "band_usd": band, "observations": len(samples)}
    for name, observations in values.items():
        result[f"median_{name}_bp"] = median(observations) if observations else None
        result[f"max_{name}_bp"] = max(observations, default=None)
    largest = max(samples, key=_abs_error, default={})
    for key in ("signal", "first_date", "last_date", "security_id"):
        result[f"max_error_{key}"] = largest.get(key)
    return result


def motion_analysis(price_rows, scale_rows, layout):
    """Считает точную ошибку изменения цены и сохраняет причины исключения"""
    windows, nominal_counts = _calendar(layout)
    dates = {day for days in windows.values() for day in days}
    scales = _scales(scale_rows, dates)
    prices, issues = _index_prices(price_rows, windows, nominal_counts, scales)

    gaps = []
    grouped = defaultdict(list)
    counts = Counter()
    for signal, days in windows.items():
        for first, last in zip(days, days[1:]):
            endpoints = prices[signal, first], prices[signal, last]
            for issue in sorted(issues[signal]):
                first_prices, last_prices = (endpoint.get(issue) for endpoint in endpoints)
                if first_prices is None or last_prices is None:
                    statuses = [
                        "ABSENT" if issue not in endpoint else "UNKNOWN" if endpoint[issue] is None else "OK"
                        for endpoint in endpoints
                    ]
                    reason = "MISSING_ENDPOINT" if "ABSENT" in statuses else "UNKNOWN_ENDPOINT"
                    counts[reason] += 1
                    gaps.append({
                        "signal": signal,
                        "first_date": first,
                        "last_date": last,
                        "security_id": issue,
                        "first_phase": "signal" if first == signal else "close",
                        "first_status": statuses[0],
                        "last_status": statuses[1],
                        "status": "UNKNOWN",
                        "reason": reason,
                    })
                    continue
                counts["COMPLETE"] += 1
                for regime in REGIMES:
                    sample = _movement(regime, signal, first, last, issue, first_prices, last_prices, scales)
                    band = sample["band_usd"]
                    grouped["ALL", regime, band].append(sample)
                    grouped[signal, regime, band].append(sample)

    table = [
        _aggregate(scope, regime, band, grouped[scope, regime, band])
        for scope in ("ALL", *windows)
        for regime in REGIMES
        for band in BANDS
    ]
    annual_samples = (
        sample for regime in REGIMES[1:] for band in BANDS for sample in grouped["ALL", regime, band]
    )
    return {
        "summary": {
            "calendar_transitions": sum(len(days) - 1 for days in windows.values()),
            "expected_key_pairs": sum(counts.values()),
            "complete_key_pairs": counts["COMPLETE"],
            "unknown_endpoint_key_pairs": counts["UNKNOWN_ENDPOINT"],
            "absent_endpoint_key_pairs": counts["MISSING_ENDPOINT"],
            "annual_bins": [row for row in table if row["scope"] == "ALL"],
            "overall_example": max(annual_samples, key=_abs_error, default=None),
        },
        "rows": {"movement_rounding.csv": table, "movement_gaps.csv": gaps},
    }
