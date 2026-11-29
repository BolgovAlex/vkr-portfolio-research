"""Recheck the released development windows with four dated Fortive rights."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.coverage.cash_effect import compare
from tools.data_foundation.s04_close_replay import SESSIONS
from tools.stage_close.s03 import ROOT


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.csv'
BEFORE = coverage.HERE / 'result.json'


def audit():
    terms = pd.read_csv(TERMS, parse_dates=['date', 'declared_on', 'record_date', 'pay_date'])
    sessions = pd.DatetimeIndex(pd.read_csv(SESSIONS, usecols=['session_date'], parse_dates=['session_date'])
                                ['session_date'])
    assert sessions.is_unique and sessions.is_monotonic_increasing
    assert len(terms) == 4 and terms.security_id.eq('CUSIP.34959J108').all()
    assert terms.date.dt.year.eq(2020).all() and terms.amount_usd.eq(0.07).all()
    assert terms.declared_on.lt(terms.date).all() and terms.pay_date.ge(terms.record_date).all()
    record_indices = sessions.get_indexer(terms.record_date)
    assert (record_indices > 0).all() and terms.date.tolist() == sessions[record_indices - 1].tolist()

    before = json.loads(BEFORE.read_text())
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    after = coverage.run(ROOT, protocol, additional_terms=(TERMS,))
    extra_source = TERMS.relative_to(ROOT).as_posix()
    return {
        'baseline_result_sha256': sha256(BEFORE.read_bytes()).hexdigest(),
        'additional_terms_sha256': after['source_sha256'][extra_source],
        **compare(before, after, (extra_source,), len(terms)),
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
