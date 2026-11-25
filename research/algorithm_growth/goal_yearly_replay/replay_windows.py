"""Перенос замороженного годового профиля SPY на все пятилетние окна после 2010."""

from argparse import ArgumentParser
from datetime import datetime
from decimal import Decimal as D, localcontext
import json
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
PROFILE = HERE.parent / 'goal_yearly_profile'
if not (PROFILE / 'profile_experiment.py').is_file():
    PROFILE = HERE.parent / 'yearly_profile'
sys.path.insert(0, str(PROFILE))
import profile_experiment as frozen
from daily_spy import Tape, csv_rows, digest
from early_experiment import window

PROTOCOL = HERE / 'protocol.json'


def merge(*parts):
    merged = {}
    for rows in parts:
        for key, item in rows:
            if key in merged and merged[key] != item:
                raise ValueError(f'Расходятся значения на общей дате {key}')
            merged[key] = item
    return dict(sorted(merged.items()))


def prices(path):
    rows = csv_rows(path)
    days = [r['date'] for r in rows]
    assert days == sorted(set(days)) and days[0] >= '2010-12-31' and days[-1] <= '2021-12-31'
    for row in rows:
        day = row['date']
        mark = D(row['close_usd'])
        volume = int(row['provider_volume'])
        stamp = datetime.fromisoformat(row['known_close_at_utc'])
        assert mark > 0 and volume >= 0 and stamp.tzinfo is not None and stamp.date().isoformat() == day
        yield day, {'date': day, 'close_usd': mark, 'provider_volume': volume, 'known_close_at_utc': stamp.isoformat()}


def payouts(path):
    for row in csv_rows(path):
        day = row['ex_date']
        assert '2010-12-31' <= day <= '2021-12-31' and row['pay_date'] >= day
        amount = D(row['gross_dividend_per_share'])
        assert amount > 0 and row['cusip'] == '78462F103'
        yield day, {'cusip': row['cusip'], 'ex_date': day, 'pay_date': row['pay_date'], 'gross_dividend_per_share': amount}


def as_of_csv(path):
    return [(r['as_of'], (r['observation_month'], D(r['index']))) for r in csv_rows(path)]


def as_of_late(path):
    rows = json.loads(path.read_text())
    return [(r['decision_date'], (r['cpi_reference_month'], D(r['cpi_known'])))
            for r in [rows['reference'], *rows['contribution_days']]]


def actual_cpi(path):
    return [(r.get('observation_month') or r['month'], D(r['index'])) for r in csv_rows(path)]


def load_history(early, middle, late, late_known, late_actual):
    names = ('early_2011_2015', 'middle_2016_2018', 'late_2019_2021')
    folders = (early, middle, late)
    sources = {f'{key}/{name}': folder / name
               for key, folder in zip(names, folders, strict=True) for name in ('prices.csv', 'dividends.csv')}
    sources.update({
        'early_2011_2015/cpi_as_of.csv': early / 'cpi_as_of.csv',
        'early_2011_2015/cpi_actual.csv': early / 'cpi_actual.csv',
        'middle_2016_2018/cpi_as_of.csv': middle / 'cpi_as_of.csv',
        'middle_2016_2018/cpi_actual.csv': middle / 'cpi_actual.csv',
        'late_2019_2021/cpi_asof.json': late_known,
        'late_2019_2021/cpi_actual.csv': late_actual,
    })
    marks = merge(*(prices(folder / 'prices.csv') for folder in folders))
    dividends = merge(*(payouts(folder / 'dividends.csv') for folder in folders))
    signal_cpi = merge(as_of_csv(early / 'cpi_as_of.csv'), as_of_csv(middle / 'cpi_as_of.csv'), as_of_late(late_known))
    actual = merge(actual_cpi(early / 'cpi_actual.csv'), actual_cpi(middle / 'cpi_actual.csv'), actual_cpi(late_actual))
    month_end = {day[:7]: day for day in marks}
    signals = tuple(month_end.values())
    assert (signals[0], signals[-1]) == ('2010-12-31', '2021-12-31')
    assert (len(marks), len(dividends), len(signals)) == (2770, 44, 133)
    assert set(signals) == set(signal_cpi) and set(month_end) == set(actual)
    assert all(prior < signal[:7] and level > 0 for signal, (prior, level) in signal_cpi.items())
    assert all(level > 0 for level in actual.values()) and set(dividends) <= set(marks)
    return Tape(marks, dividends, signals, {k: v[1] for k, v in signal_cpi.items()}, actual,
                {name: digest(path) for name, path in sources.items()})


def load_frozen(replay_plan):
    receipt_path = PROFILE / 'calibration.json'
    assert digest(receipt_path) == replay_plan['frozen_calibration_sha256']
    receipt = json.loads(receipt_path.read_text(), parse_float=D)
    prior = json.loads(frozen.PROTOCOL.read_text(), parse_float=D)
    market = json.loads(frozen.MARKET_PROTOCOL.read_text())
    setup_path = frozen.PROTECTION / 'protocol.json'
    setup = frozen.Guard.from_plan(json.loads(setup_path.read_text(), parse_float=D))
    references = {
        'study_sha256': frozen.PROTOCOL, 'engine_sha256': frozen.EARLY / 'daily_spy.py',
        'guard_sha256': frozen.PROTECTION / 'drawdown_guard.py', 'guard_protocol_sha256': setup_path,
        'order_rule_sha256': PROFILE / 'profile_order.py', 'selector_sha256': PROFILE / 'profile_experiment.py',
        'solver_sha256': frozen.MODEL / 'goal_game.py',
    }
    assert all(receipt[key] == digest(source) for key, source in references.items())
    assert receipt['calibration_last_close'] == '2010-12-31'
    assert [100 * D(c) for c in receipt['selected_profile']['centres']] == replay_plan['fixed_profile_pct']
    assert (prior['annual_profile_half_width_pp'], 100 * setup.cap, prior['months']) == (
        replay_plan['profile_half_width_pp'], replay_plan['drawdown_cap_pct'], replay_plan['months'])
    assert (prior['max_exposure_gap_pp'], prior['max_yearly_exposure_gap_pp'], prior['max_drawdown_gap_pp']) == (
        replay_plan['exposure_gap_limit_pp'], replay_plan['yearly_gap_limit_pp'], replay_plan['drawdown_gap_limit_pp'])
    game = frozen.Game.from_plan(json.loads((frozen.MODEL / 'protocol.json').read_text()))
    actions = frozen.freeze_original(game, market, policy_names=(frozen.BASE,))[frozen.BASE]
    baseline = frozen.make_chooser(game, actions, setup.budget)
    return receipt, prior, market, setup, baseline


