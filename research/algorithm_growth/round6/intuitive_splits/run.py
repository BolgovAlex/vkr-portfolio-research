"""Verify the two Intuitive Surgical forward splits against the frozen valuation tape."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal, localcontext
import json
from pathlib import Path

import pandas as pd

from integration import corporate_events_i1 as ledger
from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.later_issuer_terms import run as later
from tools.data_foundation import s04_close_replay as native


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.csv'
ROOT = later.ROOT


def arithmetic_witnesses(terms_path=TERMS, *, archive_path=None):
    bridge = later.followup.bridge
    events = pd.read_csv(terms_path, dtype=str).to_dict('records')
    days = tuple(pd.read_csv(native.SESSIONS, usecols=['session_date'], parse_dates=['session_date']).session_date.dt.date)
    native_marks, actions, *_ = native.load_inputs(False)
    archive = pd.read_csv(archive_path or bridge.dated.MARKS, dtype=str).to_dict('records')
    dated_marks = {(row['date'], row['security_id']): row for row in archive}
    witness = []
    for row in events:
        issue = row['security_id']
        day = date.fromisoformat(row['date'])
        previous = days[days.index(day) - 1]
        before = Decimal(str(native_marks.at[(pd.Timestamp(previous), issue), 'nominal_close_candidate_usd']))
        initial_moment = ledger.Moment(previous, ledger.Phase.CLOSE)
        assert before > 0 and actions[day][issue].basis_failure and not actions[day][issue].cash_failure
        mark = dated_marks[row['date'], issue]
        assert mark['scope'] == 'valuation_only' and mark['execution_allowed'] == 'False'
        following = Decimal(mark['nominal_close_usd'])
        initial = ledger.Price(before, ledger.PriceBasis.NOMINAL,
                               ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'conditional S04 mark', initial_moment),
                               observed_at=initial_moment)
        book = ledger.Ledger([ledger.Instrument(issue, row['symbol'])], cash=0, positions={issue: 1},
                             marks={issue: initial}, as_of=initial_moment)
        ratio = Decimal(row['ratio'])
        moment = ledger.Moment(day, ledger.Phase.BEFORE_OPEN)
        book.apply(ledger.Split(event_id=f'split:{day}', when=moment, instrument_id=issue, ratio=ratio,
                                evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED, row['source_url'], moment)))
        assert book.state.positions[issue] == ratio
        with localcontext() as context:
            context.prec = 50  # Точность проводок и оценки Ledger
            assert book.state.marks[issue].value == before / ratio
            # Деление цены при дроблении 3:1 округляет последний разряд Decimal
            assert before.next_minus() <= book.valuation().total <= before.next_plus()
        close = ledger.Moment(day, ledger.Phase.CLOSE)
        market_evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'archival nominal mark', close)
        new_mark = ledger.Price(following, ledger.PriceBasis.NOMINAL, market_evidence, observed_at=close)
        book.apply(ledger.SetMark(event_id=f'mark:{day}', when=close, evidence=market_evidence,
                                  instrument_id=issue, price=new_mark))
        assert book.valuation().total == ratio * following and book.state.cash == 0
        witness.append({'date': str(day), 'shares_before': '1', 'shares_after': str(ratio),
                        'prior_close_per_share_usd': str(before), 'close_per_share_usd': str(following),
                        'position_close_usd': str(book.valuation().total)})
    return witness


def audit():
    witnesses = arithmetic_witnesses()
    followup = later.followup
    bridge = followup.bridge
    prior = bridge.prior
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    previous_file = later.HERE / 'result.json'
    previous = json.loads(previous_file.read_text())
    cash = (prior.fortive.TERMS, prior.issuer.TERMS, followup.TERMS, later.reused.TERMS, later.TERMS)
    valuation = (prior.M03, prior.COURT, prior.wiki_source.EARLY, bridge.cta.MARKS, bridge.two_archives.MARKS,
                 bridge.dated.MARKS)
    settings = {'valuation_paths': valuation, 'identity_path': bridge.MOVES, 'additional_terms': cash}
    before = coverage.run(ROOT, protocol, **settings)
    after = coverage.run(ROOT, protocol, split_terms=TERMS, **settings)
    assert after['identity_transfers'] == before['identity_transfers']
    change = compare(before, after, (TERMS.relative_to(ROOT).as_posix(),), 0)
    del change['scheduled_payments_restored']
    for group in ('unique_unresolved_rights', 'window_gates'):
        assert all(counts['before'] == previous[group][key]['after'] for key, counts in change[group].items())
    rights = change['unique_unresolved_rights']['possible_hold_unresolved_right']
    assert rights['before'] - rights['after'] == len(witnesses)
    return {
        'previous_result_sha256': coverage.digest(previous_file),
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path)
                          for path in (TERMS, bridge.dated.MARKS, native.SESSIONS)},
        'nominal_inventory_witnesses': witnesses,
        **change,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(), indent=2) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
