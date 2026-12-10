"""Replay complete sale refusals against the three frozen moment-guard policies."""

import argparse
from collections import Counter
from fractions import Fraction
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
from unittest.mock import patch

import pandas as pd
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.moment_guard_replay import run as guard
from research.mop_dynamic_policy.reachable_guard_replay import run as previous
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
REFERENCE = previous.HERE / 'result.json'
REFERENCE_SHA = 'd8ef00743e3040e88e91aa6158a90ded84b8ab49006d6656be17796f249e316f'
PROTOCOL_SHA = 'a41743f0ed2433f117fbc8b8691aebf41a8827ccd0f391efe01b052759d5991d'
EXECUTION_PINS = {
    'tools/data_foundation/s04_close_replay.py': 'c57041973c3111b25e3ac894af1e46f40e67ab4041604b821d5940cbeafcbd06',
    'tools/data_foundation/s04_joint_2020_r5_verify.py': 'eb72da230713d626984362c90feef93da62fedd80357cfe31f7f1a9bc91c3b14',
}
VARIANT = guard.VARIANT
CHECK_TOLERANCE = Fraction('1e-22')


class SellExecutionMask:
    """Deny only trade keys of already submitted sell lines in the active tape."""

    def __init__(self, tape):
        self.native = tape[7]
        self.halts = tape[6]
        self.batches = {}
        self.sell_lines = {}
        self.lookups = Counter()

    def record(self, signal, orders):
        day = pd.Timestamp(signal.signal_date.iloc[0]).date()
        execution = pd.Timestamp(signal.next_scheduled_session.iloc[0]).date()
        assets = {key for key, _, _ in orders}
        if day in self.batches or len(assets) != len(orders):
            raise ValueError('Ожидалась одна поданная строка на выпуск и дату сигнала')
        self.batches[day] = tuple(orders)
        for key, quantity, limit in orders:
            if quantity < 0:
                identity = execution, key
                if identity in self.sell_lines:
                    raise ValueError('Одна маска должна действовать на одну дату и выпуск')
                if identity in self.halts:
                    refusal = 'source_halt_at_close'
                elif identity not in self.native:
                    refusal = 'native_missing_trade_key'
                else:
                    refusal = 'stress_sell_refusal'
                self.sell_lines[identity] = {
                    'signal_date': str(day), 'execution_date': str(execution), 'security_id': key,
                    'submitted_sales_shares': int(-quantity), 'limit_usd': limit, 'reason': refusal,
                }

    def __contains__(self, key):
        if key in self.sell_lines:
            self.lookups[key] += 1
            return False
        return key in self.native

    def apply(self, inputs):
        if inputs[7] is not self.native:
            raise ValueError('Маска получила неподходящие базовые ключи исполнения')
        return (*inputs[:7], self, *inputs[8:])

    def verify(self, book, second):
        if (self.batches, self.sell_lines, self.lookups) != (second.batches, second.sell_lines, second.lookups):
            raise ValueError('Независимые заявки, отказы или обращения к маске расходятся')
        submitted = {day: tuple(orders) for day, _, orders in book['submitted']}
        if submitted != self.batches or any(quantity <= 0 for _, _, quantity, _, _ in book['fills']):
            raise ValueError('Поданные заявки изменились или появилась продажа в исполнении')
        looked_up = Counter({key: 1 for key, row in self.sell_lines.items() if row['reason'] != 'source_halt_at_close'})
        if self.lookups != looked_up:
            raise ValueError('Не все продажи без штатной остановки проверены по ключу маски')
        counts = Counter(row['reason'] for row in self.sell_lines.values())
        if (sum(counts.values()) != sum(quantity < 0 for orders in submitted.values() for _, quantity, _ in orders)
                or counts['source_halt_at_close'] > book['execution_refusals'].get('source_halt_at_close', 0)
                or (counts['native_missing_trade_key'] + counts['stress_sell_refusal']
                    > book['execution_refusals'].get('no_independent_positive_volume_on_session', 0))):
            raise ValueError('Числа отказов продаж расходятся со счетом')
        return {
            'sell_lines_submitted': len(self.sell_lines), 'sell_lines_filled': 0,
            'buy_lines_filled': len(book['fills']), 'sell_refusals_by_reason': dict(counts),
            'sell_refusal_lines': list(self.sell_lines.values()),
        }


