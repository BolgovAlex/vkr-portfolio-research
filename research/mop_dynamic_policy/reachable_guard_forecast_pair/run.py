"""Compare two frozen forecast inputs under the same buying and risk limits."""

import argparse
from contextlib import nullcontext
from dataclasses import replace
from fractions import Fraction
from importlib.metadata import version
import json
from math import log
from pathlib import Path
from platform import python_version
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.causal_prefix_suite.run import clip_inputs
from research.mop_dynamic_policy.moment_guard_replay import run as guard
from research.mop_dynamic_policy.paired_calendar_robustness.run import nav_lookup, paired_months
from research.mop_dynamic_policy.reachable_guard_replay import run as previous
from research.mop_dynamic_policy.transfer_replay_2021.run import certified_retry
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
REFERENCE = previous.HERE / 'result.json'
REFERENCE_SHA = 'd8ef00743e3040e88e91aa6158a90ded84b8ab49006d6656be17796f249e316f'
PROTOCOL_SHA = '7cbe97970a294017f26d3dbd0c68c3a0b031d503423d133d543be7aded1f9e4f'
NUMERICS_SHA = 'c9e94d24bd097e6b8799c83ecdfd30ed1b11d275985c7f27ff56932c99646e42'
CAPS = tuple((name, cap) for name, cap in previous.CAPS if cap is not None)
FORECASTS = ('history', 'boosted_market')
VARIANT = guard.VARIANT


def verify_laws(study):
    counts = {}
    for day, (ids, probabilities, laws) in study.items():
        if (len(ids) != len(set(ids)) or not len(probabilities)
                or any(laws[name].shape != (len(probabilities), len(ids)) for name in FORECASTS)
                or (laws[FORECASTS[0]] == laws[FORECASTS[1]]).all()):
            raise ValueError(f'{day}: неполная общая поддержка или совпадающие прогнозы')
        counts[str(day)] = {'assets': len(ids), 'scenarios': len(probabilities)}
    if len(counts) != guard.STEPS:
        raise ValueError('Нужны все 12 сигналов на общей поддержке')
    return counts


def physical_prefix(tape, settings, study, rights):
    end = max(tape[3])
    clipped_rights = replace(
        rights,
        spin_offs={key: value for key, value in rights.spin_offs.items() if key[0] <= end},
        valuation_only=frozenset(key for key in rights.valuation_only if key[0] <= end),
        split_fractions={key: value for key, value in rights.split_fractions.items() if key[0] <= end},
    )
    future_locked_ids = rights.locked_ids - clipped_rights.locked_ids
    registry = [item for item in tape[8] if item.instrument_id not in future_locked_ids]
    clipped_tape, clipped_settings = clip_inputs((*tape[:8], registry, tape[9]), settings, end)
    marks, events, signals, clocks, releases, cta, halts, trading, _, _ = clipped_tape
    forecasts = {day: study[day] for day in signals}
    dated_inputs = set(events) | set(signals) | set(clocks) | set(releases)
    dated_inputs.update(day for day, _ in cta.keys() | halts | trading)
    if any(day > end for day in dated_inputs) or len(forecasts) >= guard.STEPS:
        raise ValueError('Короткие входы содержат даты после отсечки')
    evidence = {
        'last_day': str(end), 'sessions': len(clocks), 'nominal_marks': len(marks),
        'event_dates': len(events), 'event_rows': sum(len(rows) for rows in events.values()),
        'forecasts': len(forecasts), 'release_keys': len(releases),
        'retained_release_values_after_cutoff': sum(day > end for day in releases.values()),
        'cta_keys': len(cta), 'halt_keys': len(halts), 'trade_keys': len(trading),
        'locked_economic_ids': sorted(clipped_rights.locked_ids),
        'excluded_future_locked_ids': sorted(future_locked_ids),
    }
    return clipped_tape, clipped_settings, forecasts, clipped_rights, evidence


