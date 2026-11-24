"""Exercise the native M03/S04 ledger on paired, deterministic price and cash shocks."""

from argparse import ArgumentParser
from datetime import date
from decimal import localcontext
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from tools.s09 import conditional_path_2020 as replay
from tools.s09 import m05_joint_tape as joint
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/m05_execution_controls.json'
D = replay.D
ORIGIN = joint.ORIGIN
RAMP = date(2020, 1, 3)
GAP = date(2020, 1, 6)
EX = date(2020, 1, 7)
PAY = date(2020, 1, 8)
LATER_SIGNAL = date(2020, 1, 9)
END = date(2020, 1, 10)
SIGNALS = (ORIGIN, RAMP, GAP, LATER_SIGNAL)


def fixture(names, mode):
    market = pd.read_csv(replay.s06_scenarios.CALENDAR, usecols=['date','close_at_utc'])
    market = market.loc[market.date.between(str(ORIGIN), str(END))]
    dates = tuple(map(date.fromisoformat, market.date))
    clocks = dict(zip(dates, pd.to_datetime(market.close_at_utc, utc=True, format='mixed'), strict=True))
    proceeds = pd.read_csv(replay.ENGINE.RELEASES, usecols=['trade_date','candidate_first_open_with_proceeds'])
    proceeds = proceeds.loc[proceeds.trade_date.between(str(ORIGIN), str(END))]
    releases = dict(zip(map(date.fromisoformat, proceeds.trade_date),
                        map(date.fromisoformat, proceeds.candidate_first_open_with_proceeds), strict=True))

    price = pd.DataFrame(100., index=pd.DatetimeIndex(dates, name='date'), columns=names)
    price.loc[str(RAMP):, names[0]] = 80.
    if mode in ('double_gap', 'missing_mark'):
        price.loc[str(GAP):, names[0]] = 60.
    if mode == 'initial_buy_gap':
        price.at[pd.Timestamp('2020-01-02'), names[0]] = 120.
    if mode == 'missing_mark':
        price.at[pd.Timestamp(END), names[1]] = np.nan
    marks = price.stack(future_stack=True).rename(replay.joint.MARK).to_frame()
    marks.index = marks.index.set_names(['date','security_id'])
    marks['quote_status'] = np.where(marks[replay.joint.MARK].isna(), 'fixture_missing_fresh_close', 'fixture_close')

    signals = {}
    for scheduled in SIGNALS:
        k = dates.index(scheduled)
        signals[scheduled] = pd.DataFrame({
            'signal_date': pd.Timestamp(scheduled), 'security_id': names,
            'signal_at_utc': clocks[scheduled] + pd.Timedelta(hours=2),
            'next_scheduled_session': pd.Timestamp(dates[k + 1]),
            'close_nominal_candidate_usd': price.loc[str(scheduled)].tolist(),
        })
    dividend = SimpleNamespace(security_id=names[1], split_ratio=1, cash_usd=.25, payable_on=pd.Timestamp(PAY),
                               cash_failure=False, basis_failure=False, event_evidence='synthetic cash-control case')
    trade_keys = {(day, key) for day in dates for key in names}
    halts = {(GAP, names[0])} if mode == 'halt' else set()
    if mode == 'no_volume':
        trade_keys.remove((GAP,names[0]))
    universe = [replay.ENGINE.ledger.Instrument(key, key) for key in names]
    return marks, {EX: {names[1]: dividend}}, signals, clocks, releases, {}, halts, trade_keys, universe, ()


def run_case(names, mode, target, settings, config, profile):
    projected = {}
    for day in SIGNALS:
        weights = np.array([.9,0.]) if day == ORIGIN else np.array([0.,.8])
        projected[day] = {'ids': names, 'weights': np.zeros(2) if target == 'cash' else weights}
    return replay.replay({'name': target, 'allocation': target, 'frequency': 'monthly'}, projected,
                         fixture(names, mode), settings, config, profile)


def series(result):
    trace, audit, day_rows, *_ = result
    summary, orders, fills, _ = trace
    return {
        'last_mark': summary['last_completed_session'], 'stop': summary['unknown'], 'daily_marks': len(day_rows),
        'refusals': summary['refusals'], 'orders': orders, 'fills': fills, 'daily': day_rows, 'independent': audit,
    }


