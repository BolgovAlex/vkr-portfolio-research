"""Переоценка, риски и парные границы на общей сетке R48."""

import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r48.results.sol_2.sizing import (
    BUY_PER_CENT, CENT, FEE_PER_CENT, MASK_COUNT, MODELS, PAYOUTS, PER_USD, RULES, SCOPE, Inputs, digest, sizes,
)
from research.hq_reviews.r48.results.sol_2.valuation import Cut, Day, Risk, cut, day_values, prefix_risk, valuation


GROUP = ("model", "payout", "rule")
OUTCOMES = ("nav", "drawdown", "turnover")
PAIRS = (("H", "B"), ("H", "M"), ("B", "M"))
RISK_UNITS = {
    "drawdown": "fraction", "violation_days80": "sessions", "violation_days10": "sessions",
    "minimum_slack80": "USD", "minimum_slack10": "USD",
}
OUTCOME_UNITS = {"nav": "USD", "drawdown": "fraction", "turnover": "USD"}
PART_UNITS = {
    "removed_shares": "shares", "reserve_left": "USD", "extra_first_nominal": "USD", "extra_first_fee": "USD",
    "payout_cash_shift": "USD", "payout_rights_shift": "USD", "removed_second_nominal": "USD",
    "saved_second_fee": "USD",
}
CHANGE_MEASURES = ("violation_dates80", "violation_dates10", "worst_drawdown_date")
ENDPOINT_FIELDS = (
    *GROUP, "mask", "removed_shares", "reserve_left_usd", "cash_usd", "sales_due_usd",
    "rights_usd", "equity_usd", "nav_usd", "turnover_usd", "extra_first_nominal_usd",
    "extra_first_fee_usd", "payout_cash_shift_usd", "payout_rights_shift_usd",
    "removed_second_nominal_usd", "saved_second_fee_usd", "scope",
)
RISK_FIELDS = (
    *GROUP, "metric", "unit", "bound", "value", "mask", "worst_date", "peak_date", "peak_to_trough_sessions",
    "recovery_date", "underwater_sessions_observed", "issuer", "violation_dates", "scope",
)
PART_FIELDS = (*GROUP, "metric", "unit", "minimum", "minimum_mask", "maximum", "maximum_mask", "scope")
PAIR_FIELDS = (
    "pair", "payout", "rule", "metric", "unit", "at_mask_0", "minimum", "minimum_mask", "maximum",
    "maximum_mask", "strict_flips", "ties", "departures_from_tie", "flip_mask", "flip_shocks",
    "tie_mask", "tie_shocks", "departure_mask", "departure_shocks", "scope",
)
ROUND_FIELDS = (
    "model", "payout", "metric", "unit", "changed_masks", "minimum", "minimum_mask",
    "maximum", "maximum_mask", "scope",
)
CHANGE_FIELDS = ("model", "payout", "measure", "changed_masks", "witness_mask", "floor", "remainder", "scope")
DAILY_FIELDS = (
    *GROUP, "mask", "date", "cash_usd", "sales_due_usd", "rights_usd", "equity_usd", "nav_usd",
    "slack80_usd", "slack10_usd", "largest_issuer", "scope",
)
ORDER_FIELDS = (*GROUP, "mask", "security_id", "demand", "selected", "removed", "limit_cents", "scope")


def usd(value, scale=PER_USD):
    sign = "-" if value < 0 else ""
    whole, remainder = divmod(abs(value), scale)
    fractional = str(remainder).zfill(len(str(scale)) - 1).rstrip("0")
    return f"{sign}{whole}" + ("." + fractional if fractional else "")


def display(value, metric, unit):
    if unit == "fraction":
        return f"{value.numerator}/{value.denominator}"
    if unit == "USD":
        return usd(value, PER_USD * 10 if metric.startswith("minimum_slack") else PER_USD)
    return str(value)


@dataclass(frozen=True)
class Outcome:
    day: Day
    risk: Risk
    turnover: int
    cut: Cut
    bump: int
    leftover: int

    def outcome_metrics(self):
        return (self.day.nav, Fraction(self.risk.loss, self.risk.denominator), self.turnover)

    def risk_metrics(self):
        return (
            Fraction(self.risk.loss, self.risk.denominator),
            self.risk.violations80.bit_count(), self.risk.violations10.bit_count(),
            self.risk.slack80, self.risk.slack10,
        )

    def parts(self, payout_shift):
        return (
            self.cut.shares, self.leftover, self.bump * CENT, self.bump * FEE_PER_CENT,
            payout_shift, -payout_shift, self.cut.gross, self.cut.fee,
        )


