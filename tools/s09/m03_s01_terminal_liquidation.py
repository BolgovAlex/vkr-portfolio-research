"""Audit corrected S01 terminal orders and a separately labeled close-fill sensitivity."""

import argparse
from collections import defaultdict
import csv
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP, localcontext
from pathlib import Path

import pandas as pd

from tools.s09 import m03_retained_isrg as retained
from tools.s09 import m03_s01_isrg_sale as sale
from tools.s09 import m03_fee_sensitivity as fee
from tools.s09 import m07_development as metrics
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m03_s01_terminal_liquidation'
PROTOCOL = OUT / 'protocol.json'
ARCHIVE = OUT / 'nasdaq_day_rows.json'
RESULT = OUT / 'result.json'
D = Decimal
TOL = D('1e-32')
CENT = D('.01')
FINAL = date(2019, 4, 1)
EXECUTION = date(2019, 4, 2)
THROUGH = date(2019, 4, 5)
CLAIM_TIME = ROOT / 'research/s04_next/trade_dates.csv'
HALT_RECEIPTS = ROOT / 'research/s04_close_acceptance/status/volume_luld_run.json'
HALT_HISTORY = ROOT / 'research/s04_followup/nyse_halts_development.csv'
CTA_INDEX = ROOT / 'research/data_foundation/sources/cta_index_development.csv'
MARK = fee.common.gate.replay.joint.MARK


def historical_tape():
    common, holding = fee.common, fee.holding
    settings, tape = common.entry.stage_inputs()
    prepared, model, _ = holding.prior.prepare(common.baseline_events(tape))
    prepared, _ = holding.met.apply(prepared, holding.prior.add_marks)
    prepared, _ = holding.stable_avgo(prepared)
    prepared, basis = retained.apply(prepared)
    assert basis == load_json(sale.previous.EVIDENCE)
    return settings, prepared, model.economic_tape


def archived_states():
    original, unchanged = sale.previous_run(1)
    archives = [sale.OUT / f'gamma_{g}.json.gz' for g in (3, 10)]
    replays = [metrics.read_archive(path) for path in archives]
    assert [row['gamma'] for row in replays] == [3, 10]
    assert all(row['id'] == load_json(sale.PROTOCOL)['id'] and row['execution_fee_bps'] == 10
               and not row['reserved_outcomes_read'] for row in replays)
    assert all(row['last_common_mark'] == str(FINAL) and row['common_marks'] == 503 for row in replays)
    g3, g10 = (row['rerun']['methods'] for row in replays)
    cases = {'markowitz_gamma_1': original['methods']['markowitz'], 'markowitz_gamma_3': g3['markowitz'],
             'markowitz_gamma_10': g10['markowitz'], 'kelly': g3['kelly']}
    return cases, [*unchanged, *map(file_info, archives)]


def close(marks, day, key):
    row = marks.loc[pd.Timestamp(day), key]
    value = D(str(row[MARK]))
    assert value.is_finite() and value > 0, (day, key, value)
    return value


