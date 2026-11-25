"""Verify M05 out-of-window rights are operationally irrelevant and PVH posts once."""
from dataclasses import replace
from datetime import date
from decimal import Decimal
import gzip
import json
from unittest.mock import patch


from research.algorithm_growth.round8.m05 import replay


def main():
    start = date(2019, 9, 30)
    last = date(2020, 9, 29)
    primary_pvh = date(2020, 3, 19)
    alternative_pvh = date(2020, 3, 3)
    key = 'CUSIP.693656100'
    original = replay.overlay
    actions = replay.load_json(replay.ROUND7)['dated_cash_rights']
    _, _, rule, _ = replay.stress.annual.execution_settings(replay.load_json(replay.stress.PROTOCOL))
    stage, _ = replay.inputs(start, last, rule)
    expected = [(date(2019, 11, 26), Decimal('0.0375'), date(2019, 12, 19))]
    for pvh_day in (primary_pvh, alternative_pvh):
        market, rights, _ = original(stage, pvh_day, actions)
        observed = [(day, Decimal(str(rows[key].cash_usd)), rows[key].payable_on.date())
                    for day, rows in market[1].items() if day <= last and key in rows]
        assert sorted(observed) == expected + [(pvh_day, Decimal('0.0375'), date(2020, 3, 31))]
        assert all(day > last for day, _ in rights.spin_offs)
        assert all(day > last for day, _ in rights.split_fractions)
    del stage

    def isolate(tape, pvh_day, cash):
        market, rights, added = original(tape, pvh_day, cash)
        marks, events, signals, clocks, releases, trades, halts, trade_keys, assets, receipts = market
        events = {day: rows for day, rows in events.items() if day <= last}
        rights = replace(rights, spin_offs={}, split_fractions={},
                         valuation_only=frozenset((day, key) for day, key in rights.valuation_only if day <= last))
        return (marks, events, signals, clocks, releases, trades, halts, trade_keys, assets, receipts), rights, added

    baseline = json.loads(gzip.decompress((replay.HERE / f'moderate_{primary_pvh}.json.gz').read_bytes()))
    with patch.object(replay, 'overlay', isolate):
        result = replay.run('moderate', primary_pvh)
    assert result['branches'] == baseline['branches']
    print(json.dumps({'pvh_event_occurs_once_per_branch': True,
                      'all_post_horizon_model_rights_removed': True,
                      'moderate_both_portfolios_match_every_trace_row': True}))


if __name__ == '__main__':
    main()
