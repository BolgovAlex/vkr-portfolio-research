"""Replay the fixed buy grid with an additional conditional negative-moment limit."""

import argparse
from decimal import Context, Decimal as D, localcontext
from fractions import Fraction
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.annual_replay import run as annual
from research.mop_dynamic_policy.annual_replay.execution_stress.run import verify_baseline
from research.mop_dynamic_policy.conditional_moment_risk import run as diagnostic
from research.mop_dynamic_policy.order_policy import policy
from research.mop_dynamic_policy.refined_order_annual_risk import run as grid_annual
from research.mop_dynamic_policy.refined_order_grid import run as grid
from research.mop_dynamic_policy.transfer_annual_2021 import run as year_2021
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
GRID_RECEIPT = grid_annual.HERE / 'result.json'
MOMENT_RECEIPT = diagnostic.HERE / 'result.json'
POWER = 20
STEPS = 12
FLOOR = D('0.8')
TARGET = D('0.05')
VARIANT = annual.PRICE_VARIANT


def equal_step_limit():
    with localcontext(Context(prec=50)):
        return (TARGET / FLOOR ** POWER) ** (D(1) / STEPS)


def moment_choice(packages, rejected, nav, probabilities, limit, guarded, choose):
    with localcontext(Context(prec=50)):
        capital = D(str(nav))
        weights = [D(str(p)) for p in probabilities]
        moments = {row.name: diagnostic.envelope_moment(row.worst_terminal_nav, capital, weights, POWER)
                   for row in packages}
        eligible = [row for row in packages if row.passes_risk_limit and moments[row.name] <= limit]
        if not guarded:
            decision = choose(packages, rejected)
        else:
            if eligible:
                selected = min(eligible, key=lambda row: (-row.expected_log_gross, row.submitted_notional, row.name))
            else:
                selected = min(packages, key=lambda row: (moments[row.name], row.upper_loss_probability,
                                                          row.submitted_notional, row.name))
            decision = policy.Decision(selected, not selected.passes_risk_limit, packages, rejected)
    selected = decision.selected
    k = moments[selected.name]
    return decision, {
        'selected_package': selected.name, 'K_t': k, 'upper_monthly_loss_probability': selected.upper_loss_probability,
        'monthly_probability_breach': not selected.passes_risk_limit, 'moment_breach': k > limit,
        'no_joint_package': not eligible, 'fallback_used': guarded and not eligible,
        'pre_order_nav_usd': capital, 'jointly_feasible_packages': [row.name for row in eligible],
        'candidate_scores': {row.name: {'K_t': moments[row.name], 'upper_monthly_loss_probability': row.upper_loss_probability,
                                       'expected_log_gross': row.expected_log_gross, 'submitted_notional_usd': row.submitted_notional}
                             for row in packages},
    }


def observed_book(replay, branch, study, tape, settings, limit, guarded):
    driver = annual.nominal.replay_targets
    choose_package = annual.nominal.choose_order_package
    choose = policy._choose
    observations = {}

    def observe_driver(inputs, plan, target, *, name, order_fraction=D(1), package_policy=None):
        if package_policy is None:
            raise ValueError('Ожидалось заданное правило пакета с бустингом')

        def observe_signal(day, held, prices, nav, cash, fee, orders):
            def evaluate(*args, **kwargs):
                if kwargs.get('objective_slippage_bps') != 10:
                    raise ValueError('Изменилась цена в цели пакета')
                probabilities = args[2]

                def choice(packages, rejected):
                    decision, row = moment_choice(packages, rejected, nav, probabilities, limit, guarded, choose)
                    if observations.setdefault(str(day), row) != row:
                        raise ValueError(f'{day}: момент и флаги расходятся в двух циклах учета')
                    return decision

                with patch.object(policy, '_choose', choice):
                    return choose_package(*args, **kwargs)

            with patch.object(annual.nominal, 'choose_order_package', evaluate):
                return package_policy(day, held, prices, nav, cash, fee, orders)

        return driver(inputs, plan, target, name=name, order_fraction=order_fraction, package_policy=observe_signal)

    with patch.object(annual.nominal, 'replay_targets', observe_driver):
        book, stop = replay(branch, study, tape, settings)
    if observations.keys() != book['signals'].keys() or any(
            book['signals'][day]['package_audit']['selected'] != row['selected_package']
            or book['signals'][day]['package_audit']['risk_breach'] != row['monthly_probability_breach']
            for day, row in observations.items()):
        raise ValueError('Сигнальные моменты расходятся с принятыми решениями книги')
    return book, stop, observations


