"""Conservative next-close control on the existing nominal event ledger."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path

import pandas as pd

from integration import corporate_events_i1 as ledger
from tools.data_foundation.s04_close_paths import KEY, MARKS, SESSIONS
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s04/close_acceptance'
S04 = ROOT / 'research/data_foundation/s04'
PRICE_FEATURES = ROOT / 'research/data_foundation/s02/price_features.parquet'
CTA = ROOT / 'research/data_foundation/sources/cta_summary_all_rows.csv.gz'
RELEASES = ROOT / 'research/stages/s04/next/trade_dates.csv'
PROTOCOL = OUT / 'protocol.json'
STATUS = OUT / 'status/known_execution_halts.csv'
VOLUME = OUT / 'status/daily_volume_matches.csv.gz'
CORRECTIONS = OUT / 'dividend_corrections.parquet'
GAPS = OUT / 'terminal/s04_nonterminal_bar_gaps.csv'
D = Decimal


def quote(value, day, phase, source, *, fill=False):
    moment = ledger.Moment(day, phase)
    evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, source, moment)
    return ledger.Price(D(str(value)), ledger.PriceBasis.NOMINAL, evidence,
                        executable=fill, observed_at=moment)


def load_inputs(baseline):
    cutoff = pd.Timestamp(load_json(PROTOCOL)['development_end'])
    paths_file = S04 / 'development_daily_paths.parquet'
    events_file = S04 / 'development_path_events.parquet'
    paths = pd.read_parquet(paths_file)
    assert paths.date.le(cutoff).all() and paths.signal_date.lt(paths.date).all()
    ordered = paths.sort_values(KEY)
    chosen = ordered.drop_duplicates(['date', 'security_id'], keep='last')
    marks = chosen.set_index(['date', 'security_id']).sort_index().copy()
    events = pd.read_parquet(events_file)
    if not baseline:
        gap = pd.read_csv(GAPS, parse_dates=['date']).dropna(subset=['cta_consolidated_close_usd'])
        for row in gap.itertuples(index=False):
            target = (row.date, row.security_id)
            assert row.price_status == 'fresh_daily_close_candidate' and pd.isna(marks.at[target, 'nominal_close_candidate_usd'])
            assert not marks.at[target, 'basis_failure'] and not marks.at[target, 'cash_failure']
            marks.at[target, 'nominal_close_candidate_usd'] = row.cta_consolidated_close_usd
            marks.at[target, 'quote_status'] = 'fresh_cta_daily_mark_for_missing_archive'
        original = events.set_index([*KEY, 'date'], verify_integrity=True)
        new = pd.read_parquet(CORRECTIONS).set_index([*KEY, 'date'], verify_integrity=True)
        assert original.loc[new.index, 'cash_failure'].all() and not new.cash_failure.any()
        original.loc[new.index, new.columns] = new
        events = original.reset_index()
    events = events.merge(chosen[['date', 'security_id', 'signal_date']],
                                                on=[*KEY, 'date'], validate='one_to_one')
    actions = {day.date(): {row.security_id: row for row in group.itertuples(index=False)}
               for day, group in events.groupby('date')}
    signal = pd.read_parquet(MARKS, columns=[*KEY, 'source_symbol', 'signal_at_utc', 'next_scheduled_session',
                            'close_nominal_candidate_usd', 'nominal_mark_admitted'])
    signal = signal.loc[signal.nominal_mark_admitted & signal.signal_date.le(cutoff)]
    features = pd.read_parquet(PRICE_FEATURES, columns=[*KEY, 'volatility_63_annualized'])
    signal = signal.merge(features, on=KEY, validate='one_to_one')
    decisions = {day.date(): group for day, group in signal.groupby('signal_date')}
    dates = pd.read_csv(SESSIONS, usecols=['session_date', 'close_at_utc'])
    closes = dict(zip(pd.to_datetime(dates.session_date).dt.date, pd.to_datetime(dates.close_at_utc, utc=True)))
    sales = pd.read_csv(RELEASES, usecols=['trade_date', 'candidate_first_open_with_proceeds'])
    releases = dict(zip(pd.to_datetime(sales.trade_date).dt.date,
                        pd.to_datetime(sales.candidate_first_open_with_proceeds).dt.date))
    cta = pd.read_csv(CTA, usecols=['security_id', 'next_scheduled_session', 'cta_consolidated_close_usd'])
    assert pd.to_datetime(cta.next_scheduled_session).le(cutoff).all()
    cta = cta.dropna(subset=['cta_consolidated_close_usd'])
    tape = {(date.fromisoformat(row.next_scheduled_session), row.security_id): row.cta_consolidated_close_usd
            for row in cta.itertuples(index=False)}
    halt_keys = set()
    day_trade_keys = None
    inputs = (PROTOCOL, paths_file, events_file, MARKS, PRICE_FEATURES, CTA, SESSIONS, RELEASES)
    if not baseline:
        halts = pd.read_csv(STATUS)
        halt_keys = {(date.fromisoformat(row.date), row.security_id)
                     for row in halts.itertuples(index=False) if row.blocks_close}
        trade_day = pd.read_csv(VOLUME)
        volume = trade_day.filter(regex='_total_volume$')
        assert trade_day.day.max() <= cutoff.date().isoformat()
        assert volume.gt(0).any(axis=1).all() and not trade_day.duplicated(['day', 'security_id']).any()
        day_trade_keys = {(date.fromisoformat(row.day), row.security_id) for row in trade_day.itertuples(index=False)}
        inputs += (STATUS, VOLUME, GAPS, CORRECTIONS)
    instruments = [ledger.Instrument(key, key) for key in sorted(signal.security_id.unique())]
    return marks, actions, decisions, closes, releases, tape, halt_keys, day_trade_keys, instruments, inputs


def order_batch(snapshot, signal, account_value, available, policy, plan, fee_rate, *, round_limits):
    number = plan['controls'][policy]
    ordering = ['volatility_63_annualized', 'security_id'] if policy.endswith('low_volatility') else ['security_id']
    selected = set(signal.sort_values(ordering).head(number).security_id)
    signal_quotes = signal.set_index('security_id').close_nominal_candidate_usd.to_dict()
    held = {key: units for key, units in snapshot.positions.items() if units}
    budget = account_value * D(plan['risky_weight']) / number
    band = D(plan['limit_band'])
    sales = []
    purchases = []
    for key in sorted(selected | held.keys()):
        if key not in signal_quotes:
            reference = held.get(key, D(0)) and snapshot.marks.get(key)
            reference = reference.value if reference else None
            if reference is None:
                continue
        else:
            reference = D(str(signal_quotes[key]))
        target = int(budget / reference) if key in selected else 0
        delta = target - held.get(key, D(0))
        if delta < 0:
            limit = reference * (1 - band)
            sales.append((key, delta, limit.quantize(D('0.01'), rounding=ROUND_CEILING) if round_limits else limit))
        elif delta > 0:
            limit = reference * (1 + band)
            purchases.append((key, delta, limit.quantize(D('0.01'), rounding=ROUND_FLOOR) if round_limits else limit))
    maximum_cash = sum(qty * limit * (1 + fee_rate) for _, qty, limit in purchases)
    scale = min(D(1), available / maximum_cash) if maximum_cash else D(1)
    buys = [(key, D(int(qty * scale)), limit) for key, qty, limit in purchases]
    return [*sales, *(order for order in buys if order[1])]


def post_events(book, day, events, payments, share_audit, claim_audit):
    keys = {key for key, units in book.state.positions.items() if units}
    held_events = [events[key] for key in sorted(keys & events.keys())]
    unresolved = [item for item in held_events if item.basis_failure or item.cash_failure]
    if unresolved:
        return {'day': day.isoformat(), 'key': unresolved[0].security_id,
                'reason': unresolved[0].event_status,
                'pending_unknown_events': {item.security_id: item.event_status for item in unresolved}}
    for index, item in enumerate(held_events):
        key = item.security_id
        stamp = ledger.Moment(day, ledger.Phase.BEFORE_OPEN, index)
        evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, item.event_evidence, stamp)
        event_id = f'{key}:{day}'
        if item.split_ratio != 1:
            share_audit[key] *= D(str(item.split_ratio))
            book.apply(ledger.Split(event_id=event_id, when=stamp, evidence=evidence,
                                    instrument_id=key, ratio=D(str(item.split_ratio))))
        elif item.cash_usd:
            payable = item.payable_on.date()
            book.apply(ledger.DividendEntitlement(event_id=event_id, when=stamp, evidence=evidence,
                       instrument_id=key, claim_id=event_id, ex_date=day, pay_date=payable,
                       amount_per_nominal_share=D(str(item.cash_usd))))
            payments[event_id] = payable
            claim_audit[event_id] = share_audit[key] * D(str(item.cash_usd))
    return None


def replay(plan, inputs, *, start, policy, bps, use_cta=False, mutation=None):
    marks, actions, decisions, clocks, releases, tape, halts, day_trade_keys, universe, _ = inputs
    end = date.fromisoformat(plan['last_session'])
    last_signal = date.fromisoformat(plan['last_signal'])
    fee_rate = D(bps) / 10000
    book = ledger.Ledger(universe, cash=plan['initial_capital_usd'], data_mode=ledger.DataMode.SYNTHETIC)
    pending_sales = defaultdict(D)
    share_audit = defaultdict(D)
    claim_audit = {}
    cash_audit = D(plan['initial_capital_usd'])
    payments = {}
    orders = []
    scheduled_day = None
    decisions_log, daily_log, fills = [], [], []
    refused = Counter()
    blocked = None
    nav_checks = 0
    cta_used = 0
    def cash_available():
        return book.state.cash - sum(pending_sales.values())

    for day in (day for day in clocks if start <= day <= end):
        if orders:
            assert day == scheduled_day
        pending_sales.pop(day, None)
        posted_events = actions.get(day, {})
        blocked = post_events(book, day, posted_events, payments, share_audit, claim_audit)
        if blocked:
            blocked['held_units'] = str(book.state.positions[blocked['key']])
            break
        held = {key for key, units in book.state.positions.items() if units}
        daily = marks.loc[pd.Timestamp(day)] if pd.Timestamp(day) in marks.index.levels[0] else None
        prices = {} if daily is None else daily.nominal_close_candidate_usd.dropna().to_dict()
        sources = {}
        if use_cta:
            for key in prices.keys() & (held | {x[0] for x in orders}):
                if (day, key) in tape:
                    prices[key] = tape[day, key]
                    sources[key] = 'CTA end-of-day close sensitivity'
        if mutation and day == mutation[0] and mutation[1] in prices:
            prices[mutation[1]] *= 1.2
        missing = held - prices.keys()
        if missing:
            key = min(missing)
            reason = 'missing_fresh_close'
            if daily is not None and key in daily.index:
                reason = daily.at[key, 'quote_status']
            blocked = {'day': day.isoformat(), 'key': key, 'reason': reason,
                       'affected_positions': sorted(missing), 'held_units': str(book.state.positions[key])}
            break
        is_signal = day in decisions and day <= last_signal
        marks_needed = held | (prices.keys() & {key for key, _, _ in orders})
        book_marked_today = bool(orders or is_signal)
        if book_marked_today:
            # OPEN is the ledger's pre-trade slot. Both quote maps here use closing data.
            phase = ledger.Phase.OPEN if orders else ledger.Phase.CLOSE
            for index, key in enumerate(sorted(marks_needed)):
                price = quote(prices[key], day, phase, sources.get(key, 'conditional nominal archive close'))
                book.apply(ledger.SetMark(event_id=f'close-mark:{day}:{key}', when=ledger.Moment(day, phase, index),
                           evidence=price.evidence, instrument_id=key, price=price))
        for sequence, (key, amount, limit) in enumerate(orders, start=len(marks_needed)):
            item = posted_events.get(key)
            if (day, key) in halts:
                refused['source_halt_at_close'] += 1
                continue
            if day_trade_keys is not None and (day, key) not in day_trade_keys:
                refused['no_independent_positive_volume_on_session'] += 1
                continue
            if key not in prices or (item is not None and (item.basis_failure or item.cash_failure
                                                           or item.split_ratio != 1)):
                refused['unknown_price_or_event'] += 1
                continue
            raw = quote(prices[key], day, ledger.Phase.TRADE, sources.get(key, 'conditional nominal archive close'),
                        fill=True)
            if (amount > 0 and raw.value > limit) or (amount < 0 and raw.value < limit):
                refused['outside_presubmitted_limit'] += 1
                continue
            fee = abs(amount) * raw.value * fee_rate
            if amount > 0 and amount * raw.value + fee > cash_available():
                refused['insufficient_settled_cash'] += 1
                continue
            book.apply(ledger.Trade(event_id=f'close-trade:{key}:{day}',
                        when=ledger.Moment(day, ledger.Phase.TRADE, sequence),
                        evidence=raw.evidence, instrument_id=key, quantity=amount, price=raw, fee=fee))
            share_audit[key] += amount
            cash_audit -= amount * raw.value + fee
            if amount < 0:
                pending_sales[releases[day]] += -amount * raw.value - fee
            cta_used += int(key in sources)
            fills.append((day, key, amount, raw.value, fee))
        orders = []
        for index, claim_id in enumerate(sorted(claim for claim, due in payments.items() if due <= day)):
            moment = ledger.Moment(day, ledger.Phase.PAYMENT, index)
            evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'modeled payable-date cash', moment)
            book.apply(ledger.PayClaim(event_id=f'pay:{claim_id}', when=moment, evidence=evidence, claim_id=claim_id))
            cash_audit += claim_audit.pop(claim_id)
            del payments[claim_id]
        state = book.state
        positions = {key: units for key, units in state.positions.items() if units}
        assert positions == {key: units for key, units in share_audit.items() if units}
        assert state.cash == cash_audit
        assert {key: claim.amount for key, claim in state.receivables.items()} == claim_audit
        expected = (cash_available() + sum(pending_sales.values())
                    + sum(claim.amount for claim in state.receivables.values())
                    + sum(units * D(str(prices[key])) for key, units in positions.items()))
        if book_marked_today:
            assert abs(book.valuation().total - expected) < D('1e-22')
            nav_checks += 1
        assert cash_available() >= 0
        daily_log.append((day, expected, len(positions), len(state.receivables)))
        if not is_signal:
            continue
        signal = decisions[day]
        scheduled = signal.next_scheduled_session.unique()
        assert len(scheduled) == 1 and signal.signal_at_utc.max() < clocks[pd.Timestamp(scheduled[0]).date()]
        scheduled_day = pd.Timestamp(scheduled[0]).date()
        orders = order_batch(state, signal, expected, cash_available(), policy, plan, fee_rate,
                             round_limits=day_trade_keys is not None)
        assert sum(qty * limit * (1 + fee_rate) for _, qty, limit in orders if qty > 0) <= cash_available()
        decisions_log.append((day, len(signal), tuple(orders)))
    if blocked:
        state = book.state
        blocked['state_at_stop'] = {'cash_including_unsettled_usd': str(state.cash),
            'unsettled_sales_usd': {day.isoformat(): str(value) for day, value in pending_sales.items()},
            'other_known_claims_usd': {key: str(value) for key, value in claim_audit.items()},
            'positions': {key: str(qty) for key, qty in state.positions.items() if qty}, 'nav': None}
    result = {'start': start.isoformat(), 'last_completed_session': daily_log[-1][0].isoformat(),
              'daily_marks': len(daily_log), 'independent_nav_checks': nav_checks,
              'policy': policy, 'cost_bps': bps, 'cta_sensitivity': use_cta, 'cta_fills': cta_used,
              'decisions': len(decisions_log), 'fills': len(fills), 'refusals': dict(refused),
              'unknown': blocked, 'total_fees_usd': str(sum(fill[-1] for fill in fills)),
              'max_positions': max(row[2] for row in daily_log), 'marks_used_for_nav': sum(row[2] for row in daily_log)}
    return result, decisions_log, fills, daily_log


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--baseline', action='store_true', help='Repeat with original data and first-pass fill conventions')
    args_cli = cli.parse_args()
    plan = load_json(PROTOCOL)
    inputs = load_inputs(args_cli.baseline)
    results = []
    excerpts = []
    with localcontext() as ctx:
        ctx.prec = 40
        for date_str in plan['restart_first_signals']:
            for policy in plan['controls']:
                for bps in plan['fee_bps']:
                    args = {'start': date.fromisoformat(date_str), 'policy': policy, 'bps': bps}
                    result, decisions, fills, daily = replay(plan, inputs, **args)
                    results.append(result)
                    if date_str == plan['first_signal'] and bps == plan['fee_bps'][0]:
                        results.append(replay(plan, inputs, **args, use_cta=True)[0])
                        first_fill = fills[0]
                        _, perturbed, perturbed_fills, perturbed_daily = replay(
                            plan, inputs, **args, mutation=(first_fill[0], first_fill[1]))
                        first_day = first_fill[0]
                        assert [x for x in daily if x[0] < first_day] == [x for x in perturbed_daily if x[0] < first_day]
                        assert [x for x in decisions if x[0] < first_day] == [x for x in perturbed if x[0] < first_day]
                        assert first_fill not in perturbed_fills
                        for day, key, quantity, price, fee in fills:
                            excerpts.append({'policy': policy, 'date': day, 'market_close_at_utc': inputs[3][day],
                                             'security_id': key, 'units': quantity, 'reference_close_usd': price,
                                             'fee_usd': fee, 'source': 'conditional archive execution'})
    if not args_cli.baseline:
        pd.DataFrame(excerpts).to_csv(OUT / 'first_origin_fills.csv', index=False)
    comparable = [row for row in results if not row['cta_sensitivity']]
    common = []
    for start in plan['restart_first_signals']:
        group = [row for row in comparable if row['start'] == start]
        common.append({'start': start, 'common_last_good_session': min(row['last_completed_session'] for row in group),
                       'common_daily_marks': min(row['daily_marks'] for row in group)})
    summary = {'status': 'conditional_control', 'baseline': args_cli.baseline, 'runs': results,
               'full_runs': sum(row['unknown'] is None for row in results),
               'common_prefixes': common, 'future_quote_mutation_passed': True,
               'reserved_outcomes_read': False, 'strict_auction_execution_certified': False,
               'inputs': [file_info(path) for path in inputs[-1]], 'code': file_info(Path(__file__))}
    save_json(OUT / ('replay_pass1.json' if args_cli.baseline else 'replay.json'), summary)
    print(pd.DataFrame([{**row, 'unknown': row['unknown']['reason'] if row['unknown'] else None}
                        for row in results])[['start', 'policy', 'last_completed_session', 'unknown', 'fills']]
          .to_string(index=False))


if __name__ == '__main__':
    main()
