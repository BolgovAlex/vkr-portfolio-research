"""Repeat three frozen forecasts with all submitted sales refused after submission."""

import argparse
from datetime import date, timedelta
from fractions import Fraction
from importlib.metadata import version
import json
from math import log
from pathlib import Path
from platform import python_version
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.reachable_guard_forecast_blend import run as blend
from research.mop_dynamic_policy.reachable_guard_sell_failure import run as stress
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PAIR = blend.previous
GUARD = PAIR.guard
ANNUAL = GUARD.annual
ORDINARY = blend.HERE / 'result.json'
STRESS = stress.HERE / 'result.json'
PINS = {
    HERE / 'PROTOCOL.md': 'aed1e217abcc1d0d3e21623d5f2771470fb95c287ec61ac850ca58428e85d2a2',
    ORDINARY: '74152bd747b431823c04814a6f6a55ac68254bcf4d3d7d0a230143cce170a142',
    Path(blend.__file__): 'b25776fa4b4f69f249b443e260340004a42042bbf78d5feb362171120b2bc7ef',
    STRESS: '2069ade17d8c7976f8a75e41940f3faffb4a70bba5ac4724b6cf7313f0d13452',
    Path(stress.__file__): '9291a14b7fa2298a696717f80e97e8bb6619a7af2a19bf9c9a47ad0ce161b5aa',
}


def verify_inputs(records):
    for record in records:
        if file_info(ANNUAL.ROOT / record['path']) != record:
            raise ValueError(f'Изменился замороженный вход {record["path"]}')


class YearBlocked(RuntimeError):
    def __init__(self, stop, book):
        self.stop = stop
        self.book = book
        self.last_verified_close = str(book['daily'][-1]['date'])
        self.verified_closes = len(book['daily'])


def use_mask(observe, forecast, cap, limit, rights, market, parameters):
    original = PAIR.previous.replay_with_cap
    audit = []

    def masked(next_observer, cap, *args):
        def check(*scope):
            book, stop, signals = next_observer(*scope)
            if stop:
                raise YearBlocked(stop, book)
            return book, stop, signals

        with patch.object(PAIR.previous, 'replay_with_cap', original):
            book, stop, signals, trace = stress.masked_replay(check, cap, *args)
        audit.append(trace)
        return book, stop, signals

    with patch.object(PAIR.previous, 'replay_with_cap', masked):
        result, retries, physical = PAIR.replay_scoped(
            observe, *parameters, limit, True, forecast=forecast, cap=cap, rights=rights, market=market)
    receipt, = audit
    return result, receipt, retries, physical


def stress_market(args, rights, weights, baseline, forecast, cap, limit):
    original = GUARD.observed_book
    traces, audits, retries, prefixes = [], [], [], []

    def observed(replay, branch, study, tape, settings, request_limit, guarded):
        if request_limit != limit or not guarded:
            raise ValueError('Сценарная ветка утратила моментное ограничение')
        result, audit, retry, physical = use_mask(
            original, forecast, cap, limit, rights, True, (replay, branch, study, tape, settings))
        traces.append(result[0])
        audits.append(audit)
        retries.append(retry)
        if physical is not None:
            prefixes.append(physical)
        return result

    with patch.object(GUARD, 'observed_book', observed):
        books, transform, moments = GUARD.annual_books(args, limit, True, list(weights))
    if (ANNUAL.encoded(transform) != ANNUAL.encoded(baseline['market_transform'])
            or len(traces) != 2 * len(weights) or len(prefixes) != len(weights)):
        raise ValueError('Сменились рыночные преобразования или префиксы')
    paths = {path: PAIR.previous.summarize(row[PAIR.VARIANT], moments[path]['signals'], limit)
             for path, row in books.items()}
    receipts = {}
    for key, full, short in zip(weights, audits[::2], audits[1::2], strict=True):
        through = paths[key]['book']['causal_prefix']['through']
        if [row for row in full['sell_refusal_lines'] if row['execution_date'] <= through] != short['sell_refusal_lines']:
            raise ValueError(f'{key}: не сверились продажи отсеченного повтора')
        receipts[key] = full
    return ({'market_paths': paths, 'market_tails': ANNUAL.tails(books, weights)[PAIR.VARIANT],
             'physical_prefixes': dict(zip(weights, prefixes, strict=True)),
             'numerical_retries_by_path': dict(zip(weights, retries[::2], strict=True))},
            dict(zip(weights, traces[::2], strict=True)), receipts)


