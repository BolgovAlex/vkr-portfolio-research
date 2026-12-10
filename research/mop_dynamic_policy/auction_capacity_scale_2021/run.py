"""Compare two 2021 books with $1m starting capital and fixed order ceilings."""

import argparse
from datetime import date
from fractions import Fraction
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.auction_cap_order_2021 import run as order
from research.mop_dynamic_policy.auction_lag_policy_2021 import run as stage
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
ENGINE, PAIR, GUARD = stage.ANNUAL, stage.PAIR, stage.GUARD
START = 1_000_000
BPS = 10
FIRST, LAST, PREFIX = (date.fromisoformat(s) for s in ('2020-12-31', '2021-12-31', '2021-01-04'))
PINNED = {
    HERE / 'PROTOCOL.md': '45fcb387741adb79567e69905a7fa32a159bc173fb41b951a6634e0fc7e450a4',
    order.HERE / 'result.json': 'a13f4cc7c6447913cd9b4e3edc753b9ae4287429d0af4296eb819552d5391374',
    Path(order.__file__): '63498f4fbd9155c6149d50bc84693d46b7a53a5166ebf65b0cecedb90bfe0be3',
    stage.HERE / 'result.json': 'befaf33fcea394cb6317f170183323267d0ac6732c28a835b1e15406b1bdd004',
}


class MissingLedgerInput(RuntimeError):
    def __init__(self, receipt, trace):
        super().__init__('Штатный учет остановился на неразрешенном входе')
        self.receipt, self.trace = receipt, trace


def build_inputs():
    for path, digest in PINNED.items():
        if file_info(path)['sha256'] != digest:
            raise ValueError(f'Изменился зафиксированный вход {path.name}')
    for path, digest in stage.PINS.items():
        if file_info(path)['sha256'] != digest:
            raise ValueError(f'Изменился вход прежнего счета {path.name}')
    year = GUARD.year_2021
    if (year.FIRST, year.LAST) != (FIRST, LAST):
        raise ValueError('Изменился календарь')
    small = load_json(order.HERE / 'result.json')
    baseline = load_json(stage.HERE / 'result.json')
    blended = load_json(stage.blend.HERE / 'result.json')
    runtime = baseline['setup']['runtime']
    if runtime != {'python': python_version(), **{name: version(name) for name in runtime if name != 'python'}}:
        raise ValueError('Среда расчета расходится с принятой')
    source = load_json(stage.LAG)
    for receipt in small['inputs'] + baseline['inputs'] + source['inputs'] + blended['inputs']:
        if file_info(ENGINE.ROOT / receipt['path']) != receipt:
            raise ValueError(f'Изменился вход {receipt["path"]}')
    schedule = {
        signal: {key: row[key] for key in ('lag', 'execution', 'signal_at_utc')}
        | {'known_q_positive': row['warm_base']['lag'].get('q_positive', 0)}
        for signal, row in source['by_signal'].items()
    }
    volumes = stage.known_volumes(source['lag_closing_cross_shares'], schedule)
    days = {date.fromisoformat(row['execution']): date.fromisoformat(signal) for signal, row in schedule.items()}
    ranks = load_json(year.BASE_RANKS)['signals'] | load_json(year.FULL_HISTORY)['signals']
    study, audit = stage.blend.middle_study(year.scenario_inputs(), ranks)
    if len(audit) != 12 or any((row['assets'], row['scenarios']) != (16, 60) for row in audit.values()):
        raise ValueError('Изменилось общее пространство 16 выпусков и 60 рангов')
    cap, limit = dict(PAIR.CAPS)[stage.blend.CAP_NAME], GUARD.equal_step_limit()
    if cap != Fraction(1, 20) or Fraction(limit) != Fraction(baseline['setup']['g']):
        raise ValueError('Изменились пределы доли и момента')
    raw, _ = year.source_tape(FIRST, LAST, load_json(year.RULE))
    early, base_rights, _ = year.source_rights(raw)
    prepared, rights, _ = year.restore(early, base_rights, end=LAST)
    options = {**load_json(year.LEDGER_RULE), 'first_session': str(FIRST), 'initial_capital_usd': START}
    return year, small, baseline, study, audit, volumes, days, cap, limit, prepared, rights, options


