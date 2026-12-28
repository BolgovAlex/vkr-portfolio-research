"""Replay unchanged S04 controls with additional, separately versioned evidence."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import localcontext
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_replay as replay
from tools.data_foundation import s04_replay_continuity as r2
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s04/evidence_r3'
BASE_CASH = r2.OUT / 'cash_overlay.csv'
NEW_MARKS = OUT / 'market/xel_mark_overlay.csv'
STOP_CASH = OUT / 'cash/stop_terms.csv'
FULL_CASH = OUT / 'cash/cash_overlay.csv'
NOMINAL_CLOSE = 'nominal_close_candidate_usd'


def apply_cash(actions, path, *, previous=False):
    terms = pd.read_csv(path, parse_dates=['date', 'pay_date'])
    assert not terms.duplicated(r2.KEY).any()
    assert terms.amount_usd.gt(0).all() and terms.source_url.str.startswith('https://').all()
    assert terms.date.le(terms.pay_date).all() and terms.pay_date.le(r2.CUTOFF).all()
    if not previous:
        record = pd.to_datetime(terms.record_date)
        assert record.between(terms.date, terms.pay_date).all()
    status = Counter()
    for term in terms.itertuples(index=False):
        catalog = actions.get(term.date.date(), {})
        row = catalog.get(term.security_id)
        if row is None:
            status['no_path_event'] += 1
        elif row.source_symbol != term.symbol or row.basis_failure:
            status['different_symbol_or_basis'] += 1
        elif not row.cash_failure:
            if row.cash_usd == term.amount_usd and row.payable_on == term.pay_date:
                status['already_agrees'] += 1
            else:
                status['already_conflicted'] += 1
        elif row.event_type != 'dividends' or row.event_status != 'unresolved_cash_amount_or_payment':
            status['not_unresolved_ordinary_cash'] += 1
        else:
            catalog[term.security_id] = row._replace(event_status='confirmed_nominal_cash_from_issuer',
                payable_on=term.pay_date, cash_usd=term.amount_usd, event_evidence=term.source_url,
                cash_source_grade=term.evidence_grade, cash_failure=False)
            status['added'] += 1
    if previous:
        assert status == {'added': len(terms)}
    return dict(status)


def apply_marks(marks, day_trade, decisions):
    quotes = pd.read_csv(NEW_MARKS, parse_dates=['date'])
    assert not quotes.duplicated(r2.KEY).any()
    assert quotes.nominal_close_usd.gt(0).all() and quotes.volume.gt(0).all() and quotes.fresh.all()
    assert quotes.date.le(r2.CUTOFF).all() and quotes.evidence_url.str.startswith('https://').all()
    proposed = []
    for quote in quotes.itertuples(index=False):
        key = quote.date, quote.security_id
        row = marks.loc[key]
        assert pd.isna(row[NOMINAL_CLOSE]) and not row.basis_failure and not row.cash_failure
        anchor = decisions[row.signal_date.date()]
        assert anchor.loc[anchor.security_id.eq(quote.security_id), 'source_symbol'].tolist() == [quote.symbol]
        marks.loc[key, NOMINAL_CLOSE] = quote.nominal_close_usd
        marks.loc[key, 'quote_status'] = 'issuer_historical_session_close'
        proposed.append({'date': quote.date.date().isoformat(), 'security_id': quote.security_id,
                         'close': quote.nominal_close_usd, 'volume': quote.volume,
                         'previous_execution_day_evidence': (quote.date.date(), quote.security_id) in day_trade})
    return proposed


def main():
    parser = ArgumentParser()
    parser.add_argument('--stop-terms-only', action='store_true')
    args = parser.parse_args()
    cash_input = STOP_CASH if args.stop_terms_only else FULL_CASH
    plan = load_json(replay.PROTOCOL)
    marks, actions, decisions, clocks, releases, tape, halts, day_trade, universe, original = replay.load_inputs(False)
    marks, _ = r2.extend_positions(marks, actions, tape, halts, day_trade)
    r2.restore_splits(marks, actions)
    apply_cash(actions, BASE_CASH, previous=True)
    inputs = marks, actions, decisions, clocks, releases, tape, halts, day_trade, universe, original
    baseline = load_json(r2.OUT / 'replay.json')
    prior = [row for row in baseline['runs'] if not row['cta_sensitivity']]

    def run(row):
        return replay.replay(plan, inputs, start=date.fromisoformat(row['start']),
                             policy=row['policy'], bps=row['cost_bps'])

    rows = []
    with localcontext() as ctx:
        ctx.prec = 40
        assert all(run(row)[0] == row for row in prior)
        cash = apply_cash(actions, cash_input)
        extra_marks = apply_marks(marks, day_trade, decisions)
        for row in prior:
            result, orders, fills, daily = run(row)
            assert result['daily_marks'] >= row['daily_marks']
            rows.append(result)
    comparisons = []
    for row in baseline['comparisons']:
        group = [item for item in rows if item['start'] == row['start']]
        count = min(item['daily_marks'] for item in group)
        comparisons.append({**row, 'r3_common_daily_marks': count,
                            'r3_last_good_session': min(item['last_completed_session'] for item in group)})
    evidence = (*original, replay.PROTOCOL, r2.OUT / 'replay.json', BASE_CASH, cash_input, NEW_MARKS,
                r2.SPLITS, r2.MARKS, r2.EVENTS, r2.EXECUTIONS, Path(r2.__file__), Path(replay.__file__))
    payload = {'status': 'conditional_replay', 'r2_reproduced': len(prior),
               'comparisons': comparisons, 'new_cash': cash, 'new_marks': extra_marks,
               'runs': rows, 'completed_full_runs': sum(row['unknown'] is None for row in rows),
               'remaining_stops': dict(Counter(row['unknown']['reason'] for row in rows if row['unknown'])),
               'strict_auction_execution_certified': False, 'reserved_outcomes_read': False,
               'inputs': [file_info(path) for path in evidence], 'code': file_info(Path(__file__))}
    save_json(OUT / 'replay.json', payload)
    print(cash)
    print(payload['remaining_stops'])
    print(pd.DataFrame(comparisons).to_string(index=False))


if __name__ == '__main__':
    main()
