"""Reconcile NAV and attribute the development pair's dollar gap on shared marks."""

from argparse import ArgumentParser
from collections import defaultdict
from decimal import Decimal, localcontext
import gzip
from hashlib import sha256
import json
from pathlib import Path


OUT = Path(__file__).resolve().parents[2] / 'research/completion/m04_kelly_pair'
SOURCE_SHA256 = '6f51728bc4c99b566b4ca28f73d5ffcb5c6e6c1cade8eb767e2eb7fe8e4f490f'
CASH_FIELDS = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd')


def account_days(ledger):
    notional, fees = defaultdict(Decimal), defaultdict(Decimal)
    marks = ledger['daily_common']
    dates = [row['date'] for row in marks]
    assert dates == sorted(set(dates))
    assert len(ledger['fills_common']) == ledger['fills_on_common_dates']
    for day, _, shares, price, fee in ledger['fills_common']:
        assert day != dates[0] and day in dates and Decimal(fee) >= 0
        notional[day] += Decimal(shares) * Decimal(price)
        fees[day] += Decimal(fee)

    values = []
    for row in marks:
        nav = Decimal(row['nav_usd'])
        stocks = Decimal(row['marked_positions_usd'])
        cash = sum(Decimal(row[field]) for field in CASH_FIELDS)
        assert nav == stocks + cash and nav > 0 and stocks >= 0
        values.append((nav, stocks, cash))
    assert values[0] == (100_000, 0, 100_000)

    days = []
    for day, before, after in zip(dates[1:], values, values[1:]):
        nav, stocks, cash = before
        next_nav, next_stocks, next_cash = after
        revaluation = next_stocks - stocks - notional[day]
        distributions = next_cash - cash + notional[day] + fees[day]
        change = next_nav - nav
        assert change == revaluation + distributions - fees[day]
        assert (stocks > 0 or revaluation == 0) and distributions >= 0
        days.append((day, stocks, stocks / nav, revaluation, distributions, fees[day], change))

    audit = ledger['accounting_full_own_trace']
    accrued = Decimal(audit['gross_distributions_usd']) + Decimal(audit['ending_receivables_usd'])
    assert sum(row[4] for row in days) == accrued
    assert sum(fees.values()) == Decimal(audit['fees_usd'])
    assert values[-1][0] == Decimal(audit['terminal_nav_usd'])
    return days


def usd(values):
    return {key: format(value, '.6f') for key, value in values.items()}


def analyze(source):
    control, candidate = source['predeclared_control_then_candidate']
    left, right = (account_days(source['ledgers'][name]) for name in (control, candidate))
    assert len(left) == len(right) == 253
    assert source['primary_ml_admitted'] is False
    total = defaultdict(Decimal)
    monthly = defaultdict(lambda: defaultdict(Decimal))
    both_invested = one_invested = 0
    for base, ml in zip(left, right):
        day, base_stocks, _, base_mark, base_cash, base_fee, base_nav_change = base
        ml_day, ml_stocks, _, ml_mark, ml_cash, ml_fee, ml_nav_change = ml
        assert day == ml_day
        exposure = sleeve = unpaired = Decimal(0)
        if base_stocks and ml_stocks:
            both_invested += 1
            base_return, ml_return = base_mark / base_stocks, ml_mark / ml_stocks
            exposure = (ml_stocks - base_stocks) * (ml_return + base_return) / 2
            sleeve = (ml_stocks + base_stocks) * (ml_return - base_return) / 2
        elif base_stocks or ml_stocks:
            one_invested += 1
            unpaired = ml_mark - base_mark
        difference = ml_nav_change - base_nav_change
        assert abs(exposure + sleeve + unpaired - (ml_mark - base_mark)) < Decimal('1e-40')
        parts = {'net': difference, 'securities_revaluation': ml_mark - base_mark,
                 'prior_stock_dollars': exposure, 'sleeve_revaluation_rate': sleeve,
                 'only_one_account_holds_securities': unpaired,
                 'accrued_cash_distributions': ml_cash - base_cash, 'commission': base_fee - ml_fee}
        assert difference == parts['securities_revaluation'] + parts['accrued_cash_distributions'] + parts['commission']
        for key, value in parts.items():
            monthly[day[:7]][key] += value
            total[key] += value

    assert total['net'] == Decimal(source['candidate_minus_control_terminal_nav_usd'])
    return {'source_sha256': SOURCE_SHA256, 'control': control, 'candidate': candidate,
            'first_mark': source['common_first_session'], 'last_mark': left[-1][0],
            'daily_changes': len(left), 'both_invested': both_invested, 'only_one_invested': one_invested,
            'neither_invested': len(left) - both_invested - one_invested,
            'mean_prior_equity_fraction': {
                name: format(sum(row[2] for row in days) / len(days), '.8f')
                for name, days in ((control, left), (candidate, right))},
            'candidate_minus_control_usd': usd(total),
            'by_mark_month_usd': {month: usd(parts) for month, parts in monthly.items()}}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Compare to the released attribution')
    args = parser.parse_args()
    payload = (OUT / 'result.json.gz').read_bytes()
    assert sha256(payload).hexdigest() == SOURCE_SHA256
    with localcontext() as money:
        money.prec = 50
        result = analyze(json.loads(gzip.decompress(payload)))
    report = OUT / 'nav_attribution.json'
    output = json.dumps(result, indent=2) + '\n'
    if args.check:
        assert report.read_text(encoding='utf-8') == output
    else:
        report.write_text(output, encoding='utf-8')


if __name__ == '__main__':
    main()
