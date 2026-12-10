"""Project the cash cost of adverse execution prices for frozen 2021 fills."""

import argparse
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from importlib.metadata import version
from itertools import combinations
import json
from pathlib import Path
from platform import python_version
from unittest.mock import patch

import pandas as pd
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.close_fill_price_sensitivity_2021 import run as price_study
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
BLEND, PAIR, YEAR, ANNUAL = price_study.blend, price_study.PAIR, price_study.YEAR, price_study.ANNUAL
REFERENCE = BLEND.HERE / 'result.json'
TAPE_AUDIT = ANNUAL.ROOT / 'research/mop_dynamic_policy/transfer_inputs_2021/result.json'
BPS = (0, 10, 25)
SIDES = ('buy', 'sell')
PINS = {
    HERE / 'PROTOCOL.md': '2597edfec4c72cb75d4323878cee42d042a21ca42c7890740aa65053c165ff3c',
    REFERENCE: '74152bd747b431823c04814a6f6a55ac68254bcf4d3d7d0a230143cce170a142',
    Path(price_study.__file__): '90d876461d8174fddafb17e81032c7941ace752957f39185daffd1e47eff94bb',
    price_study.HERE / 'result.json': '18f18af88fc27b9bc22291b28c64ac11ae81943211f7951d69617a684eca98d1',
    BLEND.BASE: 'b5c1fd4351080cd703c69f4b0507a881003734d57658a36c2397c0b395a230b8',
    Path(YEAR.__file__): 'd39147a5e6acec2261a111e74ed99edff50cbabb7132fbf9f3f3327e00228ec7',
    Path(ANNUAL.__file__): 'b9e5b6e073bae2e393b88e5e772487397ab53cb35267f4213298fbd37c7addf6',
    Path(ANNUAL.nominal.__file__): '4cbce8dc36f6d998262c76117e77c61039fe04686718d6ef7740ab6b48745480',
    TAPE_AUDIT: 'cdc5350e31503e4ae74db3ec91ce4a26ea236c128254fcbfef7c01b3212874e6',
    ANNUAL.ROOT / 'tools/s07/allocation.py': '250e59afb3df0cf0342e3c62bf92f9f6e6cc477166aab17aae77eb1c36ddfa1d',
    ANNUAL.ROOT / 'tools/s09/wide_2020_risk_gate.py': 'fab41fedf2106b30d49992c5786a907cee016f8ab0e30e121d772a2afdb8a198',
    ANNUAL.ROOT / 'tools/s09/s04_economic_rights.py': '7a2dbe9f8f3145e8c9dc59ce8fe098a83137ea8f1c1f733f324599d003a9c95d',
    ANNUAL.ROOT / 'tools/s09/conditional_path_2020.py': '6302a7fed09fe32522ba7ca6ac9105dc8c7628c441ac0c0f69a9f4a5458cb931',
    ANNUAL.ROOT / 'tools/data_foundation/s04_joint_2020_r5_verify.py': 'eb72da230713d626984362c90feef93da62fedd80357cfe31f7f1a9bc91c3b14',
    ANNUAL.ROOT / 'tools/data_foundation/s04_close_replay.py': 'c57041973c3111b25e3ac894af1e46f40e67ab4041604b821d5940cbeafcbd06',
    ANNUAL.ROOT / 'research/mop_dynamic_policy/ledger_smoke/run.py': 'bc7439d9e3eddf285da3480c19e2b47bf299126881a68668c45d74296566515a',
    ANNUAL.ROOT / 'research/mop_dynamic_policy/scenarios.py': '93b2f5e67ce149022ec625de34aaa30ea72dc81fed6f976eba42db75bd49123b',
    ANNUAL.ROOT / 'integration/corporate_events_i1.py': 'ae3a07f855b728e9434451fe9126d8b8d38ed4833cb440b0fe2a1c405259a62c',
    YEAR.LEDGER_RULE: 'e0560ae49f8c112903ed622962f9c7546f61a1df8e843d094a56266213d80d88',
    YEAR.RULE: '788bf8f708261176d8e9f1ee4c3ebf65855807cc194057b65b1196ae6e12682f',
}