def evaluate(sizing, books, offset, model, payout, rule, preliminary=None, cut_cache=None):
    book = books[model]
    choice = sizing.selected[model, payout, rule][offset]
    bump = sizing.extra_cents[model][offset]
    cost = bump * BUY_PER_CENT
    if cut_cache is None:
        removed = cut(book, sizing.orders[model], choice.quantities)
    else:
        removed = cut_cache.get(choice.quantities)
        if removed is None:
            removed = cut(book, sizing.orders[model], choice.quantities)
            cut_cache[choice.quantities] = removed
    last = len(book.archive) - 1
    closing = day_values(book, last, cost, payout, removed)
    pre = preliminary if preliminary is not None else prefix_risk(book, cost)
    risk = pre.advance(last, closing.nav, closing.equity, closing.largest, closing.issuer)
    turnover = sizing.initial_gross[model] + bump * CENT + book.second_gross - removed.gross
    return Outcome(closing, risk, turnover, removed, bump, choice.leftover)


@dataclass
class Extrema:
    minimum: object = None
    maximum: object = None
    minimum_mask: int = 0
    maximum_mask: int = 0

    def add(self, value, mask):
        if self.minimum is None or value < self.minimum:
            self.minimum, self.minimum_mask = value, mask
        if self.maximum is None or value > self.maximum:
            self.maximum, self.maximum_mask = value, mask

    def stamps(self, metric, unit):
        return dict(
            minimum=display(self.minimum, metric, unit), minimum_mask=self.minimum_mask,
            maximum=display(self.maximum, metric, unit), maximum_mask=self.maximum_mask,
        )


def _earlier(candidate, previous):
    if previous is None or (candidate.bit_count(), candidate) < (previous.bit_count(), previous):
        return candidate
    return previous


@dataclass
class PairStats:
    baseline: object
    bounds: Extrema
    flips: int = 0
    ties: int = 0
    departures: int = 0
    flip_mask: int | None = None
    tie_mask: int | None = None
    departure_mask: int | None = None

    def add(self, value, mask):
        self.bounds.add(value, mask)
        if value == 0:
            self.ties += 1
            if self.baseline != 0:
                self.tie_mask = _earlier(mask, self.tie_mask)
        elif self.baseline == 0:
            self.departures += 1
            self.departure_mask = _earlier(mask, self.departure_mask)
        elif (value > 0) != (self.baseline > 0):
            self.flips += 1
            self.flip_mask = _earlier(mask, self.flip_mask)


def _observe_changes(store, model, payout, floor, rest, mask):
    for measure, x, y in (
        ("violation_dates80", floor.risk.violations80, rest.risk.violations80),
        ("violation_dates10", floor.risk.violations10, rest.risk.violations10),
        ("worst_drawdown_date", floor.risk.bottom, rest.risk.bottom),
    ):
        key = (model, payout, measure)
        count, example = store[key]
        if x != y:
            store[key] = count + 1, _earlier(mask, example)


def _endpoint(model, payout, rule, mask, case, paid):
    row = case.day
    return dict(
        model=model, payout=payout, rule=rule, mask=mask, removed_shares=case.cut.shares,
        reserve_left_usd=usd(case.leftover), cash_usd=usd(row.cash), sales_due_usd=usd(row.sales_due),
        rights_usd=usd(row.rights), equity_usd=usd(row.equity), nav_usd=usd(row.nav), turnover_usd=usd(case.turnover),
        extra_first_nominal_usd=usd(case.bump * CENT), extra_first_fee_usd=usd(case.bump * FEE_PER_CENT),
        payout_cash_shift_usd=usd(paid), payout_rights_shift_usd=usd(-paid),
        removed_second_nominal_usd=usd(case.cut.gross), saved_second_fee_usd=usd(case.cut.fee), scope=SCOPE,
    )


@dataclass(frozen=True)
class Scan:
    endpoints: list
    risk: dict
    pairs: dict
    parts: dict
    rounding: dict
    round_counts: dict
    changes: dict


