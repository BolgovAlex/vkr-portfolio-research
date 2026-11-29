"""Reconcile issuer cash terms with dated settlement on the frozen S09 development windows."""

from argparse import ArgumentParser
from collections import Counter
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.coverage.identity import IdentityBridge
from research.algorithm_growth.round6.identity_bridge import run as bridge
from tools.data_foundation.s04_close_replay import SESSIONS
from tools.stage_close.s04_settlement import standard_settlement_date
from tools.stage_close.s03 import ROOT


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.csv'
NASDAQ = ROOT / 'data/release_v1/prices/raw/nasdaq_div_AVGO.json'
BEFORE = bridge.HERE / 'result.json'
NO_SETTLEMENT = HERE / 'no_settlement.csv'


def check_terms(terms_path=TERMS, *, additional_sessions=()):
    table = pd.read_csv(terms_path, dtype={'amount_usd': str}, parse_dates=['date', 'record_date', 'pay_date'])
    dates = pd.DatetimeIndex(pd.read_csv(SESSIONS, usecols=['session_date'], parse_dates=['session_date']).session_date)
    if additional_sessions:
        assert min(additional_sessions) > dates[-1]
        dates = dates.append(pd.DatetimeIndex(additional_sessions))
    assert dates.is_unique and dates.is_monotonic_increasing
    closed = pd.read_csv(NO_SETTLEMENT, parse_dates=['date'])
    assert closed.date.is_unique and closed.date.isin(dates).all() and closed.source_url.str.startswith('https://').all()
    clearing = tuple(d.date() for d in dates[~dates.isin(closed.date)])
    assert not table.duplicated(['date', 'legal_security_id']).any()
    assert table.pay_date.ge(table.record_date).all() and table.source_url.str.startswith('https://').all()
    assert table.date.isin(dates).all() and table.record_date.isin(dates).all() and table.date.lt(table.record_date).all()
    nasdaq_dates = {}
    if table.symbol.eq('AVGO').any():
        raw = json.loads(NASDAQ.read_text())
        for row in raw['data']['dividends']['rows']:
            day = datetime.strptime(row['exOrEffDate'], '%m/%d/%Y').date()
            nasdaq_dates.setdefault(day, []).append(row)

    moves = IdentityBridge.read(bridge.MOVES)
    for row in table.itertuples(index=False):
        day = row.date.date()
        assert moves.issue(day, row.security_id) == row.legal_security_id
        record = row.record_date.date()
        previous = dates[dates.get_loc(row.date) - 1].date()
        assert standard_settlement_date(previous, clearing) <= record < standard_settlement_date(day, clearing), row
        if row.symbol == 'AVGO':
            (event,) = nasdaq_dates[day]
            assert event['currency'] == 'USD' and event['type'] == 'Cash'
            assert Decimal(row.amount_usd) == Decimal(event['amount'].removeprefix('$')) > 0
            assert row.record_date.strftime('%m/%d/%Y') == event['recordDate']
            assert row.pay_date.strftime('%m/%d/%Y') == event['paymentDate']
        else:
            assert Decimal(row.amount_usd) > 0
    return dict(sorted(Counter(table.symbol).items()))


def audit():
    terms_by_ticker = check_terms()
    num_terms = sum(terms_by_ticker.values())
    expected = json.loads(BEFORE.read_text())
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    prior = bridge.prior
    cash = (prior.fortive.TERMS, prior.issuer.TERMS)
    valuation = (prior.M03, prior.COURT, prior.wiki_source.EARLY, bridge.cta.MARKS, bridge.two_archives.MARKS,
                 bridge.dated.MARKS)
    settings = {'valuation_paths': valuation, 'identity_path': bridge.MOVES}
    before = coverage.run(ROOT, protocol, additional_terms=cash, **settings)
    assert before['origin_windows'] == expected['windows']
    assert bridge.coverage_totals(before) == expected['coverage_after_identity_only']
    after = coverage.run(ROOT, protocol, additional_terms=(*cash, TERMS), **settings)
    assert after['identity_transfers'] == before['identity_transfers']
    changes = compare(before, after, (TERMS.relative_to(ROOT).as_posix(),), num_terms)
    assert num_terms == (changes['unique_unresolved_rights']['possible_hold_unresolved_right']['before']
                         - changes['unique_unresolved_rights']['possible_hold_unresolved_right']['after'])
    return {
        'previous_result_sha256': coverage.digest(BEFORE),
        'terms_by_ticker': terms_by_ticker,
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path)
                          for path in (TERMS, NASDAQ, bridge.MOVES, SESSIONS, NO_SETTLEMENT)},
        **changes,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