def scaled_scope(observe, study, tape, plan, rights, forecast, cap, limit):
    stopped = []
    original = PAIR.previous.replay_with_cap

    def capture(*args, **kwargs):
        book, stop, signals = outcome = original(*args, **kwargs)
        if stop:
            stopped.append((book, stop, signals))
        return outcome

    with patch.object(PAIR.previous, 'replay_with_cap', capture):
        try:
            return PAIR.replay_scoped(observe, ENGINE.replay, PAIR.VARIANT, study, tape, plan, limit,
                                      True, forecast=forecast, cap=cap, rights=rights, market=False)
        except ValueError as error:
            if (str(error) != 'Прогноз не совпадает в целях и проверке пакета обоих денежных циклов'
                    or len(stopped) != 1):
                raise
    return stopped[0], [], None


def make_driver(prepared, rights, options):
    def transfer(observe, _, forecast, cap, limit):
        study = GUARD.year_2021.scenario_inputs()
        full, setup = ENGINE.nominal.gate.through(prepared, options, LAST)
        short, short_setup = ENGINE.nominal.gate.through(prepared, options, PREFIX)
        if len(full[3]) != 253 or len(short[3]) != 2 or set(full[2]) != set(study):
            raise ValueError('Изменился полный или физически укороченный календарь')
        (book, stop, moments), retries, _ = scaled_scope(observe, study, full, setup, rights, forecast, cap, limit)
        (prefix, prefix_stop, prefix_moments), prefix_retries, evidence = scaled_scope(
            observe, study, short, short_setup, rights, forecast, cap, limit)
        ENGINE.nominal.verify_prefix(book, prefix)
        if any(moments.get(day) != row for day, row in prefix_moments.items()):
            raise ValueError('Короткий счет изменил риск или сумму покупок')
        if any(Fraction(item['daily'][0]['nav_usd']) != START for item in (book, prefix)):
            raise ValueError('Счет начался с другого капитала')
        if stop:
            cutoff = date.fromisoformat(str(stop['day']))
            blocked, blocked_setup = ENGINE.nominal.gate.through(prepared, options, cutoff)
            (negative, repeat_stop, _), _, _ = scaled_scope(
                observe, study, blocked, blocked_setup, rights, forecast, cap, limit)
            if repeat_stop != stop or (prefix_stop and prefix_stop != stop):
                raise ValueError('Причина неизвестного входа изменилась на обрезанной ленте')
            ENGINE.nominal.verify_prefix(book, negative)
            raise MissingLedgerInput({
                'strict_stop': stop, 'book': ENGINE.compact(book, stop),
                'last_verified_date': str(book['daily'][-1]['date']),
                'first_prefix': ENGINE.compact(prefix, prefix_stop),
                'stop_repeated_on_truncated_tape': True, 'truncated_tape_end': str(cutoff),
                'truncated_stop_trace': ENGINE.trace_receipt(negative),
                'resume_condition': 'Подтвердить указанный выпуск и недостающий вход на дату остановки',
                'saved_partial_ledger': {field: book[field] for field in ENGINE.FIELDS},
            }, book)
        if prefix_stop or len(prefix['daily']) != 2 or len(prefix_moments) != 1 or evidence['last_day'] != str(PREFIX):
            raise ValueError('Короткий счет не сверился до первого исполнения')
        if Fraction(prefix['accounting']['maximum_nav_error_usd']):
            raise ValueError('Короткий денежный счет имеет ненулевую ошибку NAV')
        report = PAIR.previous.summarize(ENGINE.compact(book, stop), moments, limit)
        prefix_receipt = {'through': str(PREFIX), 'ledger_sha256': ENGINE.trace_receipt(prefix)}
        return report | {'causal_prefix': prefix_receipt}, book, evidence, {'full': retries, 'prefix': prefix_retries}
    return transfer


