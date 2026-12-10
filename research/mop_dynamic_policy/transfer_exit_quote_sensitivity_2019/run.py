"""Repeat isolated 2019 off-roster sale scenarios without changing the native tape."""

import argparse
from collections import Counter
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction
import json
from pathlib import Path

import pandas as pd

from integration import corporate_events_i1 as ledger
from research.mop_dynamic_policy.transfer_inputs_2019 import run as ready
from research.mop_dynamic_policy.transfer_successor_2019 import run as successor
from tools.data_foundation import s04_close_replay as engine
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
ROOT = ready.checks.ROOT
EVIDENCE = HERE.parent / 'transfer_exit_evidence_2019/result.json'
EXITS = HERE.parent / 'transfer_exit_2019/result.json'
REPAIRS = HERE.parent / 'transfer_data_repairs_2019/result.json'
RESIDUAL = HERE.parent / 'transfer_residual_2019/result.json'
PLAN = ready.checks.LEDGER_RULE
SESSIONS = ROOT / 'data/release_v1/market_inputs/sessions.csv'
BARS = ready.checks.DAILY_PANEL
EVENTS = BARS.with_name('events.csv.gz')
PINNED = {
    HERE / 'PROTOCOL.md': 'aa0c50872b6798436242b8e6510cc1518d89c16e510d07f15023105f692039af',
    HERE / 'PROXY_PROTOCOL.md': '90ee057d5a4c21738f010d9603fc295e31df4059299cf72817f68e838e3ab5ab',
    EVIDENCE: '443ae0669a3b283eb7423fedb24c11868545288b1cdeecd415f6783bc20565a8',
    EXITS: '2574a2f4ce5c93d9120153c474d1f36b04569ee639a687028807db4606712641',
    REPAIRS: '15ef145abe9af4a366b4cfbebcbcac5c8c299f8da52c7145ff682bdd6f14e750',
    RESIDUAL: '141e44b50bff3ebdcb399ac4c325f8b0c4982550b27fdf3503c8bdbb9b8c71ee',
    PLAN: 'e0560ae49f8c112903ed622962f9c7546f61a1df8e843d094a56266213d80d88',
}
SHARES = Decimal(100)
SLIPPAGE = (0, 10, 25)
CENT = Decimal('0.01')


def accepted_marks():
    approved = {}
    for path, field in ((REPAIRS, 'valuation_only_marks'), (RESIDUAL, 'valuation_only_prices')):
        for day, key, price, sources in load_json(path)[field]:
            if (day, key) in approved or not sources or Decimal(price) <= 0:
                raise ValueError(f'Оценка имеет неопределенный источник {day}/{key}')
            lineage = sources if path == REPAIRS else [
                (RESIDUAL.parent / 'post_ex_prices.json').relative_to(ROOT).as_posix()
            ]
            approved[day, key] = Decimal(price), sources, lineage
    return approved


