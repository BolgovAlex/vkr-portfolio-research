"""Complete the forecast by target-weight comparison on the accepted 2019 ledger."""

import argparse
from fractions import Fraction
import json
from math import log
from pathlib import Path
import re
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.reachable_guard_blend_equal_control_2019 import run as control
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
TRANSFER, ENGINE, PAIR, BLEND, YEAR = control.transfer, control.ENGINE, control.PAIR, control.BLEND, control.YEAR
FORECAST = TRANSFER.HERE / 'result.json'
ALLOCATION = control.HERE / 'result.json'
TOLERANCE = 1e-12
PINS = {
    HERE / 'PROTOCOL.md': 'c23682a1019add5d952ac1d0340105b6b0e101fb67680237034c2700ebbaaf8a',
    FORECAST: 'f764985c76957e0406b4a769da18130f728819cbfd507e72a09ca5dd80d2e7fc',
    ALLOCATION: 'c92577dd8b85a760ca7d71ee80fbf6c881c563c97e28571f5e54e53c8fbde51d',
    Path(TRANSFER.__file__): '607ed42153ebf33aadc08a4869d48eed2d03777d10ee262835e9fd468a7b855f',
    Path(control.__file__): 'e3945340730679d25a711e969cc66b8ea6f010ce6f28fd2d76e3545374e321c4',
    ENGINE.ROOT / 'tools/s07/allocation.py': '250e59afb3df0cf0342e3c62bf92f9f6e6cc477166aab17aae77eb1c36ddfa1d',
    ENGINE.ROOT / 'tools/s09/wide_2020_risk_gate.py': 'fab41fedf2106b30d49992c5786a907cee016f8ab0e30e121d772a2afdb8a198',
    ENGINE.ROOT / 'tools/s09/s04_economic_rights.py': '7a2dbe9f8f3145e8c9dc59ce8fe098a83137ea8f1c1f733f324599d003a9c95d',
    ENGINE.ROOT / 'tools/s09/conditional_path_2020.py': '6302a7fed09fe32522ba7ca6ac9105dc8c7628c441ac0c0f69a9f4a5458cb931',
    ENGINE.ROOT / 'tools/data_foundation/s04_joint_2020_r5_verify.py': 'eb72da230713d626984362c90feef93da62fedd80357cfe31f7f1a9bc91c3b14',
    ENGINE.ROOT / 'research/mop_dynamic_policy/ledger_smoke/run.py': 'bc7439d9e3eddf285da3480c19e2b47bf299126881a68668c45d74296566515a',
    ENGINE.ROOT / 'research/mop_dynamic_policy/scenarios.py': '93b2f5e67ce149022ec625de34aaa30ea72dc81fed6f976eba42db75bd49123b',
    ENGINE.ROOT / 'integration/corporate_events_i1.py': 'ae3a07f855b728e9434451fe9126d8b8d38ed4833cb440b0fe2a1c405259a62c',
}


def checked_inputs():
    records = []
    for path, expected in PINS.items():
        row = file_info(path)
        if row['sha256'] != expected:
            raise ValueError(f'Изменился замороженный вход {path}')
        records.append(row)
    _, runtime = TRANSFER.checked_inputs()
    forecast, allocation = (load_json(path) for path in (FORECAST, ALLOCATION))
    TRANSFER.joint.verify_items(forecast['inputs'] + allocation['inputs'])
    if forecast['setup'] != allocation['setup'] or runtime != forecast['setup']['runtime']:
        raise ValueError('Принятые книги используют разные правила или среду')
    return records, forecast, allocation


def verify_book(arm):
    account, prefix = arm['book'], arm['causal_prefix']
    if (account['status'] != 'complete' or account['sessions'] != 253 or account['decisions'] != 12
            or Fraction(account['accounting']['maximum_nav_error_usd'])
            or not prefix['full_and_prefix_equal'] or prefix['daily_marks'] != 23
            or prefix['decisions'] != 2 or Fraction(prefix['independent_nav_error_usd'])
            or prefix['scope']['last_day'] != str(YEAR.PREFIX)):
        raise ValueError('Ожидалась полная принятая книга 253×12 и физический префикс 23×2')
    for hashes in (account['ledger_sha256'], prefix['trace']):
        if set(hashes) != set(ENGINE.FIELDS) or any(not re.fullmatch('[0-9a-f]{64}', sha) for sha in hashes.values()):
            raise ValueError('Неполный набор четырех хешей денежного журнала')