def replay_scoped(observe, replay, branch, study, tape, settings, limit, guarded, *, forecast, cap, rights, market):
    annual = guard.annual
    nominal = annual.nominal
    state_scenarios = nominal.state_scenarios
    prefix = None
    if len(tape[3]) < 253:
        tape, settings, study, rights, prefix = physical_prefix(tape, settings, study, rights)
    arguments = replay, branch, study, tape, settings, limit, guarded
    calls = []

    def state(law, name, held):
        calls.append(name)
        return state_scenarios(law, name, held)

    economic = annual.use_economic_units(rights.locked_ids) if market else nullcontext()
    with rights.adapt(), economic, certified_retry() as retries:
        if not guarded:
            return observe(*arguments), list(retries), prefix
        spec = nominal.BRANCHES['boosted_risk']
        if branch != VARIANT or spec != ('boosted_market', 'kelly', True):
            raise ValueError('Изменилась принятая ветка прогноза, весов или исполнения')
        with (patch.dict(nominal.BRANCHES, {'boosted_risk': (forecast, *spec[1:])}),
              patch.object(nominal, 'state_scenarios', state)):
            book, stop, signals = previous.replay_with_cap(observe, cap, *arguments)
        if (stop or book['forecast'] != forecast
                or calls != [forecast] * (4 * len(signals))):
            raise ValueError('Прогноз не совпадает в целях и проверке пакета обоих денежных циклов')
    return (book, stop, signals), list(retries), prefix


def replay_transfer(observe, baseline, forecast, cap, limit):
    annual = guard.annual
    year = guard.year_2021
    study = year.scenario_inputs()
    raw, _ = year.source_tape(year.FIRST, year.LAST, load_json(year.RULE))
    input_tape, base_rights, _ = year.source_rights(raw)
    prepared, rights, _ = year.restore(input_tape, base_rights, end=year.LAST)
    gate = annual.nominal.gate
    tape, plan = gate.through(prepared, {**load_json(year.LEDGER_RULE), 'first_session': str(year.FIRST)}, year.LAST)
    end = sorted(tape[3])[1]
    short, short_plan = gate.through(tape, plan, end)
    with patch.object(guard.policy, '_candidates', guard.grid.refined_candidates):
        for guarded in (False, True):
            scope = {'forecast': forecast, 'cap': cap, 'rights': rights, 'market': False}
            (book, stop, signals), full_retries, _ = replay_scoped(
                observe, annual.replay, VARIANT, study, tape, plan, limit, guarded, **scope)
            (prefix, short_stop, short_signals), prefix_retries, physical = replay_scoped(
                observe, annual.replay, VARIANT, study, short, short_plan, limit, guarded, **scope)
            if stop or short_stop or any(signals.get(day) != row for day, row in short_signals.items()):
                raise ValueError('Прерван причинный перенос 2021 или разошлись его сигналы')
            annual.nominal.verify_prefix(book, prefix)
            causal = {'through': str(end), 'ledger_sha256': annual.trace_receipt(prefix)}
            compact = annual.compact(book, stop)
            if not guarded:
                original = baseline['calendar_2021']['books']['base']
                actual = {'book': compact, 'moment_signals': signals, 'causal_prefix': causal}
                if annual.encoded(actual) != annual.encoded(original):
                    raise ValueError('Изменилась базовая книга проверки переноса')
    return previous.summarize(compact, signals, limit) | {'causal_prefix': causal}, book, physical, {
        'full': full_retries, 'prefix': prefix_retries,
    }