def price_scenario(reference, close, band, fee_rate, slippage):
    limit = (reference * (1 - band)).quantize(CENT, rounding=ROUND_CEILING)
    price = (close * (1 - Decimal(slippage) / 10_000)).quantize(CENT, rounding=ROUND_FLOOR)
    net = SHARES * price * (1 - fee_rate) if price >= limit else None

    exact_minimum = Fraction(reference) * (1 - Fraction(band)) * 100
    exact_close = Fraction(close) * (1 - Fraction(slippage, 10_000)) * 100
    cents_limit = -(-exact_minimum.numerator // exact_minimum.denominator)
    cents_price = exact_close.numerator // exact_close.denominator
    exact_net = Fraction(SHARES) * Fraction(cents_price, 100) * (1 - Fraction(fee_rate))
    if (Fraction(limit) != Fraction(cents_limit, 100) or Fraction(price) != Fraction(cents_price, 100)
            or (net is None) != (cents_price < cents_limit)
            or (net is not None and Fraction(net) != exact_net)):
        raise ValueError('Десятичный расчет разошелся с рациональным')
    return limit, price, net


def checked_events(events, provider_actions, day, prior, key, symbol):
    event_days = [d for d in events if prior < d <= day and key in events[d]]
    eligible_regular_dividends = {}
    for d in event_days:
        item = events[d][key]
        if (item.event_type != 'dividends' or item.basis_failure or item.cash_failure
                or item.split_ratio != 1 or pd.isna(item.payable_on) or item.cash_usd <= 0):
            return None
        eligible_regular_dividends[d.isoformat()] = {
            'date': d.isoformat(), 'amount_per_share_usd': str(item.cash_usd),
            'pay_date': pd.Timestamp(item.payable_on).date().isoformat(),
        }
    interval = provider_actions[(symbol, prior, day)]
    if any(kind != 'dividends' or stamped not in eligible_regular_dividends for stamped, kind in interval):
        return None
    return list(eligible_regular_dividends.values())


def clock_support(rows, tape, wide_report):
    clocks = tape[3]
    days = sorted(clocks)
    entry_by_execution = {row['execution']: signal for signal, row in wide_report.items()}
    calendar = pd.read_csv(SESSIONS).set_index('session_date', verify_integrity=True)
    contexts = {}
    for execution in sorted({row['date'] for row in rows}):
        signal = entry_by_execution[date.fromisoformat(execution)]
        day, signal_day = date.fromisoformat(execution), date.fromisoformat(signal)
        day_index = days.index(day)
        previous = days[day_index - 1]
        cutoff = tape[2][signal_day].signal_at_utc.min()
        model_at = pd.Timestamp(calendar.at[previous.isoformat(), 'daily_bar_available_at_utc'])
        settle = wide_report[signal]['model_settlement']
        release = wide_report[signal]['first_open_with_proceeds']
        if (previous != signal_day or pd.Timestamp(calendar.at[previous.isoformat(), 'close_at_utc']) != clocks[previous]
                or days[day_index + 2:day_index + 4] != [settle, release]
                or tape[4][day] != release):
            raise ValueError(f'Расходится модельный календарь {day}')
        contexts[day] = (previous, cutoff, model_at, settle, release)
    return contexts


def provider_context(rows, contexts):
    columns = ['date', 'source_symbol', 'security_id', 'daily_bar_available_at_utc', 'ohlc_quality_valid']
    days = sorted({row['date'] for row in rows} | {item[0].isoformat() for item in contexts.values()})
    symbols = sorted({row['ticker'] for row in rows})
    panel = pd.read_parquet(BARS, columns=columns, filters=[('date', 'in', days), ('source_symbol', 'in', symbols)])
    marks = panel.set_index(['date', 'source_symbol'], verify_integrity=True)
    actions = pd.read_csv(EVENTS, usecols=['source_symbol', 'event_date', 'event_type'])
    actions = actions[actions.source_symbol.isin(symbols) & actions.event_date.between(days[0], days[-1])]
    intervals = {}
    for row in rows:
        symbol, text = row['ticker'], row['date']
        day = date.fromisoformat(text)
        prior = contexts[day][0]
        active = actions[actions.source_symbol.eq(symbol) & actions.event_date.gt(prior.isoformat())
                         & actions.event_date.le(text)]
        intervals[symbol, prior, day] = list(active[['event_date', 'event_type']].itertuples(index=False, name=None))
    return marks, intervals


def evaluate(rows, original, contexts, provider, provider_actions, marks, tape, bridge, band, fee_rate):
    quotes, events, _, clocks, _, _, halts, trade, *_ = tape
    reference_states = Counter()
    result = []
    for data in sorted(rows, key=lambda row: (row['date'], row['security_id'])):
        execution, key, symbol = data['date'], data['security_id'], data['ticker']
        day = date.fromisoformat(execution)
        prior, cutoff, available_at, settle, release = contexts[day]
        reference_day = prior.isoformat()
        quote_key = (pd.Timestamp(prior), key)
        if quote_key in quotes.index:
            anchor = quotes.loc[quote_key]
            if anchor.quote_status != 'unresolved_price_basis' or pd.notna(anchor[ready.checks.MARK]):
                raise ValueError(f'Не совпала причина отсутствия штатного входа {reference_day}/{key}')
            state = 'unresolved_price_basis'
        else:
            state = 'no_native_reference_key'
        reference_states[state] += 1
        if key in set(tape[2][prior].security_id):
            raise ValueError(f'Выпуск появился в штатном сигнале {reference_day}/{key}')
        if ((execution, key) not in original or (day, key) in trade or data['current_trading_key']
                or data['finra']['total_volume'] <= 0):
            raise ValueError(f'Изменился исходный недопуск или объем {execution}/{key}')
        row = {
            'execution_date': execution, 'security_id': key, 'ticker': symbol, 'reference_date': reference_day,
            'reference_close_at_utc': clocks[prior].isoformat(), 'modeled_bar_ready_at_utc': available_at.isoformat(),
            'signal_not_before_utc': cutoff.isoformat(), 'native_signal_input': state,
            'native_execution_gaps': original[execution, key],
        }
        result.append(row)
        ref_key, close_key = (reference_day, key), (execution, key)
        if not clocks[prior] <= available_at < cutoff < clocks[day]:
            row['blocker'] = 'reference_availability'
            continue
        if ref_key not in marks or close_key not in marks:
            row['blocker'] = 'missing_dated_valuation_only_price'
            continue
        if (bridge.issue(prior, key) != key or bridge.issue(day, key) != key
                or (reference_day, symbol) not in provider.index or (execution, symbol) not in provider.index):
            row['blocker'] = 'unresolved_dated_identity'
            continue
        prior_bar, later_bar = provider.loc[(reference_day, symbol)], provider.loc[(execution, symbol)]
        if (prior_bar.security_id != later_bar.security_id or not prior_bar.ohlc_quality_valid
                or not later_bar.ohlc_quality_valid or pd.Timestamp(prior_bar.daily_bar_available_at_utc) != available_at):
            row['blocker'] = 'unresolved_provider_basis_or_clock'
            continue
        rights = checked_events(events, provider_actions, day, prior, key, symbol)
        if rights is None or (day, key) in halts:
            row['blocker'] = 'corporate_basis_or_known_halt'
            continue
        reference, ref_sources, _ = marks[ref_key]
        close, close_sources, lineage = marks[close_key]
        if close != Decimal(data['valuation_close_usd']) or set(lineage) != set(data['valuation_references']):
            raise ValueError(f'Изменилась цена или происхождение исполнения {execution}/{key}')
        row.update({
            'reference_usd': str(reference), 'reference_sources': ref_sources, 'valuation_only_close_usd': str(close),
            'valuation_sources': close_sources, 'valuation_evidence': lineage,
            'provider_id': later_bar.security_id, 'confirmed_cash_rights': rights,
            'finra_reported_session_shares': data['finra']['total_volume'], 'orders': {},
        })
        for slippage in SLIPPAGE:
            limit, price, net = price_scenario(reference, close, band, fee_rate, slippage)
            row['orders'][str(slippage)] = {
                'sell_limit_usd': str(limit), 'conditional_price_usd': str(price),
                'filled': net is not None, 'net_sale_proceeds_usd': str(net) if net is not None else None,
                'settlement_t_plus_2': settle.isoformat() if net is not None else None,
                'first_open_with_proceeds': release.isoformat() if net is not None else None,
            }
    return dict(reference_states), result


def ledger_witness(row, slippage, band, fee_rate):
    key = row['security_id']
    prior, day = [date.fromisoformat(row[date_key]) for date_key in ('reference_date', 'execution_date')]
    reference, close = [Decimal(row[price_key]) for price_key in ('reference_usd', 'valuation_only_close_usd')]
    expected = row['orders'][str(slippage)]
    mark = engine.quote(reference, prior, ledger.Phase.CLOSE, 'conditional nominal reference')
    book = ledger.Ledger([ledger.Instrument(key, key)], cash=0, positions={key: SHARES}, marks={key: mark},
                         as_of=ledger.Moment(prior, ledger.Phase.CLOSE), data_mode=ledger.DataMode.SYNTHETIC)
    unrelated_signal = pd.DataFrame([{'security_id': 'unrelated', 'close_nominal_candidate_usd': 1}])
    batch = engine.order_batch(book.state, unrelated_signal, book.valuation().total, Decimal(0), 'control',
                               {'controls': {'control': 1}, 'risky_weight': '0.30', 'limit_band': str(band)},
                               fee_rate, round_limits=True)
    if batch != [(key, -SHARES, Decimal(expected['sell_limit_usd']))]:
        raise ValueError('Штатный расчет лимита отдельной книги разошелся')
    before_trade = book.state
    previous_mark = before_trade.marks[key]
    if previous_mark != mark or previous_mark.observed_at.day != prior or book.valuation().total != SHARES * reference:
        raise ValueError('До условного исполнения использована цена текущего закрытия')
    if expected['filled']:
        price_value = Decimal(expected['conditional_price_usd'])
        sale = engine.quote(price_value, day, ledger.Phase.TRADE, 'modeled execution proxy', fill=True)
        book.apply(ledger.Trade(event_id='sell', when=sale.observed_at, evidence=sale.evidence, instrument_id=key,
                                quantity=-SHARES, price=sale, fee=SHARES * price_value * fee_rate))
        if book.state.last_moment != sale.observed_at or book.state.marks[key] != previous_mark:
            raise ValueError('В фазе TRADE новая отметка стоимости уже попала в книгу')
        pending = Decimal(expected['net_sale_proceeds_usd'])
    else:
        pending = Decimal(0)
    closing = engine.quote(close, day, ledger.Phase.CLOSE, 'valuation_only nominal close')
    book.apply(ledger.SetMark(event_id='close', when=closing.observed_at, evidence=closing.evidence,
                              instrument_id=key, price=closing))
    holding = book.state.positions.get(key, Decimal(0))
    # S04 subtracts modeled pending sale proceeds from ledger cash until release.
    before_availability = book.state.cash - pending
    if (holding != (0 if expected['filled'] else SHARES) or before_availability != 0
            or book.valuation().total != pending + holding * close):
        raise ValueError('Расходятся состояние, NAV или недоступная выручка отдельной книги')
    return {'execution_date': row['execution_date'], 'security_id': key, 'slippage_bps': slippage,
            'filled': expected['filled'], 'shares_after': str(holding), 'book_cash_usd': str(book.state.cash),
            's04_modeled_cash_available_before_release_usd': str(before_availability),
            'mark_before_trade_date': previous_mark.observed_at.day.isoformat(),
            'mark_before_trade_usd': str(previous_mark.value),
            'execution_phase': 'TRADE' if expected['filled'] else None,
            'valuation_mark_phase': closing.observed_at.phase.name,
            'nav_usd': str(book.valuation().total)}


def calculate():
    inputs = []
    for path, digest in PINNED.items():
        row = file_info(path)
        if row['sha256'] != digest:
            raise ValueError(f'Изменился зафиксированный вход {path.name}')
        inputs.append(row)
    rows = load_json(EVIDENCE)['by_key']
    gaps = load_json(EXITS)['remaining_wide_exits']
    unavailable = {(row['date'], row['security_id']): row['gaps'] for row in gaps}
    if len(rows) != 50 or len(unavailable) != 50 or {(row['date'], row['security_id']) for row in rows} != unavailable.keys():
        raise ValueError('Точные множества 50 пар разошлись')
    template = load_json(PLAN)
    band, commission = Decimal(template['limit_band']), Decimal(template['commission_bps_per_side'])
    if (band, commission) != (Decimal('0.05'), Decimal(3)):
        raise ValueError('Изменился лимит или размер комиссии')
    fee_rate = commission / 10_000
    rule = load_json(ready.checks.RULE)
    tape, windows = ready.source_tape(ready.FIRST, ready.LAST, rule)
    features, holders = ready.checks.read_datapoints()
    wide_report, _ = ready.schedule_report(tape, windows, rule, features, holders)
    contexts = clock_support(rows, tape, wide_report)
    panel, event_actions = provider_context(rows, contexts)
    bridge = successor.IdentityBridge.read(successor.identity_receipt.MOVES)
    references, records = evaluate(rows, unavailable, contexts, panel, event_actions, accepted_marks(), tape, bridge,
                                   band, fee_rate)

    valid = [row for row in records if 'orders' in row]
    passed = [row for row in valid if all(order['filled'] for order in row['orders'].values())]
    failed = [row for row in valid if not any(order['filled'] for order in row['orders'].values())]
    transitions = [row for row in valid if row not in passed and row not in failed]
    cases = [(passed[0], 0), (failed[0], 0)]
    cases.append((transitions[0] if transitions else passed[-1], 25))
    witnesses = [ledger_witness(case, bps, band, fee_rate) for case, bps in cases]
    totals = {}
    for bps in SLIPPAGE:
        good = [row['orders'][str(bps)] for row in valid if row['orders'][str(bps)]['filled']]
        totals[str(bps)] = {
            'limit_passed': len(good), 'limit_rejected': len(valid) - len(good),
            'sum_independent_lot_net_proceeds_usd': str(sum(Decimal(row['net_sale_proceeds_usd']) for row in good)),
        }
    sources = [BARS, EVENTS, SESSIONS, ready.RELEASES, successor.identity_receipt.MOVES, Path(__file__)]
    return {'inputs': inputs + [file_info(path) for path in sources], 'original_pair_count': len(records),
            'native_reference_states': references, 'native_current_signal_rows': 0,
            'native_reference_admissible': 0, 'proxy_reference_admissible': len(valid),
            'proxy_blockers': dict(Counter(row['blocker'] for row in records if 'blocker' in row)),
            'scenarios': totals, 'ledger_witnesses': witnesses, 'by_key': records,
            'scope': 'separate_conditional_100_share_sales_no_change_to_trading_keys'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    text = json.dumps(calculate(), ensure_ascii=False, indent=2) + '\n'
    if check:
        if text != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Разошлась квитанция условных продаж 2019\n')
        print('Сигнальная основа и три сценария для 50 возможных продаж совпали')
    else:
        print(text, end='')


if __name__ == '__main__':
    main()