def reconstruct(case, tape, economic):
    marks, actions, _, clocks, releases, *_ = tape
    end = case['daily_common'][-1]
    fills = defaultdict(list)
    for day, key, quantity, price, commission in case['fills_common']:
        fills[date.fromisoformat(day)].append((key, D(quantity), D(price), D(commission)))
    positions = {}
    settled = D(100_000)
    sales = defaultdict(D)
    dividends = {}
    for day, expected in zip(clocks, case['daily_common'], strict=True):
        assert str(day) == expected['date']
        settled += sales.pop(day, D(0))
        events = actions.get(day, {})
        for key in sorted(positions.keys() & events.keys()):
            event = events[key]
            assert not event.cash_failure and not event.basis_failure and key not in economic.locked_ids
            units = positions[key] * D(str(event.split_ratio))
            if (day, key) in economic.split_fractions:
                units, fraction = divmod(units, D(1))
                if fraction:
                    alias = economic.split_fractions[day, key]
                    positions[alias] = positions.get(alias, D(0)) + fraction
            positions[key] = units
            if event.cash_usd:
                assert event.split_ratio == 1
                dividends[key, day] = event.payable_on.date(), units * D(str(event.cash_usd))
        positions = {key: units for key, units in positions.items() if units}
        for parent, right in economic.on_day(day).items():
            if parent in positions:
                adding = positions[parent] * right.numerator / right.denominator
                positions[right.child] = positions.get(right.child, D(0)) + adding
        for key, quantity, price, commission in fills[day]:
            assert quantity == quantity.to_integral_value() and commission == sale.FEE * abs(quantity) * price
            assert close(marks, day, key) == price
            new_quantity = positions.get(key, D(0)) + quantity
            assert new_quantity >= 0
            if new_quantity:
                positions[key] = new_quantity
            else:
                positions.pop(key)
            if quantity > 0:
                settled -= quantity * price + commission
                assert settled >= 0
            else:
                sales[releases[day]] += -quantity * price - commission
        for key, (pay, amount) in list(dividends.items()):
            if pay <= day:
                del dividends[key]
                settled += amount
        market_value = sum((units * close(marks, day, key) for key, units in positions.items()), D(0))
        unsettled = sum(sales.values(), D(0))
        receivables = sum((claim[1] for claim in dividends.values()), D(0))
        values = {'nav_usd': settled + unsettled + receivables + market_value, 'settled_cash_usd': settled,
                  'unsettled_sales_usd': unsettled, 'dividend_receivables_usd': receivables,
                  'marked_positions_usd': market_value}
        assert len(positions) == expected['position_count'] and len(dividends) == expected['receivable_count']
        assert all(abs(value - D(expected[key])) <= TOL for key, value in values.items()), (day, values)
    last_signal = max(case['decisions'])
    audited = {key: D(qty) for key, qty in case['decisions'][last_signal]['after_trade']['positions'].items()}
    assert positions == audited and not positions.keys() & economic.locked_ids
    return {'book': end, 'positions': positions, 'settled': settled, 'pending_sales': dict(sales),
            'dividends': dividends, 'reconciled_days': len(clocks)}


def quote_witnesses(plan, marks, positions):
    roster = pd.read_parquet(retained.early.series.MARKS, filters=[('signal_date', '==', pd.Timestamp('2019-03-29'))],
                             columns=['security_id', 'source_symbol', 'nominal_mark_admitted'])
    roster = roster.loc[roster.security_id.isin(positions)].set_index('source_symbol', verify_integrity=True)
    assert len(roster) == len(positions) and roster.nominal_mark_admitted.all()
    data = load_json(ARCHIVE)
    assert {row['symbol'] for row in data} == set(roster.index)
    result = {}
    for item in data:
        ticker = item['symbol']
        key = roster.loc[ticker, 'security_id']
        assert item['url'] == ('https://github.com/dieperdev/nasdaq-stock-data/blob/'
                               f"{plan['archive_revision']}/data/{ticker}.csv")
        assert len(item['sha']) == 40 and int(item['sha'], 16)
        scale = D(plan['quote_scale'].get(ticker, 1))
        dates = set()
        market = {}
        for day, close_text, volume, open_text, high, low in csv.reader(item['line']):
            stamp = datetime.strptime(day, '%m/%d/%Y').date()
            dates.add(stamp)
            open_, high_, low_, last = [D(value.removeprefix('$')) * scale for value in (open_text, high, low, close_text)]
            nominal = last.quantize(CENT, ROUND_HALF_UP)
            volume = int(volume.replace(',', ''))
            assert 0 < low_ <= min(open_, last) <= max(open_, last) <= high_ and volume > 0
            assert nominal == close(marks, stamp, key), (ticker, stamp, nominal, close(marks, stamp, key))
            market[str(stamp)] = {'nominal_close_usd': str(nominal), 'nominal_low_usd': str(low_),
                                  'conditional_archive_volume': volume}
        assert dates == {FINAL, EXECUTION, THROUGH}
        result[key] = {'ticker': ticker, 'price_scale': int(scale), 'source_commit': plan['archive_revision'],
                       'source_blob': item['sha'], 'url': item['url'], 'rows': market}
    return result


