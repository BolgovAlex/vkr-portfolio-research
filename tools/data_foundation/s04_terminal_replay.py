"""Reproduce the fixed-cash event and payment timing sensitivity on the S04 account."""

from argparse import ArgumentParser
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, localcontext
from pathlib import Path

from tools.data_foundation import s04_open_vsm as vsm, s04_r5_replay as replay
from tools.data_foundation import s04_r4_extended_exits as exits
from tools.s04_final import terminal
from tools.stage_close.s03 import file_info, load_json, save_json


OUT = replay.OUT.parent / 's04_terminal_replay'
PROTOCOL = OUT / 'protocol.json'
RESULT = OUT / 'result.json'
DAILY = OUT / 'daily.csv'
DAILY_FIELDS = ('date', 'nav_usd', 'positions', 'claims')


def reference_prices():
    marks = {(date.fromisoformat(row['date']), row['security_id']):
             {'price': Decimal(row['close_usd']), 'source': row['source']}
             for row in vsm.csv_rows(replay.MARKS) if row['close_usd']}
    for row in vsm.csv_rows(vsm.GAPS):
        assert row['status'] in {'confirmed_fresh', 'corroborated_close_trf_active'}
        key = (date.fromisoformat(row['date']), vsm.CHILD)
        assert key not in marks
        marks[key] = {'price': Decimal(row['close_usd']), 'source': row['source']}
    apd_patch, _ = vsm.apd_references()
    assert not marks.keys() & apd_patch.keys()
    return marks | apd_patch


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--probe', action='store_true', help='Run the reference case without writing outputs')
    args = parser.parse_args()
    assert not (args.check and args.probe)
    spec = load_json(PROTOCOL)
    plan = load_json(replay.prior.PROTOCOL)
    assert plan['last_session'] == spec['plan_end'] <= spec['development_end']
    terminal_rules = {date.fromisoformat(day): by_key for day, by_key in spec['cash_events'].items()}
    for day, by_key in terminal_rules.items():
        for row in by_key.values():
            seen = datetime.fromisoformat(row['observed_at_et'])
            assert seen.date() == day and (seen.hour, seen.minute) < (9, 30)
            assert row['broker_credit'] is None
    events = {date.fromisoformat(row['ex_date']): row for row in load_json(replay.PROTOCOL)['events']}
    inputs, _ = replay.inputs_and_baseline()
    exit_evidence = exits.exit_check.verified_exits(inputs, plan)
    assert exit_evidence == load_json(exits.exit_check.OUT)['sale_references']
    exit_references = {(date.fromisoformat(row['date']), exits.aph.SECURITY): row for row in exit_evidence}
    inputs = exits.with_liquidations(inputs, exit_references)
    references = reference_prices()
    child_rules = defaultdict(dict)
    for row in vsm.csv_rows(replay.CHILD_ACTIONS) + vsm.csv_rows(vsm.DIVIDENDS):
        child_rules[date.fromisoformat(row['date'])][row['security_id']] = row
    prefix = [tuple(row[key] for key in DAILY_FIELDS) for row in vsm.csv_rows(vsm.APD_DAILY)]
    assert len(prefix) == 947
    baseline = load_json(vsm.RESULT)['updated_with_apd_candidate']
    parameters = {'start': date.fromisoformat(spec['account_start']), 'policy': baseline['policy'],
                  'bps': str(spec['cost_bps_each_side']), 'mode': baseline['mode']}
    scenarios = [spec['reference_lag_sessions']] if args.probe else spec['payment_lags_sessions']
    traces, reports = [], []
    with localcontext() as context:
        context.prec = 40
        for lag in scenarios:
            result, _, fills, daily = replay.run(plan, inputs, events, references, child_rules,
                                                **parameters, terminal_rules=terminal_rules, terminal_lag=lag,
                                                sell_only_keys=exit_references)
            assert [tuple(map(str, row)) for row in daily[:len(prefix)]] == prefix
            claim, = result['terminal_claims']
            first_new = daily[len(prefix)]
            assert claim['date'] == str(first_new[0]) == '2019-10-07'
            assert int(claim['quantity']) == 8 and Decimal(claim['amount_usd']) == 424
            assert all(row[1] != vsm.CHILD for row in fills)
            sale_fills = [row for row in fills if (row[0], row[1]) in exit_references]
            for _, _, amount, price, fee in sale_fills:
                assert amount < 0 and fee == -amount * price * Decimal(spec['cost_bps_each_side']) / 10000
            key = 'pending' if lag is None else str(lag)
            traces.extend((key, *row) for row in daily)
            reports.append({'lag_sessions': lag, 'account': result,
                            'aph_sales': [list(map(str, row)) for row in sale_fills]})
            stop = result['unknown']
            print(key, len(daily), daily[-1][0],
                  (stop['day'], stop['key'], stop['reason']) if stop else None, flush=True)
    if args.probe:
        return
    vsm.store_daily(DAILY, traces, ('lag_sessions', *DAILY_FIELDS), args.check)
    input_paths = (PROTOCOL, vsm.RESULT, vsm.APD_DAILY, vsm.GAPS, vsm.DIVIDENDS,
                   vsm.APD_RAW, vsm.APD_ANCHORS, vsm.APD_WIKI, replay.MARKS, replay.CHILD_ACTIONS,
                   exits.exit_check.OUT, Path(__file__), Path(replay.__file__), Path(terminal.__file__))
    report = {'protocol': spec['id'], 'identical_prior_sessions': len(prefix), 'scenarios': reports,
              'inputs': [file_info(path) for path in input_paths], 'daily': file_info(DAILY)}
    if args.check:
        assert report == load_json(RESULT)
    else:
        save_json(RESULT, report)


if __name__ == '__main__':
    main()
