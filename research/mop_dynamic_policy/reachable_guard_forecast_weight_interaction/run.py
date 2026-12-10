"""Cross the frozen forecast and target-weight rules on the same guarded books."""

import argparse
from contextlib import contextmanager
from datetime import date
from fractions import Fraction
from importlib.metadata import version
import json
from math import log
from pathlib import Path
from platform import python_version
from unittest.mock import patch

import pandas as pd
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.reachable_guard_allocation_control import run as control
from research.mop_dynamic_policy.reachable_guard_forecast_blend import run as blend
from tools.s09.s04_economic_rights import MARK
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PAIR, ANNUAL = blend.previous, blend.previous.guard.annual
AVERAGE_RESULT = blend.HERE / 'result.json'
WEIGHT_RESULT = control.HERE / 'result.json'
BASE = blend.BASE
TOLERANCE = 1e-12
PINS = {
    HERE / 'PROTOCOL.md': '5edb87c5c97c196d97df7b6d3783f839267396089948d00aac63528c7567d07b',
    AVERAGE_RESULT: '74152bd747b431823c04814a6f6a55ac68254bcf4d3d7d0a230143cce170a142',
    WEIGHT_RESULT: 'ecc8986166b4a8b723c867c749f67f1dc7979851f442fab6e5fba1c55dd1b5ad',
    Path(blend.__file__): 'b25776fa4b4f69f249b443e260340004a42042bbf78d5feb362171120b2bc7ef',
    Path(control.__file__): 'c151fadb477618f1d0bd7b46a56996092502dbaf399ad7dfda4308c83696624d',
    BASE: 'b5c1fd4351080cd703c69f4b0507a881003734d57658a36c2397c0b395a230b8',
    Path(ANNUAL.__file__): 'b9e5b6e073bae2e393b88e5e772487397ab53cb35267f4213298fbd37c7addf6',
    Path(ANNUAL.nominal.__file__): '4cbce8dc36f6d998262c76117e77c61039fe04686718d6ef7740ab6b48745480',
    ANNUAL.ROOT / 'tools/s09/m04_annual_pair_2020.py': '0c7f0f3e9a99d2d7fa8c02e347a3837eb1861672a8cea6105cbfdcc76a4f1ee9',
}


class MissingHeldInput(RuntimeError):
    def __init__(self, stop, book, sessions):
        super().__init__(str(stop))
        self.book = book
        self.record = {'engine_stop': stop, 'tape_sessions': sessions,
                       'last_verified_close': str(book['daily'][-1]['date']),
                       'verified_closes': len(book['daily']),
                       'verified_prefix_trace': ANNUAL.trace_receipt(book),
                       'resume_condition': 'Подтвердить вход для указанного выпуска и сессии, повторить ту же ветку'}


def checked_inputs():
    items = []
    for path, expected in PINS.items():
        record = file_info(path)
        if record['sha256'] != expected:
            raise ValueError(f'Изменился исходный артефакт {path}')
        items.append(record)
    seen = {}
    for path in (AVERAGE_RESULT, WEIGHT_RESULT, BASE, blend.PAIR):
        receipt = load_json(path)
        for item in receipt['inputs'] + receipt.get('external_dividends', []):
            old = seen.setdefault(item['path'], item)
            if old != item:
                raise ValueError(f'Принятые входы расходятся для {item["path"]}')
    for name, item in seen.items():
        if file_info(ANNUAL.ROOT / name) != item:
            raise ValueError(f'Изменился замороженный вход {name}')
    return items


def replay_inputs(reference, baseline):
    args, rights, weights = PAIR.previous.initialize_market(baseline)
    market, support_m04 = blend.middle_study(args[0], load_json(ANNUAL.nominal.RANKS)['signals'])
    year = PAIR.guard.year_2021
    ranks = load_json(year.BASE_RANKS)['signals'] | load_json(year.FULL_HISTORY)['signals']
    transfer, support_2021 = blend.middle_study(year.scenario_inputs(), ranks)
    if reference['common_rank_audit'] != {'M04': support_m04, '2021': support_2021}:
        raise ValueError('Изменилась поддержка среднего прогноза')
    return (market, *args[1:]), rights, weights, year, transfer


