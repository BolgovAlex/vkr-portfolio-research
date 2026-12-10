"""Value the Organon cash-in-lieu right as a fixed, nontradeable claim."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal as D
from fractions import Fraction
from importlib.metadata import version
import json
from math import log
from pathlib import Path
from platform import python_version
from unittest.mock import patch

import pandas as pd
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.reachable_guard_blend_sell_failure import run as strict
from tools.s09.s04_economic_rights import ENGINE, MARK, RightsTape, SpinOff
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PAIR, GUARD, ANNUAL = strict.PAIR, strict.GUARD, strict.ANNUAL
BLEND = strict.blend
RECORD = date(2021, 5, 17)
DISTRIBUTION = date(2021, 6, 2)
EX = date(2021, 6, 3)
DIVIDEND = date(2021, 8, 20)
PREFIX = date(2021, 8, 23)
STRICT_PREFIX = date(2021, 8, 19)
PARENT, STOCK, ALIAS = 'CUSIP.58933Y105', 'CUSIP.68622V106', 'CIL.OGN'
ANCHOR = D('37.00')
PROXIES = {'100pct': ANCHOR, '50pct': ANCHOR / 2}
RISK_FIELDS = ('holding_limit_breach', 'selected_moment_breach', 'selected_monthly_probability_breach')
STRICT_RECEIPT = strict.HERE / 'result.json'
PINS = {
    HERE / 'PROTOCOL.md': '6e791371e68da7e6d96088491266bb540dc702d81a78206cf61dd08b5330de1d',
    STRICT_RECEIPT: 'b67cb5fafda86f7fd28eb06b431f36dee72341d168267f9b1029ec4e6c10550e',
    Path(strict.__file__): 'f47f4213e343e31b2cfc96bcf455e66463bb587767c072076c2afdaa6ebc79bf',
    ANNUAL.ROOT / 'tools/s09/s04_economic_rights.py': '7a2dbe9f8f3145e8c9dc59ce8fe098a83137ea8f1c1f733f324599d003a9c95d',
}


def fractional_units(parent_units):
    if parent_units != parent_units.to_integral_value() or not 0 < parent_units < 10:
        raise ValueError('Денежный прокси допустим только для положительной дроби меньше одной акции')
    return parent_units / 10


@dataclass(frozen=True)
class FractionRights(RightsTape):
    expected_parent: D = D(0)
    event_audit: list = field(default_factory=list, compare=False)

    @contextmanager
    def adapt(self):
        with super().adapt():
            base_post = ENGINE.post_events

            def post(book, day, events, payments, shares, claims):
                if ALIAS in events or any(ALIAS in key for key in payments.keys() | claims.keys()):
                    raise ValueError('Денежная компенсация получила торговое или денежное событие')
                distribution = None
                if day == EX:
                    quantity = fractional_units(shares.get(PARENT, D(0)))
                    if shares[PARENT] != self.expected_parent or shares.get(ALIAS, 0):
                        raise ValueError('Право не совпадает с предшествующей позицией Merck')
                    distribution = quantity, shares.get(STOCK, D(0)), book.state.cash
                stop = base_post(book, day, events, payments, shares, claims)
                if stop:
                    return stop
                if distribution is not None:
                    quantity, issued, cash = distribution
                    if (book.state.positions.get(ALIAS) != quantity or shares[ALIAS] != quantity
                            or book.state.positions.get(STOCK, D(0)) != issued or book.state.cash != cash
                            or book.state.sellable.get(ALIAS) != 0):
                        raise ValueError('Смешаны право, выпущенная акция и свободные деньги')
                    self.event_audit.append({'date': day, 'parent_units': shares[PARENT], 'fraction_units': quantity,
                                             'issued_units': issued, 'cash_delta_usd': D(0), 'sellable_units': D(0)})
                if STOCK in events and day >= EX:
                    cash_rate = D(str(events[STOCK].cash_usd))
                    share_claim = claims.get(f'{STOCK}:{day}', D(0))
                    issued = shares.get(STOCK, D(0))
                    if (share_claim != issued * cash_rate
                            or any(ALIAS in key for key in payments.keys() | claims.keys())):
                        raise ValueError('Дивиденд выпущенной акции начислен на денежное право')
                    self.event_audit.append({'date': day, 'issued_units': issued, 'stock_rate_usd': cash_rate,
                                             'stock_dividend_claim_usd': share_claim, 'cash_right_dividend_usd': D(0)})
                return None

            with patch.object(ENGINE, 'post_events', post):
                yield


def check_dividend_and_whole_share_gate(events):
    ledger = ENGINE.ledger
    universe = [ledger.Instrument(name, name) for name in (PARENT, STOCK, ALIAS)]
    split = {(EX, PARENT): SpinOff(ALIAS, 1, 10)}
    initial = {'cash': 1000, 'as_of': ledger.Moment(DISTRIBUTION, ledger.Phase.CLOSE),
               'data_mode': ledger.DataMode.SYNTHETIC}
    with FractionRights(split, expected_parent=D(8)).adapt():
        # Напрямую задаем целую позицию OGN для проверки разделения двух требований.
        shares = defaultdict(D, {PARENT: D(8), STOCK: D(1)})
        book = ledger.Ledger(universe, positions=dict(shares), **initial)
        payments, claims = {}, {}
        if ENGINE.post_events(book, EX, {}, payments, shares, claims):
            raise ValueError('Остановлен контроль дробной и выпущенной позиции')
        if ENGINE.post_events(book, DIVIDEND, {STOCK: events[DIVIDEND][STOCK]}, payments, shares, claims):
            raise ValueError('Остановлено начисление по выпущенной акции')
        if (shares[STOCK] != 1 or shares[ALIAS] != D('0.8') or claims != {f'{STOCK}:{DIVIDEND}': D('0.28')}
                or book.state.cash != 1000):
            raise ValueError('Дивиденд начислен на дробь или зачислен сразу в свободную кассу')
    rejected = []
    for value in (D(10), D(11)):
        with FractionRights(split, expected_parent=value).adapt():
            shares = defaultdict(D, {PARENT: value})
            book = ledger.Ledger(universe, positions=dict(shares), **initial)
            try:
                ENGINE.post_events(book, EX, {}, {}, shares, {})
            except ValueError as error:
                if 'меньше одной акции' not in str(error) or book.state.positions.get(ALIAS):
                    raise
                rejected.append(value)
            else:
                raise ValueError('Целая акция или смешанная позиция попала в денежную модель')
    return {'issued_stock_test_units': D(1), 'locked_fraction_test_units': D('0.8'),
            'issued_stock_dividend_usd': D('0.28'), 'cash_right_dividend_usd': D(0),
            'rejected_parent_units': rejected}


def parent_positions(book):
    lines = [row for row in book['fills'] if row[1] == PARENT and date.fromisoformat(str(row[0])) <= DISTRIBUTION]
    if any(D(str(row[2])) <= 0 for row in lines):
        raise ValueError('Стрессовый режим пропустил продажу Merck')
    if any(date.fromisoformat(str(row[0])) in (date(2021, 5, 14), RECORD) for row in lines):
        raise ValueError('Нужна отдельная проверка расчетов по сделкам перед датой реестра')
    record = sum((D(str(row[2])) for row in lines if date.fromisoformat(str(row[0])) <= RECORD), D(0))
    regular = sum((D(str(row[2])) for row in lines), D(0))
    return {
        'record_date_parent_units': record,
        'regular_way_before_ex_parent_units': regular,
        'record_date_hypothetical_fraction': record / 10,
        'regular_way_model_fraction': fractional_units(regular),
        'pre_distribution_fills': lines,
    }


def prepare_proxy(prepared, value, parent):
    tape, settings, original = prepared
    marks, events, signals, clocks, releases, cta, halts, trades, instruments, files = tape
    key = EX, PARENT
    if original.spin_offs[key] != SpinOff(STOCK, 1, 10) or D(str(marks.at[(pd.Timestamp(EX), STOCK), MARK])) != ANCHOR:
        raise ValueError('Изменилось распределение Merck или первая номинальная оценка Organon')
    if (ALIAS in marks.index.get_level_values('security_id') or any(ALIAS in items for items in events.values())
            or any(ALIAS == code for _, code in trades | halts) or any(ALIAS == code for _, code in cta)
            or any(ALIAS == item.instrument_id for item in instruments)):
        raise ValueError('Денежный ключ уже присутствует в исходных входах')
    dates = [day for day in clocks if day >= EX]
    proxy = marks.loc[[(pd.Timestamp(EX), STOCK)]].iloc[[0] * len(dates)].copy()
    proxy.index = pd.MultiIndex.from_tuples([(pd.Timestamp(day), ALIAS) for day in dates], names=marks.index.names)
    proxy[MARK] = float(value)
    proxy['quote_status'] = 'conditional_fixed_ogn_cash_in_lieu'
    both = pd.concat((marks, proxy), verify_integrity=True).sort_index()
    rights = FractionRights(
        original.spin_offs | {key: SpinOff(ALIAS, 1, 10)},
        original.valuation_only | frozenset((day, ALIAS) for day in dates),
        original.split_fractions,
        expected_parent=parent,
    )
    adjusted = rights.prepare((both, events, signals, clocks, releases, cta, halts, trades, instruments, files))
    if (adjusted[1] is not events or adjusted[7] != trades or len(adjusted[8]) != len(instruments) + 1
            or STOCK not in {item.instrument_id for item in adjusted[8]}
            or not adjusted[0].drop(index=ALIAS, level='security_id').equals(marks)):
        raise ValueError('Изменилась исходная торговая, ценовая или событийная лента')
    return (adjusted, settings, rights), len(dates)


@contextmanager
def fixed_cash_scenarios():
    original = ANNUAL.nominal.state_scenarios
    observed = []

    def without_equity_returns(law, name, held):
        codes, probabilities, returns, caps = original(law, name, held)
        if ALIAS in codes:
            pos = codes.index(ALIAS)
            if ALIAS in law[0] or caps[pos] != 0 or not 0 < held.get(ALIAS, 0) < 1:
                raise ValueError('Денежный прокси вышел на активную поддержку портфеля')
            returns[:, pos] = 0
            observed.append(name)
        return codes, probabilities, returns, caps

    with patch.object(ANNUAL.nominal, 'state_scenarios', without_equity_returns):
        yield observed


def run_case(year, prepared, study, forecast, cap, limit, end):
    checks = []
    observe = GUARD.observed_book
    rights = prepared[2]
    rights.event_audit.clear()

    def capture(*args):
        outcome = observe(*args)
        checks.append(outcome[2])
        return outcome

    with fixed_cash_scenarios() as returns, patch.object(GUARD, 'observed_book', capture):
        book, mask, retries, physical = strict.stress_year(year, prepared, study, forecast, cap, limit, end)
    moments, = checks
    expected = 4 * sum(date.fromisoformat(str(day)) >= EX for day in book['signals'])
    if returns != [forecast] * expected:
        raise ValueError('Не совпали сценарии заблокированного права в обоих денежных циклах')
    return book, mask, retries, physical, moments, list(rights.event_audit), len(returns)


def check_contribution(book, marks, value, fraction):
    daily_contributions = []
    for row in book['daily']:
        day = date.fromisoformat(str(row['date']))
        units = row.get('locked_economic_units', {})
        has_right = ALIAS in units
        if has_right != (day >= EX):
            raise ValueError(f'{day}: право отсутствует или оценено до распределения')
        if units:
            all_locked = sum((D(amount) * D(str(marks.at[(pd.Timestamp(day), key), MARK]))
                              for key, amount in units.items()), D(0))
            if all_locked != D(str(row['locked_economic_value_usd'])):
                raise ValueError(f'{day}: двойной учет экономической позиции')
        if has_right:
            valuation = D(units[ALIAS]) * D(str(marks.at[(pd.Timestamp(day), ALIAS), MARK]))
            if D(units[ALIAS]) != fraction or valuation != value * fraction or STOCK in units:
                raise ValueError('Изменилась сумма неизрасходуемой оценки')
            remainder = D(str(row['nav_usd'])) - valuation
            independent = sum((D(str(row[key])) for key in ('marked_positions_usd', 'settled_cash_usd',
                               'unsettled_sales_usd', 'dividend_receivables_usd')), D(0))
            if remainder != independent - valuation:
                raise ValueError('Расходится бухгалтерский мост NAV')
            daily_contributions.append({'date': day, 'units': fraction, 'mark_usd': valuation,
                                        'nav_without_cil_mark_usd': remainder,
                                        'settled_cash_usd': row['settled_cash_usd']})
    if (any(row[1] == ALIAS for row in book['fills'])
            or any(ALIAS == key for _, _, group in book['submitted'] for key, _, _ in group)):
        raise ValueError('Денежное право попало в заявки или исполнения')
    return daily_contributions


def conditional_score(books, growth_m04, market_risk_ok):
    growth = {'M04': growth_m04, '2021': {
        name: log(Fraction(book['daily'][-1]['nav_usd']) / Fraction(book['daily'][0]['nav_usd']))
        for name, book in books.items()
    }}
    classes = BLEND.HISTORY, BLEND.BOOSTED
    best = {group: max(values[name] for name in classes) for group, values in growth.items()}
    regret = {name: max(max(0, best[group] - values[name]) for group, values in growth.items()) for name in BLEND.POLICIES}
    return {
        'weighted_log_growth_by_group': growth, 'worst_regret_log_units': regret,
        'strict_criterion_evaluated': False,
        'conditional_average_passes': market_risk_ok and all(regret[BLEND.BLEND] + 1e-12 < regret[name] for name in classes),
    }


def calculate():
    inputs = []
    for path, pin in PINS.items():
        receipt = file_info(path)
        if receipt['sha256'] != pin:
            raise ValueError(f'Изменился замороженный вход {path}')
        inputs.append(receipt)
    saved = load_json(STRICT_RECEIPT)
    strict.verify_inputs(saved['inputs'])
    for path in (strict.ORDINARY, BLEND.BASE, BLEND.PAIR):
        strict.verify_inputs(load_json(path)['inputs'])
    expected_runtime = saved['setup']['runtime']
    runtime = {'python': python_version(), **{name: version(name) for name in expected_runtime if name != 'python'}}
    if runtime != expected_runtime:
        raise ValueError('Изменилось окружение условного опыта')
    year = GUARD.year_2021
    cap = dict(PAIR.CAPS)[BLEND.CAP_NAME]
    limit = GUARD.equal_step_limit()
    if cap != Fraction(1, 20) or Fraction(limit) != Fraction(saved['setup']['g']):
        raise ValueError('Изменился моментный предел или лимит закупок')
    ranks = load_json(year.BASE_RANKS)['signals'] | load_json(year.FULL_HISTORY)['signals']
    scenario, _ = BLEND.middle_study(year.scenario_inputs(), ranks)
    prepared = strict.prepare_year(year)
    unit_checks = check_dividend_and_whole_share_gate(prepared[0][1])
    strict_books, bases, outputs, traces = {}, {}, {}, {}
    with threadpool_limits(limits=1), patch.object(year, 'scenario_inputs', return_value=scenario):
        for name in BLEND.POLICIES:
            book, *_ = strict.stress_year(year, prepared, scenario, name, cap, limit, STRICT_PREFIX)
            blocker = saved['year_2021_blockers'][name]
            if (ANNUAL.trace_receipt(book) != blocker['verified_prefix_sha256']
                    or (blocker['stop']['day'], blocker['stop']['key'], blocker['stop']['reason'])
                    != (str(DIVIDEND), STOCK, 'event_on_locked_economic_position')):
                raise ValueError(f'{name}: строгий префикс разошелся')
            bases[name] = parent_positions(book)
            if bases[name]['regular_way_model_fraction'] != D(blocker['stop']['held_units']):
                raise ValueError(f'{name}: позиция Merck и исходная доля Organon разошлись')
            strict_books[name] = book
        for label, value in PROXIES.items():
            outputs[label], traces[label] = {}, {}
            for name in BLEND.POLICIES:
                trial, rows_added = prepare_proxy(prepared, value, bases[name]['regular_way_before_ex_parent_units'])
                try:
                    book, mask, retries, _, moments, events, risk_calls = run_case(year, trial, scenario, name, cap, limit, year.LAST)
                except strict.YearBlocked as blocked:
                    outputs[label][name] = {'status': 'blocked', 'stop': blocked.stop,
                                            'last_verified_close': blocked.last_verified_close,
                                            'verified_closes': blocked.verified_closes}
                    continue
                prefix, short_mask, _, physical, _, short_events, _ = run_case(
                    year, trial, scenario, name, cap, limit, PREFIX)
                expected_refusals = [row for row in mask['sell_refusal_lines'] if row['execution_date'] <= str(PREFIX)]
                if (ANNUAL.dated_fields(book, PREFIX) != ANNUAL.dated_fields(prefix, PREFIX)
                        or short_mask['sell_refusal_lines'] != expected_refusals):
                    raise ValueError(f'{label}/{name}: физический префикс разошелся')
                if (ANNUAL.dated_fields(book, DISTRIBUTION) != ANNUAL.dated_fields(strict_books[name], DISTRIBUTION)
                        or [row for row in events if row['date'] <= PREFIX] != short_events
                        or not any(row['date'] == DIVIDEND and row.get('stock_rate_usd') == D('0.28')
                                   and row.get('cash_right_dividend_usd') == 0 for row in events)
                        or any(D(str(row[2])) < 0 for row in book['fills'])):
                    raise ValueError(f'{label}/{name}: изменился контроль до права или нарушена маска')
                bridge = check_contribution(book, trial[0][0], value, bases[name]['regular_way_model_fraction'])
                compact = PAIR.previous.summarize(ANNUAL.compact(book, None), moments, limit)
                outputs[label][name] = {'status': 'complete', 'metrics': compact, 'mask': mask, 'numerical_retries': retries,
                                        'physical_prefix': physical, 'matched_prefix_sale_refusals': len(expected_refusals),
                                        'event_audit': events,
                                        'risk_engine_calls_with_fixed_cash_mark': risk_calls,
                                        'claim_mark_rows_added': rows_added, 'claim_daily_nav': bridge}
                traces[label][name] = book

    diagnostics = {}
    for label, books in traces.items():
        if set(books) != set(BLEND.POLICIES):
            continue
        counts_m04 = saved['stress_M04_forecasts'][BLEND.BLEND]['market_paths']
        risk_ok = all(row['counts'][field] == 0 for row in counts_m04.values() for field in RISK_FIELDS)
        risk_ok &= all(outputs[label][BLEND.BLEND]['metrics']['counts'][field] == 0 for field in RISK_FIELDS)
        diagnostics[label] = conditional_score(books, saved['M04_weighted_log_growth'], risk_ok)
    sensitivity = {}
    for name in BLEND.POLICIES:
        if name not in traces['100pct'] or name not in traces['50pct']:
            continue
        high, low = (traces[label][name] for label in ('100pct', '50pct'))
        delta = D(str(high['daily'][-1]['nav_usd'])) - D(str(low['daily'][-1]['nav_usd']))
        mark = bases[name]['regular_way_model_fraction'] * (PROXIES['100pct'] - PROXIES['50pct'])
        sensitivity[name] = {
            'terminal_nav_delta_usd': delta, 'terminal_mark_delta_usd': mark, 'other_terminal_nav_delta_usd': delta - mark,
            'same_submitted_orders': high['submitted'] == low['submitted'], 'same_fills': high['fills'] == low['fills'],
            'same_ending_settled_cash': high['daily'][-1]['settled_cash_usd'] == low['daily'][-1]['settled_cash_usd'],
        }
    return {
        'inputs': inputs + [file_info(Path(__file__))], 'strict_status': saved['full_hypothesis_status'],
        'tested_valuation_usd': PROXIES, 'conditional_position_bases': bases, 'conditional_2021': outputs,
        'conditional_M04_with_2021': diagnostics, 'proxy_sensitivity': sensitivity, 'unit_checks': unit_checks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    flags = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    result = HERE / 'result.json'
    if flags.write:
        result.write_text(content, encoding='utf-8')
    elif result.read_text(encoding='utf-8') != content:
        parser.exit(1, 'Повтор условной компенсации Organon разошелся с квитанцией\n')
    print('Воспроизведены условные книги денежного права Organon')


if __name__ == '__main__':
    main()
