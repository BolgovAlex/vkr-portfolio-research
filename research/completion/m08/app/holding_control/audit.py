"""Replay the attained M08 positions on the 252 subsequent development sessions."""

from argparse import ArgumentParser
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from tools.data_foundation import s04_close_paths as paths
from tools.data_foundation import s04_joint_2020_r5 as joint
from tools.stage_close.s03 import ROOT, file_info, load_json

HERE = Path(__file__).resolve().parent
RECORD = HERE.parent / 'clean_u4/m08-56a599bfff856a45e4c9-bcb502d7890b.json'
AAPL = 'CUSIP.037833100'
NOVEMBER_DIVIDEND = date(2020, 11, 6)
HORIZON = 252
D = joint.D
ENGINE = joint.engine
LEDGER = ENGINE.ledger


def positive_positions(book):
    return {row['security_id']: row['achieved_shares'] for row in book['positions'] if row['achieved_shares']}


def supplement(marks, actions, sessions, signal_date, symbols):
    index = pd.MultiIndex.from_product([pd.DatetimeIndex(sessions), sorted(symbols)], names=marks.index.names)
    grid = marks.reindex(index)[[joint.MARK, 'basis_failure', 'cash_failure']].copy()
    missing = grid.index[grid[joint.MARK].isna()]
    if len(missing) != 41 or set(missing.get_level_values(1)) != {AAPL}:
        raise ValueError('Unexpected missing marks in the saved holdings')
    if pd.Timestamp('2020-08-31') >= missing.get_level_values(0).min():
        raise ValueError('Apple marks include the pre-split quote unit')
    signals, bars, original_events, *_ = paths.sources()
    links = signals.loc[signals.signal_date.eq(pd.Timestamp(signal_date)) & signals.security_id.isin(symbols),
                        ['security_id', *paths.PROVIDER]]
    if links.set_index('security_id').source_symbol.to_dict() != symbols or links.duplicated(paths.PROVIDER).any():
        raise ValueError('The saved holdings and dated source identifiers differ')
    apple = links.loc[links.security_id.eq(AAPL), 'v1_security_id'].item()
    source_rows = bars.loc[bars.source_symbol.eq('AAPL') & bars.v1_security_id.eq(apple)
                           & bars.date.isin(missing.get_level_values(0))].set_index('date', verify_integrity=True)
    if len(source_rows) != len(missing) or not source_rows.bar_ok.all():
        raise ValueError('Incomplete Apple closes')
    for tick in missing:
        timestamp, _ = tick
        grid.at[tick, joint.MARK] = float(D(str(source_rows.at[timestamp, 'close_provider'])).quantize(
            D('0.01'), rounding=ROUND_HALF_UP))
        grid.loc[tick, ['basis_failure', 'cash_failure']] = False
    if not grid[joint.MARK].gt(0).all() or grid[['basis_failure', 'cash_failure']].ne(False).any().any():
        raise ValueError('Unusable price in the holdings path')
    recorded = original_events.loc[original_events.date.between(pd.Timestamp(sessions[1]), pd.Timestamp(sessions[-1]))]
    reported = recorded.merge(links, on=paths.PROVIDER, validate='many_to_one')
    reported['date'] = reported.date.dt.date
    if reported.duplicated(['date', 'security_id']).any():
        raise ValueError('Ambiguous event flags in the released panel')
    events = {day: {key: action for key, action in entries.items() if key in symbols}
              for day, entries in actions.items() if sessions[0] < day <= sessions[-1]}
    keys = {(day, key) for day, entries in events.items() for key in entries}
    reported_keys = set(zip(reported.date, reported.security_id))
    if keys - reported_keys:
        raise ValueError('An applied event is missing from the source registry')
    omitted = reported_keys - keys
    if omitted != {(NOVEMBER_DIVIDEND, AAPL)}:
        raise ValueError(f'Unexpected omitted corporate events: {omitted}')
    dividend, = reported.loc[reported.date.eq(NOVEMBER_DIVIDEND) & reported.security_id.eq(AAPL)].itertuples()
    if (dividend.event_type, dividend.cash_match, dividend.cash_source_tier,
            D(dividend.nominal_amount), dividend.payment_date, dividend.record_date) != (
            'dividends', 'True', 'exchange_API_nominal_cash', D('.205'), '2020-11-12', '2020-11-09'):
        raise ValueError('Apple cash terms differ from the accepted exchange record')
    dividend_source = ROOT / dividend.cash_source_file
    if file_info(dividend_source)['sha256'] != dividend.cash_source_sha256:
        raise ValueError('Apple cash evidence has changed')
    events.setdefault(NOVEMBER_DIVIDEND, {})[AAPL] = SimpleNamespace(
        security_id=AAPL, basis_failure=False, cash_failure=False, split_ratio=1,
        cash_usd=D(dividend.nominal_amount), payable_on=pd.Timestamp(dividend.payment_date),
        event_evidence=dividend.cash_source_file,
    )
    for source in reported.itertuples(index=False):
        action = events[source.date][source.security_id]
        if source.event_type == 'splits':
            valid = D(str(action.split_ratio)) == D(source.provider_ratio)
        elif source.event_type == 'dividends':
            valid = (abs(D(str(action.cash_usd)) - D(source.nominal_amount)) <= D('.000001')
                     and action.payable_on.date().isoformat() == source.payment_date)
        else:
            valid = False
        if not valid or action.basis_failure or action.cash_failure:
            raise ValueError(f'Unconfirmed source event: {source.source_symbol} {source.date}')
    return grid[joint.MARK], events, len(reported), len(missing), dividend_source