def prepare_year(year):
    raw, _ = year.source_tape(year.FIRST, year.LAST, load_json(year.RULE))
    source, rights, _ = year.source_rights(raw)
    tape, rights, _ = year.restore(source, rights, end=year.LAST)
    settings = {**load_json(year.LEDGER_RULE), 'first_session': str(year.FIRST)}
    return tape, settings, rights


def stress_year(year, prepared, study, forecast, cap, limit, end):
    raw, settings, rights = prepared
    tape, plan = PAIR.clip_inputs(raw, settings, end)
    retained = ({right.child for (day, _), right in rights.spin_offs.items() if day <= end}
                | {child for (day, _), child in rights.split_fractions.items() if day <= end})
    with ANNUAL.use_economic_units(retained), patch.object(GUARD.policy, '_candidates', GUARD.grid.refined_candidates):
        result, audit, retries, physical = use_mask(
            GUARD.observed_book, forecast, cap, limit, rights, False, (ANNUAL.replay, PAIR.VARIANT, study, tape, plan))
    if result[1] or Fraction(result[0]['accounting']['maximum_nav_error_usd']):
        raise ValueError('Ожидался завершенный проверенный префикс')
    return result[0], audit, retries, physical


def verify_starts(normal, stopped, audit):
    result = {}
    for name, rows in audit.items():
        introduced = [row['execution_date'] for row in rows['sell_refusal_lines'] if row['reason'] == 'stress_sell_refusal']
        if not introduced:
            raise ValueError(f'{name}: стресс не затронул ни одного ключа')
        cutoff = date.fromisoformat(min(introduced)) - timedelta(days=1)
        expected = ANNUAL.dated_fields(normal[name], cutoff)
        if expected != ANNUAL.dated_fields(stopped[name], cutoff):
            raise ValueError(f'{name}: общий счет изменился до первого отказа')
        result[name] = {'last_checked_day': str(cutoff), 'daily_marks_before_refusal': len(expected['daily']),
                        'common_prefix_sha256': ANNUAL.trace_receipt(expected)}
    return result


def compare_saved_boosting(output, audit, saved):
    for pathway, actual in output['market_paths'].items():
        ref = saved['market_paths'][pathway]
        expected = {key: value for key, value in ref.items()
                    if key not in ('execution_mask', 'terminal_nav_difference_vs_same_arm_without_stress_usd')}
        if ANNUAL.encoded(actual) != ANNUAL.encoded(expected):
            raise ValueError(f'{pathway}: изменился принятый стресс бустинга')
        if ANNUAL.encoded({k: audit[pathway][k] for k in ref['execution_mask']}) != ANNUAL.encoded(ref['execution_mask']):
            raise ValueError(f'{pathway}: изменился журнал маски бустинга')
    if output['market_tails'] != saved['market_tails']:
        raise ValueError('Изменился хвост принятого стресса')