def observe(replay_book, branch, study, tape, settings, limit, guarded):
    book, stop, moments = observed_book(replay_book, branch, study, tape, settings, limit, guarded)
    if stop:
        raise MissingHeldInput(stop, book, len(tape[3]))
    return book, stop, moments


observed_book = PAIR.guard.observed_book


def avg_equal_replay(prepared, baseline, cap, limit):
    args, rights, weights, year, transfer = prepared

    with (threadpool_limits(limits=1),
          patch.object(year, 'scenario_inputs', return_value=transfer),
          patch.object(PAIR.guard, 'observed_book', observe),
          patch.object(control, 'FORECAST', blend.BLEND)):
        return control.replay_equal(args, rights, weights, baseline, cap, limit)


def equal_scope(study, tape, settings, rights, cap, limit, market):
    original_retry = PAIR.certified_retry
    targets = []

    @contextmanager
    def adapted_retry():
        with original_retry() as retries:
            certified = ANNUAL.nominal.solve_allocation

            def equal(method, scenarios, probabilities, **options):
                result, proof = control.equal_target(certified, method, scenarios, probabilities, options)
                targets.append(proof)
                return result

            with patch.object(ANNUAL.nominal, 'solve_allocation', equal):
                yield retries

    with patch.object(PAIR, 'certified_retry', adapted_retry):
        (book, _, signals), retries, physical = PAIR.replay_scoped(
            observe, ANNUAL.replay, PAIR.VARIANT, study, tape, settings, limit, True,
            forecast=blend.BLEND, cap=cap, rights=rights, market=market)
    n = len(signals)
    if targets[:n] != targets[n:] or len(targets) != 2 * n or Fraction(book['accounting']['maximum_nav_error_usd']):
        raise ValueError('Независимые цели или NAV расходятся при повторе отдельного пути')
    return book, signals, retries, physical, dict(zip(signals, targets[:n], strict=True))


def trials(prepared, baseline):
    args, rights, _, year, transfer = prepared
    study, tape, settings, windows, benchmark, rule, calibration, _ = args
    for factor in calibration['regimes']:
        path = str(factor['id'])
        full, plan, receipt = ANNUAL.transformed(tape, settings, windows, benchmark, rule, factor, calibration, ANNUAL.END)
        short, short_plan, _ = ANNUAL.transformed(
            tape, settings, windows, benchmark, rule, factor, calibration, ANNUAL.nominal.PREFIX)
        if ANNUAL.encoded(receipt) != ANNUAL.encoded(baseline['market_transform'][path]):
            raise ValueError(f'Изменилась трансформация пути М04 {path}')
        yield path, (study, full, plan, rights), (study, short, short_plan, rights)
    raw, _ = year.source_tape(year.FIRST, year.LAST, load_json(year.RULE))
    source, right, _ = year.source_rights(raw)
    tape, right, _ = year.restore(source, right, end=year.LAST)
    settings = {**load_json(year.LEDGER_RULE), 'first_session': str(year.FIRST)}
    gate = ANNUAL.nominal.gate
    full, plan = gate.through(tape, settings, year.LAST)
    short, short_plan = gate.through(tape, settings, sorted(full[3])[1])
    yield '2021', (transfer, full, plan, right), (transfer, short, short_plan, right)


def split_stopped_trace(book, signals, end):
    scheduled = {str(day): pd.Timestamp(frame.next_scheduled_session.iloc[0]).date()
                 for day, frame in signals.items()}
    trace = ANNUAL.dated_fields(book, end)
    if (trace != {field: book[field] for field in ANNUAL.FIELDS}
            or {str(row[0]) for row in trace['submitted']} != trace['signals'].keys()):
        raise ValueError('Остановленный счет сохраняет данные после последнего закрытия или несвязанные заявки')
    pending = {day for day in trace['signals'] if scheduled[day] > end}
    match = trace | {
        'signals': {day: signal for day, signal in trace['signals'].items() if day not in pending},
        'submitted': [row for row in trace['submitted'] if str(row[0]) not in pending],
    }
    boundary = {
        'scheduled_execution_dates': {day: str(scheduled[day]) for day in sorted(pending)},
        'signals': {day: signal for day, signal in trace['signals'].items() if day in pending},
        'submitted': [row for row in trace['submitted'] if str(row[0]) in pending],
        'fills': [],
    }
    return match, boundary


