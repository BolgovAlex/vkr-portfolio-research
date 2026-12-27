"""Диагностика одного применения шкалы к восьми вымышленным ценам"""

from collections import defaultdict
from fractions import Fraction
from math import isfinite

from adapter import BP, process, scale_fraction


SYNTHETIC_CENTS = (1, 2, 5, 10, 100, 1000, 10_000, 100_000)
MASSES = {0: Fraction(1, 9), 1: Fraction(4, 9), 2: Fraction(4, 9)}


def binary_scale(donor, actual, opening):
    """Имитирует float(L)/(float(A)/float(A0)) по отдельным десятичным строкам"""
    levels = (float(donor), float(actual), float(opening))
    if not all(isfinite(level) and level > 0 for level in levels):
        raise ValueError("Неположительный или неконечный уровень binary64")
    left, right, base = levels
    native = right / base
    if not isfinite(native) or native <= 0:
        raise ValueError("Недопустимый исходный рост binary64")
    value = left / native
    if not isfinite(value) or value <= 0:
        raise ValueError("Недопустимый коэффициент binary64")
    return value


def calendar_keys(layout):
    windows = layout["windows"]
    sessions = layout["sessions"]
    starts = {row["signal"] for row in windows}
    next_closes = {row["execution"] for row in windows}
    dates = sorted(starts | {row["date"] for row in sessions})
    if (len(starts), len(next_closes), len(sessions), len(dates)) != (12, 12, 252, 253):
        raise ValueError("Не совпали размеры шкалы ключей и календаря")
    return [(day, int(day in starts), int(day in next_closes)) for day in dates]


def check_factors(rows, calendar):
    """Сверяет опубликованные коэффициенты и готовит только данные диагностики"""
    by_regime = defaultdict(dict)
    for row in rows:
        regime = int(row["regime"])
        t = int(row["t"])
        if regime not in MASSES or t in by_regime[regime]:
            raise ValueError(f"Недопустимая или повторная запись шкалы {regime}/{t}")
        if scale_fraction(row["mass"]) != MASSES[regime]:
            raise ValueError(f"Масса расходится с режимом {regime}")
        by_regime[regime][t] = row
    if by_regime.keys() != MASSES.keys():
        raise ValueError("Нет всех трех режимов шкалы")

    normalized = []
    actual_by_date = {}
    for regime, entries in sorted(by_regime.items()):
        if entries.keys() != set(range(len(calendar))):
            raise ValueError(f"Неполная шкала режима {regime}")
        opening = entries[0]["adjusted_close"]
        base = Fraction(opening)
        if base <= 0:
            raise ValueError(f"Неположительный начальный уровень режима {regime}")
        for t, (day, signal, next_close) in enumerate(calendar):
            row = entries[t]
            key = f"{regime}/{t}/{day}"
            if (row["date"], row["signal"], row["next_close"]) != (day, str(signal), str(next_close)):
                raise ValueError(f"Шкала расходится с датой или фазой {key}")
            actual = Fraction(row["adjusted_close"])
            donor = Fraction(row["donor_level"])
            native = scale_fraction(row["native_level"])
            scale = scale_fraction(row["scale"])
            if actual <= 0 or donor <= 0:
                raise ValueError(f"Неположительный исходный уровень {key}")
            if actual_by_date.setdefault(day, actual) != actual:
                raise ValueError(f"Разные исходные уровни одной даты {key}")
            if native != actual / base or scale != donor / native or (t == 0 and scale != 1):
                raise ValueError(f"Расходится формула опубликованной шкалы {key}")
            simulated = binary_scale(row["donor_level"], row["adjusted_close"], opening)
            normalized.append({
                "regime": regime, "t": t, "date": day, "scale": scale,
                "binary64_scale": simulated,
            })
    return normalized


def binary_price(source_cents, scale):
    original_usd = float(Fraction(source_cents, 100))
    stressed_usd = original_usd * scale
    raw_cents = stressed_usd * 100.0
    return raw_cents, round(raw_cents)


