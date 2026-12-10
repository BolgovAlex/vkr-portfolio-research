"""Transfer the fixed guarded forecast comparison to the 2019 calendar."""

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

from research.mop_dynamic_policy.reachable_guard_forecast_blend import run as blend
from research.mop_dynamic_policy.reachable_guard_forecast_pair import run as pair
from research.mop_dynamic_policy.transfer_annual_2019 import run as year
from research.mop_dynamic_policy.transfer_joint_inputs_2019 import run as joint
from tools.s09.s04_economic_rights import RightsTape
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PROTOCOL = HERE / 'PROTOCOL.md'
PRIOR = blend.HERE / 'result.json'
COMPOSED = joint.HERE / 'result.json'
YEAR_BOOKS = year.HERE / 'result.json'
HISTORY, BOOSTING, AVERAGE = blend.POLICIES
ENGINE = pair.guard.annual
PINNED = (
    (PROTOCOL, '9ad5372ca327480d3e52ff6e88d420a9975e794f605210f020884cf069254f91'),
    (PRIOR, '74152bd747b431823c04814a6f6a55ac68254bcf4d3d7d0a230143cce170a142'),
    (Path(pair.__file__), '92c53dac750310754022e2aede38b80cab2b082a75871c508beefff89e743614'),
    (COMPOSED, '4a454275a33a3d34e81ea4e170f9f598e339cc78ec7c7714acb21c079290f345'),
    (YEAR_BOOKS, '890c8cfc24f042f3b6f1504deead925c986b280ea83628daf0735bcce19eaba0'),
)


def checked_inputs():
    result = []
    for path, expected in PINNED:
        actual = file_info(path)
        if actual['sha256'] != expected:
            raise ValueError(f'Изменился вход {path.name}')
        result.append(actual)
    expected = load_json(PRIOR)['setup']['runtime']
    runtime = {'python': python_version(), **{name: version(name) for name in expected if name != 'python'}}
    if runtime != expected:
        raise ValueError('Нужна прежняя среда расчета')
    joint.verify_items(load_json(YEAR_BOOKS)['inputs'] + load_json(COMPOSED)['inputs'])
    paths = (Path(blend.__file__), Path(pair.previous.__file__), Path(pair.guard.__file__),
             Path(pair.guard.grid.__file__), Path(pair.guard.policy.__file__),
             Path(ENGINE.__file__), Path(ENGINE.nominal.__file__), Path(__file__))
    return result + [file_info(path) for path in paths], runtime


def changed_marks(before, after):
    price = year.MARK
    old, new = before[price].align(after[price])
    changed = ~old.eq(new) & (old.notna() | new.notna())
    return {(day.date(), key): [old.at[(day, key)], new.at[(day, key)]] for day, key in old.index[changed]}


def event_index(events):
    return {(day, key): val for day, rows in events.items() for key, val in rows.items()}


