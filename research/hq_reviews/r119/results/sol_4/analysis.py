"""Проверка знаменателей, веса учебных месяцев и границы по кодам."""

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from api import PRICES, RETURNS, Codes, _integer, _summed, checked_cell

YEARS = (25, 35, 40, 50)
BANDS = ("short", "9", "60")
OUTCOME = "OUTCOME_MONTH"
DECISION = "DECISION_MONTH"
CAUSES = (
    "INTERIOR_QUOTE_REQUIRED", "END_QUOTE_REQUIRED", "END_ROW_ABSENT", "END_PRICE_BLANK",
    "END_PRICE_ZERO", "END_QUOTE_OTHER_BREAK", "POSITIVE_END_NONNUMERIC_RET", "INTERIOR_BREAK_UNRESOLVED",
)


@dataclass(frozen=True)
class Counts:
    candidates: int
    strict: int
    quoted: int
    cells: Counter[Codes]


def _records(folder, name):
    with (folder / f"{name}.csv").open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file, strict=True))


def month_label(index):
    return f"{1972 + index // 12:04d}-{1 + index % 12:02d}"


def _calendar_day(raw):
    parsed = date.fromisoformat(raw)
    if parsed.isoformat() != raw:
        raise ValueError("STOP требуется дата YYYY-MM-DD")
    return parsed


def _totals(row, fields, earliest, index, cells):
    raw = [row[name] for name in fields]
    if index < earliest:
        if raw != ["UNKNOWN"] * 3 or cells:
            raise ValueError(f"STOP доступность до порога {row['month']} {fields[0]}")
        return None
    candidates, strict, quoted = (_integer(value, field) for value, field in zip(raw, fields, strict=True))
    if not 0 <= strict <= quoted <= candidates:
        raise ValueError(f"STOP порядок численностей {row['month']} {fields[0]}")
    parts = _summed(cells)
    if parts["total"] != candidates - strict or parts["q_inside"] + parts["q_end"] != quoted - strict:
        raise ValueError(f"STOP сверка знаменателя или числа q {row['month']} {fields[0]}")
    return Counts(candidates, strict, quoted, cells)


def load_months(folder):
    months = _records(folder, "months")
    if len(months) != 600:
        raise ValueError("STOP требуется 600 опубликованных месяцев")
    month_index = {month_label(index): index for index in range(600)}
    by_band = defaultdict(Counter)
    seen = set()
    for row in _records(folder, "gaps"):
        month, band = row["month"], row["band"]
        if month not in month_index or band not in BANDS:
            raise ValueError("STOP месяц или группа вне календаря")
        index = month_index[month]
        if (band == "9" and index < 9) or (band == "60" and index < 60):
            raise ValueError("STOP группа до достижения строгой предыстории")
        key, weight = checked_cell(row)
        if (month, band, key) in seen:
            raise ValueError(f"STOP повтор ячейки {month} {band}")
        seen.add((month, band, key))
        by_band[month, band][key] += weight

    p9, p60 = [], []
    prior_end = None
    for index, row in enumerate(months):
        month = row["month"]
        signal, end = _calendar_day(row["signal"]), _calendar_day(row["end"])
        if (
            month != month_label(index) or row["end"][:7] != month or signal >= end
            or (prior_end is not None and signal != prior_end)
            or (index == 0 and row["signal"][:7] != "1971-12")
        ):
            raise ValueError(f"STOP календарь {month}")
        prior_end = end
        short, middle, long = (by_band[month, band] for band in BANDS)
        groups = (
            _totals(row, ("full", "strict", "quoted"), 0, index, short + middle + long),
            _totals(row, ("p9", "strict9", "quoted9"), 9, index, middle + long),
            _totals(row, ("p60", "strict60", "quoted60"), 60, index, long),
        )
        for parent, subset in zip(groups, groups[1:]):
            if subset is not None and (parent is None or any(
                getattr(subset, column) > getattr(parent, column) for column in ("candidates", "strict", "quoted")
            )):
                raise ValueError(f"STOP нарушена вложенность групп {month}")
        p9.append(groups[1])
        p60.append(groups[2])
    return {"p9": p9, "p60": p60}