def check_inputs(reference, baseline):
    records = []
    for path, digest in PINS.items():
        actual = file_info(path)
        if actual['sha256'] != digest:
            raise ValueError(f'Изменился замороженный вход {path}')
        records.append(actual)
    previous = (reference, baseline, load_json(BLEND.PAIR))
    dependencies = [item for receipt in previous for item in receipt['inputs'] + receipt.get('external_dividends', [])]
    for item in dependencies + load_json(TAPE_AUDIT)['input_files']:
        if file_info(ANNUAL.ROOT / item['path']) != item:
            raise ValueError(f'Изменился принятый вход {item["path"]}')
    expected = reference['setup']['runtime']
    actual = {'python': python_version(), **{name: version(name) for name in expected if name != 'python'}}
    if actual != expected:
        raise ValueError('Изменилась принятая среда денежного счета')
    return records


def direction_witness():
    close = D('10.01')
    rows = {}
    for side, amount, expected in (('buy', 3, D('10.04')), ('sell', -3, D('9.98'))):
        varied = price_study.execution_price(close, amount, 25)
        if (varied != expected or not price_study.limit_allows(amount, varied, varied)
                or price_study.limit_allows(amount, varied, close)):
            raise ValueError('Отрицательный контроль цены и лимита не пройден')
        rows[side] = {'close_usd': close, 'quote_usd': varied, 'equal_limit_allowed': True,
                      'original_close_as_limit_refused': True}
    return rows


def real_limit_boundary(outcomes, fee):
    filled = outcomes[BLEND.HISTORY]['scenarios']['0']['lines']
    fixtures = (('CUSIP.69351T106', 320, D('30.25')), ('CUSIP.00206R102', 540, D('23.99')))
    output = {}
    for issue, bps, outside_quote in fixtures:
        original, = [row for row in filled if row['issue'] == issue and str(row['session']) == '2021-11-01']
        at_limit, = reprice([original], bps, fee)
        outside, = reprice([original], bps + 1, fee)
        if (at_limit['adjusted_price_usd'] != original['submitted_limit_usd']
                or not at_limit['within_original_limit'] or outside['within_original_limit']
                or outside['adjusted_price_usd'] != outside_quote):
            raise ValueError(f'{issue}: контроль равенства лимиту и пересечения не прошел')
        output[original['side']] = {'at_limit_bps': bps, 'at_limit': at_limit, 'outside_limit_bps': bps + 1,
                                    'outside_limit': outside}
    return output


def order_index(book, tape):
    result = {}
    for day, _, orders in book['submitted']:
        signal = pd.Timestamp(day).date()
        scheduled = tape[2][signal].next_scheduled_session
        session = pd.Timestamp(scheduled.iloc[0]).date()
        if not scheduled.eq(scheduled.iloc[0]).all() or not signal < session:
            raise ValueError(f'{signal}: неизвестная сессия исполнения')
        for issue, quantity, limit in orders:
            key = session, issue
            if key in result:
                raise ValueError(f'{key}: несколько заявок на одно исполнение')
            result[key] = signal, D(str(quantity)), D(str(limit))
    return result


def verify_fills(book, tape, fee):
    orders = order_index(book, tape)
    fills = []
    seen = set()
    for day, issue, quantity, fill_price, commission in book['fills']:
        session = pd.Timestamp(day).date()
        key = session, issue
        units, price, charged = (D(str(value)) for value in (quantity, fill_price, commission))
        signal, requested, ceiling = orders[key]
        close = D(str(tape[0].at[(pd.Timestamp(session), issue), price_study.PRICE]))
        if (key in seen or not units or units != requested or units != units.to_integral_value()
                or (session, issue) not in tape[7] or (session, issue) in tape[6]
                or not price.is_finite() or price <= 0 or price != close
                or ceiling <= 0 or not price_study.limit_allows(units, price, ceiling)
                or charged != abs(units) * price * fee):
            raise ValueError(f'{key}: не совпала исходная заявка, допуск, цена или комиссия')
        seen.add(key)
        fills.append({'signal': signal, 'session': session, 'issue': issue, 'units': units,
                      'side': 'buy' if units > 0 else 'sell', 'original_price_usd': price,
                      'original_fee_usd': charged, 'submitted_limit_usd': ceiling})
    proof = book['summary']
    if (len(fills) != proof['filled_lines'] or len(orders) != proof['submitted_lines']
            or sum(row['original_fee_usd'] for row in fills) != D(str(proof['commissions_usd']))):
        raise ValueError('Число заявок, исполнений или базовая комиссия расходятся')
    return fills


