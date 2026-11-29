"""Audit published M03 issuer terms on the frozen S09 development windows."""

from argparse import ArgumentParser
import csv
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.issuer_cash_terms_followup import run as followup
from tools.stage_close.s04_settlement import standard_settlement_date


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.csv'
ROOT = followup.ROOT
M03 = ROOT / 'research/completion/m03_wide_development/long_actions/cash_terms_extended.csv'
REFERENCE = followup.HERE / 'result.json'


def check_terms():
    with M03.open(newline='') as stream:
        source = {(row['ex_date'], row['security_id']): row for row in csv.DictReader(stream)}
    with TERMS.open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    days = tuple(pd.read_csv(followup.SESSIONS, usecols=['session_date'],
                             parse_dates=['session_date']).session_date.dt.date)
    calendar = {day: index for index, day in enumerate(days)}
    closed = set(pd.read_csv(followup.NO_SETTLEMENT, parse_dates=['date']).date.dt.date)
    clearing = tuple(day for day in days if day not in closed)
    keys = {(row['date'], row['security_id']) for row in rows}
    assert len(rows) == len(keys)
    for row in rows:
        original = source[row['date'], row['security_id']]
        assert original['tier'] == row['evidence_grade'] == 'issuer_terms_with_dated_ex'
        assert row['source_url'] == original['primary_url']
        assert row['symbol'] == original['ticker'] and row['security_id'] == row['legal_security_id']
        assert all(row[key] == original[key] for key in ('record_date', 'pay_date', 'amount_usd'))
        assert Decimal(row['amount_usd']) > 0
        ex_day, record, pay = (date.fromisoformat(row[key]) for key in ('date', 'record_date', 'pay_date'))
        assert ex_day < record <= pay
        previous = days[calendar[ex_day] - 1]
        assert standard_settlement_date(previous, clearing) <= record < standard_settlement_date(ex_day, clearing), row
    return len(rows)


def audit():
    num_terms = check_terms()
    previous = json.loads(REFERENCE.read_text())
    bridge = followup.bridge
    prior = bridge.prior
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    cash = (prior.fortive.TERMS, prior.issuer.TERMS, followup.TERMS)
    valuation = (prior.M03, prior.COURT, prior.wiki_source.EARLY, bridge.cta.MARKS, bridge.two_archives.MARKS,
                 bridge.dated.MARKS)
    settings = {'valuation_paths': valuation, 'identity_path': bridge.MOVES}
    before = coverage.run(ROOT, protocol, additional_terms=cash, **settings)
    after = coverage.run(ROOT, protocol, additional_terms=(*cash, TERMS), **settings)
    assert after['identity_transfers'] == before['identity_transfers']
    changes = compare(before, after, (TERMS.relative_to(ROOT).as_posix(),), num_terms)
    for group in ('unique_unresolved_rights', 'window_gates'):
        assert all(counts['before'] == previous[group][key]['after'] for key, counts in changes[group].items())
    supporting = changes['unique_unresolved_rights']['possible_hold_unresolved_right']
    assert supporting['before'] - supporting['after'] == num_terms
    return {
        'previous_result_sha256': coverage.digest(REFERENCE),
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path)
                          for path in (M03, TERMS, followup.SESSIONS, followup.NO_SETTLEMENT)},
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