def differences(row):
    dynamic, calendar = (row['results'][name] for name in ('dynamic', 'calendar'))
    first, second = (case['real_conditional_exit_usd'] for case in (dynamic, calendar))
    return {
        'dynamic_minus_calendar_shortfall_reduction_usd': calendar['real_shortfall_usd'] - dynamic['real_shortfall_usd'],
        'dynamic_minus_calendar_conditional_exit_usd': first - second if first is not None and second is not None else None,
    }


def signed_counts(values):
    return {
        'count': len(values),
        'dynamic_higher': sum(d > 0 for d in values),
        'calendar_higher': sum(d < 0 for d in values),
        'equal': sum(d == 0 for d in values),
    }


def summarize(windows, starting_wealth, goal):
    mark = [row['dynamic_minus_calendar_real_terminal_usd'] for row in windows]
    exit_ = [row['dynamic_minus_calendar_conditional_exit_usd'] for row in windows]
    shortfall = [row['dynamic_minus_calendar_shortfall_reduction_usd'] for row in windows]
    percent = [100 * value / starting_wealth for value in mark]
    liquidatable = [row for row in windows if row['dynamic_minus_calendar_conditional_exit_usd'] is not None]
    return {
        'windows': len(windows),
        'terminal_mark_comparison': signed_counts(mark),
        'conditional_exit_comparison': signed_counts([x for x in exit_ if x is not None]),
        'goal_shortfall_comparison': signed_counts(shortfall),
        'exit_reverses_sign_count': sum(b is not None and a * b < 0 for a, b in zip(mark, exit_, strict=True)),
        'terminal_delta_pct_of_starting_wealth': {
            'min': min(percent), 'median': median(percent), 'max': max(percent)
        } if percent else None,
        'goals_at_mark': {key: sum(row['results'][key]['goal_met_at_mark'] for row in windows)
                          for key in ('dynamic', 'calendar')},
        'goals_at_conditional_exit': {
            key: sum(row['results'][key]['real_conditional_exit_usd'] >= goal for row in liquidatable)
            for key in ('dynamic', 'calendar')
        },
    }


def calculate(tape, replay_plan, receipt, prior, market, setup, baseline):
    year_end = {int(day[:4]): day for day in tape.signals if day[5:7] == '12'}
    windows = []
    for y in replay_plan['opening_years']:
        path = window(tape, year_end[y], year_end[y + 5], replay_plan['months'])
        row = frozen.test(path, setup, prior, market, baseline, receipt)
        if path.signals[0] == prior['test_first_close']:
            published = json.loads((PROFILE / 'holdout.json').read_text())
            for name in ('daily_closes', 'results', 'test_match', 'different_submitted_quantity_signals'):
                assert json.loads(json.dumps(row[name], default=str)) == published[name], name
        result = {k: v for k, v in row.items() if k != 'inputs_sha256'}
        windows.append({**result, **differences(row), 'non_overlapping_reference': y in replay_plan['reference_non_overlapping_opening_years']})
    comparable = [row for row in windows if row['test_comparable']]
    return {
        'windows': windows,
        'all_windows_description': summarize(windows, market['initial_real_usd'], D(prior['goal_real_usd'])),
        'risk_matched_description': summarize(comparable, market['initial_real_usd'], D(prior['goal_real_usd'])),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    for flag in ('early', 'middle', 'late', 'late-known', 'late-actual'):
        parser.add_argument('--' + flag, type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    plan = json.loads(PROTOCOL.read_text(), parse_float=D)
    receipt, prior, market, setup, baseline = load_frozen(plan)
    tape = load_history(args.early, args.middle, args.late, args.late_known, args.late_actual)
    common = frozen.boundary(tape, '2010-12-31')
    assert all(str(common[key]) == str(value) for key, value in receipt['boundary'].items())
    with localcontext() as arithmetic:
        arithmetic.prec = 42
        results = calculate(tape, plan, receipt, prior, market, setup, baseline)
    report = {
        'protocol_sha256': digest(PROTOCOL), 'replay_source_sha256': digest(Path(__file__)),
        'frozen_calibration_sha256': plan['frozen_calibration_sha256'],
        'reproduced_original_holdout_sha256': digest(PROFILE / 'holdout.json'),
        'first_close': tape.signals[0], 'last_close': tape.signals[-1],
        'input_sha256': tape.receipts, 'shared_profile_pct': plan['fixed_profile_pct'],
        **results,
    }
    payload = json.dumps(report, indent=2, default=str, ensure_ascii=False, allow_nan=False) + '\n'
    path = HERE / 'evidence.json'
    if args.check:
        assert path.read_text() == payload
    else:
        path.write_text(payload)


if __name__ == '__main__':
    main()