def compare_scale_control(small, baseline):
    case = baseline['arms']['participation_10bp']
    if case['pair_vs_control']['terminal_nav_delta_usd'] != '0' or case['summary']['candidate_lines_reduced'] != 0:
        raise ValueError('Изменилась исходная чувствительность на 100 тыс.')
    reverse_rows = [row for day in small['arms'][order.REVERSED]['volume_decisions'].values()
                    for row in day['orders'] if row['lag_volume'] is not None]
    if (small['reverse_vs_control']['terminal_nav_delta_usd'] != '0'
            or any(abs(row['quantity_after_equity']) > row['lag_volume'] * BPS // 10_000 for row in reverse_rows)):
        raise ValueError('Монотонность для сохраненного порядка 5% затем 1 б.п. не подтвердилась')
    return {'start_usd': 100_000, 'tested_volume_bps': BPS, 'order': 'volume_then_equity',
            'nav_difference_usd': case['pair_vs_control']['terminal_nav_delta_usd'],
            'lines_reduced': case['summary']['candidate_lines_reduced'],
            'accepted_reverse_1bp': small['reverse_vs_control'],
            'prior_reverse_known_rows_under_10bp': len(reverse_rows)}


def observed_capacity(arm):
    known = [(day, row) for day, item in arm['volume_decisions'].items()
             for row in item['orders'] if row['lag_volume'] is not None]

    def participation(entry):
        row = entry[1]
        return Fraction(10_000 * abs(row['quantity_after_equity']), row['lag_volume'])

    largest = max(known, key=participation, default=None)
    slack = [row['ceiling_share_count'] - abs(row['quantity_after_equity']) for _, row in known]
    return {'known_rows': len(known), 'absolute_shares_after_equity': sum(abs(row['quantity_after_equity'])
                                                                         for _, row in known),
            'minimum_unused_shares_under_ceiling': min(slack, default=None),
            'max_quantity_to_lag_bps': participation(largest) if largest else None,
            'max_participation_witness': {'signal': largest[0], **largest[1]} if largest else None}


def calculate():
    year, small, baseline, study, audit, volumes, days, cap, limit, tape, rights, options = build_inputs()
    driver = make_driver(tape, rights, options)
    arms, traces = {}, {}
    args = year, baseline, study, volumes, days, cap, limit
    with (threadpool_limits(limits=1), patch.object(ENGINE, 'INITIAL', Fraction(START)),
          patch.object(PAIR, 'replay_transfer', driver), patch.object(order, 'LIMIT_BPS', BPS)):
        for key in ('control', 'equity_then_10bp'):
            try:
                if key == 'control':
                    arms[key], traces[key] = stage.execute(*args, None)
                else:
                    arms[key], traces[key] = order.execute_reversed(stage.execute, *args)
            except MissingLedgerInput as error:
                arms[key], traces[key] = error.receipt, error.trace
    left, right = traces.values()
    common = max(set(x['date'] for x in left['daily']) & set(x['date'] for x in right['daily']))
    common_delta = tuple(next(Fraction(row['nav_usd']) for row in b['daily'] if row['date'] == common) for b in (left, right))
    complete = not any('strict_stop' in row for row in arms.values())
    return {'inputs': [file_info(path) for path in [*PINNED, stage.LAG, Path(stage.__file__), Path(__file__)]],
            'setup': {'starting_nav_usd': START, 'equity_cap': cap, 'volume_limit_bps': BPS,
                      'moment_limit': limit, 'monthly_probability_limit': GUARD.policy.ALPHA,
                      'runtime': baseline['setup']['runtime'],
                      'calendar_first': FIRST, 'calendar_last': LAST, 'physical_prefix_last': PREFIX},
            'support': audit, 'scale_reference': compare_scale_control(small, baseline), 'arms': arms,
            'closing_cross_capacity': observed_capacity(arms['equity_then_10bp'])
            if 'strict_stop' not in arms['equity_then_10bp'] else None,
            'risk_by_signal': {name: order.risk_evidence(row, traces[name], Fraction(limit))
                               for name, row in arms.items() if 'strict_stop' not in row},
            'common_result': {'last_common_mark': common, 'nav_difference_usd': common_delta[1] - common_delta[0],
                              'both_annual_books_complete': complete,
                              'annual_vs_control': order.comparisons(left, right) if complete else None}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    result = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'
    if check:
        if result != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Счет с масштабированным капиталом расходится с квитанцией\n')
        print('Совпали масштабированный счет, ограничения, риски и денежные префиксы')
    else:
        print(result, end='')


if __name__ == '__main__':
    main()
