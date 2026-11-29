"""Replay a retained Pentair lot across the S09 windows exposed to the nVent distribution."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

import pandas as pd

from integration import corporate_events_i1 as ledger
from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.later_issuer_terms import run as later
from research.algorithm_growth.round6.nvent_year import run as nvent
from tools.data_foundation import s04_close_replay as native
from tools.data_foundation import s04_replay_continuity as continuity


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'parent_terms.csv'
ROOT = later.ROOT
PARENT, CHILD = nvent.PARENT, nvent.CHILD
EX = nvent.START
DISTRIBUTION_DATE = date(2018, 4, 30)


def inputs():
    followup = later.followup
    checked = followup.check_terms(TERMS)
    parent_terms = nvent.rows(TERMS)
    assert checked == {'PNR': len(parent_terms)}
    child_reference = nvent.HERE / 'result.json'
    child_terms = json.loads(child_reference.read_text())['dividends']

    terms = [(date.fromisoformat(row['date']), PARENT, date.fromisoformat(row['pay_date']),
              Decimal(row['amount_usd']), row['source_url']) for row in parent_terms]
    terms.extend((date.fromisoformat(row['ex_date']), CHILD, date.fromisoformat(row['pay_date']),
                  Decimal(row['amount_per_share_usd']), row['source']) for row in child_terms)
    quote_sha = json.loads(nvent.QUOTE_REPORT.read_text())['csv_sha256']
    assert coverage.digest(nvent.QUOTES) == quote_sha
    prices = {(date.fromisoformat(row['date']), row['security_id']): Decimal(row['nominal_close_usd'])
              for row in nvent.rows(nvent.QUOTES)
              if row['security_id'] in (PARENT, CHILD) and date.fromisoformat(row['date']) >= EX
              and row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'}
    return parent_terms, terms, prices, child_reference


def windows():
    followup = later.followup
    bridge = followup.bridge
    prior = bridge.prior
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    result = coverage.run(ROOT, protocol, identity_path=bridge.MOVES, observe_hold=(EX, PARENT),
                          additional_terms=(prior.fortive.TERMS, prior.issuer.TERMS, followup.TERMS,
                                            later.reused.TERMS, later.TERMS),
                          valuation_paths=(prior.M03, prior.COURT, prior.wiki_source.EARLY, bridge.cta.MARKS,
                                           bridge.two_archives.MARKS, bridge.dated.MARKS))
    applicable = []
    for record in result['windows']:
        flag = record['layers'][prior.LAYER]['possible_hold_before_open']
        if flag is not None:
            applicable.append({'origin': record['origin'], 'terminal': record['terminal'], 'held_before_open': flag})
    return result['origin_windows'], applicable, result['source_sha256']


def describe_source_gaps(parent_terms):
    marks, actions, _, _, _, tape, halts, trade, _, _ = native.load_inputs(False)
    continuity.extend_positions(marks, actions, tape, halts, trade)
    split = actions[EX][PARENT]
    assert split.event_type == 'splits' and split.basis_failure and not split.cash_failure
    parent_open = Decimal(str(marks.at[(pd.Timestamp(DISTRIBUTION_DATE), PARENT),
                                      'nominal_close_candidate_usd']))
    assert parent_open > 0
    missed = []
    unconfirmed = []
    for row in parent_terms:
        day = date.fromisoformat(row['date'])
        event = actions.get(day, {}).get(PARENT)
        if event is None:
            missed.append(str(day))
        else:
            assert event.source_symbol == 'PNR' and event.event_type == 'dividends' and event.cash_failure
            assert not event.basis_failure
            unconfirmed.append(str(day))
    return parent_open, missed, unconfirmed


def replay(dates, prices, terms, parent_open):
    """Seed one already held PNR, then post rights and daily marks in the shared ledger."""
    initial_moment = ledger.Moment(DISTRIBUTION_DATE, ledger.Phase.CLOSE)
    initial_evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'S04 conditional nominal close', initial_moment)
    initial = ledger.Price(parent_open, ledger.PriceBasis.NOMINAL, initial_evidence, observed_at=initial_moment)
    book = ledger.Ledger([ledger.Instrument(PARENT, 'PNR'), ledger.Instrument(CHILD, 'NVT')], cash=0,
                         positions={PARENT: 1}, marks={PARENT: initial}, as_of=initial_moment,
                         data_mode=ledger.DataMode.SYNTHETIC)
    rights_moment = ledger.Moment(EX, ledger.Phase.BEFORE_OPEN)
    distribution = ledger.Evidence(ledger.EvidenceStatus.VERIFIED, nvent.OCC, rights_moment)
    book.apply(ledger.SpinOff(event_id='PNR-NVT', when=rights_moment, evidence=distribution, ex_date=EX,
                             parent_id=PARENT, child_id=CHILD, ratio=Decimal(1), delivered=False,
                             legal_distribution_date=DISTRIBUTION_DATE, eligible_nominal_qty=Decimal(1)))
    output = {}
    for day in dates:
        for sequence, (ex, key, pay, amount, source) in enumerate(row for row in terms if row[0] == day):
            moment = ledger.Moment(day, ledger.Phase.BEFORE_OPEN, sequence)
            evidence = ledger.Evidence(ledger.EvidenceStatus.VERIFIED, source, moment)
            claim = f'{key}:{day}'
            book.apply(ledger.DividendEntitlement(event_id=claim, when=moment, evidence=evidence, instrument_id=key,
                                                  claim_id=claim, ex_date=day, pay_date=pay,
                                                  amount_per_nominal_share=amount))
        for sequence, key in enumerate((PARENT, CHILD)):
            moment = ledger.Moment(day, ledger.Phase.CLOSE, sequence)
            evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'M03 valuation-only nominal close', moment)
            mark = ledger.Price(prices[day, key], ledger.PriceBasis.NOMINAL, evidence, observed_at=moment)
            book.apply(ledger.SetMark(event_id=f'mark:{key}:{day}', when=moment, evidence=evidence,
                                      instrument_id=key, price=mark))
        state = book.state
        assert state.positions == {PARENT: Decimal(1), CHILD: Decimal(1)}
        assert state.cash == 0 and state.sellable[CHILD] == 0
        parent_right = sum((row[3] for row in terms if row[1] == PARENT and row[0] <= day), Decimal(0))
        child_right = sum((row[3] for row in terms if row[1] == CHILD and row[0] <= day), Decimal(0))
        assert sum(claim.amount for claim in state.receivables.values()) == parent_right + child_right
        total = prices[day, PARENT] + prices[day, CHILD] + parent_right + child_right
        assert book.valuation().total == total
        output[str(day)] = {
            'parent_close': str(prices[day, PARENT]), 'child_close': str(prices[day, CHILD]),
            'parent_claims': str(parent_right), 'child_claims': str(child_right),
            'economic_value_usd': str(total), 'available_cash_usd': '0',
        }
    return output


def audit():
    parent_terms, terms, prices, child_reference = inputs()
    window_count, overlap, coverage_hashes = windows()
    eligible = [row for row in overlap if row['held_before_open']]
    end = max(row['terminal'] for row in eligible)
    dates = tuple(day for day in (date.fromisoformat(row['session_date']) for row in nvent.rows(nvent.SESSIONS))
                  if EX <= day <= date.fromisoformat(end))
    assert all((day, key) in prices for day in dates for key in (PARENT, CHILD))
    parent_open, absent_terms, unresolved_terms = describe_source_gaps(parent_terms)
    values = replay(dates, prices, terms, parent_open)
    counts = []
    for window in eligible:
        sessions = sum(str(day) <= window['terminal'] for day in dates)
        counts.append({**window, 'post_distribution_sessions': sessions, 'last_value': values[window['terminal']]})
    return {
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path)
                          for path in (TERMS, nvent.QUOTES, nvent.QUOTE_REPORT, nvent.SESSIONS, child_reference)},
        'coverage_input_sha256': coverage_hashes,
        'windows': window_count, 'ex_session_overlap': overlap, 'eligible_windows': counts,
        'unique_post_distribution_sessions': len(dates),
        'window_session_valuations': sum(row['post_distribution_sessions'] for row in counts),
        'first_post_distribution_valuation': values[str(EX)],
        'pre_distribution_close_pnr_usd': str(parent_open),
        'source_ordinary_dividends_absent': absent_terms,
        'source_ordinary_dividends_unresolved': unresolved_terms,
        'assumes_no_broker_cash_credit': True,
        'added_execution_keys': 0,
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