def composed_tapes():
    acceptance = load_json(COMPOSED)
    raw, _ = year.source_tape(year.FIRST, year.LAST, load_json(year.RULE))
    base, windows, rule, initial = joint.residual.input_tape()
    if (base[7] != raw[7] or base[2].keys() != raw[2].keys()
            or any(not base[2][day].equals(raw[2][day]) for day in raw[2])):
        raise ValueError('Совместный вход изменил торговый допуск или сигналы')
    days = sorted(base[3])
    values, events, marks_proof = joint.valued_tape(base, initial)
    bridge = joint.successors.IdentityBridge.read(joint.successors.identity_receipt.MOVES)
    joint.successors.check_dated_bridge(bridge)
    states, removed, inserted, witnesses = joint.remap_successors(events, days, bridge)
    applied, additions, parent_witnesses, parent_coverage = joint.add_parent_dividends(states, days, base[2])
    amended = (values, applied, *base[2:])
    events_before, events_after = event_index(raw[1]), event_index(applied)
    events_sha = joint.canonical_hash([(day, key, events_after[day, key]) for day, key in sorted(events_after)])
    coverage, count = joint.audit_coverage(base, amended, windows, rule, days, bridge)
    if (events_sha != acceptance['events_sha256'] or count != acceptance['admitted_basket_pairs']
            or base[3] != raw[3] or len(days) != 253
            or year.normalize(coverage) != acceptance['coverage']
            or year.normalize(witnesses) != acceptance['successor_cash_witnesses']
            or year.normalize(parent_witnesses) != acceptance['parent_cash_witnesses']
            or year.normalize(parent_coverage) != acceptance['parent_cash_coverage']
            or year.normalize(marks_proof) != acceptance['overlay_changes']):
        raise ValueError('Совместная лента расходится с исходной приемкой')
    changes = changed_marks(raw[0], values)
    changed_events = {(day, issue) for day, issue in events_before.keys() | events_after.keys()
                      if (year.FIRST <= day <= year.LAST
                          and ENGINE.encoded(events_before.get((day, issue))) !=
                          ENGINE.encoded(events_after.get((day, issue))))}
    info = {'joint_event_hash': events_sha, 'joint_calendar_sessions': len(days),
            'trade_keys_and_signal_frames_equal': True, 'joint_basket_pairs': count,
            'changed_nominal_values': len(changes), 'changed_rights': len(changed_events),
            'removed_successor_legacy_key_count': len(removed), 'new_successor_event_count': len(inserted),
            'parent_dividend_releases_added': len(additions), 'joint_overlay_counts': marks_proof}
    return {'original_r4': raw, 'joint_2019': amended}, info, changes, changed_events


def run_checked(study, tape, setup, cap, limit, forecast):
    # Keep the normal scoped driver and retain its partial ledger if a true input stop occurs.
    original_prefix, original_cap, original_retry = pair.physical_prefix, pair.previous.replay_with_cap, pair.certified_retry
    original_state = ENGINE.nominal.state_scenarios
    seen, prefixes, retries, calls = [], [], [], []

    def keep_cap(*args, **kwargs):
        output = original_cap(*args, **kwargs)
        seen.append(output)
        return output

    def keep_prefix(*args, **kwargs):
        output = original_prefix(*args, **kwargs)
        prefixes.append(output[-1])
        return output

    @contextmanager
    def keep_retries():
        with original_retry() as history:
            try:
                yield history
            finally:
                retries.extend(history)

    def keep_state(laws, name, held):
        calls.append(name)
        return original_state(laws, name, held)

    with (patch.object(pair, 'physical_prefix', keep_prefix),
          patch.object(pair.previous, 'replay_with_cap', keep_cap),
          patch.object(pair, 'certified_retry', keep_retries),
          patch.object(ENGINE.nominal, 'state_scenarios', keep_state)):
        try:
            pair.replay_scoped(pair.guard.observed_book, ENGINE.replay, pair.VARIANT, study, tape, setup, limit,
                               True, forecast=forecast, cap=cap, rights=RightsTape(), market=False)
        except ValueError as error:
            if (str(error) != 'Прогноз не совпадает в целях и проверке пакета обоих денежных циклов'
                    or len(seen) != 1 or not seen[0][1]):
                raise
    if len(seen) != 1 or len(prefixes) != int(len(tape[3]) < 253):
        raise ValueError('Неполный контроль фактически использованных входов')
    book, stop, signals = seen[0]
    if calls != [forecast] * (4 * len(signals)) or len(signals) != len(book['submitted']):
        raise ValueError('Не совпал прогноз или количество успешно обработанных решений')
    return book, stop, signals, retries, prefixes[0] if prefixes else None


def serialize_stop(stop, book):
    return {'engine_stop': stop, 'last_completed_mark': str(book['daily'][-1]['date']),
            'resume_condition': ('Проверить и дополнить штатный вход по указанным выпуску, дате и причине. '
                                 'Затем повторить тот же расчет без замены исходной книги')}