def scan(sizing, books):
    endpoints = []
    risk, parts, rounding = defaultdict(Extrema), defaultdict(Extrema), defaultdict(Extrema)
    round_counts = defaultdict(int)
    pairs = {}
    changes = defaultdict(lambda: (0, None))
    caches = {model: {} for model in MODELS}
    for offset, mask in enumerate(sizing.masks):
        cases = {}
        for model in MODELS:
            pre = prefix_risk(books[model], sizing.extra_cents[model][offset] * BUY_PER_CENT)
            for payout in PAYOUTS:
                paid = books[model].payout_shift[payout][-1]
                for rule in RULES:
                    case = evaluate(sizing, books, offset, model, payout, rule, pre, caches[model])
                    cases[model, payout, rule] = case
                    for metric, value in zip(RISK_UNITS, case.risk_metrics()):
                        risk[model, payout, rule, metric].add(value, mask)
                    for metric, value in zip(PART_UNITS, case.parts(paid)):
                        parts[model, payout, rule, metric].add(value, mask)
                    if mask in (0, MASK_COUNT - 1):
                        endpoints.append(_endpoint(model, payout, rule, mask, case, paid))

                floor, rest = (cases[model, payout, rule] for rule in RULES)
                for metric, x, y in zip(OUTCOMES, floor.outcome_metrics(), rest.outcome_metrics()):
                    key = (model, payout, metric)
                    rounding[key].add(y - x, mask)
                    round_counts[key] += x != y
                _observe_changes(changes, model, payout, floor, rest, mask)

        for left, right in PAIRS:
            for payout in PAYOUTS:
                for rule in RULES:
                    x = cases[left, payout, rule].outcome_metrics()
                    y = cases[right, payout, rule].outcome_metrics()
                    for metric, a, b in zip(OUTCOMES, x, y):
                        key = (f"{left}-{right}", payout, rule, metric)
                        if key not in pairs:
                            if mask != 0:
                                raise ValueError("the common-mask scan must begin with mask zero")
                            pairs[key] = PairStats(a - b, Extrema())
                        pairs[key].add(a - b, mask)
    return Scan(endpoints, risk, pairs, parts, rounding, round_counts, changes)


def trace(sizing, books, model, payout, rule, mask):
    offset = sizing.masks.index(mask)
    book = books[model]
    case = evaluate(sizing, books, offset, model, payout, rule)
    selected = sizing.selected[model, payout, rule][offset]
    key = dict(model=model, payout=payout, rule=rule, mask=mask)
    days = [
        day_values(book, i, case.bump * BUY_PER_CENT, payout, case.cut)
        for i in range(len(book.archive))
    ]
    daily = [
        dict(**key, date=day.date, cash_usd=usd(day.cash), sales_due_usd=usd(day.sales_due),
             rights_usd=usd(day.rights), equity_usd=usd(day.equity), nav_usd=usd(day.nav),
             slack80_usd=usd(8 * day.nav - 10 * day.equity, 10 * PER_USD),
             slack10_usd=usd(day.nav - 10 * day.largest, 10 * PER_USD), largest_issuer=day.issuer, scope=SCOPE)
        for day in days
    ]
    orders = [
        dict(**key, security_id=sid, demand=q, selected=n, removed=q - n, limit_cents=limit, scope=SCOPE)
        for (sid, q, limit), n in zip(sizing.orders[model], selected.quantities)
    ]
    return daily, orders, case


def _dates(book, flags):
    return "|".join(day.date for i, day in enumerate(book.archive) if flags & (1 << i)) or "NONE"


def risk_rows(result, sizing, books):
    rows = []
    for (model, payout, rule, metric), stat in result.risk.items():
        book = books[model]
        unit = RISK_UNITS[metric]
        for bound, mask, value in (
            ("MIN", stat.minimum_mask, stat.minimum), ("MAX", stat.maximum_mask, stat.maximum),
        ):
            daily, _, case = trace(sizing, books, model, payout, rule, mask)
            r = case.risk
            common = dict(
                model=model, payout=payout, rule=rule, metric=metric, unit=unit,
                bound=bound, value=display(value, metric, unit), mask=mask,
            )
            if metric == "drawdown":
                if r.loss:
                    observed_peak = daily[r.top]["nav_usd"]
                    peak = Fraction(observed_peak)
                    recovery = next(
                        (i for i in range(r.bottom + 1, len(daily)) if Fraction(daily[i]["nav_usd"]) >= peak), None,
                    )
                    rec_date = daily[recovery]["date"] if recovery is not None else "OPEN_AT_END"
                    duration = (recovery if recovery is not None else len(daily) - 1) - r.top
                else:
                    rec_date, duration = "NONE", 0
                rows.append(dict(
                    **common, worst_date=book.archive[r.bottom].date, peak_date=book.archive[r.top].date,
                    peak_to_trough_sessions=r.bottom - r.top, recovery_date=rec_date,
                    underwater_sessions_observed=duration, issuer="NOT_APPLICABLE", violation_dates="NOT_APPLICABLE",
                    scope=SCOPE,
                ))
            else:
                is_ten = metric.endswith("10")
                day = r.day10 if is_ten else r.day80
                flags = r.violations10 if is_ten else r.violations80
                rows.append(dict(
                    **common, worst_date=book.archive[day].date, peak_date="NOT_APPLICABLE",
                    peak_to_trough_sessions="NOT_APPLICABLE", recovery_date="NOT_APPLICABLE",
                    underwater_sessions_observed="NOT_APPLICABLE", issuer=r.issuer10 if is_ten else "NOT_APPLICABLE",
                    violation_dates=_dates(book, flags), scope=SCOPE,
                ))
    return rows


