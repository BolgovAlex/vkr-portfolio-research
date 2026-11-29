"""Audit one year of marks and recorded rights for the locked nVent child share."""

from argparse import ArgumentParser
import csv
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path

from research.algorithm_growth.round6.coverage.run import digest
from tools.s09.m03_long_all_events import NVT_DIVIDENDS, QUOTES, QUOTE_REPORT
from tools.s09.s04_economic_rights import RightsTape, SpinOff
from tools.s09.s04_locked_dividends import LockedDividend, LockedDividendTape
from tools.stage_close.s03 import ROOT
from tools.stage_close.s04_settlement import standard_settlement_date


HERE = Path(__file__).resolve().parent
APRIL = HERE / 'april.csv'
SESSIONS = ROOT / 'data/release_v1/market_inputs/sessions.csv'
CHILD = 'CUSIP.G6700G107'
ALIAS = f'{CHILD}:2018-05-01-LOCKED'
PARENT = 'CUSIP.G7S00T104'
START, END = (date(2018, 5, 1), date(2019, 4, 30))
PRIOR_END = date(2019, 4, 1)
CENT = Decimal('.01')
ARCHIVES = {
    'nasdaq': {
        'url': 'https://raw.githubusercontent.com/dieperdev/nasdaq-stock-data/0352380b59129a878249aedbb1723696c893f920/data/NVT.csv',
        'sha256': '9eda46c0c2fc348b8bd96e2aeeb37a972ce5ab82c2aef5ad37575027df9c4347',
        'date_format': '%m/%d/%Y',
    },
    'yahoo': {
        'url': 'https://raw.githubusercontent.com/dieperdev/yfinance-stock-data/a342efb774eb9ba994d553f735372ec04e944063/data/NVT.csv',
        'sha256': '2effe097c3fcbd1698f5c47b38b8a01e40e1bc147a69290765a17d26bb11b76d',
        'date_format': '%Y-%m-%d',
    },
}
OCC = 'https://www.miaxglobal.com/sites/default/files/alert-files/PNR_distribution_42946.pdf'
FUND = 'https://www.sec.gov/Archives/edgar/data/1100663/000119312519189479/d716467dncsr.htm'
Q1 = 'https://www.sec.gov/Archives/edgar/data/1720635/000172063519000019/nvent-2019033110q.htm'


