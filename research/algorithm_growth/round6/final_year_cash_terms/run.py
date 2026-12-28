"""Reconcile dated nominal cash dividends in the 46 development windows."""

from argparse import ArgumentParser
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage import valuation_ceiling as baseline
from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.issuer_cash_terms_followup import run as terms_check


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.csv'
RESULT = HERE / 'result.json'
ROOT = baseline.aon.ROOT
HISTORICAL_SESSIONS = ROOT / 'data/long_history/market/sessions.csv'
SETTLEMENT_DATES = ROOT / 'research/completion/m06_settlement_extension/trade_dates.csv'
CNS = ROOT / 'research/stages/s04/calendar_addendum/cns_observations/daily.csv'
DTC_NOTICE = 'https://www.dtcc.com/-/media/Files/pdf/2021/12/20/16271-21.pdf'


def clearing_extension():
    tail = pd.DatetimeIndex(pd.read_csv(HISTORICAL_SESSIONS, usecols=['date'], parse_dates=['date']).date)
    tail = tail[(tail > '2021-12-31') & (tail <= '2022-01-04')]
    scheduled = pd.DatetimeIndex(pd.read_csv(SETTLEMENT_DATES, usecols=['trade_date'],
                                             parse_dates=['trade_date']).trade_date)
    expected = pd.DatetimeIndex(['2022-01-03', '2022-01-04'])
    assert tail.equals(expected) and tail.isin(scheduled).all()
    cns = pd.read_csv(CNS).set_index('date', verify_integrity=True)
    boundary = cns.loc[['2021-12-30', '2021-12-31', *expected.strftime('%Y-%m-%d')]]
    assert boundary.xnys_trading_session.eq(1).all()
    assert boundary.candidate_standard_equity_settlement_day.eq(1).all()
    assert boundary.observed_cns_rows.gt(0).all()
    return tuple(tail), boundary.observed_cns_rows.to_dict()


def coverage_inputs():
    aon = baseline.aon
    protocol, prior_marks, native_moves, parameters = aon.coverage_inputs()
    inputs = {**parameters, 'include_missing_hold_marks': False,
              'valuation_paths': (*prior_marks, aon.MARKS, baseline.early.MARKS,
                                  baseline.late.MARKS, baseline.latest.MARKS),
              'identity_path': (native_moves, aon.MOVE_TERMS)}
    return protocol, inputs


def audit():
    added_sessions, observed_cns_rows = clearing_extension()
    checked = terms_check.check_terms(TERMS, additional_sessions=added_sessions)
    count = sum(checked.values())
    assert count == 17
    protocol, inputs = coverage_inputs()
    coverage = baseline.aon.coverage
    before = coverage.run(ROOT, protocol, **inputs)
    after = coverage.run(ROOT, protocol, **{**inputs, 'additional_terms': (*inputs['additional_terms'], TERMS)})
    assert before['identity_transfers'] == after['identity_transfers']
    reference = json.loads(baseline.RESULT.read_text())
    for snapshot in (before, after):
        summary = snapshot['counts_by_layers']['continuity_and_cash']
        for field in ('possible_hold_missing_mark', 'off_roster_missing_trade_state'):
            assert summary['unique_missing_keys'][field] == reference['unique_missing_checks'][field]
    changes = compare(before, after, (TERMS.relative_to(ROOT).as_posix(),), count)
    rights = changes['unique_unresolved_rights']['possible_hold_unresolved_right']
    assert rights['before'] == reference['unique_missing_checks']['possible_hold_unresolved_right']
    assert rights['before'] - rights['after'] == count
    return {
        'previous_coverage_sha256': coverage.digest(baseline.RESULT),
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path) for path in
                          (TERMS, HISTORICAL_SESSIONS, SETTLEMENT_DATES, CNS, terms_check.NO_SETTLEMENT)},
        'trade_sessions_used_for_ex_date_only': [day.date().isoformat() for day in added_sessions],
        'year_end_clearing_notice': DTC_NOTICE,
        'year_end_observed_cns_rows': observed_cns_rows,
        'terms_by_ticker': checked,
        **changes,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