def execute_forecast(args, rights, weights, baseline, forecast, cap, limit):
    annual = guard.annual
    observe = guard.observed_book
    recorded_books, retries, physical = [], [], []

    def observed(*arguments):
        outcome, numerical, prefix = replay_scoped(
            observe, *arguments, forecast=forecast, cap=cap, rights=rights, market=True)
        recorded_books.append(outcome[0])
        retries.append(numerical)
        if prefix is not None:
            physical.append(prefix)
        return outcome

    with patch.object(guard, 'observed_book', observed):
        books, transform, moments = guard.annual_books(args, limit, True, list(weights))
    if annual.encoded(transform) != annual.encoded(baseline['market_transform']) or len(recorded_books) != 2 * len(weights):
        raise ValueError('Изменились рыночные пути или отсутствует полный либо короткий повтор')
    transfer_book, year_trace, year_prefix, year_retries = replay_transfer(observe, baseline, forecast, cap, limit)
    prefixes = dict(zip(weights, physical, strict=True))
    if (year_prefix['nominal_marks'], year_prefix['event_dates'], year_prefix['forecasts']) != (676, 2, 1):
        raise ValueError('Физический срез 2021 расходится по котировкам, событиям или прогнозам')
    if any((row['event_dates'], row['event_rows'], row['forecasts']) != (20, 54, 2) for row in prefixes.values()):
        raise ValueError('Физический срез М04 расходится по событиям или прогнозам')
    return {
        'market_paths': {path: previous.summarize(row[VARIANT], moments[path]['signals'], limit)
                         for path, row in books.items()},
        'market_tails': annual.tails(books, weights)[VARIANT],
        'calendar_2021': transfer_book,
        'physical_prefixes': {'M04': prefixes, '2021': year_prefix},
        'numerical_retries_M04': [attempt for items in retries for attempt in items],
        'numerical_retries_M04_by_scope': {
            key: {'full': full, 'prefix': prefix}
            for key, full, prefix in zip(weights, retries[::2], retries[1::2], strict=True)
        },
        'numerical_retries_2021': year_retries,
    }, dict(zip(weights, recorded_books[::2], strict=True)) | {'2021': year_trace}


def pair_book(ml, history):
    ml, history = ({**book, 'daily': [{**row, 'date': str(row['date'])} for row in book['daily']]}
                   for book in (ml, history))
    boundaries, relative = paired_months(ml, history)
    navs = [nav_lookup(book) for book in (ml, history)]
    exact = [{row['date']: Fraction(row['nav_usd']) for row in book['daily']} for book in (ml, history)]
    monthly = []
    for start, end, delta in zip(boundaries[:-1], boundaries[1:], relative, strict=True):
        growth = [log(nav[end] / nav[start]) for nav in navs]
        if abs(growth[0] - growth[1] - delta) > 2e-12:
            raise ValueError('Месячная разница не соответствует двум денежным книгам')
        left, right = (nav[end] / nav[start] for nav in exact)
        direction = 'boosting_higher' if left > right else 'history_higher' if left < right else 'equal'
        monthly.append({'start': start, 'end': end, 'boosted_market': growth[0], 'history': growth[1],
                        'boosting_minus_history': float(delta), 'exact_nav_ratio_order': direction})
    total = float(relative.sum())
    return {
        'months': monthly,
        'months_with_higher_boosting_growth': sum(row['exact_nav_ratio_order'] == 'boosting_higher' for row in monthly),
        'months_with_identical_growth': sum(row['exact_nav_ratio_order'] == 'equal' for row in monthly),
        'annual_log_growth_boosting_minus_history': total,
        'terminal_nav_boosting_minus_history_usd': (
            Fraction(ml['daily'][-1]['nav_usd']) - Fraction(history['daily'][-1]['nav_usd'])),
    }


