"""Adjudicate the dated Broadcom 1:1 successor in the first 24 M03 months."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal, ROUND_FLOOR, localcontext
import gzip
import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from integration import corporate_events_i1 as ledger
from tools.data_foundation import s04_close_paths as paths
from tools.data_foundation import s04_close_replay as engine
from tools.s04_final.terminal import TerminalConversion, TerminalLedger
from tools.s09 import m03_long_common as common
from tools.s09 import m03_long_entry_probe as entry
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OLD = 'CUSIP.Y09827109'
NEW = 'CUSIP.11135F101'
SYMBOL = 'AVGO'
V1 = 'US.CIK0001730168.COMMON'
LAST_OLD = date(2018, 4, 4)
FIRST_NEW = date(2018, 4, 5)
DIVIDEND_EX = date(2018, 6, 19)
DIVIDEND_PAY = date(2018, 6, 29)
D = Decimal
MARK = 'nominal_close_candidate_usd'
SEC = 'https://www.sec.gov/Archives/edgar/data/1730168/000119312518107559/d562806d8k12b.htm'
EXCHANGE = 'https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2018-59'
ISSUER_DIVIDEND = 'https://investors.broadcom.com/news-releases/news-release-details/broadcom-inc-announces-second-quarter-fiscal-year-2018-0'
DIVIDENDS = ROOT / 'data/release_v1/prices/raw/nasdaq_div_AVGO.json'
OUT = common.OUT / 'avgo_identity.json'


def legal_sid(day, key):
    return NEW if key == OLD and day >= FIRST_NEW else key


def rekey_scenarios(windows):
    """Keep the original return matrix and its column order; translate the legal label by date."""
    result = {}
    for day, (names, history) in windows.items():
        changed = tuple(legal_sid(day, key) for key in names)
        assert len(set(changed)) == len(names)
        result[day] = changed, history
    return result


def cash_release(event):
    rows = load_json(DIVIDENDS)['data']['dividends']['rows']
    witness, = [row for row in rows if row['exOrEffDate'] == '06/19/2018']
    assert (witness['currency'], witness['amount'], witness['recordDate'], witness['paymentDate']) == (
        'USD', '$1.75', '06/20/2018', '06/29/2018',
    )
    records = pd.read_csv(paths.EVENTS, dtype=str, keep_default_na=False)
    raw, = records.loc[records.source_symbol.eq(SYMBOL) & records.security_id.eq(V1)
                       & records.event_date.eq(str(DIVIDEND_EX))].itertuples(index=False)
    assert file_info(DIVIDENDS)['sha256'] == raw.cash_source_sha256
    assert (raw.cash_match, raw.provider_amount, raw.nominal_amount, raw.cash_amount_independent) == ('False', '0.35', '3.5', '1.75')
    assert event.security_id == NEW and event.cash_failure and not event.basis_failure and event.split_ratio == 1
    return event._replace(cash_failure=False, cash_usd=1.75, payable_on=pd.Timestamp(DIVIDEND_PAY),
                          event_status='successor_dividend_confirmed_issuer_and_nasdaq', event_evidence=ISSUER_DIVIDEND,
                          cash_source_grade='issuer_and_nasdaq_exchange_cash')


def rekey_tape(inputs):
    marks, events, signals, clocks, releases, references, halts, trade_keys, instruments, sources = inputs
    end = max(clocks)
    assert all(any(item.instrument_id == key for item in instruments) for key in (OLD, NEW))
    assert FIRST_NEW in clocks and LAST_OLD in clocks and DIVIDEND_EX in clocks
    rekeys = []
    new_signals = {}
    for day, signal in signals.items():
        affected = signal.security_id.eq(OLD)
        if day < FIRST_NEW or not affected.any():
            assert not affected.any() or signal.next_scheduled_session.iloc[0].date() < FIRST_NEW
            new_signals[day] = signal
            continue
        assert affected.sum() == 1 and not signal.security_id.eq(NEW).any()
        changed = signal.copy()
        changed.loc[affected, 'security_id'] = NEW
        new_signals[day] = changed
        rekeys.append({'signal': str(day), 'next_session': str(signal.next_scheduled_session.iloc[0].date()),
                       'asof_nominal_close_usd': float(signal.loc[affected, 'close_nominal_candidate_usd'].iat[0])})
    assert len(rekeys) == 12
    original_dates = {(day, OLD) for day in clocks if day >= FIRST_NEW and (day, OLD) in trade_keys}
    volume_columns = ['nyse_total_volume', 'finra_nasdaq_trf_total_volume', 'finra_nyse_trf_total_volume', 'finra_cnms_total_volume']
    volume = pd.read_csv(engine.VOLUME)
    volume = volume.loc[volume.security_id.eq(OLD) & volume.day.between(str(FIRST_NEW), str(end))].copy()
    assert set(volume.day) == {str(day) for day, _ in original_dates} == {row['next_session'] for row in rekeys}
    assert volume.source_symbol.eq(SYMBOL).all() and volume[volume_columns].gt(0).any(axis=1).all()
    volume_by_day = volume.set_index('day', verify_integrity=True)
    for row in rekeys:
        row['exchange_or_finra_volume'] = {key: int(volume_by_day.at[row['next_session'], key])
                                          for key in volume_columns if pd.notna(volume_by_day.at[row['next_session'], key])}

    old_marks = marks.xs(OLD, level='security_id').loc[pd.Timestamp(FIRST_NEW):pd.Timestamp(end)]
    new_points = {(stamp, NEW) for stamp in old_marks.index}
    assert not new_points.intersection(marks.index)
    assert old_marks[MARK].notna().all()
    panel = pd.read_parquet(paths.BARS, columns=['date', 'close_provider', 'source_split_normalization_factor'],
                            filters=[('source_symbol', '==', SYMBOL), ('security_id', '==', V1),
                                     ('date', '>=', str(LAST_OLD)), ('date', '<=', str(end))]).set_index('date', verify_integrity=True)
    assert panel.source_split_normalization_factor.eq(10).all()
    nominal = (panel.close_provider * panel.source_split_normalization_factor).round(2)
    assert list(nominal.loc[old_marks.index.strftime('%Y-%m-%d')]) == old_marks[MARK].tolist()
    assert marks.at[(pd.Timestamp(LAST_OLD), OLD), MARK] == nominal.at[str(LAST_OLD)] == 236.99
    assert nominal.at[str(FIRST_NEW)] == 236.31 and nominal.at[str(DIVIDEND_EX)] == 260.95

    new_index = pd.MultiIndex.from_tuples([(stamp, legal_sid(stamp.date(), key) if stamp.date() <= end else key)
                                           for stamp, key in marks.index], names=marks.index.names)
    assert new_index.is_unique
    moved_marks = marks.set_axis(new_index).sort_index()
    new_events = dict(events)
    moved_cash = []
    for day, table in events.items():
        if not FIRST_NEW <= day <= end or OLD not in table:
            continue
        assert NEW not in table
        old_event = table[OLD]
        assert old_event.source_symbol == SYMBOL and old_event.v1_security_id == V1 and old_event.event_type == 'dividends'
        changed = old_event._replace(security_id=NEW)
        if day == DIVIDEND_EX:
            changed = cash_release(changed)
            moved_marks.at[(pd.Timestamp(day), NEW), 'cash_failure'] = False
        new_events[day] = {**{key: value for key, value in table.items() if key != OLD}, NEW: changed}
        moved_cash.append({'date': str(day), 'entitled_cusip': NEW, 'amount_usd': changed.cash_usd,
                           'payment': str(changed.payable_on.date())})
    assert len(moved_cash) == 4
    def keyed_pair(pair):
        day, key = pair
        return day, legal_sid(day, key) if day <= end else key
    traded = {keyed_pair(pair) for pair in trade_keys}
    notices = {keyed_pair(pair) for pair in halts}
    cta = {keyed_pair(pair): price for pair, price in references.items()}
    assert len(traded) == len(trade_keys) and len(notices) == len(halts) and len(cta) == len(references)
    assert traded - trade_keys == {(day, NEW) for day, _ in original_dates}
    return (moved_marks, new_events, new_signals, clocks, releases, cta, notices, traded, instruments, sources), {
        'old_cusip': OLD, 'new_cusip': NEW, 'last_old_market_close': str(LAST_OLD), 'first_successor_market_session': str(FIRST_NEW),
        'issuer_and_exchange': [SEC, EXCHANGE], 'one_for_one_without_cash': True,
        'old_final_close_usd': 236.99, 'new_first_close_usd': 236.31, 'rekeyed_valuation_rows': len(old_marks),
        'rekeyed_nominations_and_volume_gates': rekeys, 'net_new_volume_observations': 0,
        'rekeyed_successor_cash_events': sorted(moved_cash, key=lambda row: row['date']),
        'june_archive_vendor_dividend_used': False,
        'inputs': [file_info(path) for path in (paths.BARS, paths.EVENTS, paths.MARKS, engine.VOLUME, DIVIDENDS)],
    }


def apply_conversion(book, day, quantity, *, sequence=0):
    """Use the existing terminal action and release separately; no order or cash movement."""
    assert day == FIRST_NEW and quantity == book.state.positions.get(OLD, 0)
    if not quantity:
        return
    moment = ledger.Moment(day, ledger.Phase.BEFORE_OPEN, sequence)
    evidence = ledger.Evidence(ledger.EvidenceStatus.VERIFIED, SEC, moment)
    conversion = book.apply(TerminalConversion(event_id='AVGO:2018:1-for-1', when=moment, evidence=evidence,
                                               old_id=OLD, effective_date=day, successor_id=NEW, successor_ratio=D(1)))
    release = book.apply(ledger.ReleaseShares(event_id='AVGO:2018:deliver', when=ledger.Moment(day, ledger.Phase.BEFORE_OPEN, sequence + 1),
                                              evidence=evidence, instrument_id=NEW, quantity=quantity))
    assert conversion.cash_delta == release.cash_delta == 0


def conversion_check():
    book = TerminalLedger([ledger.Instrument(OLD, SYMBOL), ledger.Instrument(NEW, SYMBOL)],
                          cash='1000', positions={OLD: '3', NEW: '2'}, data_mode=ledger.DataMode.SYNTHETIC)
    apply_conversion(book, FIRST_NEW, D(3))
    assert book.canceled(OLD) and book.state.positions == {NEW: D(5)} and book.state.sellable == {NEW: D(5)}
    assert book.state.cash == 1000 and not book.state.receivables
    ex = ledger.Moment(DIVIDEND_EX, ledger.Phase.BEFORE_OPEN)
    evidence = ledger.Evidence(ledger.EvidenceStatus.VERIFIED, ISSUER_DIVIDEND, ex)
    book.apply(ledger.DividendEntitlement(event_id='AVGO:2018:dividend', when=ex, evidence=evidence, instrument_id=NEW,
                                         amount_per_nominal_share=D('1.75'), ex_date=DIVIDEND_EX,
                                         pay_date=DIVIDEND_PAY, claim_id='AVGO:cash'))
    assert book.state.cash == 1000 and book.state.receivables['AVGO:cash'].amount == D('8.75')
    pay = ledger.Moment(DIVIDEND_PAY, ledger.Phase.PAYMENT)
    book.apply(ledger.PayClaim(event_id='AVGO:2018:pay', when=pay, evidence=evidence, claim_id='AVGO:cash'))
    assert book.state.cash == D('1008.75') and not book.state.receivables
    return {'synthetic_old_units': 3, 'synthetic_existing_new_units': 2, 'units_delivered_and_held': 5,
            'corporate_action_cash_usd': 0, 'dividend_entitlement_usd': '8.75', 'prior_cash_preserved_until_payment': True}


def scoped_native_probe(inputs, corrected, settings):
    """Exercise actual AVGO quotes and volume with one stipulated old-issue order."""
    start = date(2018, 3, 29)
    fill_day = date(2018, 4, 2)
    order_size = D(100)
    plan = {**settings, 'first_session': str(start), 'last_session': str(DIVIDEND_PAY), 'last_signal': str(start),
            'commission_bps_per_side': load_json(common.PROTOCOL)['fee_bps_per_side']}
    fee_rate = D(plan['commission_bps_per_side']) / 10_000

    def narrow(tape):
        marks, events, signals, clocks, releases, references, halts, trades, instruments, files = tape
        mask = marks.index.get_level_values('security_id').isin({OLD, NEW})
        cov = {day: stamp for day, stamp in clocks.items() if start <= day <= DIVIDEND_PAY}
        actions = {day: {key: event for key, event in events.get(day, {}).items() if key in {OLD, NEW}} for day in cov}
        return marks.loc[mask], actions, {start: signals[start].loc[signals[start].security_id.eq(OLD)]}, cov, releases, references, halts, trades, instruments, files

    def order(_state, signal, _nav, _cash, _policy, plan, _fee, *, round_limits):
        row, = signal.itertuples(index=False)
        assert round_limits and row.security_id == OLD
        limit = (D(str(row.close_nominal_candidate_usd)) * (1 + D(plan['limit_band']))).quantize(D('.01'), rounding=ROUND_FLOOR)
        return [(OLD, order_size, limit)]

    base_post = engine.post_events
    migration = []

    def post(book, day, events, payments, holdings, claims):
        blocked = base_post(book, day, events, payments, holdings, claims)
        if blocked or day != FIRST_NEW or not holdings[OLD]:
            return blocked
        quantity = holdings.pop(OLD)
        after = book.state.last_moment
        seq = (after.sequence + 1) if after is not None and after.day == day else 0
        apply_conversion(book, day, quantity, sequence=seq)
        holdings[NEW] += quantity
        migration.append({'date': str(day), 'old_units_removed': int(quantity), 'new_units_delivered': int(quantity)})
        return None

    corrected_tape = narrow(corrected)
    with localcontext() as money, patch.object(engine, 'order_batch', order):
        money.prec = 40
        baseline = engine.replay(plan, narrow(inputs), start=start, policy='avgo_identity_probe', bps=plan['commission_bps_per_side'])
        with patch.object(engine, 'post_events', post), patch.object(ledger, 'Ledger', TerminalLedger):
            trace = engine.replay(plan, corrected_tape, start=start, policy='avgo_identity_probe', bps=plan['commission_bps_per_side'])
            shocked = engine.replay(plan, corrected_tape, start=start, policy='avgo_identity_probe', bps=plan['commission_bps_per_side'],
                                    mutation=(fill_day, OLD))
    fill, = trace[2]
    assert fill[:3] == (fill_day, OLD, order_size) and fill[-1] == order_size * fill[3] * fee_rate
    assert baseline[2] == trace[2] and baseline[1] == trace[1] == shocked[1] and not shocked[2]
    assert baseline[0]['unknown']['day'] == str(DIVIDEND_EX) and baseline[0]['unknown']['held_units'] == str(order_size)
    assert trace[0]['unknown'] is None and trace[0]['last_completed_session'] == str(DIVIDEND_PAY)
    assert baseline[3] == [row for row in trace[3] if row[0] < DIVIDEND_EX]
    assert [row for row in trace[3] if row[0] < fill_day] == [row for row in shocked[3] if row[0] < fill_day]
    assert migration == [{'date': str(FIRST_NEW), 'old_units_removed': 100, 'new_units_delivered': 100}]
    after_buy = D(plan['initial_capital_usd']) - (fill[3] * order_size + fill[-1])
    entitlement = order_size * D('1.75')
    marks = corrected_tape[0]
    trajectory = []
    for day, reported, _, count_claims in trace[3]:
        if day < fill_day:
            assert reported == D(plan['initial_capital_usd'])
            continue
        close = D(str(marks.at[(pd.Timestamp(day), legal_sid(day, OLD)), MARK]))
        expected_cash = after_buy + (entitlement if day >= DIVIDEND_PAY else 0)
        claim = entitlement if DIVIDEND_EX <= day < DIVIDEND_PAY else D(0)
        assert reported == expected_cash + claim + order_size * close
        assert count_claims == bool(claim)
        if day in (LAST_OLD, FIRST_NEW, DIVIDEND_EX, DIVIDEND_PAY):
            trajectory.append({'date': str(day), 'held_legal_id': legal_sid(day, OLD), 'cash_usd': str(expected_cash),
                               'unpaid_dividend_usd': str(claim), 'nav_usd': str(reported)})
    return {'stipulated_order_units': int(order_size), 'actual_fill_price_usd': str(fill[3]), 'native_transfer': migration,
            'baseline_archive_stopped_on': str(DIVIDEND_EX), 'baseline_archive_held_old_units_at_stop': str(order_size),
            'corrected_last_mark': str(DIVIDEND_PAY), 'exact_native_nav_checks': len(trace[3]),
            'future_quote_mutation_preserved_prior_nav_and_order': True, 'dated_states': trajectory}


def published_control_scope():
    output = {}
    for name in ('baseline', 'cash_edition'):
        path = common.OUT / f'{name}.json.gz'
        archive = json.loads(gzip.decompress(path.read_bytes()))
        output[name] = {'last_common_mark': archive['last_common_mark'], 'contains_first_successor_market_session':
                        archive['last_common_mark'] >= str(FIRST_NEW), 'receipt': file_info(path)}
    return output


def run():
    settings, inputs = entry.stage_inputs()
    corrected, evidence = rekey_tape(inputs)
    s09_plan = load_json(common.gate.replay.PROTOCOL)
    rule = load_json(ROOT / s09_plan['s06_protocol'])
    windows = common.scenario_windows(inputs[2], rule, entry.START, entry.END)
    mapped = rekey_scenarios(windows)
    assert len(windows) == 25 and tuple(windows) == tuple(mapped)
    assert all(mapped[day][1] is matrix for day, (_, matrix) in windows.items())
    assert sum(mapped[day][0] != names for day, (names, _) in windows.items()) == 12
    return {**evidence, 'conversion_component_check': conversion_check(), 'published_control_scope': published_control_scope(),
            'fixed_original_scenario_calendars_and_matrices': len(windows),
            'native_current_tape_control': scoped_native_probe(inputs, corrected, settings),
            'common_replay_with_identity_rekey_verified': False}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUT)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    evidence = run()
    if args.check:
        assert load_json(args.output) == evidence
    else:
        save_json(args.output, evidence)
    print('Signals:', len(evidence['rekeyed_nominations_and_volume_gates']), 'marks:', evidence['rekeyed_valuation_rows'],
          'dividends:', len(evidence['rekeyed_successor_cash_events']), 'conversion:', evidence['conversion_component_check'])


if __name__ == '__main__':
    main()
