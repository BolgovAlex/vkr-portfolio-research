"""Check exact next-session execution support for an M03 terminal sale."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd

from tools.s09 import m03_fee_sensitivity as fees
from tools.stage_close.s03 import file_info, load_json, save_json


OUT = fees.OUT / 'liquidation_support.json'
TEN = fees.OUT / 'result.json.gz'
D = Decimal


def run():
    plan, _ = fees.require_protocol()
    common, holding = fees.common, fees.holding
    settings, tape = common.entry.stage_inputs()
    prepared, model, _ = holding.prior.prepare(common.baseline_events(tape))
    prepared, _ = holding.met.apply(prepared, holding.prior.add_marks)
    prepared, _ = holding.stable_avgo(prepared)
    marks, events, _, clocks, settlements, _, halts, trading, _, inputs = prepared
    engine = common.gate.replay.ENGINE
    calendar = pd.read_csv(engine.SESSIONS, dtype=str).set_index('session_date')
    after = date.fromisoformat(plan['last_execution'])
    assert list(clocks)[-1] == after
    execution = date.fromisoformat(calendar.index[calendar.index.get_loc(str(after)) + 1])
    available_at = pd.Timestamp(calendar.at[str(after), 'daily_bar_available_at_utc'])
    later = pd.Timestamp(calendar.at[str(execution), 'close_at_utc'])
    assert clocks[after] <= available_at < pd.Timestamp(calendar.at[str(execution), 'open_at_utc'])
    assert available_at < later and settlements[execution] > execution
    volume_keys = sorted(key for day, key in trading if day == execution)

    base = fees.metrics.read_archive(fees.HOLDING_ARCHIVE)
    ten = fees.metrics.read_archive(TEN)['rerun']
    result = {}
    notional = common.gate.replay.joint.MARK
    for bps, archive in ((3, base), (10, ten)):
        assert archive['last_common_mark'] == str(after)
        cases = {}
        for arm in fees.ARMS:
            report = archive['methods'][arm]
            traced = report['decisions'][max(report['decisions'])]['after_trade']
            daily = report['daily_common'][-1]
            assert traced['execution_session'] == daily['date'] == str(after)
            quantities = {key: D(qty) for key, qty in traced['positions'].items()}
            assert daily['position_count'] == len(quantities)
            locked = {key: qty for key, qty in quantities.items() if key in model.economic_tape.locked_ids}
            active = {key: qty for key, qty in quantities.items() if key not in locked}
            references = {key: D(str(marks.at[(pd.Timestamp(after), key), notional])) for key in active}
            assert all(value.is_finite() and value > 0 for value in references.values())
            orders = common.gate.replay.nominal_orders({}, references, active, D(daily['nav_usd']),
                                                 D(daily['settled_cash_usd']), D(bps) / 10000,
                                                 D(settings['limit_band']))
            assert {key: -qty for key, qty, _ in orders} == active
            eligible = [key for key, _, _ in orders if (execution, key) in trading and (execution, key) not in halts]
            assert not eligible, 'Some orders are eligible: use full S04 execution and reconciliation before inferring proceeds.'
            marks_available = []
            for key, _, _ in orders:
                point = pd.Timestamp(execution), key
                if point in marks.index and pd.notna(marks.at[point, notional]):
                    marks_available.append(key)
            cases[arm] = {
                'final_accounting': daily, 'locked_positions_excluded_from_sales': {key: str(qty) for key, qty in locked.items()},
                'sale_orders': [[key, str(qty), str(limit)] for key, qty, limit in orders],
                'next_close_mark_keys': marks_available,
                'next_day_event_keys_for_held_positions': sorted(quantities.keys() & events.get(execution, {}).keys()),
                'orders_with_native_trading_permission': eligible,
                'liquidation_payoff_usd': None,
            }
        result[str(bps)] = cases
    return {
        'id': 'M03-S01-terminal-liquidation-support-r1',
        'classification': 'blocked_missing_independent_execution_permission',
        'submitted_after_close': str(after), 'submission_information_end_utc': available_at.isoformat(),
        'next_recognized_execution_session': str(execution), 'scheduled_close_utc': later.isoformat(),
        'earliest_scheduled_settlement_if_filled': str(settlements[execution]),
        'native_trade_keys_at_next_close': volume_keys, 'comparison': result,
        'reserved_outcomes_read': False,
        'inputs': [file_info(path) for path in dict.fromkeys([fees.PROTOCOL, fees.HOLDING_ARCHIVE, TEN,
                     engine.SESSIONS, engine.VOLUME, engine.RELEASES, *inputs])],
        'code': file_info(Path(__file__)),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    if args.check:
        assert result == load_json(OUT)
    else:
        save_json(OUT, result)
    print(result['classification'], result['next_recognized_execution_session'], len(result['native_trade_keys_at_next_close']))


if __name__ == '__main__':
    main()
