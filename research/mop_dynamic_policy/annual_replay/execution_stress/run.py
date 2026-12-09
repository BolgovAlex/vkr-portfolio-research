"""Повтор 2020 с двумя семействами датированных отказов исполнения М04."""

import argparse
from collections import Counter
from datetime import date
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys

import pandas as pd
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.annual_replay import run as annual
from tools.stage_close.s03 import ROOT, file_info, load_json


HERE = Path(__file__).resolve().parent
PLAN_SHA = '4419418fee899e2c16f850b18d847644427c98bbb0fb02d78437e5987a9860fb'
MASK_RECEIPT_SHA = 'fb21f6a5f5cb7eabc2046b3aa6c6c9f6d51de30cf13686359cff05b3a13d6c78'
BASELINE_SHA = '43e129dd158b6434f1796f1a1a195393579c6545c92d8cd4245d86061782a948'
BEFORE_MASK = date(2020, 7, 31)
BRANCHES = ('historical_standard', 'boosted_standard', annual.PRICE_VARIANT)


def verify_baseline(path):
    published = load_json(annual.m04.locked(path, BASELINE_SHA))
    inputs = [published['code'], published['protocol'], published['price_objective_10bp']['protocol'],
              *published['inputs']]
    for input_ in inputs:
        if file_info(ROOT / input_['path']) != input_:
            raise ValueError(f'Вход отличается от квитанции годового повтора, {input_["path"]}')
    return published


def mask_schedule(tape, plan, receipt):
    masks = annual.m04.states_for(tape, plan, True)
    if list(masks) != list(receipt['masks']) or masks['published'] is not tape:
        raise ValueError('Набор масок отличается от М04')
    stress = plan['optional_access']
    if (stress['ordinals'] != receipt['ordinals'] or stress['total_family_weight'] != receipt['family_mass']
            or not receipt['applied_to_both_arms'] or not receipt['applied_to_all_market_factors']):
        raise ValueError('Изменились условия применения исходных масок')
    dates = [date.fromisoformat(day) for day in receipt['dates']]
    candidates = set.intersection(*({key for day, key in tape[7] if day == dt} for dt in dates))
    # Формат строки соответствует квитанции М04.
    raw_ids = json.dumps(sorted(candidates), ensure_ascii=False, indent=2) + '\n'
    common_hash = sha256(raw_ids.encode()).hexdigest()
    if len(candidates) != receipt['common_trade_keys_issues'] or common_hash != receipt['common_issues_sha256']:
        raise ValueError('Корзина маски отличается от квитанции М04')
    results = {}
    for family, pairs in stress['families'].items():
        if Counter(item for pair in pairs for item in pair) != Counter(range(1, len(dates) + 1)):
            raise ValueError(f'Не совпали месячные маргиналы, {family}')
        for number, pair in enumerate(pairs):
            name = f'{family}_{number}'
            blocked_dates = [dates[item - 1] for item in pair]
            masked = masks[name]
            removed = tape[7] - masked[7]
            blocked_hash = sha256((json.dumps(sorted(removed), indent=2, default=str) + '\n').encode()).hexdigest()
            old_mask = receipt['masks'][name]
            if old_mask['blocked_pairs_count'] != len(removed) or old_mask['blocked_pairs_sha256'] != blocked_hash:
                raise ValueError(f'Ключи маски {name} отличаются от квитанции М04')
            if (len(blocked_dates) != 2 or removed != {(day, key) for day in blocked_dates for key in candidates}
                    or masked[7] - tape[7] or any(masked[index] is not tape[index] for index in range(len(tape)) if index != 7)):
                raise ValueError(f'Маска {name} изменила лишние входы или неполна')
            results[name] = {'family': family, 'dates': blocked_dates, 'removed_keys': removed,
                             'removed_keys_sha256': blocked_hash}
    return results


