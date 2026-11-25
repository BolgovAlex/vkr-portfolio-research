"""Independently verify H53 published ledgers from complete cash components."""

from argparse import ArgumentParser
from decimal import Decimal as D, localcontext
import gzip
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
CENT_RISK = D('0.10')
FEE = D('0.0003')


def read(path):
    data = path.read_bytes()
    return json.loads(gzip.decompress(data) if path.suffix == '.gz' else data)


def verify(base, reference):
    checked_marks = checked_orders = checked_fills = checked_routes = 0
    admitted_h48 = 0
    common = set.intersection(*(
        {row['date'] for row in case['ledger']['daily_common']}
        for method in base['outcomes'].values() for case in method['arms'].values()
    ))
    assert (len(common), min(common), max(common)) == (base['common_marks'], base['first'], base['last'])
    for method, group in base['outcomes'].items():
        original_branch = reference['pvh_cases']['2020-03-19']['methods'][method]
        for mode, case in group['arms'].items():
            ledger, audits = case['ledger'], case['dispatch_audit']
            full_orders = dict(ledger['orders_common'])
            part_fills = [row for row in ledger['fills_common'] if row[0] in common]
            daily = [row for row in ledger['daily_common'] if row['date'] in common]
            peak, max_drawdown = D(0), D(0)
            equity_sum = D(0)
            for row in daily:
                nav = D(row['nav_usd'])
                components = sum(D(row[key]) for key in (
                    'settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd'
                ))
                assert D(row['settled_cash_usd']) >= 0 and nav > 0 and nav == components
                equity_sum += D(row['marked_positions_usd']) / nav
                peak = max(peak, nav)
                drawdown = 1 - nav / peak
                assert drawdown == D(row['drawdown'])
                max_drawdown = max(max_drawdown, drawdown)
                checked_marks += 1
            assert D(case['terminal_nav_usd']) == D(daily[-1]['nav_usd'])
            assert D(case['drawdown']) == max_drawdown
            assert D(case['average_daily_marked_equity_fraction']) == equity_sum / len(daily)
            for _, _, qty, price, fee in part_fills:
                assert abs(D(qty)) * D(price) * FEE == D(fee)
                checked_fills += 1
            assert D(case['traded_notional_usd']) == sum(abs(D(q) * D(px)) for _, _, q, px, _ in part_fills)
            assert D(case['fees_usd']) == sum(D(fee) for *_, fee in part_fills)
            if 'annual_realized_losses' in base:
                witness = base['annual_realized_losses'][method][mode]
                if len(daily) <= 252:
                    assert witness is None
                else:
                    start, terminal = D(daily[0]['nav_usd']), D(daily[252]['nav_usd'])
                    assert witness['terminal_date'] == daily[252]['date'] and witness['session_intervals'] == 252
                    assert D(witness['terminal_loss_usd']) == start - terminal
                    assert D(witness['terminal_loss_fraction']) == (start - terminal) / start
                    assert witness['observed_exceeds_10pct'] == (start - terminal > start * D('0.10'))
                    assert witness['observed_exceeds_25pct'] == (start - terminal > start * D('0.25'))
            for signal, audit in audits.items():
                raw, submitted = audit['original_packet'], audit['placed_packet']
                normalized = lambda packet: [(name, D(q), D(limit)) for name, q, limit in packet]
                assert normalized(full_orders[signal]) == normalized(submitted)
                assert [(key, q, limit) for key, q, limit in normalized(raw) if q < 0] == [
                    (key, q, limit) for key, q, limit in normalized(submitted) if q < 0
                ]
                total = lambda rows: sum(q * limit * (1 + FEE) for _, q, limit in normalized(rows) if q > 0)
                optimal = audit['risk']['submitted_ratio']
                assert total(submitted) <= D(optimal) * total(raw) <= D(audit['settled_cash'])
                checked_orders += len(submitted)
                checked_routes += 1
                if mode == 'joint_h45' and 'design_grid_by_law' in audit['risk']:
                    grid = audit['risk']['design_grid_by_law']
                    possible = set.intersection(*({ratio for ratio, st in sizes.items()
                        if D(str(st['es'])) <= CENT_RISK and D(str(st['upper_var_95'])) <= CENT_RISK}
                        for sizes in grid.values()))
                    assert audit['risk']['chosen_design_ratio'] == (max(possible, key=D) if possible else None)
                    admitted_h48 += bool(possible)
            if mode == 'original' and group['archive_parity']['all_numeric_exact']:
                assert [{k: D(v) if isinstance(v, str) and k != 'date' else v for k, v in r.items()} for r in daily] == [
                    {k: D(v) if isinstance(v, str) and k != 'date' else v for k, v in r.items()}
                    for r in original_branch['daily_common'] if r['date'] in common]
    assert base['paired_future_quote_test']['prior_equal'] and base['paired_future_quote_test']['original_fill_removed']
    return dict(marks=checked_marks, orders=checked_orders, fills=checked_fills,
                routed_packets=checked_routes, design_admitted_h48=admitted_h48)


def verify_clock(base, inputs):
    import pandas as pd

    dates = pd.to_datetime(list(base['verified_schedule']))
    filters = [('signal_date', '>=', dates.min()), ('signal_date', '<=', dates.max())]
    data = pd.read_parquet(inputs / 'admissions.parquet', filters=filters)
    clocks = pd.read_csv(inputs / 'sessions.csv', parse_dates=['session_date']).set_index('session_date')
    released = pd.to_datetime(clocks['daily_bar_available_at_utc'], utc=True, format='mixed')
    stamps = pd.to_datetime(data['signal_at_utc'], utc=True, format='mixed')
    past_fields = ('membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc')
    for field in past_fields:
        assert (pd.to_datetime(data[field], utc=True, format='mixed') <= stamps).all()
    marks = pd.read_parquet(inputs / 'nominal_signal_marks.parquet', filters=filters)
    marks = marks[marks.nominal_mark_admitted]
    marked_at = pd.to_datetime(marks['signal_at_utc'], utc=True, format='mixed')
    assert (pd.to_datetime(marks['latest_anchor_published_at_utc'], utc=True, format='mixed') <= marked_at).all()
    for day in dates:
        observed = released.loc[:day].tail(253)
        times = stamps[data.signal_date.eq(day)]
        assert len(observed) == 253 and len(times) > 0 and (observed <= times.min()).all()
    return {'admission_rows_with_three_time_checks': len(data), 'nominal_anchor_time_checks': len(marks),
            'analytical_bar_time_checks': len(dates) * 253}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--result', type=Path, default=HERE / 'result.json.gz')
    parser.add_argument('--inputs', type=Path, help='Independently check release times on local S04 and S02 inputs')
    args = parser.parse_args()
    with localcontext() as context:
        context.prec = 40
        base = read(args.result)
        output = verify(base, read(args.archive))
        if args.inputs is not None:
            output['clock_checks'] = verify_clock(base, args.inputs)
        print(json.dumps(output, indent=2))