def run():
    name_a, name_b = joint.frozen_roster()[:2]
    names = (name_a, name_b)
    source = load_json(replay.PROTOCOL)
    original = load_json(ROOT / source['s04_protocol'])
    settings = {**original, 'first_session':str(ORIGIN), 'last_session':str(END), 'last_signal':str(LATER_SIGNAL)}
    config = load_json(ROOT / source['path_protocol'])
    profile = config['profiles'][source['common_profile']]
    with localcontext() as context:
        context.prec = 40
        outcomes = {mode: series(run_case(names, mode, 'rotate', settings, config, profile))
                    for mode in ('plain','double_gap','initial_buy_gap','no_volume','halt','missing_mark')}
        outcomes['cash'] = series(run_case(names, 'double_gap', 'cash', settings, config, profile))
    base, gap, missing, cash = (outcomes[key] for key in ('plain','double_gap','missing_mark','cash'))

    trigger = next(orders for day, _, orders in base['orders'] if day == RAMP)
    assert trigger == next(orders for day, _, orders in gap['orders'] if day == RAMP)
    sale_order = next((qty, limit) for key, qty, limit in trigger if key == name_a)
    assert sale_order == (D(-900), D('76.00'))
    control_sale, = [fill for fill in base['fills'] if fill[0] == GAP and fill[1] == name_a and fill[2] < 0]
    assert control_sale[3] == D(80)
    assert not any(fill[0] == GAP and fill[1] == name_a for fill in gap['fills'])
    assert gap['refusals']['outside_presubmitted_limit'] == 1
    assert outcomes['no_volume']['refusals']['no_independent_positive_volume_on_session'] == 1
    assert outcomes['halt']['refusals']['source_halt_at_close'] == 1
    buy_gap = outcomes['initial_buy_gap']
    assert buy_gap['orders'][0] == base['orders'][0]
    assert not any(fill[0] == date(2020, 1, 2) for fill in buy_gap['fills'])
    assert buy_gap['refusals']['outside_presubmitted_limit'] == 1
    assert buy_gap['daily'][1]['settled_cash_usd'] == D('100000')
    assert base['orders'][-1] == (LATER_SIGNAL, 2, ((name_b, D(556), D('105.00')),))
    assert gap['orders'][-1] == (LATER_SIGNAL, 2, ())
    assert gap['daily'][-1]['settled_cash_usd'] == D('54077.33')

    proceeds = -control_sale[2] * control_sale[3] - control_sale[4]
    for mode in ('plain','double_gap'):
        result = outcomes[mode]
        sale, = [fill for fill in result['fills'] if fill[2] < 0 and fill[1] == name_a]
        release = fixture(names, mode)[4][sale[0]]
        value = -sale[2] * sale[3] - sale[4]
        relevant = [row for row in result['daily'] if sale[0] <= row['date'] <= release]
        assert relevant and relevant[-1]['date'] == release
        assert all(row['unsettled_sales_usd'] == value for row in relevant[:-1])
        assert relevant[-1]['unsettled_sales_usd'] == 0
        # Reconciler exposes the balance available only after the native S04 posting.
        entitlement = sum(fill[2] for fill in result['fills'] if fill[1] == name_b and fill[0] < EX) * D('.25')
        assert next(row for row in result['daily'] if row['date'] == EX)['dividend_receivables_usd'] == entitlement
        assert next(row for row in result['daily'] if row['date'] == PAY)['dividend_receivables_usd'] == 0
        assert D(result['independent']['gross_distributions_usd']) == entitlement
        total_notional = sum(abs(qty) * price for _, _, qty, price, _ in result['fills'])
        assert sum(fill[4] for fill in result['fills']) == total_notional * D('.0003')

    assert missing['stop']['day'] == str(END) and missing['stop']['key'] == name_b
    assert missing['daily'] == [row for row in gap['daily'] if row['date'] < END]
    assert missing['fills'] == [row for row in gap['fills'] if row[0] < END]
    assert not cash['fills'] and all(row['nav_usd'] == D('100000') for row in cash['daily'])
    assert all(D(row['independent']['maximum_nav_error_usd']) == 0 for row in outcomes.values())
    return {
        'scope': 'Native M03/S04 order and ledger controls on a deterministic target switch. Conditional simulated execution.',
        'covered': ['whole shares', 'three bps per side', 'five percent presubmitted limit', 'settlement',
                    'cash dividend entitlement and posting', 'market halt', 'unconfirmed volume', 'missing held mark'],
        'gap': {'initial_100_then_80_then_60': True, 'date': str(GAP), 'frozen_sale_limit_usd': str(sale_order[1]),
                'control_sale_net_usd': str(proceeds), 'orders_before_second_gap_identical': True},
        'inputs': [file_info(path) for path in (joint.wide_2020_first_trade.OUT, replay.PROTOCOL, ROOT / source['s04_protocol'],
                   ROOT / source['path_protocol'], replay.s06_scenarios.CALENDAR, replay.ENGINE.RELEASES)],
        'code': [file_info(Path(__file__)), file_info(Path(replay.__file__)), file_info(Path(replay.ENGINE.__file__)),
                 file_info(Path(replay.VERIFIER.__file__))],
        'cases': outcomes,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    text = json.dumps(run(), indent=2, ensure_ascii=False, allow_nan=False, default=str) + '\n'
    if args.check:
        assert OUT.read_text(encoding='utf-8') == text
        print('PASS: M05 native execution controls')
    else:
        OUT.write_text(text, encoding='utf-8')


if __name__ == '__main__':
    main()