def reprice(rows, bps, fee):
    detail = []
    for original in rows:
        units, close, old_fee, limit = (original[name] for name in (
            'units', 'original_price_usd', 'original_fee_usd', 'submitted_limit_usd'))
        price = price_study.execution_price(close, units, bps)
        new_fee = abs(units) * price * fee
        price_delta = -(price - close) * units
        fee_delta = old_fee - new_fee
        cash_delta = price_delta + fee_delta
        limit_ok = price_study.limit_allows(units, price, limit)
        independent = (-Fraction(units) * Fraction(price) - Fraction(abs(units)) * Fraction(price) * Fraction(fee)
                       + Fraction(units) * Fraction(close) + Fraction(old_fee))
        if (price <= 0 or cash_delta > 0 or price_delta > 0 or Fraction(cash_delta) != independent
                or (bps == 0 and (price != close or new_fee != old_fee or not limit_ok))):
            raise ValueError('Ценовой или комиссионный денежный эффект разошелся')
        detail.append(original | {'adjusted_price_usd': price, 'recomputed_fee_usd': new_fee,
                                  'price_cash_delta_usd': price_delta, 'fee_cash_delta_usd': fee_delta,
                                  'total_cash_delta_usd': cash_delta, 'within_original_limit': limit_ok})
    return detail


def summarize_rows(rows):
    amounts = {'original_notional_usd': lambda row: abs(row['units']) * row['original_price_usd'],
               'adjusted_notional_usd': lambda row: abs(row['units']) * row['adjusted_price_usd'],
               'original_commissions_usd': lambda row: row['original_fee_usd'],
               'adjusted_commissions_usd': lambda row: row['recomputed_fee_usd']}
    for key in ('price_cash_delta_usd', 'fee_cash_delta_usd', 'total_cash_delta_usd'):
        amounts[key] = lambda row, key=key: row[key]
    return {
        'fills': len(rows),
        'limit_breaches': sum(not row['within_original_limit'] for row in rows),
        'original_notional_of_limit_breaches_usd': sum(
            (amounts['original_notional_usd'](row) for row in rows if not row['within_original_limit']), D(0)),
        **{key: sum((value(row) for row in rows), D(0)) for key, value in amounts.items()},
    }


def project(book, tape, fee):
    fills = verify_fills(book, tape, fee)
    starting_nav = D(str(book['daily'][0]['nav_usd']))
    terminal = D(str(book['daily'][-1]['nav_usd']))
    forecasts = {}
    for bps in BPS:
        adjusted = reprice(fills, bps, fee)
        net = summarize_rows(adjusted)
        by_side = {side: summarize_rows([row for row in adjusted if row['side'] == side]) for side in SIDES}
        if any(net[key] != sum(row[key] for row in by_side.values()) for key in net):
            raise ValueError('Суммы сторон не сверились с общей поправкой')
        forecasts[str(bps)] = {
            'by_side': by_side, 'all_fills': net, 'limit_compliant_on_fixed_executions': not net['limit_breaches'],
            'arithmetic_terminal_value_usd': terminal + net['total_cash_delta_usd'],
            'diagnostic_adjustment_bps_of_initial_nav': net['total_cash_delta_usd'] / starting_nav * 10_000,
            'lines': adjusted,
        }
    return {'initial_nav_usd': starting_nav, 'baseline_terminal_nav_usd': terminal, 'scenarios': forecasts}


def compare_profiles(outcomes):
    report = {}
    for bps in BPS:
        label = str(bps)
        terminal = {name: row['scenarios'][label]['arithmetic_terminal_value_usd'] for name, row in outcomes.items()}
        pairs = {}
        for one, other in combinations(BLEND.POLICIES, 2):
            base = outcomes[one]['baseline_terminal_nav_usd'] - outcomes[other]['baseline_terminal_nav_usd']
            adjusted_gap = terminal[one] - terminal[other]
            pairs[f'{one}_minus_{other}'] = {'baseline_gap_usd': base, 'adjusted_arithmetic_gap_usd': adjusted_gap,
                                             'gap_change_usd': adjusted_gap - base}
        report[label] = {'arithmetic_order_descending': sorted(terminal, key=terminal.get, reverse=True),
                         'all_fixed_executions_within_original_limits': all(
                             row['scenarios'][label]['limit_compliant_on_fixed_executions'] for row in outcomes.values()),
                         'pairwise_gaps': pairs}
    return report