def daily_exposure(book):
    shares = []
    for row in book['daily']:
        nav, settled, unsettled, dividends, held = (Fraction(row[field]) for field in (
            'nav_usd', 'settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd',
        ))
        if unsettled or settled < 0 or nav <= 0 or abs(nav - settled - dividends - held) > CHECK_TOLERANCE:
            raise ValueError(f'{row["date"]}: нарушена денежная сверка или возникла выручка от продаж')
        shares.append((str(row['date']), held / nav))
    largest = max(shares, key=lambda row: row[1])
    return {'terminal_equity_share': shares[-1][1], 'maximum_daily_equity_share': largest[1],
            'maximum_daily_equity_share_date': largest[0]}


def masked_replay(observe, cap, replay, branch, study, tape, settings, limit, guarded):
    s09 = guard.annual.nominal.s09
    engine, verifier = s09.ENGINE, s09.VERIFIER
    native_engine, native_verifier = engine.replay, verifier.reconcile
    engine_mask, verify_mask = SellExecutionMask(tape), SellExecutionMask(tape)

    def run_engine(plan, inputs, **kwargs):
        order_batch = engine.order_batch

        def record(state, signal, *args, **options):
            orders = order_batch(state, signal, *args, **options)
            engine_mask.record(signal, orders)
            return orders

        with patch.object(engine, 'order_batch', record):
            return native_engine(plan, engine_mask.apply(inputs), **kwargs)

    def run_verifier(case, plan, inputs, trace, fund_ids, **kwargs):
        recalculate_orders = verifier.recalculate_orders

        def record(case, plan, signal, *args):
            orders = recalculate_orders(case, plan, signal, *args)
            verify_mask.record(signal, orders)
            return orders

        with patch.object(verifier, 'recalculate_orders', record):
            return native_verifier(case, plan, verify_mask.apply(inputs), trace, fund_ids, **kwargs)

    with (patch.object(engine, 'replay', run_engine), patch.object(verifier, 'reconcile', run_verifier)):
        args = replay, branch, study, tape, settings, limit, guarded
        book, stop, signals = observe(*args) if cap is None else previous.replay_with_cap(observe, cap, *args)
    if stop:
        raise ValueError(f'М04: незавершенный счет при маске продаж, {stop}')
    audit = engine_mask.verify(book, verify_mask)
    sales_by_day = Counter(row['signal_date'] for row in audit['sell_refusal_lines'])
    for day, item in signals.items():
        item['submitted_sales_refused'] = sales_by_day[day]
    return book, stop, signals, audit | daily_exposure(book)


def rerun_arm(args, rights, weights, base, cap, limit, stressed):
    annual = guard.annual
    observe = guard.observed_book
    audits = []

    def observed(*params):
        if stressed:
            book, stop, signals, audit = masked_replay(observe, cap, *params)
            audits.append(audit)
            return book, stop, signals
        return observe(*params) if cap is None else previous.replay_with_cap(observe, cap, *params)

    with (rights.adapt(), annual.use_economic_units(rights.locked_ids), patch.object(guard, 'observed_book', observed)):
        books, transform, moments = guard.annual_books(args, limit, True, list(weights))
    if annual.encoded(transform) != annual.encoded(base['market_transform']):
        raise ValueError('Изменились три рыночных преобразования М04')
    rows = {path: previous.summarize(row[VARIANT], moments[path]['signals'], limit) for path, row in books.items()}
    tails = annual.tails(books, weights)[VARIANT]
    if stressed:
        for path, full, short in zip(weights, audits[::2], audits[1::2], strict=True):
            through = rows[path]['book']['causal_prefix']['through']
            full_prefix = [row for row in full['sell_refusal_lines'] if row['execution_date'] <= through]
            if full_prefix != short['sell_refusal_lines']:
                raise ValueError(f'{path}: отказы продаж расходятся с физически обрезанным префиксом')
            rows[path]['execution_mask'] = full
    return {'market_paths': rows, 'market_tails': tails}


