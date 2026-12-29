"""Помесячная диагностика предоставленных ценовых агрегатов."""

from datetime import date
from fractions import Fraction
from itertools import groupby

from coverage import repair_bounds

ACTUAL_FIELDS = (
    "members", "p", "days", "x60", "single", "one_gap", "many_gaps", "gap_sessions", "tail_min", "tail_sum",
)
HISTORY_FIELDS = ("continuous", "h60", "extra", "extra_prior_spell", "extra_one_source", "extra_both")
HORIZONS = (25, 35, 40, 50)
BOUND_FIELDS = (
    "recover_1", "recover_le2_lower", "recover_le2_upper", "recover_le5_lower", "recover_le5_upper",
    "recover_exact2_lower", "recover_exact2_upper", "recover_exact5_outer_lower", "recover_exact5_outer_upper",
)


def _count(name, value):
    if not value.isascii() or not value.isdigit():
        raise ValueError(f"STOP недопустимый счетчик {name}")
    return int(value)


def _month_index(value):
    month = date.fromisoformat(value + "-01")
    return month.year * 12 + month.month - 1


def monthly_rows(raw_rows):
    result = []
    first = _month_index("1972-01")
    seen_full_mask = False
    for raw in raw_rows:
        month = raw["return_month"]
        day = date.fromisoformat(raw["signal"])
        expected = first + len(result)
        if _month_index(month) != expected or day.year * 12 + day.month != expected:
            raise ValueError(f"STOP неверная ось сигналов {day}, {month}")
        if raw["mask"] not in ("0", "1") or (seen_full_mask and raw["mask"] != "1"):
            raise ValueError(f"STOP несогласованная полная календарная маска {day}")
        seen_full_mask = raw["mask"] == "1"
        actual = {field: _count(field, raw[field]) for field in ACTUAL_FIELDS}
        if not actual["single"] <= actual["x60"] <= actual["p"] <= actual["members"]:
            raise ValueError(f"STOP нарушена вложенность P, X60 и одного источника {day}")
        comparable = raw["h60"] != ""
        history: dict[str, int | None]
        if comparable:
            if any(raw[field] == "" for field in HISTORY_FIELDS):
                raise ValueError(f"UNKNOWN неполная строка сопоставления H60 {day}")
            known = {field: _count(field, raw[field]) for field in HISTORY_FIELDS}
            if (
                not known["h60"] <= min(actual["x60"], known["continuous"]) <= actual["p"]
                or known["continuous"] > actual["p"]
                or known["extra"] != actual["x60"] - known["h60"]
                or known["extra"] > actual["p"] - known["continuous"]
                or not known["extra_both"] <= min(known["extra_one_source"], known["extra_prior_spell"])
                or known["extra_one_source"] + known["extra_prior_spell"] - known["extra_both"] > known["extra"]
                or known["extra_one_source"] > actual["single"]
                or actual["single"] - known["extra_one_source"] > known["h60"]
            ):
                raise ValueError(f"STOP нарушено архивное сопоставление H60 {day}")
            history = {**known}
        else:
            if any(raw[field] != "" for field in HISTORY_FIELDS):
                raise ValueError(f"STOP детализация без базового H60 {day}")
            history = dict.fromkeys(HISTORY_FIELDS)
        bounds = repair_bounds(
            actual["days"], actual["p"], actual["x60"], actual["one_gap"], actual["many_gaps"],
            actual["gap_sessions"], actual["tail_min"], actual["tail_sum"],
        )
        result.append({
            "signal": day.isoformat(), "return_month": month, "mask": int(seen_full_mask),
            **actual, **history, **bounds,
            "non_p": actual["members"] - actual["p"],
            "full_multi_source": actual["x60"] - actual["single"],
            "incomplete_tail_sum": actual["tail_sum"] - actual["x60"] * actual["days"],
            "x60_after_recover_1": actual["x60"] + bounds["recover_1"],
            "x60_after_recover_le2_lower": actual["x60"] + bounds["recover_le2_lower"],
            "x60_after_recover_le2_upper": actual["x60"] + bounds["recover_le2_upper"],
            "x60_after_recover_le5_lower": actual["x60"] + bounds["recover_le5_lower"],
            "x60_after_recover_le5_upper": actual["x60"] + bounds["recover_le5_upper"],
            "h60_comparison_status": "KNOWN" if comparable else "UNKNOWN",
        })
    if len(result) != 600:
        raise ValueError("STOP нужна полная известная ось из 600 месяцев")
    return result


def _total(rows, field):
    return sum(row[field] for row in rows)


def _ratio(numerator, denominator):
    return str(Fraction(numerator, denominator)) if denominator else None


