"""Reconstruct a sequential S04 account from dated inputs and submitted orders."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from math import ceil, floor, log

import pandas as pd


MARK = 'nominal_close_candidate_usd'
ZERO = Fraction(0)
TOLERANCE = Fraction('1e-22')


def money(value):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 40
        return str(Decimal(value.numerator) / Decimal(value.denominator))


def require(condition, where, check):
    if not condition:
        raise ValueError(f'{where}: {check}')


def as_date(value):
    return date.fromisoformat(value) if isinstance(value, str) else value


def normalized_orders(rows):
    return tuple((key, Fraction(quantity), Fraction(limit)) for key, quantity, limit in rows)


def execution_price(close, quantity, bps):
    if bps == 0:
        return close
    cents = close * (10_000 + (bps if quantity > 0 else -bps)) / 100
    return Fraction(ceil(cents) if quantity > 0 else floor(cents), 100)


def apply_rights(day, events, grants, split_fractions, locked, positions, claims):
    current_events = positions.keys() & events.keys()
    blocked_locked = current_events & locked
    unresolved = {key: events[key].event_status for key in sorted(current_events)
                  if events[key].basis_failure or events[key].cash_failure}
    if blocked_locked:
        return (min(blocked_locked), 'event_on_locked_economic_position'), []
    if unresolved:
        key = next(iter(unresolved))
        return (key, unresolved[key]), []

    activity = []
    for key in sorted(current_events):
        event = events[key]
        ratio = Fraction(str(event.split_ratio))
        cash_rate = Fraction(str(event.cash_usd))
        require(ratio > 0 and cash_rate >= 0 and (ratio == 1 or not cash_rate),
                (day, key), 'некорректные условия корпоративного действия')
        before = positions[key]
        if ratio != 1:
            after = before * ratio
            child = split_fractions.get((day, key))
            if child is not None:
                whole, remainder = divmod(after, 1)
                if remainder:
                    positions[child] = positions.get(child, ZERO) + remainder
                after = Fraction(whole)
            require(after.denominator == 1, (day, key), 'нет условий учета дроби после сплита')
            if after:
                positions[key] = after
            else:
                del positions[key]
            entry = {'type': 'split', 'security_id': key, 'before': money(before), 'after': money(after)}
            if child is not None:
                entry.update(locked_id=child, locked_units=money(remainder))
            activity.append(entry)
        elif cash_rate:
            pay_day = pd.Timestamp(event.payable_on).date()
            require(not pd.isna(pay_day) and pay_day >= day, (day, key), 'некорректная дата выплаты')
            claim = before * cash_rate
            claims[f'{key}:{day}'] = (pay_day, claim)
            activity.append({'type': 'dividend_entitlement', 'security_id': key,
                             'units': money(before), 'pay_date': str(pay_day), 'amount_usd': money(claim)})

    for parent, right in sorted(grants.items()):
        if parent in positions:
            require(right.child in locked and parent != right.child and min(right.numerator, right.denominator) > 0,
                    (day, parent), 'некорректные условия выделения')
            quantity = positions[parent] * Fraction(right.numerator, right.denominator)
            positions[right.child] = positions.get(right.child, ZERO) + quantity
            activity.append({'type': 'spin_off', 'parent_id': parent, 'locked_id': right.child,
                             'parent_units': money(positions[parent]), 'locked_units': money(quantity)})
    return None, activity


def refusal_reason(day, key, quantity, price, limit, commission, cash, events, halts, trading):
    if (day, key) in halts:
        return 'source_halt_at_close'
    if (day, key) not in trading:
        return 'no_independent_positive_volume_on_session'
    event = events.get(key)
    if price is None or (event is not None and (event.basis_failure or event.cash_failure or event.split_ratio != 1)):
        return 'unknown_price_or_event'
    if quantity * (price - limit) > 0:
        return 'outside_presubmitted_limit'
    if quantity > 0 and quantity * price + commission > cash:
        return 'insufficient_settled_cash'
    return None


def verify_submission(day, batch, frame, observed, positions, locked, closing, nav, cash, fee, band):
    require(batch[0] == len(frame), day, 'не совпало число допущенных выпусков сигнала')
    require(positions == {key: Fraction(qty) for key, qty in observed['positions'].items()},
            day, 'позиции сигнала расходятся с денежной книгой')
    require(abs(Fraction(observed['nav_usd']) - nav) < TOLERANCE, day, 'NAV сигнала расходится')

    orders = normalized_orders(batch[1])
    if 'package_audit' in observed:
        audit = observed['package_audit']
        selected = [row['orders'] for row in audit['candidates'] if row['name'] == audit['selected']]
        require(len(selected) == 1 and normalized_orders(selected[0]) == orders, day, 'подан другой пакет')

    references = frame.set_index('security_id', verify_integrity=True).close_nominal_candidate_usd.to_dict()
    reserved = ZERO
    seen = set()
    for key, shares, limit in orders:
        require(key not in seen and key not in locked and (key in positions or key in references),
                (day, key), 'недопустимый или повторный выпуск в пакете')
        seen.add(key)
        require(shares and shares.denominator == 1 and shares + positions.get(key, ZERO) >= 0,
                (day, key), 'недопустимое количество в заявке')
        reference = closing[key] if key in positions else Fraction(str(references[key]))
        target = reference * (1 + band if shares > 0 else 1 - band) * 100
        expected_limit = Fraction(floor(target) if shares > 0 else ceil(target), 100)
        require(expected_limit > 0 and limit == expected_limit,
                (day, key), 'лимит расходится с ценой сигнала')
        if shares > 0:
            reserved += shares * expected_limit * (1 + fee)
    require(reserved <= cash, day, 'резерв покупок превышает свободную кассу сигнала')
    return orders


def check_stop(expected, stop, cash, sales, claims, positions):
    require(expected is not None and (expected['day'], expected['key'], expected['reason']) == stop,
            stop[0], 'не совпали дата, выпуск или причина остановки')
    require(Fraction(expected['held_units']) == positions[stop[1]], stop[0], 'позиция при остановке расходится')
    state = expected['state_at_stop']
    require(state['nav'] is None and Fraction(state['cash_including_unsettled_usd']) == cash + sum(sales.values())
            and {key: Fraction(value) for key, value in state['unsettled_sales_usd'].items()}
            == {str(day): value for day, value in sales.items()}
            and {key: Fraction(value) for key, value in state['other_known_claims_usd'].items()}
            == {key: value for key, (_, value) in claims.items()}
            and {key: Fraction(value) for key, value in state['positions'].items()} == positions,
            stop[0], 'денежное состояние при остановке расходится')


def reconcile(book, tape, plan, rights, bps):
    """Verify submitted books at 0, 10 or 25 bp without replaying the trading policy.

    Inputs are the book from annual_replay.replay and the corresponding
    prepared S04 tape and settings. The independently derived account uses exact
    rational arithmetic, the dated sale-release schedule, and nominal closes.
    """
    require(type(bps) is int and bps in (0, 10, 25), bps, 'неизвестный сценарий цены')
    marks, actions, signals, clocks, releases, _, halts, trading, _, _ = tape
    first, last, last_signal = (date.fromisoformat(plan[key]) for key in ('first_session', 'last_session', 'last_signal'))
    days = [day for day in clocks if first <= day <= last]
    require(days and days == sorted(set(days)) and (days[0], days[-1]) == (first, last),
            'календарь', 'неполный или неупорядоченный вход')
    require(trading is not None and not Fraction(plan.get('cash_interest_rate', '0')),
            'настройки', 'нужны торговый допуск и расчет без процентов на кассу')
    initial = Fraction(plan['initial_capital_usd'])
    fee_rate = Fraction(plan['commission_bps_per_side']) / 10_000
    band = Fraction(plan['limit_band'])
    require(initial > 0 and 0 <= fee_rate < 1 and 0 <= band < 1, 'настройки', 'некорректные параметры книги')

    observed_stop = book.get('status', {}).get('unknown')
    batches = {as_date(day): (count, rows) for day, count, rows in book['submitted']}
    require(len(batches) == len(book['submitted']) and list(batches) == sorted(batches),
            'заявки', 'повтор или нарушение порядка сигналов')
    reported_fills = defaultdict(list)
    fill_days = [as_date(row[0]) for row in book['fills']]
    require(fill_days == sorted(fill_days) and set(fill_days) <= set(days),
            'исполнения', 'сделки вне календаря или нарушен порядок')
    for day, key, quantity, price, fee in book['fills']:
        reported_fills[as_date(day)].append((key, Fraction(quantity), Fraction(price), Fraction(fee)))
    daily = iter(book['daily'])

    grants = defaultdict(dict)
    for (day, parent), right in rights.spin_offs.items():
        grants[day][parent] = right
    locked = {right.child for right in rights.spin_offs.values()} | set(rights.split_fractions.values())
    valuation_only = rights.valuation_only | rights.spin_offs.keys() | rights.split_fractions.keys()
    require(not trading.intersection(valuation_only) and not any(key in locked for _, key in trading),
            'допуск', 'оценочное право доступно для торговли')
    require(marks.index.is_unique, 'номинальные оценки', 'повтор даты и выпуска')
    marks = marks.groupby(level='date', sort=False)

    positions, sales, claims = {}, {}, {}
    pending = {}
    refusals = Counter()
    session_audit, rights_activity = {}, {}
    cash, peak = initial, initial
    fees = notional = max_drawdown = max_nav_error = dividends_paid = ZERO
    checked_signals, navs = [], []
    checked_fills = paid_claims = 0
    stop = None
    next_session = dict(zip(days, days[1:]))
    for day in days:
        settled_today = sales.pop(day, ZERO)
        cash += settled_today
        events = actions.get(day, {})
        blocked, actions_today = apply_rights(day, events, grants[day], rights.split_fractions, locked, positions, claims)
        if blocked:
            stop = (str(day), *blocked)
            break
        timestamp = pd.Timestamp(day)
        try:
            source = marks.get_group(timestamp).droplevel('date')
        except KeyError:
            source = None
        closing = {} if source is None else source[MARK].dropna().to_dict()
        signal_day, orders = pending.pop(day, (None, ()))
        needed = positions.keys() | {key for key, _, _ in orders}
        prices = {key: Fraction(str(closing[key])) for key in needed & closing.keys()}
        require(all(price > 0 for price in prices.values()), day, 'неположительная номинальная цена')
        missing = positions.keys() - prices.keys()
        if missing:
            key = min(missing)
            reason = source.at[key, 'quote_status'] if source is not None and key in source.index else 'missing_fresh_close'
            stop = (str(day), key, reason)
            break

        before_orders = cash
        fills, order_audit = [], []
        for key, quantity, limit in orders:
            close = prices.get(key)
            price = None if close is None else execution_price(close, quantity, bps)
            commission = ZERO if price is None else abs(quantity) * price * fee_rate
            refused = refusal_reason(day, key, quantity, price, limit, commission, cash, events, halts, trading)
            order_audit.append({'security_id': key, 'units': int(quantity), 'limit_usd': money(limit),
                                'nominal_close_usd': None if close is None else money(close),
                                'execution_quote_usd': None if price is None else money(price),
                                'status': refused or 'filled'})
            if refused:
                refusals[refused] += 1
                continue
            require(price > 0 and key not in locked, (day, key), 'недопустимое исполнение')
            shares = positions.get(key, ZERO) + quantity
            require(shares >= 0 and shares.denominator == 1, (day, key), 'недопустимая позиция после сделки')
            if shares:
                positions[key] = shares
            else:
                del positions[key]
            if quantity > 0:
                cash -= quantity * price + commission
            else:
                release = releases.get(day)
                require(release is not None and release > day and (release > last or release in clocks),
                        (day, key), 'некорректная дата освобождения выручки')
                sales[release] = sales.get(release, ZERO) - quantity * price - commission
            fees += commission
            notional += abs(quantity) * price
            fills.append((key, quantity, price, commission))
        require(fills == reported_fills.pop(day, []), day, 'не совпали исполнения, цены или комиссии')
        checked_fills += len(fills)

        paid_today = ZERO
        for claim_id in sorted(key for key, (pay, _) in claims.items() if pay <= day):
            pay_day, amount = claims.pop(claim_id)
            paid_today += amount
            paid_claims += 1
            actions_today.append({'type': 'dividend_payment', 'claim_id': claim_id,
                                  'pay_date': str(pay_day), 'amount_usd': money(amount)})
        dividends_paid += paid_today
        cash += paid_today
        if actions_today:
            rights_activity[str(day)] = actions_today
        unsettled = sum(sales.values(), ZERO)
        receivables = sum((amount for _, amount in claims.values()), ZERO)
        marked = sum((quantity * prices[key] for key, quantity in positions.items()), ZERO)
        nav = cash + unsettled + receivables + marked
        require(nav > 0 and cash >= 0, day, 'недопустимый номинальный NAV или остаток кассы')
        peak = max(peak, nav)
        drawdown = 1 - nav / peak
        max_drawdown = max(max_drawdown, drawdown)
        navs.append(nav)
        balances = {'settled_cash_usd': cash, 'unsettled_sales_usd': unsettled, 'dividend_receivables_usd': receivables}
        daily_values = balances | {'date': day, 'nav_usd': nav, 'marked_positions_usd': marked,
                                   'position_count': len(positions), 'receivable_count': len(claims), 'drawdown': drawdown}
        economic = {key: quantity for key, quantity in positions.items() if key in locked}
        if economic:
            daily_values.update(locked_economic_value_usd=sum(economic[key] * prices[key] for key in economic))
        observed = next(daily, None)
        require(observed is not None and as_date(observed['date']) == day, day, 'не найдена дневная отметка книги')
        for key, value in daily_values.items():
            if key != 'date':
                require(abs(Fraction(observed[key]) - value) < TOLERANCE, day, f'расходится {key}')
        max_nav_error = max(max_nav_error, abs(Fraction(observed['nav_usd']) - nav))
        economic_values = {'locked_economic_units': economic, 'locked_whole_units': {key: floor(qty) for key, qty in economic.items()},
                           'locked_fractional_units': {key: qty % 1 for key, qty in economic.items()}}
        for field, expected in economic_values.items():
            require({key: Fraction(value) for key, value in observed.get(field, {}).items()} == expected,
                    day, f'расходится {field}')
        require(economic or not observed.get('locked_economic_value_usd'), day, 'лишняя оценка заблокированного права')

        if signal_day is not None:
            session_audit[str(day)] = {
                'signal': str(signal_day), 'orders': order_audit, 'fills': len(fills),
                'positions': {key: money(value) for key, value in sorted(positions.items())},
                'nominal_position_marks_usd': {key: money(prices[key]) for key in sorted(positions)},
                'available_before_orders_usd': money(before_orders), 'sale_proceeds_released_today_usd': money(settled_today),
                'dividends_paid_after_orders_usd': money(paid_today),
                'sales_by_release_date_usd': {str(key): money(value) for key, value in sorted(sales.items())},
                'open_dividend_claims': {key: {'pay_date': str(pay), 'amount_usd': money(value)}
                                         for key, (pay, value) in sorted(claims.items())},
                **{key: money(value) if key != 'date' else str(value) for key, value in daily_values.items()},
            }
        if day in signals and day <= last_signal:
            frame = signals[day]
            scheduled = {pd.Timestamp(value).date() for value in frame.next_scheduled_session}
            require(len(scheduled) == 1, day, 'неоднозначная сессия исполнения')
            execution_day = next(iter(scheduled))
            require(execution_day == next_session.get(day)
                    and not pending and frame.signal_at_utc.max() < clocks[execution_day],
                    day, 'сессия исполнения не соответствует датированному допуску')
            require(day in batches and str(day) in book['signals'], day, 'нет поданного пакета или состояния сигнала')
            snapshot = book['signals'][str(day)]
            for key, balance in balances.items():
                require(Fraction(snapshot[key]) == balance, day, f'сигнальный остаток {key} расходится')
            orders = verify_submission(day, batches[day], frame, snapshot, positions, locked, prices, nav, cash, fee_rate, band)
            pending[execution_day] = (day, orders)
            checked_signals.append(day)

    require(navs and next(daily, None) is None and not reported_fills,
            'журналы', 'календарь дневных отметок или исполнений расходится')
    require(checked_signals == list(batches) and [str(day) for day in checked_signals] == list(book['signals']),
            'сигналы', 'даты решений и поданных заявок расходятся')
    require(dict(refusals) == book['execution_refusals'], 'исполнения', 'счетчики отказов расходятся')
    if stop:
        check_stop(observed_stop, stop, cash, sales, claims, positions)
    else:
        require(not observed_stop and not pending, 'книга', 'лишняя остановка или нерассмотренный пакет')
        reported = book['summary']
        submitted = sum(len(batch[1]) for batch in batches.values())
        require((reported['sessions'], reported['submitted_lines'], reported['filled_lines'])
                == (len(navs), submitted, checked_fills) and Fraction(reported['commissions_usd']) == fees
                and abs(Fraction(reported['terminal_nav_usd']) - navs[-1]) < TOLERANCE,
                'итог', 'расходятся календарь, оборот в строках, комиссии или терминальный NAV')
        mean_nav = sum(navs) / len(navs)
        for name, value in {'log_growth': log(float(navs[-1] / navs[0])), 'maximum_drawdown': float(max_drawdown),
                            'traded_notional_over_mean_nav': float(notional / mean_nav)}.items():
            require(abs(reported[name] - value) < 6e-13, 'итог', f'расходится {name}')

    return {'fill_bps': bps, 'checked_sessions': len(navs), 'checked_signals': len(checked_signals),
            'checked_fills': checked_fills, 'maximum_nav_error_usd': money(max_nav_error),
            'terminal_nav_usd': None if stop else money(navs[-1]), 'last_reconciled_nav_usd': money(navs[-1]),
            'traded_notional_usd': money(notional), 'fees_usd': money(fees),
            'dividends_paid_usd': money(dividends_paid), 'paid_dividend_claims': paid_claims,
            'maximum_drawdown': money(max_drawdown), 'refusals': dict(refusals), 'stop': observed_stop,
            'execution_sessions': session_audit, 'rights_activity': rights_activity}