def recovered_prefix(stopped, source, cap, limit, market):
    book = stopped.book
    study, full, plan, rights = source
    end = date.fromisoformat(stopped.record['last_verified_close'])
    if Fraction(book['accounting']['maximum_nav_error_usd']):
        raise ValueError('Невозможно принять префикс с ошибкой независимого NAV')
    expected, boundary = split_stopped_trace(book, full[2], end)
    result = {'scope': None, 'ledger_sha256': None, 'stopped_ledger_on_common_dates_sha256': None,
              'not_replayed_unexecuted_boundary': boundary}
    if not expected['signals']:
        return result
    tape, settings = ANNUAL.nominal.gate.through(full, plan, end)
    physical_prefix = PAIR.physical_prefix

    def late_prefix(tape, settings, study, rights):
        # A late stop can follow all 12 decisions and still omit the last daily mark.
        with patch.object(PAIR.guard, 'STEPS', PAIR.guard.STEPS + 1):
            return physical_prefix(tape, settings, study, rights)

    with patch.object(PAIR, 'physical_prefix', late_prefix):
        short, _, _, scope, _ = equal_scope(study, tape, settings, rights, cap, limit, market)
    actual = {field: short[field] for field in ANNUAL.FIELDS}
    live_sha, physical_sha = ANNUAL.trace_receipt(expected), ANNUAL.trace_receipt(actual)
    if actual != expected or live_sha != physical_sha:
        raise ValueError('Четыре журнала физического префикса расходятся на совместных датах')
    return result | {'scope': scope, 'ledger_sha256': physical_sha, 'stopped_ledger_on_common_dates_sha256': live_sha,
                     'common_trace_counts': {field: len(rows) for field, rows in actual.items()}}


def recover_independent_paths(prepared, baseline, cap, limit, fixture=None):
    books, traces, targets, blocked = {}, {}, {}, {}
    with (threadpool_limits(limits=1),
          patch.object(PAIR.guard.policy, '_candidates', PAIR.guard.grid.refined_candidates)):
        for path, full, short in trials(prepared, baseline):
            market = path != '2021'
            if fixture and fixture[0] == path:
                session, issue = fixture[1:]
                study, tape, plan, rights = full
                marks = tape[0].copy()
                key = pd.Timestamp(session), issue
                if pd.isna(marks.at[key, MARK]):
                    raise ValueError('Для отрицательной проверки нужна исходная оценка удержания')
                marks.at[key, MARK] = float('nan')
                marks.at[key, 'quote_status'] = 'audit_missing_held'
                full = (study, (marks, *tape[1:]), plan, rights)
            try:
                book, signals, _, _, full_targets = equal_scope(*full, cap, limit, market)
            except MissingHeldInput as stopped:
                blocked[path] = stopped.record | {'group': 'M04' if market else '2021', 'path': path,
                                                 'common_verified_closes': stopped.record['verified_closes'],
                                                 'physical_common_prefix': recovered_prefix(stopped, full, cap, limit, market)}
                continue
            prefix, early_signals, _, _, short_targets = equal_scope(*short, cap, limit, market)
            ANNUAL.nominal.verify_prefix(book, prefix)
            if (not short_targets or any(full_targets[day] != row for day, row in short_targets.items())
                    or any(signals[day] != row for day, row in early_signals.items())):
                raise ValueError(f'{path}: расходится префикс целей или риска')
            compact = ANNUAL.compact(book, None)
            causal = {'through': str(max(short[1][3])), 'ledger_sha256': ANNUAL.trace_receipt(prefix)}
            summarized = PAIR.previous.summarize(compact | ({'causal_prefix': causal} if market else {}), signals, limit)
            books[path] = summarized if market else summarized | {'causal_prefix': causal}
            targets[path] = {'targets': full_targets, 'matched_prefix': sorted(short_targets)}
            traces[path] = book
    return books, traces, targets, blocked


