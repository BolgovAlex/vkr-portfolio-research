"""Local variants of S04 replay and RightsTape.reconcile, pinned by manifest.json.

These copies leave the historical modules byte-identical. Only the execution
price changes, immediately before the limit, fee, settlement and trade checks.
"""
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date
from fractions import Fraction
from functools import partial, partialmethod
from math import ceil, floor
from unittest.mock import patch

import pandas as pd

from tools.data_foundation import s04_close_replay as legacy
from tools.s09.s04_economic_rights import D, MARK, RightsTape, VERIFIER, date_of, ledger
from research.mop_dynamic_policy.close_fill_price_sensitivity_2021.run import execution_price


@contextmanager
def execution_model(shock):
    if shock not in (0, 10, 25):
        raise ValueError(shock)
    with (patch.object(legacy, 'replay', partial(replay, shock=shock)),
          patch.object(RightsTape, 'reconcile', partialmethod(reconcile, shock=shock))):
        yield


def replay(plan, inputs, *, shock, start, policy, bps, use_cta=False, mutation=None):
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
        blocked = legacy.post_events(book, day, posted_events, payments, share_audit, claim_audit)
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
                price = legacy.quote(prices[key], day, phase, sources.get(key, 'conditional nominal archive close'))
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
            # Only the trade slot changes. SetMark and the daily NAV use prices[key].
            execution = execution_price(D(str(prices[key])), amount, shock)
            raw = legacy.quote(execution, day, ledger.Phase.TRADE, f'conditional fill {shock} bp', fill=True)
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
        orders = legacy.order_batch(state, signal, expected, cash_available(), policy, plan, fee_rate,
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


def reconcile(self, case, plan, inputs, trace, fund_ids, audited_positions, *, shock, mutation=None):
    """Independently replay the dated rights, fills, settlement and daily NAV in USD."""
    summary, expected_orders, expected_fills, expected_daily = trace
    marks, actions, signals, clocks, releases, _, halts, trading, _, _ = inputs
    locked = self.locked_ids
    initial = D(plan['initial_capital_usd'])
    fee = D(plan['commission_bps_per_side']) / 10_000
    cash = initial
    peak, drawdown, error = initial, D(0), D(0)
    peak_day = date_of(plan['first_session'])
    peak_trough = (peak_day, peak_day)
    sales, claims, held = defaultdict(D), {}, {}
    orders, fills, daily = [], [], []
    outstanding = ()
    refused = Counter()
    paid_total, fees, turnover = D(0), D(0), D(0)
    paid_claims = 0
    stop = None
    for day in clocks:
        sales.pop(day, None)
        events = actions.get(day, {})
        current_events = sorted(held.keys() & events.keys())
        locked_events = sorted(set(current_events) & locked)
        bad_events = [key for key in current_events if events[key].basis_failure or events[key].cash_failure]
        if locked_events or bad_events:
            key = (locked_events or bad_events)[0]
            reason = 'event_on_locked_economic_position' if locked_events else events[key].event_status
            stop = (str(day), key, reason)
            break
        for key in current_events:
            event = events[key]
            assert event.split_ratio == 1 or not event.cash_usd
            quantity = held[key] * D(str(event.split_ratio))
            if (day, key) in self.split_fractions:
                whole, fraction = divmod(quantity, D(1))
                if fraction:
                    alias = self.split_fractions[day, key]
                    held[alias] = held.get(alias, D(0)) + fraction
                quantity = whole
            if quantity:
                held[key] = quantity
            else:
                held.pop(key)
            if event.cash_usd:
                claims[key, day] = (event.payable_on.date(), quantity * D(str(event.cash_usd)))
        for parent, grant in self.on_day(day).items():
            if parent in held:
                held[grant.child] = held.get(grant.child, D(0)) + held[parent] * grant.numerator / grant.denominator
        timestamp = pd.Timestamp(day)
        try:
            source = marks.loc[timestamp]
            prices = source[MARK].dropna().to_dict()
        except KeyError:
            source, prices = None, {}
        if mutation and day == mutation[0] and mutation[1] in prices:
            prices[mutation[1]] *= 1.2
        prices = {key: D(str(value)) for key, value in prices.items()}
        missing = held.keys() - prices.keys()
        if missing:
            key = min(missing)
            reason = source.at[key, 'quote_status'] if source is not None and key in source.index else 'missing_fresh_close'
            stop = (str(day), key, reason)
            break
        for key, size, limit in outstanding:
            event = events.get(key)
            price = prices.get(key)
            if (day, key) in halts:
                refused['source_halt_at_close'] += 1
                continue
            if (day, key) not in trading:
                refused['no_independent_positive_volume_on_session'] += 1
                continue
            if price is None or (event and (event.basis_failure or event.cash_failure or event.split_ratio != 1)):
                refused['unknown_price_or_event'] += 1
                continue
            assert key not in locked and size == int(size) and price > 0
            if shock:
                # Independent integer tick calculation, retaining the original mark.
                ticks = Fraction(price) * (10000 + (shock if size > 0 else -shock)) / 100
                price = D(ceil(ticks) if size > 0 else floor(ticks)) / 100
            if (size > 0 and price > limit) or (size < 0 and price < limit):
                refused['outside_presubmitted_limit'] += 1
                continue
            notional = size * price
            commission = abs(notional) * fee
            if size > 0 and notional + commission > cash - sum(sales.values(), D(0)):
                refused['insufficient_settled_cash'] += 1
                continue
            quantity = held.get(key, D(0)) + size
            assert quantity >= 0
            if quantity:
                held[key] = quantity
            else:
                held.pop(key)
            cash -= notional + commission
            if size < 0:
                assert releases[day] > day
                sales[releases[day]] += -notional - commission
            turnover += abs(notional)
            fees += commission
            fills.append((day, key, size, price, commission))
        outstanding = ()
        for item in [key for key, (pay, _) in claims.items() if pay <= day]:
            _, amount = claims.pop(item)
            cash += amount
            paid_total += amount
            paid_claims += 1
        dividends = sum((amount for _, amount in claims.values()), D(0))
        unsettled = sum(sales.values(), D(0))
        positions = sum((quantity * prices[key] for key, quantity in held.items()), D(0))
        economic = {key: quantity for key, quantity in held.items() if key in locked}
        locked_value = sum((quantity * prices[key] for key, quantity in economic.items()), D(0))
        settled = cash - unsettled
        nav = cash + dividends + positions
        reported_day, reported_nav, reported_count, reported_claims = expected_daily[len(daily)]
        error = max(error, abs(reported_nav - nav))
        assert (day, len(held), len(claims)) == (reported_day, reported_count, reported_claims)
        assert nav > 0 and settled >= 0 and error < D('1e-22')
        assert all(key not in locked or quantity > 0 for key, quantity in held.items())
        if nav > peak:
            peak, peak_day = nav, day
        current_drawdown = 1 - nav / peak
        if current_drawdown > drawdown:
            drawdown, peak_trough = current_drawdown, (peak_day, day)
        record = {'date': day, 'nav_usd': nav, 'settled_cash_usd': settled,
                  'unsettled_sales_usd': unsettled, 'dividend_receivables_usd': dividends,
                  'marked_positions_usd': positions, 'position_count': len(held),
                  'receivable_count': len(claims), 'drawdown': current_drawdown}
        if economic:
            record.update(locked_economic_value_usd=locked_value,
                          locked_economic_units={key: str(qty) for key, qty in sorted(economic.items())},
                          locked_whole_units={key: str(int(qty)) for key, qty in sorted(economic.items())},
                          locked_fractional_units={key: str(qty % 1) for key, qty in sorted(economic.items())})
        daily.append(record)
        audited_positions[day] = (held.copy(), prices)
        if day in signals:
            signal = signals[day]
            outstanding = VERIFIER.recalculate_orders(case, plan, signal, held, prices, nav, settled, fund_ids, fee)
            orders.append((day, len(signal), outstanding))
    assert len(daily) == len(expected_daily) == summary['daily_marks']
    assert orders == expected_orders and fills == expected_fills and dict(refused) == summary['refusals']
    assert fees == D(summary['total_fees_usd'])
    if stop:
        assert stop == tuple(summary['unknown'][key] for key in ('day', 'key', 'reason'))
    else:
        assert summary['unknown'] is None and not outstanding
    return ({'independent_daily_nav_marks': len(daily), 'independent_signal_batches': len(orders),
             'independent_fills': len(fills), 'maximum_nav_error_usd': str(error),
             'terminal_nav_usd': str(nav), 'net_return': str(nav / initial - 1),
             'maximum_drawdown': str(drawdown), 'drawdown_peak_date': str(peak_trough[0]),
             'drawdown_trough_date': str(peak_trough[1]), 'traded_notional_usd': str(turnover),
             'fees_usd': str(fees), 'released_dividend_claims': paid_claims,
             'gross_distributions_usd': str(paid_total), 'ending_receivables_usd': str(dividends),
             'ending_unsettled_sales_usd': str(unsettled)}, daily)