def blocked_orders(book, tape, removed):
    checked = {(day, key) for day, key, *_ in book['fills']} & removed
    if checked:
        raise ValueError(f'Исполнение на закрытых ключах, {sorted(checked)}')
    last = book['daily'][-1]['date']
    attempts, rejected = Counter(), Counter()
    for signal, _, orders in book['submitted']:
        execution = pd.Timestamp(tape[2][signal].next_scheduled_session.iat[0]).date()
        for key, _, _ in orders:
            pair = (execution, key)
            if pair in removed:
                attempts[str(execution)] += 1
                if execution <= last and pair not in tape[6]:
                    rejected[str(execution)] += 1
    if sum(rejected.values()) > book['execution_refusals'].get('no_independent_positive_volume_on_session', 0):
        raise ValueError('Учтено меньше отказов доступа, чем заявок на закрытых ключах')
    return {'submitted_on_removed_keys': dict(attempts), 'refused_for_removed_access': dict(rejected)}


def matched_published(full, reference, branch):
    if annual.trace_receipt(full) != reference['ledger_sha256'] or full['summary']['sessions'] != reference['sessions']:
        raise ValueError(f'Изменился опубликованный счет, {branch}')


def replay_market(factor, tape, settings, windows, benchmark, rule, calibration, study, masks, reference):
    publish, setup, _ = annual.transformed(tape, settings, windows, benchmark, rule, factor, calibration, annual.END)
    controls = {}
    for cutoff in (annual.nominal.PREFIX, BEFORE_MASK):
        partial, partial_setup, _ = annual.transformed(tape, settings, windows, benchmark, rule, factor, calibration, cutoff)
        partial = (*partial[:7], {(day, key) for day, key in partial[7] if day <= cutoff}, *partial[8:])
        if any(partial[7] & mask['removed_keys'] or min(mask['dates']) <= cutoff for mask in masks.values()):
            raise ValueError('Маска меняет вход общего короткого счета')
        controls[cutoff] = (partial, partial_setup)
    baseline, prefixes = {}, {}
    for branch in BRANCHES:
        book, stop = annual.replay(branch, study, publish, setup)
        if stop:
            raise ValueError(f'Прерван контроль опубликованного доступа, {branch}, {stop}')
        matched_published(book, reference[branch], branch)
        baseline[branch] = annual.dated_fields(book, BEFORE_MASK)
        prefixes[branch] = {}
        for cutoff, (input_, setup_) in controls.items():
            prefix, stop = annual.replay(branch, study, input_, setup_)
            if stop:
                raise ValueError(f'Прерван общий причинный префикс, {branch}, {cutoff}, {stop}')
            annual.nominal.verify_prefix(book, prefix)
            if cutoff == annual.nominal.PREFIX and annual.trace_receipt(prefix) != reference[branch]['causal_prefix']['ledger_sha256']:
                raise ValueError(f'Изменился сохраненный причинный префикс, {branch}')
            prefixes[branch][str(cutoff)] = prefix
    results = {}
    for name, mask in masks.items():
        removed = mask['removed_keys']
        if removed - publish[7]:
            raise ValueError(f'Поддержка маски {name} отсутствует на ценовом пути {factor["id"]}')
        masked = (*publish[:7], publish[7] - removed, *publish[8:])
        results[name] = {}
        for branch in BRANCHES:
            book, stop = annual.replay(branch, study, masked, setup)
            for prefix in prefixes[branch].values():
                annual.nominal.verify_prefix(book, prefix)
            if annual.first_differences(baseline[branch], annual.dated_fields(book, BEFORE_MASK)):
                raise ValueError(f'Данные или заявки изменились до действия маски, {name}, {branch}')
            row = annual.compact(book, stop) | blocked_orders(book, masked, removed)
            row['causal_prefix'] = {key: annual.trace_receipt(prefix) for key, prefix in prefixes[branch].items()}
            row['matches_published_before_mask_including_july_signal'] = True
            results[name][branch] = row
            nav = row['summary']['terminal_nav_usd'] if not stop else stop
            print(f'{factor["id"]}/{name}/{branch}: {nav}', file=sys.stderr, flush=True)
    return results