def arm(study, source, cap, limit, name):
    setup = {**load_json(year.LEDGER_RULE), 'first_session': str(year.FIRST)}
    full, plan = ENGINE.nominal.gate.through(source, setup, year.LAST)
    prefix, plan_prefix = ENGINE.nominal.gate.through(source, setup, year.PREFIX)
    if set(study) != set(full[2]) or len(full[3]) != 253 or len(prefix[3]) != 23:
        raise ValueError('Разошлись полная лента и короткая календарная отсечка')
    book, stop, signals, retries, _ = run_checked(study, full, plan, cap, limit, name)
    short, short_stop, short_signals, short_retries, evidence = run_checked(
        study, prefix, plan_prefix, cap, limit, name)
    if (Fraction(short['accounting']['maximum_nav_error_usd']) or evidence['forecasts'] != 2
            or evidence['sessions'] != 23 or evidence['last_day'] != str(year.PREFIX)
            or any(signals.get(day) != obs for day, obs in short_signals.items())):
        raise ValueError('Физический срез изменил результат, риск или численную сверку')
    if short_stop:
        if short_stop != stop:
            raise ValueError('Причина остановки меняется при добавлении будущих дней')
    elif len(short['daily']) != 23 or len(short_signals) != 2:
        raise ValueError('Короткая книга должна закрыть 23 отметки и два решения')
    ENGINE.nominal.verify_prefix(book, short)
    compact = ENGINE.compact(book, stop)
    summary = (pair.previous.summarize(compact, signals, limit) if not stop else
               {'book': compact, 'stop': serialize_stop(stop, book), 'completed_signal_audit': signals,
                'preserved_partial_trace': {field: book[field] for field in ENGINE.FIELDS}})
    return summary | {'causal_prefix': {
            'full_and_prefix_equal': True, 'daily_marks': len(short['daily']), 'decisions': len(short_signals),
            'independent_nav_error_usd': short['accounting']['maximum_nav_error_usd'],
            'scope': evidence, 'trace': ENGINE.trace_receipt(short), 'stop': short_stop,
        }, 'solver_retries': {'full': retries, 'prefix': short_retries}}, book


def score_groups(prior, arms, ledger):
    growth = {name: log(Fraction(ledger[name]['daily'][-1]['nav_usd']) /
                        Fraction(ledger[name]['daily'][0]['nav_usd']))
              for name in blend.POLICIES if arms[name]['book']['status'] == 'complete'}
    combined = prior['groups_net_log_growth'] | {'2019': growth}
    risk = {name: all(row.get('counts', {}).get(field) == 0 for field in blend.RISK_FIELDS)
            for name, row in arms.items()}
    result = {'groups_net_log_growth': combined, '2019_all_checks_by_forecast': risk}
    if len(growth) != len(blend.POLICIES):
        return result | {'all_three_groups_compared': False, 'worst_regret_log_units': None}
    best = {key: max(row[HISTORY], row[BOOSTING]) for key, row in combined.items()}
    losses = {key: {name: max(0, best[key] - row[name]) for name in blend.POLICIES}
              for key, row in combined.items()}
    regret = {name: max(row[name] for row in losses.values()) for name in blend.POLICIES}
    paired = {name: blend.paired_months(ledger[AVERAGE], ledger[name], name) for name in (HISTORY, BOOSTING)}
    for name, row in paired.items():
        if (len(row['months']) != 12
                or abs(row['annual_log_growth_average_minus_endpoint'] - (growth[AVERAGE] - growth[name])) > 1e-12):
            raise ValueError(f'Парные месяцы не сходятся с годом для {name}')
    all_pass = risk[AVERAGE] and prior['all_average_risk_checks_pass']
    return result | {'all_three_groups_compared': True, 'group_endpoint_benchmarks': best,
                     'group_losses_log_units': losses, 'worst_regret_log_units': regret,
                     'all_average_risk_checks_pass': all_pass,
                     'average_passes_frozen_criterion': all_pass and all(
                         regret[AVERAGE] + 1e-12 < regret[name] for name in (HISTORY, BOOSTING)),
                     'paired_2019': paired}