def rows(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def decimal_field(raw):
    return Decimal(raw.replace('$', '').replace(',', ''))


def cents(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def read_raw(kind, path, archives=ARCHIVES, *, days=None):
    spec = archives[kind]
    assert digest(path) == spec['sha256']
    parsed = {}
    for line, row in enumerate(rows(path), 2):
        day = datetime.strptime(row['Date'], spec['date_format']).date()
        if days is not None and day not in days:
            continue
        close = decimal_field(row['Close'])
        low, high = decimal_field(row['Low']), decimal_field(row['High'])
        volume = int(decimal_field(row['Volume']))
        assert day not in parsed
        if low <= close <= high and close > 0 and volume > 0:
            parsed[day] = (line, cents(close), volume)
    return parsed


def verify_prices(trade_days, raw):
    assert digest(QUOTES) == json.loads(QUOTE_REPORT.read_text())['csv_sha256']
    older = {date.fromisoformat(row['date']): Decimal(row['nominal_close_usd'])
             for row in rows(QUOTES) if row['security_id'] == CHILD
             and row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'}
    before = tuple(day for day in trade_days if day <= PRIOR_END)
    assert tuple(sorted(older)) == before and older[PRIOR_END] == Decimal('27.50')
    recent = rows(APRIL)
    assert tuple(date.fromisoformat(row['date']) for row in recent) == trade_days[len(before):]
    prices = dict(older)
    volumes_equal, volumes_equal_after_rounding = 0, 0
    for row in recent:
        day = date.fromisoformat(row['date'])
        price = Decimal(row['nominal_close_usd'])
        assert row['security_id'] == CHILD and row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
        assert price > 0 and cents(price) == price
        assert Decimal(row['nasdaq_close_usd']) == Decimal(row['yahoo_close_usd']) == price
        for kind in ARCHIVES:
            line, volume = (int(row[f'{kind}_{field}']) for field in ('line', 'volume'))
            assert line > 1 and volume > 0
            if raw is not None:
                assert raw[kind][day] == (line, price, volume)
        prices[day] = price
        nasdaq_volume, yahoo_volume = (int(row[f'{kind}_volume']) for kind in ARCHIVES)
        volumes_equal += int(nasdaq_volume == yahoo_volume)
        volumes_equal_after_rounding += int((nasdaq_volume + 50) // 100 * 100 == yahoo_volume)
    if raw is not None:
        assert all(tape[PRIOR_END][1] == older[PRIOR_END] for tape in raw.values())
    return prices, len(older), volumes_equal, volumes_equal_after_rounding


def audit(nasdaq=None, yahoo=None):
    days = tuple(date.fromisoformat(row['session_date']) for row in rows(SESSIONS))
    assert days == tuple(sorted(set(days)))
    trade_days = tuple(day for day in days if START <= day <= END)
    raw = {'nasdaq': read_raw('nasdaq', nasdaq), 'yahoo': read_raw('yahoo', yahoo)} if nasdaq else None
    prices, prior_count, equal_volume_rows, rounded_volume_rows = verify_prices(trade_days, raw)
    declarations = (*NVT_DIVIDENDS, ('2019-04-17', '2019-05-03', Q1))
    records = ('2018-08-03', '2018-10-19', '2019-01-25', '2019-04-18')
    terms = []
    for (ex, pay, source), record in zip(declarations, records, strict=True):
        ex_day, record_day = date.fromisoformat(ex), date.fromisoformat(record)
        prior_day = days[days.index(ex_day) - 1]
        assert standard_settlement_date(prior_day, days) <= record_day < standard_settlement_date(ex_day, days)
        assert ex_day in prices
        terms.append(LockedDividend(ex_day, ALIAS, date.fromisoformat(pay), Decimal('.175'), source))
    tape = LockedDividendTape(RightsTape(spin_offs={(START, PARENT): SpinOff(ALIAS, 1, 1)}), tuple(terms))
    total = sum(term.amount_usd for term in tape.dividends)
    assert len(tape.blocked_cash_ids) == 4
    assert cents(Decimal(202498) / Decimal(7245)) == prices[END]
    return {
        'parent': PARENT, 'child': CHILD, 'distribution_terms_url': OCC,
        'start': str(START), 'end': str(END), 'sessions': len(prices),
        'existing_m03_marks': prior_count, 'matched_added_marks': len(prices) - prior_count,
        'equal_reported_volumes_in_added_marks': equal_volume_rows,
        'yahoo_equal_to_nasdaq_volume_rounded_to_100': rounded_volume_rows,
        'archives': ARCHIVES,
        'source_sha256': {path.relative_to(ROOT).as_posix(): digest(path)
                          for path in (APRIL, SESSIONS, QUOTES, QUOTE_REPORT)},
        'first_close_per_share_usd': str(prices[START]),
        'last_close_per_share_usd': str(prices[END]),
        'last_close_fund_value_control': {'url': FUND, 'shares': 7245, 'rounded_position_value_usd': 202498},
        'dividends': [{'ex_date': str(term.ex_date), 'record_date': record, 'pay_date': str(term.pay_date),
                       'amount_per_share_usd': str(term.amount_usd), 'source': term.source}
                      for term, record in zip(tape.dividends, records, strict=True)],
        'last_claims_per_share_usd': str(total),
        'last_child_economic_value_per_share_usd': str(prices[END] + total),
        'fourth_payment_after_end': tape.dividends[-1].pay_date > END,
        'available_cash_from_child_usd': '0',
        'added_execution_keys': 0,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--nasdaq', type=Path)
    parser.add_argument('--yahoo', type=Path)
    args = parser.parse_args()
    if (args.nasdaq is None) != (args.yahoo is None):
        parser.error('To check the raw archives, supply both --nasdaq and --yahoo')
    payload = json.dumps(audit(args.nasdaq, args.yahoo), indent=2) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
