"""Концентрация на неизменных остатках при изменении комиссии"""

from dataclasses import dataclass
from fractions import Fraction

from .inputs import EXECUTIONS, FEES, MODELS, SCOPE, SNAPSHOTS
from .turnover import status


@dataclass(frozen=True)
class Point:
    date: str
    sid: str | None
    symbol: str | None
    value: int
    nav3: int
    units: int

    @property
    def rule(self):
        return "80" if self.sid is None else "10"

    @property
    def cap(self):
        return Fraction(4, 5) if self.sid is None else Fraction(1, 10)

    def nav(self, fee):
        return self.nav3 + (3 - fee) * self.units

    def slack(self, fee):
        return self.cap * self.nav(fee) - self.value

    def share(self, fee):
        return Fraction(self.value, self.nav(fee))

    def root(self):
        return Fraction(self.nav(0) - self.value / self.cap, self.units) if self.units else None


def make_points(model, dates, days, trades, positions):
    results = {}
    cumulative = 0
    for day in dates:
        cumulative += sum(trade.units for trade in trades.get((model, day), ()))
        balance = days[model, day]
        results[day, None] = Point(day, None, None, balance.equity, balance.nav, cumulative)
        for sid, position in positions.get((model, day), {}).items():
            results[day, sid] = Point(day, sid, position.symbol, position.value, balance.nav, cumulative)
    return results


def threshold_row(model, point, book):
    root = point.root()
    if point.slack(0) < 0:
        outcome = "BREACH_ALL"
    elif point.slack(50) > 0 or root is None:
        outcome = "PASS_ALL"
    elif root == 50:
        outcome = "TOUCH_AT_50"
    else:
        outcome = "PASS_THEN_BREACH"
    critical = root if root is not None and 0 <= root <= 50 else None
    return dict(
        scope=SCOPE, model=model, date=point.date, rule=point.rule, security_id=point.sid, symbol=point.symbol,
        fee_bp=critical, linear_root_bp=root, slack_0_micro=point.slack(0), slack_50_micro=point.slack(50),
        domain_outcome=outcome, status_at_threshold=status(book, critical, point.date)[0] if critical is not None else None,
    )


def share_comparisons(dates, points):
    comparisons = [(points[before, None], points[after, None])
                   for before, after in zip(dates, dates[1:]) if after not in EXECUTIONS]
    for start, end in zip(SNAPSHOTS[::2], SNAPSHOTS[1::2], strict=True):
        comparisons.extend((item, points[end, sid]) for (date, sid), item in points.items()
                           if date == start and sid is not None)
    return comparisons


def concentration_rows(dates, days, trades, positions, packages):
    details, summary, boundaries, growth = [], [], [], []
    for model in MODELS:
        book = packages[model]
        points = make_points(model, dates, days, trades, positions)
        comparisons = share_comparisons(dates, points)
        boundaries.extend(threshold_row(model, point, book) for point in points.values())
        for fee in FEES:
            low80, low10 = (min((point for point in points.values() if point.rule == rule),
                                key=lambda point: point.slack(fee)) for rule in ("80", "10"))
            over80, over10 = [], []
            key = dict(scope=SCOPE, model=model, fee_bp=fee)
            for point in points.values():
                value = point.slack(fee)
                state, failed = status(book, fee, point.date)
                known, _ = status(book, fee, point.date, include_signal=False)
                details.append(dict(
                    **key, date=point.date, rule=point.rule, security_id=point.sid, symbol=point.symbol,
                    value_micro=point.value, nav_micro=point.nav(fee), share=point.share(fee),
                    slack_micro=value, exceeds=value < 0, status=state, valuation_status=known,
                    first_failed_signal=failed,
                ))
                if value < 0:
                    (over80 if point.rule == "80" else over10).append(point)
            state, _ = status(book, fee)
            summary.append(dict(
                **key, status=state, days_over80=len(over80), dates_over80=" ".join(point.date for point in over80),
                worst80_date=low80.date, worst80_slack_micro=low80.slack(fee),
                issuer_days_over10=len(over10), dates_over10=" ".join(sorted({point.date for point in over10})),
                issuers_over10=" ".join(sorted({point.symbol for point in over10})),
                worst10_date=low10.date, worst10_issue=low10.sid, worst10_symbol=low10.symbol,
                worst10_slack_micro=low10.slack(fee),
            ))
            for before, after in comparisons:
                delta = after.share(fee) - before.share(fee)
                if delta > 0:
                    original = after.share(3) - before.share(3)
                    growth.append(dict(
                        **key, rule=after.rule, security_id=after.sid, symbol=after.symbol, first_date=before.date,
                        date=after.date, first_share=before.share(fee), last_share=after.share(fee), share_change=delta,
                        change_at_3=original, tariff_difference_in_change=delta - original,
                        status=status(book, fee, after.date)[0],
                    ))
    return {
        "limits.csv": summary, "limit_points.csv": details, "limit_thresholds.csv": boundaries,
        "concentration_growth.csv": growth,
    }