def trace_differences(all_books, changed, events):
    contrasts = {}
    for name in blend.POLICIES:
        raw, joint_book = (all_books[label][name] for label in ('original_r4', 'joint_2019'))
        diffs = ENGINE.first_differences(raw, joint_book)
        owned = {row[1] for book in (raw, joint_book) for row in book['fills']}
        held = {key for book in (raw, joint_book) for signal in book['signals'].values()
                for key in signal['positions']}
        ordered = {key for book in (raw, joint_book) for _, _, rows in book['submitted'] for key, *_ in rows}
        related = owned | held | ordered
        changed_dates = set(value for value in diffs.values() if isinstance(value, str))
        touched = sorted((day, key) for day, key in changed if key in related)
        touched_events = sorted((day, key) for day, key in events if key in related)
        contrasts[name] = {'first_trace_differences': diffs, 'same_ledger_trace': not diffs,
                           'same_execution_refusals': raw['execution_refusals'] == joint_book['execution_refusals'],
                           'changed_mark_pairs_on_held_or_ordered_issues': len(touched),
                           'changed_rights_pairs_on_held_or_ordered_issues': len(touched_events),
                           'mark_changes_on_first_difference': [
                               (day, key, [str(x) if pd.notna(x) else None for x in changed[(day, key)]])
                               for day, key in touched if str(day) in changed_dates],
                           'rights_keys_on_first_difference': [(day, key)
                                                               for day, key in touched_events if str(day) in changed_dates]}
    return contrasts


def calculate():
    inputs, runtime = checked_inputs()
    prior = load_json(PRIOR)
    cap = dict(pair.CAPS)[blend.CAP_NAME]
    limit = pair.guard.equal_step_limit()
    if cap != Fraction(1, 20) or Fraction(limit) != Fraction(prior['setup']['g']):
        raise ValueError('Изменился порог покупок или условного момента')
    study, support = blend.middle_study(year.study(), load_json(year.RANKS)['signals'])
    if len(support) != 12 or any((x['assets'], x['scenarios']) != (16, 60) for x in support.values()):
        raise ValueError('Календарь должен содержать 12 общих задач размерности 60 на 16')
    layers, proof, changed, events = composed_tapes()
    scores, traces = {}, {}
    with threadpool_limits(limits=1), patch.object(pair.guard.policy, '_candidates', pair.guard.grid.refined_candidates):
        for label, tape in layers.items():
            rows, books = {}, {}
            for name in blend.POLICIES:
                rows[name], books[name] = arm(study, tape, cap, limit, name)
            scores[label] = {'books': rows, 'score': score_groups(prior, rows, books)}
            traces[label] = books
    setup = {'market_weights': prior['setup']['market_weights'], 'runtime': runtime, 'moment_limit': limit,
             'moment_power': pair.guard.POWER, 'wealth_floor': pair.guard.FLOOR,
             'wealth_floor_probability_bound': pair.guard.TARGET, 'purchase_exposure_cap': cap,
             'monthly_loss_limit': pair.guard.policy.LOSS_LIMIT, 'monthly_probability_cap': pair.guard.policy.ALPHA}
    return {'inputs': inputs, 'setup': setup, 'common_support': support, 'composed_inputs': proof, 'layers': scores,
            'comparison_of_tapes': trace_differences(traces, changed, events)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    result = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'
    if check:
        if result != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Квитанция трех прогнозов расходится\n')
        print('Повторились сравнение трех прогнозов, учет и физические префиксы 2019')
    else:
        print(result, end='')


if __name__ == '__main__':
    main()
