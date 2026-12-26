"""Оборот с оценкой выхода, парные вклады и границы порядка"""

from fractions import Fraction
from typing import Any

from .cycle import build_cycles, decompose, summarize
from .inputs import ASSESSMENT, CENT, EXECUTIONS, FEES, LAST, MODELS, PAIRS, SCOPE, check


def rate_sign(value):
    return "FIRST_HIGHER" if value > 0 else "SECOND_HIGHER" if value < 0 else "TIE"


def turnover_record(model, fee, days, trades, terminal) -> dict[str, Any]:
    nominal_first, nominal_second = (sum(x.nominal for x in trades[model, day].values()) for day in EXECUTIONS)
    v1, v2 = (days[model, fee, day].nav + fee * (gross // CENT)
              for day, gross in zip(EXECUTIONS, (nominal_first, nominal_second), strict=True))
    last = days[model, fee, LAST]
    exit_value = sum(holding.nominal for holding in terminal[model].values())
    exit_cost = fee * (exit_value // CENT)
    first, second, extra = Fraction(nominal_first, v1), Fraction(nominal_second, v2), Fraction(exit_value, last.nav)
    return dict(
        scope=SCOPE, assessment=ASSESSMENT, model=model, fee_bp=fee, status=last.status,
        first=first, second=second, before=first + second, extra=extra, after=first + second + extra,
        first_micro=nominal_first, second_micro=nominal_second, exit_micro=exit_value,
        first_pre_micro=v1, second_pre_micro=v2, nav_mark_micro=last.nav, exit_cost_micro=exit_cost,
        past_cost_micro=fee * ((nominal_first + nominal_second) // CENT),
        nav_after_exit_assessment_micro=last.nav - exit_cost,
    )


def concentration_record(model, fee, dates, days, holdings):
    last = days[model, fee, LAST]
    ordered = sorted(holdings.items(), key=lambda item: (-item[1].nominal, item[0]))
    above = [holding for _, holding in ordered if 10 * holding.nominal > last.nav]
    above_value = sum(holding.nominal for holding in above)
    past = [date for date in dates[:-1] if 5 * days[model, fee, date].equity > 4 * days[model, fee, date].nav]
    return dict(
        scope=SCOPE, assessment=ASSESSMENT, model=model, fee_bp=fee, status=last.status, date=LAST,
        nav_mark_micro=last.nav, equity_micro=last.equity, equity_share=Fraction(last.equity, last.nav),
        largest_symbol=ordered[0][1].symbol, largest_share=Fraction(ordered[0][1].nominal, last.nav),
        count_above10=len(above), symbols_above10=" ".join(holding.symbol for holding in above),
        exit_nominal_of_issues_above10_micro=above_value, share_of_exit_above10=Fraction(above_value, last.equity),
        share_of_nav_above10=Fraction(above_value, last.nav), earlier_days_above80=len(past),
        earlier_dates_above80=" ".join(past),
    )


def pair_records(model, reference, fee, records, terminal, marks):
    left, right = records[model, fee], records[reference, fee]
    key = dict(scope=SCOPE, assessment=ASSESSMENT, pair=f"{model}-{reference}", fee_bp=fee,
               status="FIXED" if left["status"] == right["status"] == "FIXED" else "PRO_FORMA")
    before = left["before"] - right["before"]
    extra = left["extra"] - right["extra"]
    after = left["after"] - right["after"]
    delta = dict(**key, before=before, extra=extra, after=after, sign_before=rate_sign(before),
                 sign_after=rate_sign(after), reversal=before * after < 0)
    a, b = Fraction(1, left["nav_mark_micro"]), Fraction(1, right["nav_mark_micro"])
    l_hold, r_hold = terminal[model], terminal[reference]
    issues = []
    for sid in sorted(l_hold.keys() | r_hold.keys()):
        l_value = l_hold[sid].nominal if sid in l_hold else 0
        r_value = r_hold[sid].nominal if sid in r_hold else 0
        group = "COMMON" if sid in l_hold and sid in r_hold else "LEFT_ONLY" if sid in l_hold else "RIGHT_ONLY"
        nominal_effect = (l_value - r_value) * (a + b) / 2
        denominator_effect = Fraction(l_value + r_value, 2) * (a - b)
        total = l_value * a - r_value * b
        check(total == nominal_effect + denominator_effect, f"не сходится вклад {model}-{reference} {sid}")
        issues.append(dict(
            **key, security_id=sid, symbol=marks[sid][0], membership=group,
            left_exit_micro=l_value, right_exit_micro=r_value, nominal_effect=nominal_effect,
            denominator_effect=denominator_effect, extra_difference=total,
        ))
    issues.sort(key=lambda row: (-abs(row["extra_difference"]), row["security_id"]))
    for i, row in enumerate(issues, 1):
        row["rank_absolute"] = i
    sources = []
    for membership in ("COMMON", "LEFT_ONLY", "RIGHT_ONLY"):
        selected = [row for row in issues if row["membership"] == membership]
        sources.append(dict(
            **key, membership=membership, issues=len(selected),
            nominal_effect=sum(row["nominal_effect"] for row in selected),
            denominator_effect=sum(row["denominator_effect"] for row in selected),
            extra_difference=sum(row["extra_difference"] for row in selected),
        ))
    check(after == before + extra and extra == sum(row["extra_difference"] for row in sources),
          f"не сходятся парные вклады {model}-{reference}")
    delta["top3_symbols"] = " ".join(row["symbol"] for row in issues[:3])
    return delta, issues, sources


def difference_enclosure(left, right, nominal, capital):
    """Границы разности двух дробей с положительными аффинными знаменателями"""
    numerators = [l[nominal] * r[capital] - r[nominal] * l[capital] for l, r in zip(left, right, strict=True)]
    denominators = [l[capital] * r[capital] for l, r in zip(left, right, strict=True)]
    corners = [Fraction(n, d) for n in numerators for d in denominators]
    return min(corners), max(corners)


def ordering_rows(records):
    rows = []
    for left, right in PAIRS:
        l, r = ([records[model, fee] for fee in (0, 50)] for model in (left, right))
        second = difference_enclosure(l, r, "second_micro", "second_pre_micro")
        extra = difference_enclosure(l, r, "exit_micro", "nav_mark_micro")
        first = l[0]["first"] - r[0]["first"]
        before_low, before_high = first + second[0], first + second[1]
        after_low, after_high = before_low + extra[0], before_high + extra[1]
        sign_before = rate_sign(before_low) if before_low > 0 or before_high < 0 else "UNRESOLVED"
        sign_after = rate_sign(after_low) if after_low > 0 or after_high < 0 else "UNRESOLVED"
        rows.append(dict(
            scope=SCOPE, assessment=ASSESSMENT, pair=f"{left}-{right}", fee_bp_low=0, fee_bp_high=50,
            before_low=before_low, before_high=before_high, after_low=after_low, after_high=after_high,
            sign_before=sign_before, sign_after=sign_after,
            reversal_everywhere={sign_before, sign_after} == {"FIRST_HIGHER", "SECOND_HIGHER"},
            status_fee_0="FIXED" if l[0]["status"] == r[0]["status"] == "FIXED" else "PRO_FORMA",
            status_fee_50="FIXED" if l[1]["status"] == r[1]["status"] == "FIXED" else "PRO_FORMA",
        ))
    return rows


def calculate(dates, days, trades, terminal, marks):
    cycles = build_cycles(trades, terminal, marks)
    rows = ("turnover", "turnover_pairs", "pair_issues", "pair_sources", "terminal_concentration",
            "cycle_issues", "cycle_totals")
    tables = {name + ".csv": [] for name in rows}
    records = {}
    for fee in FEES:
        for model in MODELS:
            row = turnover_record(model, fee, days, trades, terminal)
            records[model, fee] = row
            tables["turnover.csv"].append(row)
            tables["terminal_concentration.csv"].append(concentration_record(model, fee, dates, days, terminal[model]))
            detailed = [decompose(item, row["first_pre_micro"], row["second_pre_micro"], row["nav_mark_micro"])
                        for item in cycles[model]]
            key = dict(scope=SCOPE, assessment=ASSESSMENT, model=model, fee_bp=fee, status=row["status"])
            tables["cycle_issues.csv"].extend(dict(**key, **item) for item in detailed)
            totals = summarize(detailed, row["after"])
            check(totals["cycle_micro"] == row["first_micro"] + row["second_micro"] + row["exit_micro"],
                  f"расходятся нормирование и полный номинал {model} {fee}")
            tables["cycle_totals.csv"].append(dict(**key, **totals))
        for left, right in PAIRS:
            delta, issues, sources = pair_records(left, right, fee, records, terminal, marks)
            tables["turnover_pairs.csv"].append(delta)
            tables["pair_issues.csv"].extend(issues)
            tables["pair_sources.csv"].extend(sources)
    tables["ordering_bounds.csv"] = ordering_rows(records)
    return tables