def calculate():
    annual = guard.annual
    pins = ((REFERENCE, REFERENCE_SHA), (HERE / 'PROTOCOL.md', PROTOCOL_SHA),
            *((annual.ROOT / path, expected) for path, expected in EXECUTION_PINS.items()))
    inputs = []
    for path, expected in pins:
        item = file_info(path)
        if item['sha256'] != expected:
            raise ValueError(f'Изменился замороженный вход {path}')
        inputs.append(item)
    baseline = load_json(guard.HERE / 'result.json')
    reference = load_json(REFERENCE)
    runtime = {'python': python_version(), **{name: version(name) for name in reference['setup']['runtime'] if name != 'python'}}
    if runtime != reference['setup']['runtime']:
        raise ValueError('Изменилась среда принятой книги')
    dividends = reference['external_dividends']
    if len(dividends) != 11 or dividends != baseline['external_dividends']:
        raise ValueError('Изменился реестр внешних дивидендов')
    for record in reference['inputs'] + baseline['inputs'] + dividends:
        if file_info(annual.ROOT / record['path']) != record:
            raise ValueError(f'Изменился вход принятой книги, {record["path"]}')
    args, rights, weights = previous.initialize_market(baseline)
    limit = guard.equal_step_limit()
    if Fraction(limit) != Fraction(baseline['setup']['g']):
        raise ValueError('Изменился принятый предел момента')
    results = {}
    with threadpool_limits(limits=1):
        for label, cap in previous.CAPS:
            control = rerun_arm(args, rights, weights, baseline, cap, limit, False)
            saved = reference['arms'][label]
            if any(annual.encoded(control[name]) != annual.encoded(saved[name]) for name in control):
                raise ValueError(f'{label}: книга без маски не совпала с принятым экспериментом')
            stressed = rerun_arm(args, rights, weights, baseline, cap, limit, True)
            for path, row in stressed['market_paths'].items():
                dates = [item['execution_date'] for item in row['execution_mask']['sell_refusal_lines']
                         if item['reason'] == 'stress_sell_refusal']
                expected = control['market_paths'][path]['signals']
                for day, item in row['signals'].items():
                    if (not dates or day < min(dates)) and annual.encoded(item) != annual.encoded(expected[day]):
                        raise ValueError(f'{label}/{path}/{day}: сигнал изменился раньше стрессового отказа')
                before = Fraction(control['market_paths'][path]['book']['summary']['terminal_nav_usd'])
                after = Fraction(row['book']['summary']['terminal_nav_usd'])
                row['terminal_nav_difference_vs_same_arm_without_stress_usd'] = after - before
            results[label] = {'cap': cap, 'reference_matches_saved': True} | stressed
    return {
        'inputs': inputs + [file_info(Path(__file__))], 'setup': reference['setup'],
        'external_dividends': dividends, 'arms': results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--write', action='store_true')
    action.add_argument('--check', action='store_true')
    options = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, sort_keys=True, default=str, indent=2) + '\n'
    receipt = HERE / 'result.json'
    if options.write:
        receipt.write_text(content, encoding='utf-8')
    elif receipt.read_text(encoding='utf-8') != content:
        parser.exit(1, 'Повтор годовой маски продаж расходится с квитанцией\n')
    print('Счета с годовым отказом продаж, префиксы и принятый контроль совпали')


if __name__ == '__main__':
    main()