def _mix(items):
    candidates = strict = quoted = 0
    cells: Counter[Codes] = Counter()
    for counts, weight in items:
        if counts is None:
            raise ValueError("STOP нет требуемой предыстории")
        candidates += weight * counts.candidates
        strict += weight * counts.strict
        quoted += weight * counts.quoted
        for key, n in counts.cells.items():
            cells[key] += weight * n
    return Counts(candidates, strict, quoted, cells)


def endpoint_candidate(key):
    """Возможная замена только последней цены, по необходимым условиям кодов."""
    price, ret, quoted = key
    return ret == "numeric" and (price in ("zero", "blank") or (price == "quote" and quoted))


def cause(key):
    price, ret, quoted = key
    if quoted:
        return "INTERIOR_QUOTE_REQUIRED" if price == "positive" else "END_QUOTE_REQUIRED"
    if price == "positive":
        return "INTERIOR_BREAK_UNRESOLVED" if ret == "numeric" else "POSITIVE_END_NONNUMERIC_RET"
    return {
        "absent": "END_ROW_ABSENT", "blank": "END_PRICE_BLANK",
        "zero": "END_PRICE_ZERO", "quote": "END_QUOTE_OTHER_BREAK",
    }[price]


def _ratio(n, d):
    return Fraction(n, d) if d else None


def metrics(counts):
    parts = _summed(counts.cells)
    parts["gaps"] = parts.pop("total")
    parts["q_gain"] = parts["q_inside"] + parts["q_end"]
    parts["last_price_upper"] = sum(n for key, n in counts.cells.items() if endpoint_candidate(key))
    parts["numeric_ret_nonpositive_end"] = sum(
        n for (price, ret, _), n in counts.cells.items() if ret == "numeric" and price != "positive"
    )
    parts["excluded_numeric_quote_q0"] = counts.cells.get(("quote", "numeric", False), 0)
    parts["explicit_nonnumeric_end_ret"] = sum(
        n for (_, ret, _), n in counts.cells.items() if ret in ("blank", "letter", "special")
    )
    parts["candidates"] = counts.candidates
    parts["strict"] = counts.strict
    parts["quoted"] = counts.quoted
    for field in ("gaps", "q_gain", "q_inside", "q_end", "residual", "absent", "last_price_upper"):
        parts[f"{field}_share_candidates"] = _ratio(parts[field], counts.candidates)
        parts[f"{field}_share_gaps"] = _ratio(parts[field], parts["gaps"])
    return parts


def _causes(counts, years, measure):
    grouped = {kind: Counter() for kind in CAUSES}
    for key, count in counts.cells.items():
        _, ret, _ = key
        cells = grouped[cause(key)]
        cells["n"] += count
        cells["numeric_end_ret"] += count if ret == "numeric" else 0
        cells["blank_end_ret"] += count if ret == "blank" else 0
        cells["letter_end_ret"] += count if ret == "letter" else 0
        cells["special_end_ret"] += count if ret == "special" else 0
        cells["absent_end_ret_row"] += count if ret == "absent" else 0
        cells["possible_last_price_only"] += count if endpoint_candidate(key) else 0
    gaps = sum(counts.cells.values())
    return [
        {
            "years": years, "measure": measure, "cause": kind,
            **{name: cells[name] for name in (
                "n", "numeric_end_ret", "blank_end_ret", "letter_end_ret", "special_end_ret",
                "absent_end_ret_row", "possible_last_price_only",
            )},
            "share_candidates": _ratio(cells["n"], counts.candidates), "share_gaps": _ratio(cells["n"], gaps),
        }
        for kind, cells in grouped.items()
    ]