def calculate():
    annual = guard.annual
    files = (
        (REFERENCE, REFERENCE_SHA), (HERE / 'PROTOCOL.md', PROTOCOL_SHA), (HERE / 'NUMERICS.md', NUMERICS_SHA),
        (annual.nominal.FORECAST, '4f5c5d5d46985fbc1a904326941790dad72a15374f266644cca5833857b3f05d'),
        (annual.nominal.RANKS, '66a6643cf7c0ae220ce9aa29f9182efcd45486a093e8d5cc2ae1d753c09d58f1'),
        (guard.year_2021.FORECAST, 'a99ad7528bccd9a1a894e1827ca618a179c9fdc32e7f36ebdae6a9fa45f6906c'),
        (HERE.parent / 'transfer_replay_2021/run.py', 'e4068b89b676452e439ccda79b6c945005c1181d1070abf840defc770c33ff01'),
        (HERE.parent / 'paired_calendar_robustness/run.py', '6a6914916cbfd56c29e459dec4892215849cedb3674c69656493bcd2039ea93f'),
        (HERE.parent / 'causal_prefix_suite/run.py', '7641f4a27ef3f93f1e4502da72cedc47d0a5fa4f6ff87f605568dcb0252fad6e'),
        (annual.ROOT / 'tools/s07/allocation.py', '250e59afb3df0cf0342e3c62bf92f9f6e6cc477166aab17aae77eb1c36ddfa1d'),
    )
    inputs = []
    for path, expected in files:
        item = file_info(path)
        if item['sha256'] != expected:
            raise ValueError(f'Изменился замороженный вход {path}')
        inputs.append(item)
    reference = load_json(REFERENCE)
    baseline = load_json(guard.HERE / 'result.json')
    runtime = {'python': python_version(), **{name: version(name) for name in reference['setup']['runtime'] if name != 'python'}}
    if runtime != reference['setup']['runtime']:
        raise ValueError('Изменилась среда предыдущего счета')
    for item in reference['inputs'] + baseline['inputs']:
        if file_info(annual.ROOT / item['path']) != item:
            raise ValueError(f'Изменился вход предыдущего счета {item["path"]}')
    dividends = reference['external_dividends']
    if len(dividends) != 11 or dividends != baseline['external_dividends']:
        raise ValueError('Нужны те же 11 внешних файлов дивидендов')
    for item in dividends:
        actual = file_info(annual.ROOT / item['path'])
        if actual != item:
            raise ValueError(f'Изменился внешний файл дивидендов {item["path"]}')
        inputs.append(actual)
    args, rights, weights = previous.initialize_market(baseline)
    supports = {'M04': verify_laws(args[0]), '2021': verify_laws(guard.year_2021.scenario_inputs())}
    limit = guard.equal_step_limit()
    if Fraction(limit) != Fraction(baseline['setup']['g']):
        raise ValueError('Изменился моментный порог')
    result = {}
    with threadpool_limits(limits=1):
        for name, cap in CAPS:
            arms, traces = {}, {}
            for forecast in FORECASTS:
                arms[forecast], traces[forecast] = execute_forecast(args, rights, weights, baseline, forecast, cap, limit)
            reference_arm = reference['arms'][name]
            accepted = arms['boosted_market']
            fields = ('market_paths', 'market_tails', 'calendar_2021')
            if any(annual.encoded(accepted[key]) != annual.encoded(reference_arm[key]) for key in fields):
                raise ValueError(f'{name}: исходные книги бустинга разошлись с предыдущим опытом')
            paired = {path: pair_book(traces['boosted_market'][path], traces['history'][path]) for path in [*weights, '2021']}
            effects = {path: paired[path]['annual_log_growth_boosting_minus_history'] for path in weights}
            result[name] = {
                'cap': cap, 'boosted_books_match_reference': True, 'forecasts': arms, 'paired': paired,
                'market_paths_with_higher_boosting_growth': [path for path in weights
                    if paired[path]['terminal_nav_boosting_minus_history_usd'] > 0],
                'market_paths_with_identical_growth': [path for path in weights
                    if paired[path]['terminal_nav_boosting_minus_history_usd'] == 0],
                'market_weighted_mean_log_growth_boosting_minus_history': sum(float(weights[path]) * effects[path] for path in weights),
            }
    return {'inputs': inputs + [file_info(Path(__file__))], 'setup': reference['setup'],
            'external_dividends': dividends, 'forecast_support': supports, 'experiments': result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--write', action='store_true')
    group.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    receipt = HERE / 'result.json'
    if args.write:
        receipt.write_text(payload, encoding='utf-8')
    elif payload != receipt.read_text(encoding='utf-8'):
        parser.exit(1, 'Парные счета прогнозов разошлись с квитанцией\n')
    print('Парные счета двух прогнозов и двух отсечек совпали с проверками')


if __name__ == '__main__':
    main()
