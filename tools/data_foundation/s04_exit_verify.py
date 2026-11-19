"""Check the frozen exit data and repeat the two previously interrupted paths."""

from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_replay as replay
from tools.data_foundation.s04_exit_continuity import KEY, OUT, VOLUME, key_index
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


def sale_keys(rows):
    return {(row.date.date(), row.security_id) for row in rows.itertuples(index=False)}


def read_exit_inputs():
    release = load_json(OUT / 'manifest.json')
    for record in [*release['inputs'], *release['outputs'], *release['code']]:
        assert file_info(ROOT / record['path']) == record
    immutable = pd.read_csv(VOLUME, usecols=['day', 'security_id'], parse_dates=['day']).rename(columns={'day': 'date'})
    marks = pd.read_csv(OUT / 'continuation_marks.csv', parse_dates=['date', 'signal_date'], index_col=KEY)
    events = pd.read_csv(OUT / 'continuation_events.csv', parse_dates=['date', 'signal_date', 'payable_on'],
                         keep_default_na=False)
    sales = pd.read_csv(OUT / 'exit_execution.csv', parse_dates=['date'])
    finra = pd.read_csv(OUT / 'exit_finra_evidence.csv', parse_dates=['date'])
    positive_volume = sales.loc[sales.positive_regular_session_volume]
    assert set(key_index(finra)) == set(key_index(positive_volume)) and finra.total_volume.gt(0).all()
    assert key_index(immutable).intersection(key_index(sales)).empty and len(immutable) == 31336
    assert marks.index.is_unique and key_index(sales).is_unique and key_index(events).is_unique
    assert key_index(events).difference(marks.index).empty
    assert sales.date.max() <= pd.Timestamp('2021-12-31')
    assert marks.index.get_level_values('date').max() <= pd.Timestamp('2021-12-31')
    return release, marks, events, sales


def repeat():
    manifest, marks, events, sales = read_exit_inputs()
    base = replay.load_inputs(False)
    old_marks, actions, signal, clocks, settlement, tape, halts, volume, instruments, files = base
    assert old_marks.index.intersection(marks.index).empty
    actions = {day: entries.copy() for day, entries in actions.items()}
    for day, group in events.groupby('date'):
        target = actions.setdefault(day.date(), {})
        assert set(target).isdisjoint(group.security_id)
        target.update({row.security_id: row for row in group.itertuples(index=False)})
    supplemental = sale_keys(sales.loc[sales.sell_reference_supported])
    assert supplemental.isdisjoint(volume)
    candidate = (pd.concat([old_marks, marks]).sort_index(), actions, signal, clocks, settlement, tape,
                 halts | sale_keys(sales.loc[sales.blocks_close]), volume | supplemental, instruments, files)
    plan = load_json(replay.PROTOCOL)
    controls = [
        ('2017-12-29', 'CUSIP.023608102', '2018-06-04', '2018-06-01', '58.11', '-38', '2018-05-31', '56.24'),
        ('2019-12-31', 'CUSIP.008252108', '2020-04-02', '2020-06-01', '68.28', '-28', '2020-05-29', '63.29'),
    ]
    evidence = []
    with localcontext() as context:
        context.prec = 40
        for origin, key, old_stop, sell_day, price, quantity, signal_day, bound in controls:
            for bps in plan['fee_bps']:
                args = {'start': date.fromisoformat(origin), 'policy': 'equal_weight_30_identifier', 'bps': bps}
                previous, old_decisions, _, _ = replay.replay(plan, base, **args)
                result, requests, fills, _ = replay.replay(plan, candidate, **args)
                assert previous['unknown']['day'] == old_stop and previous['unknown']['key'] == key
                assert previous['unknown']['reason'] == 'missing_fresh_close'
                assert result['last_completed_session'] >= sell_day
                submitted = {day.isoformat(): days_orders for day, _, days_orders in requests}
                assert (key, Decimal(quantity), Decimal(bound)) in submitted[signal_day]
                order_record = [(day.isoformat(), qty, close) for day, item, qty, close, _ in fills if item == key]
                assert (sell_day, Decimal(quantity), Decimal(price)) in order_record
                assert all((day, item) not in supplemental for day, item, qty, _, _ in fills if qty > 0)
                first_request = '2018-05-31' if key.endswith('023608102') else '2020-03-31'
                assert [entry for entry in old_decisions if entry[0].isoformat() <= first_request] == [
                    entry for entry in requests if entry[0].isoformat() <= first_request]
                if key.endswith('008252108'):
                    for decision, execution, limit in [('2020-03-31', '2020-04-01', '56.19'),
                                                       ('2020-04-30', '2020-05-01', '66.47')]:
                        assert (key, Decimal(quantity), Decimal(limit)) in submitted[decision]
                        assert all(row[0] != execution for row in order_record)
                evidence.append({'start': origin, 'bps': bps, 'security_id': key, 'original_stop': old_stop,
                                 'sale_date': sell_day, 'sale_limit_usd': bound, 'units': quantity,
                                 'price_usd': price, 'last_completed': result['last_completed_session'],
                                 'new_stop': {name: result['unknown'][name] for name in ('day', 'key', 'reason')}
                                             if result['unknown'] else None})
    results = {'release': file_info(OUT / 'manifest.json'), 'run_id': manifest['run_id'],
               'code': [file_info(Path(__file__)), file_info(Path(replay.__file__))],
               'fixture': file_info(replay.PROTOCOL), 's04_buy_keys': 31336, 's04_buy_keys_added': 0,
               'conditional_sales_reproduced': evidence}
    save_json(OUT / 'verification.json', results)
    print(evidence, flush=True)


if __name__ == '__main__':
    repeat()