def accepted_arms(forecast, allocation):
    books = forecast['layers']['joint_2019']['books']
    if (allocation['forecast'] != BLEND.BLEND or not allocation['kelly_matches_published_receipt']
            or allocation['joint_tape'] != forecast['composed_inputs']
            or allocation['common_support'] != forecast['common_support']
            or allocation['arms']['kelly'] != books[BLEND.BLEND]):
        raise ValueError('Принятые сравнения расходятся по общей книге Келли или исходной ленте')
    arms = {'boosted_kelly': books[BLEND.BOOSTED], 'average_kelly': books[BLEND.BLEND],
            'average_equal': allocation['arms']['equal']}
    for row in arms.values():
        verify_book(row)
    return arms


def replay_new(forecast, cap, limit, missing=None):
    support, audit = BLEND.middle_study(YEAR.study(), load_json(YEAR.RANKS)['signals'])
    tapes, assembled, _, _ = TRANSFER.composed_tapes()
    if (audit != forecast['common_support']
            or ENGINE.encoded(assembled) != ENGINE.encoded(forecast['composed_inputs'])):
        raise ValueError('Изменилась совместная лента или общие ранги 2019')
    tape = tapes['joint_2019']
    if missing:
        tape = control.missing_mark(tape, *missing)
    with (threadpool_limits(limits=1),
          patch.object(PAIR.guard.policy, '_candidates', PAIR.guard.grid.refined_candidates),
          control.record_equal_targets() as captured):
        arm, book = TRANSFER.arm(support, tape, cap, limit, BLEND.BOOSTED)
    full, prefix = captured
    if any(full[day] != row for day, row in prefix.items()):
        raise ValueError('Равные веса изменились при физической отсечке')
    return arm, book, full, sorted(prefix)


def log_growth(arm):
    book = arm['book']
    terminal = Fraction(book['summary']['terminal_nav_usd'])
    return log(terminal / (terminal + Fraction(book['terminal_loss_usd'])))


def pref(value):
    if abs(value) <= TOLERANCE:
        return 'same'
    return 'kelly_higher' if value > 0 else 'equal_weights_higher'


def compare(arms, new_book, forecast, allocation):
    source = forecast['layers']['joint_2019']['score']['paired_2019'][BLEND.BOOSTED]['months']
    controls = allocation['comparison']['months']
    daily = {str(row['date']): Fraction(row['nav_usd']) for row in new_book['daily']}
    effects = {}
    for policy in ('boosted', 'average'):
        effects[policy] = log_growth(arms[f'{policy}_kelly']) - log_growth(arms[f'{policy}_equal'])
    interaction = effects['average'] - effects['boosted']
    paired = []
    for fore, weight in zip(source, controls, strict=True):
        start, end = fore['start'], fore['end']
        if ((start, end) != (weight['start'], weight['end']) or abs(fore[BLEND.BLEND] - weight['kelly']) > TOLERANCE):
            raise ValueError('Месячные границы или общая книга Келли расходятся')
        boosted_equal = log(daily[end] / daily[start])
        boost = fore[BLEND.BOOSTED] - boosted_equal
        avg = weight['kelly'] - weight['equal']
        paired.append({'start': start, 'end': end, 'boosted_equal_log_growth': boosted_equal,
                       'kelly_minus_equal_boosted': boost, 'kelly_minus_equal_average': avg,
                       'interaction_log_growth': avg - boost})
    if (len(paired) != 12
            or abs(sum(row['interaction_log_growth'] for row in paired) - interaction) > TOLERANCE
            or any(abs(sum(row[f'kelly_minus_equal_{name}'] for row in paired) - effects[name]) > TOLERANCE
                   for name in ('boosted', 'average'))):
        raise ValueError('Месячные эффекты не согласуются с полными книгами')
    signs = {name: pref(value) for name, value in effects.items()}
    risk = {}
    for field in BLEND.RISK_FIELDS:
        counts = {name: arm['counts'][field] for name, arm in arms.items()}
        risk[field] = {'counts': counts, 'interaction': counts['average_kelly'] - counts['average_equal']
                       - counts['boosted_kelly'] + counts['boosted_equal']}
    return {
        'annual_net_log_growth': {name: log_growth(arm) for name, arm in arms.items()},
        'kelly_minus_equal': effects, 'interaction_log_growth': interaction,
        'point_interaction_exceeds_tolerance': abs(interaction) > TOLERANCE,
        'preference_by_forecast': signs,
        'preference_reverses': set(signs.values()) == {'kelly_higher', 'equal_weights_higher'},
        'risk': risk, 'months': paired,
    }