def _mask_fields(label, mask):
    return {
        f"{label}_mask": mask if mask is not None else "NONE",
        f"{label}_shocks": mask.bit_count() if mask is not None else "NONE",
    }


def pair_rows(result):
    return [
        dict(
            pair=pair, payout=payout, rule=rule, metric=metric, unit=OUTCOME_UNITS[metric],
            at_mask_0=display(stat.baseline, metric, OUTCOME_UNITS[metric]),
            **stat.bounds.stamps(metric, OUTCOME_UNITS[metric]),
            strict_flips=stat.flips, ties=stat.ties, departures_from_tie=stat.departures,
            **_mask_fields("flip", stat.flip_mask), **_mask_fields("tie", stat.tie_mask),
            **_mask_fields("departure", stat.departure_mask), scope=SCOPE,
        )
        for (pair, payout, rule, metric), stat in result.pairs.items()
    ]


def _change_rows(result, sizing, books):
    rows = []
    for model in MODELS:
        for payout in PAYOUTS:
            for measure in CHANGE_MEASURES:
                count, example = result.changes[model, payout, measure]
                values = []
                if example is not None:
                    for rule in RULES:
                        _, _, case = trace(sizing, books, model, payout, rule, example)
                        r = case.risk
                        values.append({
                            "violation_dates80": _dates(books[model], r.violations80),
                            "violation_dates10": _dates(books[model], r.violations10),
                            "worst_drawdown_date": books[model].archive[r.bottom].date,
                        }[measure])
                else:
                    values = ["NONE", "NONE"]
                rows.append(dict(
                    model=model, payout=payout, measure=measure, changed_masks=count,
                    witness_mask=example if example is not None else "NONE",
                    floor=values[0], remainder=values[1], scope=SCOPE,
                ))
    return rows


def _write(output, tables):
    output.mkdir(parents=True, exist_ok=False)
    digests = []
    for name, fields, rows in tables:
        path = output / name
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        digests.append(f"{digest(path.read_bytes())}  {name}\n")
    (output / "output.sha256").write_text("".join(digests), encoding="utf-8")


def path(root, model, payout, rule, mask):
    """Восстановить 23 строки и целые покупки для одного свидетельства."""
    source = Inputs(root)
    sizing = sizes(source, (mask,))
    books = valuation(source, sizing)
    daily, orders, _ = trace(sizing, books, model, payout, rule, mask)
    return daily, orders


def _tables(sizing, books, result):
    parts = [
        dict(model=model, payout=payout, rule=rule, metric=metric, unit=PART_UNITS[metric],
             **stat.stamps(metric, PART_UNITS[metric]), scope=SCOPE)
        for (model, payout, rule, metric), stat in result.parts.items()
    ]
    round_effect = [
        dict(model=model, payout=payout, metric=metric, unit=OUTCOME_UNITS[metric],
             changed_masks=result.round_counts[model, payout, metric],
             **stat.stamps(metric, OUTCOME_UNITS[metric]), scope=SCOPE)
        for (model, payout, metric), stat in result.rounding.items()
    ]
    return (
        ("endpoints.csv", ENDPOINT_FIELDS, result.endpoints),
        ("components.csv", PART_FIELDS, parts),
        ("risk_ranges.csv", RISK_FIELDS, risk_rows(result, sizing, books)),
        ("pairs.csv", PAIR_FIELDS, pair_rows(result)),
        ("rounding.csv", ROUND_FIELDS, round_effect),
        ("risk_changes.csv", CHANGE_FIELDS, _change_rows(result, sizing, books)),
    )


def run(root, output):
    source = Inputs(root)
    sizing = sizes(source)
    books = valuation(source, sizing)
    _write(output, _tables(sizing, books, scan(sizing, books)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--witness", nargs=4, metavar=("MODEL", "PAYOUT", "RULE", "MASK"))
    args = parser.parse_args()
    if args.witness:
        model, payout, rule, mask = args.witness
        daily, orders = path(args.root, model, payout, rule, int(mask))
        _write(args.output, (("daily.csv", DAILY_FIELDS, daily), ("orders.csv", ORDER_FIELDS, orders)))
    else:
        run(args.root, args.output)