def family_tails(books, masks, market_weights, published):
    result = {}
    for family in dict.fromkeys(mask['family'] for mask in masks.values()):
        chosen = [key for key, mask in masks.items() if mask['family'] == family]
        if len(chosen) != 2:
            raise ValueError(f'В семействе {family} нужна пара целых масок')
        cases = {f'{regime}/{name}': books[regime][name] for regime in market_weights for name in chosen}
        weights = {f'{regime}/{name}': mass * Fraction(1, 2) for regime, mass in market_weights.items() for name in chosen}
        conditional = annual.tails(cases, weights)
        mixed = cases | {f'{regime}/published': published[regime] for regime in market_weights}
        mixed_weights = {key: value * Fraction(1, 2) for key, value in weights.items()}
        mixed_weights.update({f'{regime}/published': mass * Fraction(1, 2) for regime, mass in market_weights.items()})
        result[family] = {'conditional_on_family': conditional, 'with_published_access': annual.tails(mixed, mixed_weights),
                          'conditional_weights': weights, 'mixed_weights': mixed_weights}
    return result


def run():
    m04 = annual.m04
    plan_path = m04.locked(m04.STUDY / 'protocol.json', PLAN_SHA)
    receipt_path = m04.locked(m04.STUDY / 'mask_receipt.json', MASK_RECEIPT_SHA)
    baseline_path = annual.HERE / 'result.json'
    plan, receipt = load_json(plan_path), load_json(receipt_path)
    if receipt['protocol_sha256'] != PLAN_SHA:
        raise ValueError('Квитанция относится к другому протоколу масок')
    baseline = verify_baseline(baseline_path)
    runtime = {'python': annual.python_version(), **{key: annual.version(key) for key in baseline['runtime'] if key != 'python'}}
    cal_path = m04.locked(m04.MARKET / 'calibration.json', plan['calibration_sha256'])
    calibration = load_json(cal_path)
    market_weights = {str(factor['id']): Fraction(factor['weight']) for factor in calibration['regimes']}
    if {key: str(value) for key, value in market_weights.items()} != baseline['market_weights']:
        raise ValueError('Изменились рыночные массы')
    _, _, settings, rule, _, _, tape, windows, rights, _, benchmark, _, dates, _ = m04.load_study(plan)
    masks = mask_schedule(tape, plan, receipt)
    study = annual.nominal.study_scenarios()
    published = {regime: {key: baseline['books'][regime][key] for key in BRANCHES[:2]}
                 | baseline['price_objective_10bp']['books'][regime] for regime in market_weights}
    books = {}
    with threadpool_limits(limits=1), rights.adapt(), annual.use_economic_units(rights.locked_ids):
        for factor in calibration['regimes']:
            regime = str(factor['id'])
            books[regime] = replay_market(factor, tape, settings, windows, benchmark, rule, calibration,
                                          study, masks, published[regime])
    expected = {(regime, name, branch) for regime in market_weights for name in masks for branch in BRANCHES}
    observed = {(regime, name, branch) for regime, states in books.items() for name, branches in states.items()
                for branch in branches}
    if len(expected) != 36 or observed != expected:
        raise ValueError('Неполное покрытие сочетаний годового стресса')
    mask_rows = {name: {'family': mask['family'], 'dates': mask['dates'], 'removed_trade_keys': len(mask['removed_keys']),
                        'removed_keys_sha256': mask['removed_keys_sha256']}
                 for name, mask in masks.items()}
    return {'protocol': file_info(HERE / 'PROTOCOL.md'), 'code': file_info(Path(__file__)),
            'inputs': [file_info(path) for path in (plan_path, receipt_path, cal_path, baseline_path)],
            'inherited_input_receipts_verified': len(baseline['inputs']), 'runtime': runtime,
            'calendar': {'origin': dates[0], 'terminal': dates[-1], 'marks': len(dates), 'transitions': len(dates) - 1},
            'verified_common_issue_sha256': receipt['common_issues_sha256'], 'masks': mask_rows,
            'market_weights': market_weights, 'books': books, 'published_tail': annual.tails(published, market_weights),
            'tails_by_family': family_tails(books, masks, market_weights, published)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = json.loads(annual.encoded(run()))
    if args.check:
        if result != load_json(HERE / 'result.json'):
            parser.exit(1, 'Независимый стрессовый повтор расходится с result.json\n')
        print('Все 36 стрессовых книг, причинные префиксы и хвосты совпали')
    else:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