def annual_books(args, limit, guarded, regime_ids):
    replay = annual.replay
    captured = []

    def observe(branch, study, tape, settings):
        book, stop, diagnostics = observed_book(replay, branch, study, tape, settings, limit, guarded)
        captured.append(diagnostics)
        return book, stop

    with (patch.object(annual, 'replay', observe),
          patch.object(policy, '_candidates', grid.refined_candidates)):
        books, _, market_transform = annual.conditional_books(*args)
    if len(captured) != 2 * len(regime_ids):
        raise ValueError('Неполная диагностика полных и причинных префиксов')
    moments = {}
    for path, full, prefix in zip(regime_ids, captured[::2], captured[1::2], strict=True):
        if not prefix or any(full.get(day) != row for day, row in prefix.items()):
            raise ValueError(f'{path}: моменты на префиксе изменились при добавлении будущих дней')
        if len(full) != books[path][VARIANT]['decisions']:
            raise ValueError(f'{path}: нет части принятых сигналов')
        moments[path] = {'signals': full, 'matched_causal_prefix_signals': list(prefix),
                         **{field: sum(row[field] for row in full.values())
                            for field in ('monthly_probability_breach', 'moment_breach', 'no_joint_package', 'fallback_used')}}
    return books, market_transform, moments


def paired_results(base, guarded, weights):
    common = grid_annual.paired_outcomes(base, guarded, weights)
    pairs = {}
    for path, row in common['by_path'].items():
        pairs[path] = {'weight': row['weight']}
        for field in ('terminal_loss_usd', 'annual_maximum_drawdown'):
            values = row[field]
            pairs[path][field] = {'grid_1_8': values['coarse'], 'guard': values['refined'],
                                  'guard_minus_grid': values['refined_minus_coarse']}
    support = common['support_mass']
    return {'by_path': pairs, 'support_mass': {'both_complete': support['both_complete'], 'grid_only': support['coarse_only'],
                                              'guard_only': support['refined_only'], 'neither_complete': support['neither_complete']},
            'exceedance_probability_guard_minus_grid': common['exceedance_probability_refined_minus_coarse']}


def calendar_2021(limit):
    saved = load_json(grid.HERE / 'result.json')['2021']['refined']
    study = year_2021.scenario_inputs()
    raw, _ = year_2021.source_tape(year_2021.FIRST, year_2021.LAST, load_json(year_2021.RULE))
    base, base_rights, _ = year_2021.source_rights(raw)
    prepared, rights, _ = year_2021.restore(base, base_rights, end=year_2021.LAST)
    tape, plan = annual.nominal.gate.through(
        prepared, {**load_json(year_2021.LEDGER_RULE), 'first_session': str(year_2021.FIRST)}, year_2021.LAST)
    short_end = sorted(tape[3])[1]
    short, short_plan = annual.nominal.gate.through(tape, plan, short_end)
    result = {}
    with rights.adapt(), year_2021.certified_retry(), patch.object(policy, '_candidates', grid.refined_candidates):
        for label in ('base', 'guard'):
            guarded = label == 'guard'
            book, stop, moments = observed_book(annual.replay, VARIANT, study, tape, plan, limit, guarded)
            prefix, prefix_stop, short_moments = observed_book(annual.replay, VARIANT, study, short, short_plan, limit, guarded)
            if stop or prefix_stop:
                return {'status': 'incomplete', 'arm': label, 'missing_input': stop or prefix_stop}
            annual.nominal.verify_prefix(book, prefix)
            if any(moments.get(day) != row for day, row in short_moments.items()) or (len(book['daily']), len(moments)) != (253, 12):
                raise ValueError('Дополнительный счет 2021 не прошел проверку календаря или префикса')
            if not guarded:
                normalized = json.loads(annual.encoded(book))
                hashes = {field: sha256(json.dumps(normalized[field], sort_keys=True).encode()).hexdigest()
                          for field in saved['trace_sha256']}
                if hashes != saved['trace_sha256']:
                    raise ValueError('Исходный перенос 2021 с сеткой 1/8 расходится с квитанцией')
            result[label] = {'book': annual.compact(book, None), 'moment_signals': moments,
                             'causal_prefix': {'through': str(short_end), 'ledger_sha256': annual.trace_receipt(prefix)}}
    before, after = (D(result[label]['book']['summary']['terminal_nav_usd']) for label in ('base', 'guard'))
    return {'status': 'complete', 'books': result, 'base_matches_saved': True, 'guard_minus_base_nav_usd': after - before}