def calculate():
    inputs = [file_info(path) for path in PINS]
    if any(record['sha256'] != digest for record, digest in zip(inputs, PINS.values(), strict=True)):
        raise ValueError('Изменился протокол или принятый счет')
    normal = load_json(ORDINARY)
    accepted_stress = load_json(STRESS)
    baseline = load_json(blend.BASE)
    for records in (normal['inputs'], accepted_stress['inputs'], accepted_stress['external_dividends'],
                    baseline['inputs'], load_json(blend.PAIR)['inputs']):
        verify_inputs(records)
    expected_runtime = normal['setup']['runtime']
    runtime = {'python': python_version(), **{name: version(name) for name in expected_runtime if name != 'python'}}
    if runtime != expected_runtime:
        raise ValueError('Изменилось окружение денежного счета')
    args, rights, weights = PAIR.previous.initialize_market(baseline)
    cap = dict(PAIR.CAPS)[blend.CAP_NAME]
    limit = GUARD.equal_step_limit()
    if cap != Fraction(1, 20) or Fraction(limit) != Fraction(normal['setup']['g']):
        raise ValueError('Сменился лимит объема или порог риска')
    current, _ = blend.middle_study(args[0], load_json(ANNUAL.nominal.RANKS)['signals'])
    year = GUARD.year_2021
    ranks = load_json(year.BASE_RANKS)['signals'] | load_json(year.FULL_HISTORY)['signals']
    transfer, _ = blend.middle_study(year.scenario_inputs(), ranks)

    prepared = prepare_year(year)
    arms, books, masks, starts, ordinary_traces, blockers, interrupted = {}, {}, {}, {}, {}, {}, {}
    with threadpool_limits(limits=1), patch.object(year, 'scenario_inputs', return_value=transfer):
        for forecast in blend.POLICIES:
            same, ordinary_trace = PAIR.execute_forecast((current, *args[1:]), rights, weights, baseline, forecast, cap, limit)
            if ANNUAL.encoded(same) != ANNUAL.encoded(normal['forecasts'][forecast]):
                raise ValueError(f'{forecast}: обычный контроль разошелся')
            ordinary_traces[forecast] = ordinary_trace
            arm, replayed, audit = stress_market((current, *args[1:]), rights, weights, baseline, forecast, cap, limit)
            arms[forecast], books[forecast], masks[forecast] = arm, replayed, audit
            starts[forecast] = verify_starts(ordinary_trace, replayed, audit)
            try:
                stress_year(year, prepared, transfer, forecast, cap, limit, year.LAST)
            except YearBlocked as blocked:
                observed = blocked.stop
                if ((observed['day'], observed['key'], observed['reason'])
                        != ('2021-08-20', 'CUSIP.68622V106', 'event_on_locked_economic_position')
                        or not 0 < Fraction(observed['held_units']) < 1):
                    raise ValueError(f'{forecast}: причина остановки 2021 изменилась') from blocked
                blockers[forecast] = {'stop': observed, 'last_verified_close': blocked.last_verified_close,
                                      'verified_closes': blocked.verified_closes}
                interrupted[forecast] = blocked.book
        if set(blockers) != set(blend.POLICIES):
            raise ValueError('Изменился допуск 2021, требуется повторить полный опыт')
        end = min(date.fromisoformat(record['last_verified_close']) for record in blockers.values())
        prefix = {}
        for forecast in blend.POLICIES:
            book, audit, numerical, physical = stress_year(year, prepared, transfer, forecast, cap, limit, end)
            expected = ANNUAL.dated_fields(interrupted[forecast], end)
            if ANNUAL.encoded(expected) != ANNUAL.encoded(ANNUAL.dated_fields(book, end)):
                raise ValueError(f'{forecast}: короткая книга разошлась с прерванной')
            blockers[forecast]['verified_prefix_sha256'] = ANNUAL.trace_receipt(expected)
            prefix[forecast] = {
                'book': ANNUAL.compact(book, None), 'execution_mask': audit,
                'normal_before_introduced_refusal': verify_starts({'2021': ordinary_traces[forecast]['2021']},
                                                                 {'2021': book}, {'2021': audit})['2021'],
                'numerical_retries': numerical, 'physical_inputs': physical,
            }

    compare_saved_boosting(arms[blend.BOOSTED], masks[blend.BOOSTED], accepted_stress['arms'][blend.CAP_NAME])
    growth = {forecast: sum(
        float(weight) * log(Fraction(books[forecast][key]['daily'][-1]['nav_usd'])
                            / Fraction(books[forecast][key]['daily'][0]['nav_usd']))
        for key, weight in weights.items()) for forecast in blend.POLICIES}
    return {'inputs': inputs + [file_info(Path(__file__))], 'setup': normal['setup'],
            'full_hypothesis_status': 'blocked_until_locked_rights_reconciled', 'criterion_evaluated': False,
            'ordinary_regret_log_units': normal['worst_regret_log_units'], 'stress_M04_forecasts': arms,
            'M04_execution_audits': masks, 'M04_ordinary_before_refusal': starts,
            'M04_weighted_log_growth': growth, 'year_2021_blockers': blockers,
            'year_2021_matched_prefix': prefix, 'year_2021_prefix_last_close': end}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    flags = parser.parse_args()
    payload = json.dumps(calculate(), ensure_ascii=False, sort_keys=True, indent=2, default=str) + '\n'
    saved = HERE / 'result.json'
    if flags.write:
        saved.write_text(payload, encoding='utf-8')
    elif saved.read_text(encoding='utf-8') != payload:
        parser.exit(1, 'Годовой стресс прогнозов разошелся с квитанцией\n')
    print('Повторены три прогноза под стрессом М04 и общий префикс 2021')


if __name__ == '__main__':
    main()
