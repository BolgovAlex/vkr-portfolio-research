"""Audit a cumulative terms supplement on the fixed 46 development windows."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.ftv_2020 import run as fortive
from tools.data_foundation.s04_close_replay import SESSIONS
from tools.stage_close.s03 import ROOT


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.csv'
NEXT_SESSIONS = ROOT / 'research/completion/m06_settlement_extension/trade_dates.csv'


def audit():
    terms = pd.read_csv(TERMS, parse_dates=['date', 'record_date', 'pay_date'])
    sessions = pd.read_csv(SESSIONS, usecols=['session_date'], parse_dates=['session_date'])
    next_sessions = pd.read_csv(NEXT_SESSIONS, usecols=['trade_date'], parse_dates=['trade_date'])
    calendar_end = sessions.session_date.max()
    next_days = next_sessions.trade_date.loc[next_sessions.trade_date.gt(calendar_end)
                                               & next_sessions.trade_date.le(terms.record_date.max())]
    days = pd.DatetimeIndex(sessions.session_date).append(pd.DatetimeIndex(next_days))
    assert days.is_unique and days.is_monotonic_increasing
    record_indices = days.get_indexer(terms.record_date)
    lags = terms.date.lt('2017-09-05').astype(int) + 1
    assert (record_indices >= lags).all()
    assert terms.date.tolist() == days[record_indices - lags].tolist()
    assert terms.pay_date.ge(terms.record_date).all() and terms.amount_usd.gt(0).all()

    baseline = json.loads(fortive.BEFORE.read_text())
    prior_reference = fortive.HERE / 'result.json'
    prior = json.loads(prior_reference.read_text())
    assert prior['baseline_result_sha256'] == sha256(fortive.BEFORE.read_bytes()).hexdigest()
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    sources = (fortive.TERMS, TERMS)
    source_names = tuple(path.relative_to(ROOT).as_posix() for path in sources)
    after = coverage.run(ROOT, protocol, additional_terms=sources)
    assert after['source_sha256'][source_names[0]] == prior['additional_terms_sha256']
    effect = compare(baseline, after, source_names, len(terms) + prior['scheduled_payments_restored'])
    assert all(effect['window_gates'][key]['before'] == counts['after']
               for key, counts in prior['window_gates'].items())
    rights = effect.pop('unique_unresolved_rights')
    for key, counts in rights.items():
        assert counts['before'] == prior['unique_unresolved_rights'][key]['before']
        counts['after_fortive_2020'] = prior['unique_unresolved_rights'][key]['after']
    assert (rights['possible_hold_unresolved_right']['after_fortive_2020']
            - rights['possible_hold_unresolved_right']['after'] == len(terms))

    return {
        'baseline_result_sha256': prior['baseline_result_sha256'],
        'prior_result_sha256': sha256(prior_reference.read_bytes()).hexdigest(),
        'next_sessions_sha256': sha256(NEXT_SESSIONS.read_bytes()).hexdigest(),
        'additional_terms_sha256': after['source_sha256'][source_names[-1]],
        'added_terms_by_symbol': dict(sorted(Counter(terms.symbol).items())),
        'unique_unresolved_rights': rights,
        **effect,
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