def calculate():
    original = verify_baseline(grid_annual.BASELINE)
    prior_grid = load_json(GRID_RECEIPT)
    runtime = {'python': python_version(), **{name: version(name) for name in original['runtime'] if name != 'python'}}
    if runtime != original['runtime'] or runtime != prior_grid['runtime']:
        raise ValueError('Среда расходится с замороженным годовым счетом')
    for item in prior_grid['inputs']:
        if file_info(annual.ROOT / item['path']) != item:
            raise ValueError(f'Изменился вход предыдущей годовой сетки, {item["path"]}')
    limit = equal_step_limit()
    first = load_json(MOMENT_RECEIPT)['development_first_signals']
    for row in first.values():
        budget = row['budgets'][str(POWER)]
        if D(budget['equal_step_budget']) != limit or not budget['candidates']['buys_1_of_8']['within_equal_year_budget']:
            raise ValueError('Параметры расходятся с проверкой первого сигнала')
    plan = load_json(annual.m04.STUDY / 'protocol.json')
    calibration = load_json(annual.m04.locked(annual.m04.MARKET / 'calibration.json', plan['calibration_sha256']))
    weights = {str(row['id']): Fraction(row['weight']) for row in calibration['regimes']}
    weight_strings = {key: str(value) for key, value in weights.items()}
    if not weight_strings == prior_grid['market_weights'] == original['market_weights'] == grid_annual.MARKET_WEIGHTS:
        raise ValueError('Изменились массы трех путей М04')
    _, _, settings, rule, _, _, tape, windows, rights, _, benchmark, _, dates, _ = annual.m04.load_study(plan)
    study = annual.nominal.study_scenarios()
    calendar = {'origin': str(dates[0]), 'terminal': str(dates[-1]), 'marks': len(dates), 'transitions': len(dates) - 1}
    if (calendar != prior_grid['calendar'] or len(dates) != 253 or dates[-1] != annual.END
            or len(study) != STEPS or list(study) != list(tape[2])
            or any(set(row[0]) - set(tape[2][day].security_id) for day, row in study.items())
            or any(len(row['levels']) != len(dates) for row in calibration['regimes'])):
        raise ValueError('Изменились горизонт, сигнал или состав М04')
    args = study, tape, settings, windows, benchmark, rule, calibration, (VARIANT,)
    with threadpool_limits(limits=1), rights.adapt(), annual.use_economic_units(rights.locked_ids):
        base, base_transform, base_moments = annual_books(args, limit, False, list(weights))
        base_tails = annual.tails(base, weights)[VARIANT]
        if (annual.encoded(base) != annual.encoded(prior_grid['refined']['books'])
                or base_tails != prior_grid['refined']['tails']
                or annual.encoded(base_transform) != annual.encoded(prior_grid['market_transform'])):
            raise ValueError('Базовая сетка 1/8 расходится с сохраненными книгами, префиксами или хвостом')
        guarded, guard_transform, guard_moments = annual_books(args, limit, True, list(weights))
    if guard_transform != base_transform:
        raise ValueError('Книги получили разные рыночные преобразования')
    for arm, moments in ((base, base_moments), (guarded, guard_moments)):
        for path, row in arm.items():
            book = row[VARIANT]
            if (Fraction(book['accounting']['maximum_nav_error_usd'])
                    or (book['status'] == 'complete' and (book['sessions'], book['decisions']) != (253, STEPS))
                    or book['signals_with_monthly_risk_breach'] != moments[path]['monthly_probability_breach']):
                raise ValueError(f'{path}: расходятся независимый учет, календарь или флаги месячного риска')
    paths = (grid_annual.BASELINE, GRID_RECEIPT, MOMENT_RECEIPT, grid.HERE / 'result.json',
             Path(diagnostic.__file__), Path(grid.__file__), Path(policy.__file__), Path(__file__), HERE / 'PROTOCOL.md',
             year_2021.HERE / 'result.json', year_2021.FORECAST, Path(year_2021.__file__))
    return {'setup': {'power': POWER, 'g': limit, 'floor': FLOOR, 'target': TARGET, 'steps': STEPS,
                      'runtime': runtime, 'calendar': calendar, 'market_weights': weight_strings},
            'inputs': [file_info(path) for path in paths], 'external_dividends': prior_grid['external_dividends'],
            'market_transform': base_transform, 'base_matches_saved': True,
            'base': {'books': base, 'moments': base_moments, 'tails': base_tails},
            'guard': {'books': guarded, 'moments': guard_moments, 'tails': annual.tails(guarded, weights)[VARIANT]},
            'paired': paired_results(base, guarded, weights), 'calendar_2021': calendar_2021(limit)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Повтор с ограничением момента расходится с result.json\n')
        print('Три пути М04, сигнальные моменты, префиксы и хвост совпали с квитанцией')
    else:
        args.output.write_text(content, encoding='utf-8')


if __name__ == '__main__':
    main()