def aggregate(rows):
    if not rows:
        raise ValueError("UNKNOWN пустая календарная группа")
    fields = ("members", "p", "x60", "single", "one_gap", "many_gaps", "gap_sessions", "tail_sum",
              "incomplete", "non_p", "full_multi_source", "incomplete_tail_sum", *BOUND_FIELDS)
    totals = {field: _total(rows, field) for field in fields}
    session_slots = sum(row["days"] * row["p"] for row in rows)
    comparable = [row for row in rows if row["h60"] is not None]
    comparable_fields = ("p", "x60", "single")
    details: dict[str, int | None]
    if comparable:
        actual = {f"{field}_comparable": _total(comparable, field) for field in comparable_fields}
        history = {field: _total(comparable, field) for field in HISTORY_FIELDS}
        outside = actual["p_comparable"] - history["continuous"]
        details = {
            **actual, **history, "p_without_continuous": outside,
            "incomplete_with_continuous": history["continuous"] - history["h60"],
            "incomplete_without_continuous": outside - history["extra"],
            "extra_multiple_source_codes": history["extra"] - history["extra_one_source"],
            "extra_one_source_without_prior_spell": history["extra_one_source"] - history["extra_both"],
        }
    else:
        details = dict.fromkeys((
            *(f"{field}_comparable" for field in comparable_fields), *HISTORY_FIELDS,
            "p_without_continuous", "incomplete_with_continuous", "incomplete_without_continuous",
            "extra_multiple_source_codes", "extra_one_source_without_prior_spell",
        ))
    return {
        "months": len(rows),
        "months_h60_comparable": len(comparable), "months_h60_unknown": len(rows) - len(comparable),
        "months_full_mask": sum(row["mask"] for row in rows), "first_signal": rows[0]["signal"],
        "last_signal": rows[-1]["signal"], **totals, **details,
        "p_share_members_exact": _ratio(totals["p"], totals["members"]),
        "x60_share_p_exact": _ratio(totals["x60"], totals["p"]),
        "single_share_x60_exact": _ratio(totals["single"], totals["x60"]),
        "single_share_p_exact": _ratio(totals["single"], totals["p"]),
        "one_gap_share_incomplete_exact": _ratio(totals["one_gap"], totals["incomplete"]),
        "mean_missing_per_incomplete_exact": _ratio(totals["gap_sessions"], totals["incomplete"]),
        "mean_missing_per_many_gaps_exact": _ratio(
            totals["gap_sessions"] - totals["one_gap"], totals["many_gaps"]
        ),
        "mean_tail_per_p_exact": _ratio(totals["tail_sum"], totals["p"]),
        "mean_tail_per_incomplete_exact": _ratio(totals["incomplete_tail_sum"], totals["incomplete"]),
        "required_session_slots_across_p_pairs": session_slots,
        "observed_session_share_exact": _ratio(session_slots - totals["gap_sessions"], session_slots),
        "months_with_one_gap": sum(row["one_gap"] > 0 for row in rows),
        "min_tail": min(row["tail_min"] for row in rows),
        "days_min": min(row["days"] for row in rows), "days_max": max(row["days"] for row in rows),
        "min_x60": min(row["x60"] for row in rows),
        "min_x60_signal": min(rows, key=lambda row: row["x60"])["signal"],
        "min_x60_after_recover_1": min(row["x60_after_recover_1"] for row in rows),
        "min_x60_after_recover_1_signal": min(rows, key=lambda row: row["x60_after_recover_1"])["signal"],
        **{
            f"min_x60_after_recover_le{budget}_{bound}": min(
                row[f"x60_after_recover_le{budget}_{bound}"] for row in rows
            )
            for budget in (2, 5) for bound in ("lower", "upper")
        },
        "wide_market_account_years": 0, "market_status": "UNKNOWN",
    }


def yearly(rows):
    return [
        {"year": year, **aggregate(list(group))}
        for year, group in groupby(rows, key=lambda row: row["return_month"][:4])
    ]


def windows(rows):
    results = []
    for years in HORIZONS:
        segment = rows[-12 * years:]
        full_mask = [row for row in segment if row["mask"]]
        for scope, chosen in (("WHOLE_WINDOW", segment), ("FULL_CALENDAR_MASK", full_mask)):
            results.append({
                "years": years, "scope": scope, "expected_months": len(segment),
                "months_excluded_by_mask": len(segment) - len(chosen), **aggregate(chosen),
            })
    return results


def history_parts(rows):
    groups = (
        ("FIRST_38_WITHOUT_H60", [row for row in rows if row["h60"] is None]),
        ("COMPARABLE_H60", [row for row in rows if row["h60"] is not None]),
        ("BASE_25_YEARS", rows[-300:]),
    )
    return [{"scope": label, **aggregate(subset)} for label, subset in groups]


def priorities(rows):
    results = []
    groups = (
        ("BASE_25_YEARS", rows[-300:]),
        ("FIRST_38_WITHOUT_H60", [row for row in rows if row["h60"] is None]),
        ("ALL_50_YEARS", rows),
    )
    for group, subset in groups:
        for criterion in ("incomplete", "gap_sessions", "one_gap", "full_multi_source"):
            top = sorted(subset, key=lambda row: (-row[criterion], row["signal"]))[:5]
            for rank, row in enumerate(top, 1):
                results.append({
                    "scope": group, "criterion": criterion, "priority": rank,
                    **{field: row[field] for field in (
                        "signal", "return_month", "mask", "p", "x60", "single", "incomplete", "gap_sessions",
                        "one_gap", "many_gaps", "full_multi_source", "tail_min", "recover_le2_upper",
                        "recover_le5_upper", "h60_comparison_status",
                    )},
                })
    return results