def fingerprint(core):
    return {
        'signal_date': core['signal_date'], 'execution_date': core['execution_date'],
        'capital_usd': core['capital_usd'], 'profile': core['profile'],
        'universe': core['universe'], 'fee_bps_per_side': core['fee_bps_per_side'],
        'horizon_sessions': core['risk']['horizon_sessions'],
        'books': {method: {'positions': positive_positions(book),
                           'cash_usd': book['last_valuation']['settled_cash_usd'],
                           'nav_usd': book['last_valuation']['nav_usd']}
                  for method, book in core['books'].items()},
    }


def replay(snapshot, marks, events, sessions):
    amounts = snapshot['positions']
    opening_cash, opening_nav = D(snapshot['cash_usd']), D(snapshot['nav_usd'])
    first = sessions[0]
    initial_marks = {key: ENGINE.quote(marks.at[(pd.Timestamp(first), key)], first, LEDGER.Phase.CLOSE,
                                      'conditional nominal development close') for key in amounts}
    book = LEDGER.Ledger([LEDGER.Instrument(key, key) for key in amounts], cash=opening_cash, positions=amounts,
                         marks=initial_marks, as_of=LEDGER.Moment(first, LEDGER.Phase.CLOSE))
    if book.valuation().total != opening_nav:
        raise ValueError('Opening marks do not reproduce the archived M08 NAV')
    payments, claims = {}, {}
    shares = {key: D(quantity) for key, quantity in amounts.items()}
    daily = []
    for day in sessions[1:]:
        stop = ENGINE.post_events(book, day, events.get(day, {}), payments, shares, claims)
        if stop is not None:
            raise ValueError(f'Unconfirmed holding event: {stop}')
        for index, key in enumerate(sorted(shares)):
            price = ENGINE.quote(marks.at[(pd.Timestamp(day), key)], day, LEDGER.Phase.CLOSE,
                                 'conditional nominal development close')
            book.apply(LEDGER.SetMark(event_id=f'holding-mark:{day}:{key}', when=LEDGER.Moment(day, LEDGER.Phase.CLOSE, index),
                                      evidence=price.evidence, instrument_id=key, price=price))
        due = sorted(key for key, payable_on in payments.items() if payable_on <= day)
        for index, key in enumerate(due):
            moment = LEDGER.Moment(day, LEDGER.Phase.PAYMENT, index)
            evidence = LEDGER.Evidence(LEDGER.EvidenceStatus.SYNTHETIC, 'modeled payable-date cash', moment)
            book.apply(LEDGER.PayClaim(event_id=f'holding-pay:{key}', when=moment, evidence=evidence, claim_id=key))
            del payments[key]
        daily.append({'date': day.isoformat(), 'nav_usd': str(book.valuation().total)})
    state = book.state
    terminal_nav = book.valuation().total
    return {
        'opening_nav_usd': str(opening_nav), 'terminal_nav_usd': str(terminal_nav),
        'historical_growth_pct': str(((terminal_nav / opening_nav - 1) * 100).quantize(D('.000001'))),
        'paid_dividends_usd': str(state.cash - opening_cash),
        'dividend_receivables_usd': str(sum((claim.amount for claim in state.receivables.values()), D(0))),
        'terminal_shares': {key: int(value) for key, value in state.positions.items()},
        'daily': daily,
    }


def audit():
    record = load_json(RECORD)
    core = record['core']
    marks_and_events, _, _ = joint.study_inputs(load_json(joint.PROTOCOL))
    marks, actions, _, clocks, *_ = marks_and_events
    start = date.fromisoformat(core['execution_date'])
    sessions = [day for day in sorted(clocks) if day >= start]
    if len(sessions) != HORIZON + 1 or sessions[-1] != date(2020, 12, 31):
        raise ValueError('Historical account calendar changed')
    signature = fingerprint(core)
    if signature['horizon_sessions'] != HORIZON:
        raise ValueError('Return and scenario horizons differ')
    symbols = {row['security_id']: row['ticker'] for book in core['books'].values()
               for row in book['positions'] if row['achieved_shares']}
    for book in core['books'].values():
        if any(D(book['last_valuation'][key]) for key in ('unsettled_sales_usd', 'dividend_receivables_usd')):
            raise ValueError('Opening state must not have unsettled sales or dividends')
    grid, events, count, added, dividend_source = supplement(marks, actions, sessions, core['signal_date'], symbols)
    books = {method: replay(snapshot, grid, events, sessions) for method, snapshot in signature['books'].items()}
    return {
        'scope': 'development_fixed_achieved_positions_after_costs',
        'signature': signature, 'last_session': sessions[-1].isoformat(),
        'held_issues': len(symbols), 'source_corporate_events': count, 'additional_apple_closes': added,
        'sources': [file_info(path) for path in (RECORD, joint.PROTOCOL, joint.stock.BASELINE,
                                                  paths.BARS, paths.EVENTS, dividend_source)],
        'books': books,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit()
    payload = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    destination = HERE / 'result.json'
    if args.check:
        if payload != destination.read_text():
            raise ValueError('Archived M08 holding result differs')
    else:
        destination.write_text(payload)
    print({method: result['books'][method]['terminal_nav_usd'] for method in result['books']})


if __name__ == '__main__':
    main()