def sale_orders(settings, state, tape, vendor):
    marks, actions, _, _, _, cta, halts, trade, _, _ = tape
    bids = {key: close(marks, FINAL, key) for key in state['positions']}
    assert sum((qty * bids[key] for key, qty in state['positions'].items()), D(0)) == D(state['book']['marked_positions_usd'])
    book = state['book']
    orders = fee.common.gate.replay.nominal_orders({}, bids, state['positions'], D(book['nav_usd']),
                                                    state['settled'], sale.FEE, D(settings['limit_band']))
    assert {key: -quantity for key, quantity, _ in orders} == state['positions']
    facts = []
    for key, qty, limit in orders:
        quote = marks.loc[pd.Timestamp(EXECUTION), key]
        assert quote.quote_status == 'conditional_nominal_vendor_close' and not quote.cash_failure and not quote.basis_failure
        price = close(marks, EXECUTION, key)
        archived = vendor[key]['rows'][str(EXECUTION)]
        assert key not in actions.get(EXECUTION, {})
        assert (EXECUTION, key) not in halts and (EXECUTION, key) not in cta and (EXECUTION, key) not in trade
        assert D(archived['nominal_close_usd']) == price >= limit
        assert D(archived['nominal_low_usd']) >= limit
        assert archived['conditional_archive_volume'] > abs(qty)
        facts.append({'security_id': key, 'ticker': vendor[key]['ticker'], 'sell_quantity': str(-qty),
                      'submission_close_usd': str(bids[key]), 'limit_usd': str(limit),
                      'next_close_usd': str(price), 'next_session_low_usd': archived['nominal_low_usd'],
                      'native_positive_trade_volume': False, 'native_cta_close_reference': False,
                      'known_execution_halt_in_released_tape': False,
                      'conditional_archive_volume': archived['conditional_archive_volume'],
                      'at_close_gross_usd': str(-qty * price), 'at_close_fee_usd': str(-qty * price * sale.FEE)})
    return facts


def carry(state, tape, late_days, orders, *, execute):
    marks, actions, _, _, releases, *_ = tape
    positions = dict(state['positions'])
    settled = state['settled']
    pending = dict(state['pending_sales'])
    dividends = dict(state['dividends'])
    path = []
    for day in late_days:
        released = pending.pop(day, D(0))
        settled += released
        assert not positions.keys() & actions.get(day, {}).keys()
        gross = commission = D(0)
        if execute and day == EXECUTION and orders:
            for row in orders:
                key = row['security_id']
                units = D(row['sell_quantity'])
                assert positions.pop(key) == units
                gross += D(row['at_close_gross_usd'])
                commission += D(row['at_close_fee_usd'])
            assert commission == sale.FEE * gross
            pending[releases[day]] = pending.get(releases[day], D(0)) + gross - commission
        dividend_cash = D(0)
        for key, (pay, amount) in list(dividends.items()):
            if pay <= day:
                dividend_cash += amount
                del dividends[key]
        settled += dividend_cash
        unsettled = sum(pending.values(), D(0))
        receivables = sum((claim[1] for claim in dividends.values()), D(0))
        valuation = sum((units * close(marks, day, key) for key, units in positions.items()), D(0))
        amounts = {'settled_cash_usd': settled, 'sales_released_at_open_usd': released,
                   'unsettled_sales_usd': unsettled, 'dividend_cash_usd': dividend_cash,
                   'dividend_receivables_usd': receivables, 'marked_positions_usd': valuation,
                   'nav_usd': settled + unsettled + receivables + valuation,
                   'terminal_orders_gross_usd': gross, 'terminal_orders_commission_usd': commission}
        path.append({'date': str(day), 'position_count': len(positions),
                     **{key: str(value) for key, value in amounts.items()}})
    assert not pending
    return path