def rounding_row(factor, cents):
    regime, day, scale = factor["regime"], factor["date"], factor["scale"]
    smooth = cents * scale
    rounded = round(smooth)
    reply = process({
        "op": "price", "regime": regime, "phase": "close", "date": day, "scale": str(scale), "cents": cents,
    })
    if rounded > 0:
        if reply["status"] != "OK" or reply.get("cents") != rounded:
            raise ArithmeticError("Целая цена расходится с адаптером")
    elif reply != {"status": "STOP", "reason": "ROUNDED_PRICE_NOT_POSITIVE"}:
        raise ArithmeticError("Адаптер передал нулевую цену")
    source_error = rounded - smooth
    absolute = abs(source_error)
    relative_to_source = Fraction(source_error * BP, cents)
    relative_to_smooth = source_error * BP / smooth
    if absolute > Fraction(1, 2) or abs(relative_to_smooth) > Fraction(BP, 2) / smooth:
        raise ArithmeticError("Нарушена математическая граница округления")
    binary = factor["binary64_scale"]
    binary_raw, binary_rounded = binary_price(cents, binary)
    if scale == 1 and (rounded != cents or binary_rounded != cents):
        raise ArithmeticError("Единичная шкала изменила исходную цену")

    return {
        "scope": "SYNTHETIC_PRICE_ON_PINNED_SCALE",
        "regime": regime,
        "t": factor["t"],
        "date": day,
        "source_cents": cents,
        "exact_scale": scale,
        "smooth_cents": smooth,
        "smooth_shift_bp_from_source": (scale - 1) * BP,
        "exact_rounded_cents": rounded,
        "exact_status": reply["status"],
        "reason": reply.get("reason"),
        "exact_shift_bp_from_source": reply.get("shift_bp"),
        "rounding_error_cents": source_error,
        "rounding_error_bp_from_source": relative_to_source,
        "rounding_error_bp_from_smooth": relative_to_smooth,
        "exact_half": smooth.denominator == 2,
        "binary64_scale": repr(binary),
        "binary64_unrounded_cents": repr(binary_raw),
        "binary64_rounded_cents": binary_rounded,
        "binary64_minus_exact_rounded_cents": binary_rounded - rounded,
    }


def rounding_analysis(scale_rows, layout):
    calendar = calendar_keys(layout)
    factors = check_factors(scale_rows, calendar)
    records = [rounding_row(factor, cents) for factor in factors for cents in SYNTHETIC_CENTS]
    groups = defaultdict(list)
    for row in records:
        groups[row["regime"], row["source_cents"]].append(row)
    summaries = []
    for (regime, c), rows in sorted(groups.items()):
        summaries.append({
            "regime": regime,
            "source_cents": c,
            "rows": len(rows),
            "unit_scale_cases": sum(row["exact_scale"] == 1 for row in rows),
            "exact_half_ties": sum(row["exact_half"] for row in rows),
            "nonzero_rounding_errors": sum(row["rounding_error_cents"] != 0 for row in rows),
            "zero_stop": sum(row["exact_status"] == "STOP" for row in rows),
            "binary64_disagreements": sum(row["binary64_minus_exact_rounded_cents"] != 0 for row in rows),
            "max_abs_rounding_error_cents": max(abs(row["rounding_error_cents"]) for row in rows),
            "max_abs_rounding_error_bp_from_source": max(abs(row["rounding_error_bp_from_source"]) for row in rows),
        })
    maximum = max(records, key=lambda row: abs(row["rounding_error_cents"]))
    return {
        "summary": {
            "scale_rows": len(factors),
            "synthetic_cases": len(records),
            "unit_scale_cases": sum(row["exact_scale"] == 1 for row in records),
            "zero_stops": [[row["regime"], row["date"]] for row in records if row["exact_status"] == "STOP"],
            "exact_half_ties": sum(row["exact_half"] for row in records),
            "binary64_disagreements": sum(row["binary64_minus_exact_rounded_cents"] != 0 for row in records),
            "max_abs_rounding_error_cents": abs(maximum["rounding_error_cents"]),
            "max_abs_rounding_error_case": {key: maximum[key] for key in ("regime", "date", "source_cents")},
        },
        "rows": {"rounding.csv": records, "rounding_summary.csv": summaries},
    }