def calculate(*, missing=None):
    inputs, prior, equal = checked_inputs()
    arms = accepted_arms(prior, equal)
    cap = dict(PAIR.CAPS)[BLEND.CAP_NAME]
    limit = PAIR.guard.equal_step_limit()
    if (cap != Fraction(1, 20) or cap != Fraction(prior['setup']['purchase_exposure_cap'])
            or Fraction(limit) != Fraction(prior['setup']['moment_limit'])):
        raise ValueError('Расходятся лимит покупок или порог риска')
    added, trace, witnesses, matched = replay_new(prior, cap, limit, missing)
    common = {'calendar': '2019', 'inputs': [*inputs, file_info(Path(__file__))],
              'setup': prior['setup'], 'accepted_cells': {name: {
                  'ledger_sha256': arm['book']['ledger_sha256'], 'physical_prefix_sha256': arm['causal_prefix']['trace'],
                  'summary': arm['book']['summary']} for name, arm in arms.items()},
              'added_cell': added, 'postfee_target_checks': witnesses, 'matched_target_prefix_dates': matched}
    if added['book']['status'] != 'complete':
        return common | {
            'state': 'blocked_at_missing_held_input', 'interaction_evaluated': False,
            'common_verified_closes': len(trace['daily']),
            'last_common_verified_close': added['stop']['last_completed_mark'],
        }
    verify_book(added)
    if (not matched or len(witnesses) != 12 or added['book']['ledger_sha256'] != ENGINE.trace_receipt(trace)
            or any(added['causal_prefix']['scope'] != row['causal_prefix']['scope'] for row in arms.values())):
        raise ValueError('Новая книга не воспроизводит два цикла учета и общую физическую ленту')
    arms['boosted_equal'] = added
    return common | {
        'state': 'complete', 'interaction_evaluated': True, 'comparison': compare(arms, trace, prior, equal),
        'new_end_of_day_equity': control.control.holdings(trace),
        'actual_pretrade_equity_by_signal': {
            name: {day: item['pretrade_equity_share'] for day, item in arm['signals'].items()}
            for name, arm in arms.items()
        },
    }


def check_stop():
    day, key = '2019-11-27', 'CUSIP.29364G103'
    result = calculate(missing=(day, key))
    added = result['added_cell']
    stop = added['stop']['engine_stop']
    if (result['state'] != 'blocked_at_missing_held_input' or result['interaction_evaluated']
            or result['common_verified_closes'] != 230 or result['last_common_verified_close'] != '2019-11-26'
            or (stop['day'], stop['key'], stop['reason']) != (day, key, 'test_missing_held_close')
            or set(result['accepted_cells']) != {'boosted_kelly', 'average_kelly', 'average_equal'}
            or not added['causal_prefix']['full_and_prefix_equal'] or added['causal_prefix']['daily_marks'] != 23):
        raise ValueError('Не сохранились точная остановка новой книги и общий проверенный префикс')
    print('Стоп бустинга с равными весами на 27.11.2019, 230 общих закрытий, годовое взаимодействие открыто')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--check-stop', action='store_true')
    args = parser.parse_args()
    if args.check_stop:
        check_stop()
        return
    content = json.dumps(calculate(), ensure_ascii=False, sort_keys=True, indent=2, default=str, allow_nan=False) + '\n'
    output = HERE / 'result.json'
    if args.write:
        output.write_text(content, encoding='utf-8')
    elif output.read_text(encoding='utf-8') != content:
        parser.exit(1, 'Парный расчет 2019 разошелся с квитанцией\n')
    print('Взаимодействие прогноза и весов на календаре 2019 воспроизведено')


if __name__ == '__main__':
    main()