def run():
    plan = load_json(PROTOCOL)
    assert (plan['submission_reference_close'], plan['next_execution_close'], plan['cash_release_evaluation_through']) == (
        str(FINAL), str(EXECUTION), str(THROUGH))
    settings, tape, economic = historical_tape()
    marks, _, _, _, releases, *_ = tape
    cases, case_inputs = archived_states()
    calendar_file = fee.common.gate.replay.ENGINE.SESSIONS
    calendar = pd.read_csv(calendar_file, dtype=str).set_index('session_date', verify_integrity=True)
    after = calendar.loc[str(EXECUTION):str(THROUGH)]
    late_days = [date.fromisoformat(day) for day in after.index]
    assert late_days == [date(2019, 4, day) for day in range(2, 6)]
    timestamp = pd.Timestamp(calendar.at[str(FINAL), 'daily_bar_available_at_utc'])
    assert timestamp < pd.Timestamp(after.iloc[0].open_at_utc)
    schedules = pd.read_csv(CLAIM_TIME, dtype=str).set_index('trade_date', verify_integrity=True)
    assert str(releases[FINAL]) == schedules.at[str(FINAL), 'candidate_first_open_with_proceeds'] == '2019-04-04'
    assert str(releases[EXECUTION]) == schedules.at[str(EXECUTION), 'candidate_first_open_with_proceeds'] == str(THROUGH)
    receipts = load_json(HALT_RECEIPTS)['source_receipts']
    assert not any(row['name'].endswith('_20190402') or '_20190402_' in row['name'] for row in receipts)
    assert not pd.read_csv(HALT_HISTORY)['Halt Date'].eq(str(EXECUTION)).any()
    original_cta = pd.read_csv(CTA_INDEX).set_index('session', verify_integrity=True)
    assert not original_cta.at[str(EXECUTION), 's04_next_scheduled_session']
    with localcontext() as ctx:
        ctx.prec = 50
        states = {name: reconstruct(case, tape, economic) for name, case in cases.items()}
        names = set().union(*(state['positions'] for state in states.values()))
        assert len(names) == 15
        vendors = quote_witnesses(plan, marks, names)
        result = {}
        for name, state in states.items():
            orders = sale_orders(settings, state, tape, vendors)
            native = carry(state, tape, late_days, orders, execute=False)
            vendor_case = carry(state, tape, late_days, orders, execute=True)
            if orders:
                gross, commission = (D(vendor_case[0][key]) for key in ('terminal_orders_gross_usd', 'terminal_orders_commission_usd'))
                proceeds = gross - commission
                assert D(native[0]['nav_usd']) - D(vendor_case[0]['nav_usd']) == commission
                assert D(vendor_case[-1]['settled_cash_usd']) - D(native[-1]['settled_cash_usd']) == proceeds
                assert D(vendor_case[-1]['sales_released_at_open_usd']) == proceeds
                assert D(vendor_case[-1]['marked_positions_usd']) == 0 and vendor_case[-1]['position_count'] == 0
            else:
                assert native == vendor_case
            result[name] = {'original_terminal_book': state['book'], 'reconciled_days': state['reconciled_days'],
                            'pending_sales_at_submission': {str(day): str(amount) for day, amount in state['pending_sales'].items()},
                            'dividend_claims_at_submission': [
                              {'security_id': key, 'ex_date': str(ex), 'pay_date': str(pay), 'amount_usd': str(amount)}
                              for (key, ex), (pay, amount) in sorted(state['dividends'].items())],
                            'terminal_orders': orders, 'native_order_refusals_lack_of_volume_evidence': len(orders),
                            'native_s04_carry': native, 'vendor_close_full_fill_sensitivity': vendor_case}
    assert sum(len(row['terminal_orders']) for row in result.values()) == 22
    return {'id': plan['id'], 'no_reserved_outcomes_read': True, 'submission_info_at_utc': timestamp.isoformat(),
            'execution_session': str(EXECUTION), 'cash_availability_through': str(THROUGH),
            'native_dated_status_source_complete': False, 'native_dated_execution_permissions': 0,
            'terminal_reference_issue_count': len(vendors), 'nominal_vendor_close_witnesses': vendors,
            'branches': result, 'code': file_info(Path(__file__)),
            'inputs': [*case_inputs, *map(file_info, (PROTOCOL, ARCHIVE, CLAIM_TIME, HALT_RECEIPTS, HALT_HISTORY,
                                                    CTA_INDEX, calendar_file, *tape[-1]))]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    result = run()
    if parser.parse_args().check:
        assert load_json(RESULT) == result
    else:
        save_json(RESULT, result)
    for name, row in result['branches'].items():
        last = row['vendor_close_full_fill_sensitivity'][-1]
        print(name, len(row['terminal_orders']), last['settled_cash_usd'], last['dividend_receivables_usd'])


if __name__ == '__main__':
    main()