def _cells(counts, years, measure):
    for price in PRICES:
        for ret in RETURNS:
            if (price == "absent") != (ret == "absent"):
                continue
            states = (False, True) if price in ("quote", "positive") and ret == "numeric" else (False,)
            for quoted in states:
                key = price, ret, quoted
                yield {
                    "years": years, "measure": measure, "end_price": price, "end_ret": ret,
                    "q": int(quoted), "n": counts.cells.get(key, 0), "cause": cause(key),
                    "last_price_only_possible_from_codes": endpoint_candidate(key),
                }


def _report_by_month(indexed, weights, years, measure, axis):
    by_year = defaultdict(list)
    residual_months = 0
    for index, weight in sorted(weights.items()):
        record = indexed[index]
        if record is None:
            raise ValueError("STOP отсутствует дата в выбранном окне")
        residual = _summed(record.cells)["residual"] > 0
        by_year[int(month_label(index)[:4])].append((record, weight, residual))
        residual_months += residual
    annual = [
        {
            "years": years, "measure": measure, "calendar_axis": axis, "year": year,
            "months": len(entries), "residual_dates": sum(flag for _, _, flag in entries),
            **metrics(_mix((counts, weight) for counts, weight, _ in entries)),
        }
        for year, entries in sorted(by_year.items())
    ]
    return residual_months, annual


def _extrema(annual):
    scopes = defaultdict(list)
    for row in annual:
        scopes[row["years"], row["measure"], row["calendar_axis"]].append(row)
    for (years, measure, axis), rows in scopes.items():
        for filter_name, group in (("ALL_OBSERVED_YEARS", rows), ("FULL_CALENDAR_YEARS", [r for r in rows if r["months"] == 12])):
            for field in ("q_gain", "q_inside", "q_end", "q_gain_share_candidates", "q_gain_share_gaps"):
                observed = [row for row in group if row[field] is not None]
                if not observed:
                    continue
                low = min(row[field] for row in observed)
                high = max(row[field] for row in observed)
                yield {
                    "years": years, "measure": measure, "calendar_axis": axis, "year_scope": filter_name,
                    "metric": field, "minimum": low, "minimum_years": "|".join(str(r["year"]) for r in observed if r[field] == low),
                    "maximum": high, "maximum_years": "|".join(str(r["year"]) for r in observed if r[field] == high),
                }


def analyze(folder):
    months = load_months(folder)
    train_months = months["p9"]
    current_months = months["p60"]
    decision_windows = {
        t: _mix((train_months[s], 1) for s in range(t - 61, t - 1)) for t in range(70, 600)
    }
    windows, annual, reasons, detail = [], [], [], []
    for years in YEARS:
        start = 600 - years * 12
        current = dict.fromkeys(range(max(60, start), 600), 1)
        common = dict.fromkeys(range(max(70, start), 600), 1)
        uses = Counter(s for t in common for s in range(t - 61, t - 1))
        decision_residual, decision_annual = _report_by_month(
            decision_windows, common, years, "train_uses", DECISION
        )
        for measure, indexed, weights, decision_dates in (
            ("train_pairs", train_months, dict.fromkeys(uses, 1), common),
            ("train_uses", train_months, uses, common),
            ("current", current_months, current, current),
            ("common", current_months, common, common),
        ):
            count = _mix((indexed[index], weight) for index, weight in weights.items())
            residual, sample_annual = _report_by_month(indexed, weights, years, measure, OUTCOME)
            annual.extend(sample_annual)
            windows.append({
                "years": years, "measure": measure, "first_outcome": month_label(min(weights)),
                "last_outcome": month_label(max(weights)), "outcome_dates": len(weights),
                "first_decision": month_label(min(decision_dates)), "last_decision": month_label(max(decision_dates)),
                "decision_dates": len(decision_dates), "residual_outcome_dates": residual,
                "residual_decision_dates": decision_residual if measure.startswith("train") else residual,
                **metrics(count),
            })
            reasons.extend(_causes(count, years, measure))
            detail.extend(_cells(count, years, measure))
        annual.extend(decision_annual)
    return {"windows": windows, "annual": annual, "year_extrema": list(_extrema(annual)), "causes": reasons, "end_codes": detail}