def all_books(arm):
    transfer = {'2021': arm['calendar_2021']} if 'calendar_2021' in arm else {}
    return arm['market_paths'] | transfer


def path_growth(book):
    terminal = Fraction(book['book']['summary']['terminal_nav_usd'])
    loss = Fraction(book['book']['terminal_loss_usd'])
    return log(terminal / (terminal + loss))


def signed(value):
    if abs(value) <= TOLERANCE:
        return 'equal'
    return 'kelly_higher' if value > 0 else 'equal_weights_higher'


def contrast(arms, weights, equal_traces, blend_ref, control_ref):
    outcomes = {name: all_books(arm) for name, arm in arms.items()}
    total_months = 0
    contrasts = {}
    beta, mix = ('boosted_kelly', 'boosted_equal'), ('average_kelly', 'average_equal')
    for path, actual in equal_traces.items():
        path_books = {name: group[path] for name, group in outcomes.items()}
        grows = {name: path_growth(book) for name, book in path_books.items()}
        difference = {
            'boosted': grows[beta[0]] - grows[beta[1]],
            'average': grows[mix[0]] - grows[mix[1]],
        }
        interaction = difference['average'] - difference['boosted']
        comparison = {'annual_net_log_growth': grows, 'kelly_minus_equal': difference,
                      'log_growth_interaction': interaction,
                      'kelly_preference': {label: signed(value) for label, value in difference.items()}}
        risk = {}
        for field in blend.RISK_FIELDS:
            counts = {name: book['counts'][field] for name, book in path_books.items()}
            risk[field] = {'counts': counts, 'interaction': counts[mix[0]] - counts[mix[1]]
                           - counts[beta[0]] + counts[beta[1]]}
        month_rows = []
        day_values = {str(item['date']): Fraction(item['nav_usd']) for item in actual['daily']}
        boost_pairs = control_ref['pairs'][path]['months']
        mix_pairs = blend_ref['paired'][blend.BOOSTED][path]['months']
        for boost, average in zip(boost_pairs, mix_pairs, strict=True):
            start, end = boost['start'], boost['end']
            if ((start, end) != (average['start'], average['end'])
                    or abs(boost['kelly'] - average[blend.BOOSTED]) > TOLERANCE):
                raise ValueError(f'{path}: уже принятые месяцы или бустинг разошлись')
            a = log(day_values[end] / day_values[start])
            delta_mix = average[blend.BLEND] - a
            month_rows.append({'start': start, 'end': end, 'average_equal_log_growth': a,
                               'kelly_minus_equal_boosted': boost['kelly_minus_equal'],
                               'kelly_minus_equal_average': delta_mix,
                               'monthly_log_growth_interaction': delta_mix - boost['kelly_minus_equal']})
        if len(month_rows) != 12 or abs(sum(row['monthly_log_growth_interaction']
                                             for row in month_rows) - interaction) > TOLERANCE:
            raise ValueError(f'{path}: 12 месячных эффектов не сходятся с годовым эффектом')
        contrasts[path] = comparison | {'risk': risk, 'months': month_rows}
        total_months += len(month_rows)
    if total_months != 12 * len(equal_traces):
        raise ValueError('Должны совпасть 12 месячных пар каждого завершенного пути')
    combined = {}
    if weights.keys() <= contrasts.keys():
        combined['M04'] = {
            forecast: sum(float(weight) * contrasts[key]['kelly_minus_equal'][forecast] for key, weight in weights.items())
            for forecast in ('boosted', 'average')
        }
    if '2021' in contrasts:
        combined['2021'] = contrasts['2021']['kelly_minus_equal']
    groups = {}
    for name, effect in combined.items():
        signs = {forecast: signed(value) for forecast, value in effect.items()}
        delta = effect['average'] - effect['boosted']
        groups[name] = {'kelly_minus_equal': effect, 'log_growth_interaction': delta,
                        'point_interaction_exceeds_tolerance': abs(delta) > TOLERANCE,
                        'kelly_preference': signs,
                        'preference_reverses': set(signs.values()) == {'kelly_higher', 'equal_weights_higher'}}
    market_es = None
    if 'M04' in combined:
        es = {name: Fraction(arm['market_tails']['var_es']['99/100']['es_usd']) for name, arm in arms.items()}
        difference_es = {'boosted': es[beta[0]] - es[beta[1]], 'average': es[mix[0]] - es[mix[1]]}
        market_es = {'by_cell': es, 'kelly_minus_equal': difference_es,
                     'interaction': difference_es['average'] - difference_es['boosted']}
    return {
        'paths': contrasts,
        'groups': groups,
        'market_es99_usd': market_es,
        'compared_months': total_months,
    }


