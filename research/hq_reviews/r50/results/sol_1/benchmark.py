"""Январский индекс и вклад исходного состава трех книг"""

from dataclasses import dataclass
from fractions import Fraction

from .inputs import CENT, MODELS, MONEY, POINTS, SCOPE, check
from .scale import ONE, ZERO, drawdown, logarithm, variance, volatility_pct


INDEX_WEIGHT = Fraction(1, 20)
INDEX_CASH = Fraction(1, 5)


@dataclass(frozen=True)
class Contribution:
    date: str
    sid: str
    price: Fraction
    rights: Fraction

    @property
    def total(self):
        return self.price + self.rights


def opening_holdings(model, fills, active, opening, cents):
    rows = [deal for deal in fills if deal.execution == POINTS[1]]
    check(rows and all(deal.held == 0 and deal.qty > 0 and deal.sid in cents and deal.cents == cents[deal.sid]
                       for deal in rows), "другой исходный состав или цена первых покупок", (model,))
    partial = {deal.sid: deal.qty for deal in rows}
    holdings = {sid: partial.get(sid, 0) for sid in active}
    check(opening.equity == sum(deal.notional for deal in rows) and opening.pending == opening.rights == 0
          and opening.nav + sum(deal.fee for deal in rows) == 100_000 * MONEY,
          "не сходятся первые исполнения и стартовая январская оценка", (model,))
    return holdings


def explain_portfolio(model, dates, path, active, holdings, cents, cumulative_rates, index):
    opening = path[0]
    exposure = {sid: Fraction(holdings[sid], opening.nav) for sid in active}
    index_exposure = {sid: INDEX_WEIGHT / (cents[dates[0]][sid] * CENT) for sid in active}
    weights = {sid: exposure[sid] * cents[dates[0]][sid] * CENT for sid in active}
    gap = {sid: exposure[sid] - index_exposure[sid] for sid in active}
    key = dict(scope=SCOPE, model=model)
    daily, by_issue_day, by_date = [], [], []
    previous = {sid: Contribution(dates[0], sid, ZERO, ZERO) for sid in active}
    levels = []
    for day, book in zip(dates, path, strict=True):
        prices = cents[day]
        rights = cumulative_rates[day]
        equity = sum(holdings[sid] * prices[sid] * CENT for sid in active)
        outside = opening.cash + sum(holdings[sid] * rights[sid] for sid in active)
        check((book.equity, book.cash + book.pending + book.rights) == (equity, outside),
              "январские позиции и права расходятся со счетом", (model, day))
        contributions = {
            sid: Contribution(day, sid, gap[sid] * (prices[sid] - cents[dates[0]][sid]) * CENT,
                              gap[sid] * rights[sid])
            for sid in active
        }
        change = [
            Contribution(day, sid, contributions[sid].price - previous[sid].price,
                         contributions[sid].rights - previous[sid].rights)
            for sid in active
        ]
        level = Fraction(book.nav, opening.nav)
        accumulated_gap = level - index[day]
        check(sum(item.total for item in contributions.values()) == accumulated_gap,
              "не сходится разложение разницы с индексом", (model, day))
        driver = max(change, key=lambda item: abs(item.total))
        combined = Contribution(day, "", sum((item.price for item in change), ZERO),
                                sum((item.rights for item in change), ZERO))
        daily.append(dict(**key, date=day, level=level, index_level=index[day], accumulated_gap=accumulated_gap,
                          price_daily=combined.price, rights_daily=combined.rights, gap_change=combined.total,
                          largest_abs_issue=driver.sid if driver.total else None, largest_abs_issue_change=driver.total))
        levels.append(level)
        if day > dates[0]:
            by_issue_day.extend(change)
            by_date.append(combined)
        previous = contributions

    issues = [dict(
        **key, security_id=sid, quantity=holdings[sid], start_cents=cents[dates[0]][sid],
        start_weight=weights[sid], start_weight_gap=weights[sid] - INDEX_WEIGHT,
        price_contribution=previous[sid].price, rights_contribution=previous[sid].rights,
        total_contribution=previous[sid].total,
    ) for sid in active]
    drivers = []
    for axis, entries in (("ISSUE_TERMINAL", tuple(previous.values())), ("DATE", by_date), ("ISSUE_DAY", by_issue_day)):
        for side, select in (("MAX", max), ("MIN", min)):
            item = select(entries, key=lambda entry: entry.total)
            drivers.append(dict(**key, axis=axis, side=side, date=item.date, security_id=item.sid or None,
                                price_contribution=item.price, rights_contribution=item.rights, contribution=item.total))
    return tuple(levels), daily, issues, drivers


def describe(series, dates, levels, weights):
    deepest = drawdown(levels)
    sample_variance = variance(levels)
    return dict(
        scope=SCOPE, series=series, start=dates[0], end=dates[-1], levels=len(dates),
        initial_cash_share=weights[0], initial_equity_share=weights[1], growth=levels[-1] - 1,
        log_growth=logarithm(levels[-1]), max_drawdown=deepest.size, peak=dates[deepest.peak],
        trough=dates[deepest.trough], recovery=dates[deepest.recovery] if deepest.recovery is not None else None,
        daily_variance=sample_variance, daily_vol_pct=volatility_pct(sample_variance),
    )


def build_benchmarks(dates, levels, trades, market):
    active, cents, rates = market
    dates = dates[1:22]
    index_rows = []
    index = {}
    cumulative = {}
    running = {sid: 0 for sid in active}
    for day in dates:
        running = {sid: running[sid] + rates[day][sid] for sid in active}
        cumulative[day] = running
        price = sum(INDEX_WEIGHT * Fraction(cents[day][sid], cents[dates[0]][sid]) for sid in active)
        claims = sum(INDEX_WEIGHT * Fraction(running[sid], cents[dates[0]][sid] * CENT) for sid in active)
        index[day] = price + claims + INDEX_CASH
        index_rows.append(dict(
            scope=SCOPE, date=day, price_level=price, price_change=price - len(active) * INDEX_WEIGHT,
            cumulative_rights=claims, index_cash_level=INDEX_CASH, index_level=index[day], cash_benchmark_level=ONE,
        ))
    summary, daily, issues, drivers = [], [], [], []
    for model in MODELS:
        path = levels[model][1:22]
        base = path[0]
        holdings = opening_holdings(model, trades[model], active, base, cents[dates[0]])
        normalized, by_date, by_issue, extremes = explain_portfolio(
            model, dates, path, active, holdings, cents, cumulative, index,
        )
        weights = Fraction(base.cash, base.nav), Fraction(base.equity, base.nav)
        summary.append(describe(model, dates, normalized, weights))
        daily.extend(by_date)
        issues.extend(by_issue)
        drivers.extend(extremes)
    summary.append(describe("EQUAL", dates, tuple(index.values()), (INDEX_CASH, len(active) * INDEX_WEIGHT)))
    summary.append(describe("CASH", dates, (ONE,) * len(dates), (ONE, ZERO)))
    return {
        "index_path.csv": index_rows, "benchmarks.csv": summary, "date_contributions.csv": daily,
        "issue_contributions.csv": issues, "drivers.csv": drivers,
    }