def calculate():
    reference, baseline = (load_json(path) for path in (REFERENCE, BLEND.BASE))
    receipts = check_inputs(reference, baseline)
    cap = dict(PAIR.CAPS)[BLEND.CAP_NAME]
    limit = PAIR.guard.equal_step_limit()
    settings = load_json(YEAR.LEDGER_RULE)
    fee = D(str(settings['commission_bps_per_side'])) / 10_000
    if cap != Fraction(1, 20) or Fraction(limit) != Fraction(reference['setup']['g']) or fee != D('0.0003'):
        raise ValueError('Изменился исходный портфельный предел, риск или комиссия')
    raw, _ = YEAR.source_tape(YEAR.FIRST, YEAR.LAST, load_json(YEAR.RULE))
    source, rights, _ = YEAR.source_rights(raw)
    tape, _, _ = YEAR.restore(source, rights, end=YEAR.LAST)
    ranks = load_json(YEAR.BASE_RANKS)['signals'] | load_json(YEAR.FULL_HISTORY)['signals']
    study, audit = BLEND.middle_study(YEAR.scenario_inputs(), ranks)
    if audit != reference['common_rank_audit']['2021']:
        raise ValueError('Не совпали общая поддержка и ранги 2021')
    outcomes, calendars = {}, []
    with threadpool_limits(limits=1), patch.object(YEAR, 'scenario_inputs', return_value=study):
        for name in BLEND.POLICIES:
            compact, book, physical, _ = PAIR.replay_transfer(PAIR.guard.observed_book, baseline, name, cap, limit)
            source = reference['forecasts'][name]
            if (ANNUAL.encoded(compact) != ANNUAL.encoded(source['calendar_2021'])
                    or physical != source['physical_prefixes']['2021']
                    or ANNUAL.trace_receipt(book) != source['calendar_2021']['book']['ledger_sha256']):
                raise ValueError(f'{name}: исходный годовой результат или четыре хеша не совпали')
            calendars.append(tuple(str(row['date']) for row in book['daily']))
            outcomes[name] = project(book, tape, fee) | {'baseline_hashes': ANNUAL.trace_receipt(book),
                                                        'physical_prefix': physical,
                                                        'checked_closes': len(book['daily']),
                                                        'checked_decisions': len(book['signals'])}
    days = calendars[0]
    if (any(other != days for other in calendars)
            or (days[0], days[-1], len(days)) != (str(YEAR.FIRST), str(YEAR.LAST), 253)
            or days != tuple(str(day) for day in tape[3])):
        raise ValueError('Исходные три книги расходятся по календарю 2021')
    setup = {
        'calendar': {'origin': days[0], 'terminal': days[-1], 'marks': len(days), 'transitions': len(days) - 1},
        'runtime': reference['setup']['runtime'], 'commission_bps_per_side': settings['commission_bps_per_side'],
        'source_monthly_purchase_exposure_cap': cap,
    }
    return {
        'inputs': receipts + [file_info(Path(__file__))],
        'setup': setup, 'direction_and_limit_witness': direction_witness(),
        'real_limit_boundary_witness': real_limit_boundary(outcomes, fee),
        'interpretation': 'fixed_fill_cash_projection_without_new_execution_or_risk',
        'outcomes': outcomes, 'comparison': compare_profiles(outcomes),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, sort_keys=True, indent=2, default=str, allow_nan=False) + '\n'
    output = HERE / 'result.json'
    if args.write:
        output.write_text(content, encoding='utf-8')
    elif output.read_text(encoding='utf-8') != content:
        parser.exit(1, 'Проекция ценового эффекта не совпала с квитанцией\n')
    print('Ценовая поправка фиксированных исполнений 2021 воспроизведена')


if __name__ == '__main__':
    main()