def partial_result(common, arms, prepared, baseline, cap, limit, reference, controls, fixture=None):
    books, traces, targets, blocked = recover_independent_paths(prepared, baseline, cap, limit, fixture)
    if not blocked:
        raise ValueError('При повторе пропуск больше не воспроизводится')
    weights = prepared[2]
    markets = {key: books[key] for key in weights if key in books}
    trial = {'market_paths': markets}
    if len(markets) == len(weights):
        trial['market_tails'] = ANNUAL.tails(
            {path: {PAIR.VARIANT: book['book']} for path, book in markets.items()}, weights)[PAIR.VARIANT]
    if '2021' in books:
        trial['calendar_2021'] = books['2021']
    comparison = contrast(arms | {'average_equal': trial}, weights, traces, reference, controls)
    return common | {
        'status': 'blocked_at_missing_held_input', 'blocked': blocked,
        'groups_not_evaluated': sorted({'M04', '2021'} - comparison['groups'].keys()),
        'completed_added_cell_paths': books, 'completed_equal_weight_checks': targets,
        'comparison': comparison,
    }


def calculate(*, fixture=None):
    items = checked_inputs()
    reference, controls, baseline = (load_json(path) for path in (AVERAGE_RESULT, WEIGHT_RESULT, BASE))
    setup = reference['setup']
    expected_runtime = setup['runtime']
    runtime = {'python': python_version(), **{name: version(name) for name in expected_runtime if name != 'python'}}
    if setup != controls['setup'] or runtime != expected_runtime:
        raise ValueError('Два принятых сравнения используют разные параметры или среду')
    cap = dict(PAIR.CAPS)[blend.CAP_NAME]
    limit = PAIR.guard.equal_step_limit()
    if cap != Fraction(1, 20) or cap != Fraction(reference['cap']) or Fraction(limit) != Fraction(setup['g']):
        raise ValueError('Изменился порог риска или предел покупок')
    forecasts = reference['forecasts']
    if forecasts[blend.BOOSTED] != controls['kelly']:
        raise ValueError('Общая книга бустинга с Келли расходится между опытами')
    arms = {'boosted_kelly': controls['kelly'], 'boosted_equal': controls['equal'],
            'average_kelly': forecasts[blend.BLEND]}
    common = {'inputs': items + [file_info(Path(__file__))], 'setup': setup,
              'limit': cap, 'accepted_cells': list(arms)}
    prepared = replay_inputs(reference, baseline)
    if fixture:
        return partial_result(common, arms, prepared, baseline, cap, limit, reference, controls, fixture)
    try:
        arms['average_equal'], traces, equal_targets = avg_equal_replay(prepared, baseline, cap, limit)
    except MissingHeldInput:
        return partial_result(common, arms, prepared, baseline, cap, limit, reference, controls)
    if any(arm['physical_prefixes'] != arms['average_equal']['physical_prefixes'] for arm in arms.values()):
        raise ValueError('Физические префиксы четырех комбинаций расходятся')
    weights = prepared[2]
    if traces.keys() != (weights.keys() | {'2021'}):
        raise ValueError('У полной проверки должны быть четыре денежные книги')
    return common | {
        'status': 'complete',
        'added_cell': arms['average_equal'],
        'added_equal_weight_checks': equal_targets,
        'comparison': contrast(arms, weights, traces, reference, controls),
    }


def check_missing_inputs():
    healthy = calculate()
    if healthy['status'] != 'complete':
        raise ValueError('Отрицательному тесту нужен полный исходный счет')
    original, original_books = healthy['comparison'], all_books(healthy['added_cell'])
    report = {}
    fixtures = (
        ('m04_terminal', '1', '2020-12-30', 'CUSIP.00206R102', '2020-12-29', 'M04', 252, {}),
        ('2021_terminal', '2021', '2021-12-31', 'CUSIP.025537101', '2021-12-30', '2021', 252, {}),
        ('m04_pending_submission', '1', '2020-03-02', 'CUSIP.704326107', '2020-02-28', 'M04', 41,
         {'2020-02-28': '2020-03-02'}),
    )
    for name, path, day, key, prior, group, sessions, pending in fixtures:
        changed = calculate(fixture=(path, day, key))
        blockers = changed['blocked']
        record = blockers[path]
        stop = record['engine_stop']
        compared = changed['comparison']
        proof = record['physical_common_prefix']
        boundary = proof['not_replayed_unexecuted_boundary']
        live_sha, common_sha = record['verified_prefix_trace'], proof['ledger_sha256']
        differing = {field for field in ANNUAL.FIELDS if live_sha[field] != common_sha[field]}
        if (list(blockers) != [path] or record['group'] != group or record['path'] != path
                or record['last_verified_close'] != prior or record['common_verified_closes'] != sessions
                or proof['scope']['sessions'] != sessions or proof['common_trace_counts']['daily'] != sessions
                or common_sha != proof['stopped_ledger_on_common_dates_sha256']
                or boundary['scheduled_execution_dates'] != pending or boundary['signals'].keys() != pending.keys()
                or {str(row[0]) for row in boundary['submitted']} != pending.keys() or boundary['fills']
                or differing != ({'signals', 'submitted'} if pending else set())
                or (pending and proof['common_trace_counts']['signals'] != 2)
                or (stop['day'], stop['key'], stop['reason']) != (day, key, 'audit_missing_held')
                or changed['groups_not_evaluated'] != [group] or compared['compared_months'] != 36):
            raise ValueError(f'Не сохранились точный путь и общий префикс проверки {path}')
        stable_paths = {name: value for name, value in original['paths'].items() if name != path}
        stable_groups = {name: value for name, value in original['groups'].items() if name != group}
        market_es = original['market_es99_usd'] if group == '2021' else None
        stable_books = {name: value for name, value in original_books.items() if name != path}
        if (compared['paths'] != stable_paths or compared['groups'] != stable_groups
                or compared['market_es99_usd'] != market_es
                or ANNUAL.encoded(changed['completed_added_cell_paths']) != ANNUAL.encoded(stable_books)):
            raise ValueError(f'Пропуск {path} изменил независимый результат')
        report[name] = {'stop': record, 'preserved_groups': list(stable_groups), 'unchanged_paths': list(stable_paths)}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--check-stops', action='store_true')
    args = parser.parse_args()
    if args.check_stops:
        print(json.dumps(check_missing_inputs(), ensure_ascii=False, indent=2, default=str))
        return
    content = json.dumps(calculate(), ensure_ascii=False, sort_keys=True, indent=2, default=str, allow_nan=False) + '\n'
    output = HERE / 'result.json'
    if args.write:
        output.write_text(content, encoding='utf-8')
    elif output.read_text(encoding='utf-8') != content:
        parser.exit(1, 'Факторное сравнение прогноза и весов разошлось с квитанцией\n')
    print('Факторное сравнение прогноза и весов воспроизведено')


if __name__ == '__main__':
    main()
