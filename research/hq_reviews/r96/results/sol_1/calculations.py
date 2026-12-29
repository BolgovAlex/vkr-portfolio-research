"""Отдельные проверки долей, прав и денежных тождеств на принятых строках"""

from ast import literal_eval
from collections import defaultdict
from datetime import date
from fractions import Fraction

from sources import (CAP, CASES, CENT_MICRO, FEE, GAMMA, MODELS, PAIR, SCENARIOS, SECURITY, SESSIONS, START_USD,
                     field, integer, number, require, usd, EvidenceError)


POINTS = ("initial", "first_close", "before_second_signal", "last_common_close")
DAILY_FIELDS = ("price_move_diff_micro", "earned_diff_micro", "negative_fees_diff_micro")
RUNNING_FIELDS = ("cumulative_price_move_diff_micro", "cumulative_earned_diff_micro", "cumulative_negative_fees_diff_micro")


def dated(row: dict, key: str, column: str) -> str:
    value = field(row, key, column)
    try:
        require(date.fromisoformat(value).isoformat() == value, key, "неверная дата")
    except ValueError:
        raise EvidenceError("STOP", key, "неверная дата") from None
    return value


def anchors(store, year: str) -> dict:
    result = {}
    for point in POINTS:
        row = store.row("checkpoints", year, PAIR, point)
        key = f"checkpoints/{year}/{PAIR}/{point}"
        require(field(row, key, "status") == "OK", key, "контрольная строка не подтверждена", status="UNKNOWN")
        require(integer(row, key, "residual_micro") == 0, key, "ненулевой остаток сверки")
        if point == "initial":
            require(all(integer(row, key, name) == 0 for name in (*RUNNING_FIELDS, "nav_diff_micro")), key,
                    "начальный денежный разрыв должен быть равен нулю")
        result[point] = dated(row, key, "date")
    require(list(result.values()) == sorted(set(result.values())), year, "нарушен порядок контрольных дат")
    return result


def order_lot(store, year: str, model: str, signal: str, side: str) -> tuple[dict, dict]:
    lot = store.row("lots", year, model, signal, SECURITY)
    order = store.row("orders", year, model, signal, SECURITY)
    key = f"{year}/{model}/{signal}/{SECURITY}"
    held, target, desired, sent, filled = (integer(lot, f"lots/{key}", name)
                                           for name in ("held", "target", "desired", "submitted", "filled"))
    require(held >= 0 and target >= 0 and target - held == desired, key, "заявка расходится с целью и остатком")
    require(field(order, key, "side") == side and sent == integer(order, key, "order_change")
            and filled == integer(order, key, "filled"), key, "лоты расходятся с записью заявки")
    require(sent == desired == filled and field(order, key, "status") == "FILLED", key,
            "пример требует полную модельную подачу и запись исполнения")
    close, limit = (integer(order, key, name) for name in ("close_cents", "limit_cents"))
    in_limit = filled > 0 and close <= limit if side == "buy" else filled < 0 and close >= limit
    require(close > 0 and limit > 0 and in_limit, key, "цена или знак исполнения несовместимы с лимитом")
    gross = integer(order, key, "gross_micro")
    fee = integer(order, key, "fee_micro")
    require(gross == abs(filled) * close * CENT_MICRO and fee == FEE * gross, key,
            "номинал или комиссия расходятся с количеством и ценой")
    return lot, order


def opening(store, year: str) -> list[dict]:
    dates = anchors(store, year)
    signal, first_close, second_signal = (dates[name] for name in POINTS[:3])
    results = []
    for model in MODELS:
        first_lot, order = order_lot(store, year, model, signal, "buy")
        second_lot, second_order = order_lot(store, year, model, second_signal, "sell")
        key = f"{year}/{model}/{signal}/{SECURITY}"
        second_key = f"{year}/{model}/{second_signal}/{SECURITY}"
        target = integer(first_lot, key, "target")
        require(integer(first_lot, key, "held") == 0 and dated(order, key, "date") == first_close, key,
                "первый лот или дата исполнения расходятся с начальным состоянием")
        require(integer(second_lot, second_key, "held") == target
                and integer(second_lot, second_key, "target") == 0, second_key, "переход к нулевой цели не подтвержден")
        for case in CASES:
            row = store.row("first", year, model, signal, SECURITY, case)
            proof_key = f"first/{key}/{case}"
            weight, capital = (number(row, proof_key, name) for name in ("weight_exact", "capital_exact"))
            cents = integer(row, proof_key, "price_cents")
            require(cents == integer(order, key, "signal_mark_cents") > 0, key, "сигнальные цены расходятся")
            q = weight * START_USD * 100 / cents
            require(q.numerator // q.denominator == target == integer(row, proof_key, "shares"), proof_key,
                    "доля и цена расходятся с целым лотом")
            require(abs(q - number(row, proof_key, "shares_continuous")) < Fraction(1, 10**10), proof_key,
                    "напечатанная непрерывная цель расходится с точной дробью")
            require(0 < weight <= CAP * capital and capital == 1 - FEE * weight
                    and number(row, proof_key, "min_gross") > 0, proof_key, "не выполнены условия принятой грани")
            mean, variance = (number(row, proof_key, name) for name in ("mean_bp", "variance"))
            require(variance > 0, proof_key, "дисперсия должна быть положительной")
            if model == "H":
                slope = number(row, proof_key, "kelly_axis_slope")
                inactive = number(row, proof_key, "max_inactive_return")
                require(weight == CAP * capital and slope > 0 and inactive < 0, proof_key,
                        "знаки или потолок не подтверждают выбранную грань")
            else:
                slope = None
                inactive = number(row, proof_key, "max_inactive_gradient")
                from_moments = (mean / 10_000 - FEE) / (GAMMA * variance)
                require(weight < CAP * capital and inactive < 0
                        and abs(weight - from_moments) < Fraction(1, 10**14), proof_key,
                        "напечатанные моменты или производные расходятся с внутренней долей")
            results.append(dict(year=year, model=model, signal=signal, case=case, security_id=SECURITY, start_usd=START_USD,
                                fee_bp=FEE * 10_000, cap_after_fee_pct=100 * CAP, gamma=GAMMA if model == "M" else None,
                                scenario_count=SCENARIOS,
                                mean_bp=mean, variance=variance, kelly_slope=slope, max_inactive=inactive,
                                weight_q=weight, weight_pct=100 * weight, capital_q=capital,
                                signal_price_usd=Fraction(cents, 100), continuous_shares_q=q, target_shares=target,
                                submitted_shares=integer(order, key, "order_change"), filled_shares=integer(order, key, "filled"),
                                first_date=first_close, first_price_usd=Fraction(integer(order, key, "close_cents"), 100),
                                first_fee_usd=usd(integer(order, key, "fee_micro")), next_signal=second_signal,
                                next_held_shares=integer(second_lot, second_key, "held"), next_target_shares=0,
                                next_submitted_shares=integer(second_order, second_key, "order_change"),
                                next_filled_shares=integer(second_order, second_key, "filled"),
                                next_date=dated(second_order, second_key, "date"),
                                proof_key=proof_key, lot_key=f"lots/{key}", order_key=f"orders/{key}",
                                next_lot_key=f"lots/{second_key}", next_order_key=f"orders/{second_key}"))
    for name in ("mean_bp", "variance", "signal_price_usd"):
        require(all(results[i][name] == results[len(CASES) + i][name] for i in range(len(CASES))), year,
                f"у H и M расходится общий вход {name}")
    return results


def paid_right(row: dict, key: str, side: str, amount: int) -> tuple[str, str, str]:
    try:
        claim = literal_eval(field(row, key, side + "_claim"))
    except (ValueError, SyntaxError):
        raise EvidenceError("STOP", key, "неверный формат сохраненного права") from None
    require(isinstance(claim, dict) and claim.get("amount_micro") == amount and claim.get("source") == "EARNED"
            and claim.get("end_state") == "PAID", key, "состояние модельного погашения расходится с начислением")
    paid = dated(claim, key, "pay_close")
    available = dated(claim, key, "first_confirmed_available_open")
    decision_date = dated(claim, key, "first_decision_cash_date")
    require(paid < available <= decision_date, key, "нарушен порядок выплаты и доступности денег")
    return paid, available, decision_date


def control(store, year: str, point: str, date_at: str) -> dict:
    saved = store.row("checkpoints", year, PAIR, point)
    daily = store.row("trace", year, PAIR, date_at)
    key = f"{year}/{PAIR}/{point}/{date_at}"
    names = (*RUNNING_FIELDS, "nav_diff_micro", "reconstructed_nav_diff_micro", "residual_micro")
    values = {name: integer(saved, key, name) for name in names}
    require(all(integer(daily, key, name) == values[name] for name in names), key,
            "контрольная точка расходится с дневной строкой")
    require(sum(values[name] for name in RUNNING_FIELDS) == values["nav_diff_micro"] == values["reconstructed_nav_diff_micro"]
            and values["residual_micro"] == 0, key, "денежные слагаемые не сходятся")
    return values


def mechanism(store, year: str) -> dict:
    dates = anchors(store, year)
    signal, first, event = (dates[name] for name in POINTS[:3])
    key = f"{year}/{PAIR}/{event}/{SECURITY}"
    right = store.row("claim_pairs", year, PAIR, SECURITY, event, "dividends")
    require(field(right, key, "source_status") == "CONDITIONAL" and field(right, key, "terms") == "KNOWN",
            key, "условное право не доказано", status="UNKNOWN")
    rate = integer(right, key, "rate_micro_per_share")
    require(rate > 0, key, "ставка выбранного начисления должна быть положительной")
    quantities, earned, prices, fees, terms = [], [], [], [], []
    for model, side in zip(MODELS, ("left", "right"), strict=True):
        opening_qty = integer(right, key, side + "_opening_qty")
        claim = integer(right, key, side + "_earned_micro")
        pos_first = store.row("positions", year, model, first, SECURITY)
        pos_event = store.row("positions", year, model, event, SECURITY)
        _, order = order_lot(store, year, model, signal, "buy")
        require(opening_qty == integer(pos_first, key, "closing_qty") == integer(pos_event, key, "opening_qty")
                == integer(pos_event, key, "closing_qty") == integer(right, key, side + "_closing_qty")
                == integer(order, key, "filled"), key, "количество на начисление расходится с журналом")
        require(claim == opening_qty * rate, key, "сумма права расходится с количеством и ставкой")
        first_mark, event_mark = (integer(row, key, "close_cents") for row in (pos_first, pos_event))
        require(first_mark == integer(order, key, "close_cents") and integer(pos_first, key, "opening_qty") == 0,
                key, "первая отметка расходится с полным модельным исполнением")
        quantities.append(opening_qty)
        earned.append(claim)
        prices.append((first_mark, event_mark))
        fees.append(integer(order, key, "fee_micro"))
        terms.append(paid_right(right, key, side, claim))
    require(prices[0] == prices[1] and terms[0] == terms[1], key, "цены или сроки различаются между книгами")
    first_mark, event_mark = prices[0]
    pay_close, available_open, first_cash_signal = terms[0]
    qty = quantities[0] - quantities[1]
    earned_gap = earned[0] - earned[1]
    fee_gap = fees[0] - fees[1]
    move = qty * (event_mark - first_mark) * CENT_MICRO
    c_first = control(store, year, "first_close", first)
    c_event = control(store, year, "before_second_signal", event)
    require(c_first["nav_diff_micro"] == -fee_gap and not any(c_first[name] for name in RUNNING_FIELDS[:2])
            and c_first[RUNNING_FIELDS[2]] == -fee_gap, key, "на первом закрытии разность не сводится к комиссии")
    require(tuple(c_event[name] for name in RUNNING_FIELDS) == (move, earned_gap, -fee_gap)
            and c_event["nav_diff_micro"] == move + earned_gap - fee_gap, key, "сумма на дату начисления расходится")
    require(earned_gap == integer(right, key, "earned_diff_micro"), key, "разность права расходится с принятой строкой")
    t_event = store.row("trace", year, PAIR, event)
    t_payment = store.row("trace", year, PAIR, pay_close)
    t_first = store.row("trace", year, PAIR, first)
    stock_gap = qty * first_mark * CENT_MICRO
    cash_gap = integer(t_first, key, "free_cash_diff_micro")
    require(cash_gap == -stock_gap - fee_gap and cash_gap + stock_gap == c_first["nav_diff_micro"],
            key, "первая разность кассы и стоимости бумаг расходится с NAV")
    require(integer(t_event, key, "open_diff_micro") == earned_gap and integer(t_event, key, "paid_diff_micro") == 0
            and integer(t_payment, key, "paid_diff_micro") == earned_gap and integer(t_payment, key, "earned_diff_micro") == 0
            and integer(t_payment, key, "open_diff_micro") == 0, key, "разность права и выплаты расходится с денежным журналом")
    return dict(year=year, pair=PAIR, security_id=SECURITY, first_date=first, accrual_date=event, pay_close=pay_close,
                available_open=available_open, first_cash_signal=first_cash_signal, qty_h=quantities[0], qty_m=quantities[1],
                qty_gap=qty, first_price_usd=Fraction(first_mark, 100), accrual_price_usd=Fraction(event_mark, 100),
                accrual_rate_usd=usd(rate), earned_h_usd=usd(earned[0]), earned_m_usd=usd(earned[1]), earned_diff_usd=usd(earned_gap),
                first_fee_h_usd=usd(fees[0]), first_fee_m_usd=usd(fees[1]), negative_first_fee_diff_usd=usd(-fee_gap),
                first_stock_diff_usd=usd(stock_gap), first_cash_diff_usd=usd(cash_gap),
                first_nav_diff_usd=usd(-fee_gap), accrual_price_move_diff_usd=usd(move),
                accrual_nav_diff_usd=usd(move + earned_gap - fee_gap), pay_day_earned_diff_usd=0, paid_diff_usd=usd(earned_gap),
                claim_source=f"claim_pairs/{year}/{PAIR}/{SECURITY}/{event}/dividends",
                first_control_source=f"checkpoints/{year}/{PAIR}/first_close", first_trace_source=f"trace/{year}/{PAIR}/{first}",
                accrual_control_source=f"checkpoints/{year}/{PAIR}/before_second_signal",
                pay_trace_source=f"trace/{year}/{PAIR}/{pay_close}")


def bool_field(row: dict, key: str, name: str) -> bool:
    value = field(row, key, name)
    require(value in ("True", "False"), f"{key}/{name}", "неверный логический признак")
    return value == "True"


def holding_groups(store, year: str) -> dict:
    grouped = defaultdict(dict)
    for (given, model, day, sid), row in store.table("positions").items():
        if given == year and model in MODELS:
            qty = integer(row, f"positions/{given}/{model}/{day}/{sid}", "closing_qty")
            require(qty >= 0, f"positions/{given}/{model}/{day}/{sid}", "отрицательное количество")
            if qty:
                grouped[day, model][sid] = qty
    return grouped


def yearly(store, year: str) -> dict:
    dates = anchors(store, year)
    holdings = holding_groups(store, year)
    rows = sorted((day, row) for (given, pair, day), row in store.table("trace").items() if (given, pair) == (year, PAIR))
    require(len(rows) == SESSIONS, f"trace/{year}/{PAIR}", "нет полного набора закрытий", status="UNKNOWN")
    first, end = dates["first_close"], dates["last_common_close"]
    require(rows[0][0] == first and rows[-1][0] == end, year, "дневные границы расходятся с контрольными")
    gap = total_paid = open_gap = 0
    running = [0, 0, 0]
    quantities_days = compositions_days = rights_days = cash_days = 0
    for day, row in rows:
        key = f"trace/{year}/{PAIR}/{day}"
        left, right = (integer(row, key, name) for name in ("left_nav_micro", "right_nav_micro"))
        changes = [integer(row, key, name) for name in DAILY_FIELDS]
        running = [old + change for old, change in zip(running, changes, strict=True)]
        require(left - right - gap == sum(changes) == integer(row, key, "daily_nav_diff_micro"), key,
                "разность дневного изменения не сходится")
        gap = left - right
        require(gap == integer(row, key, "nav_diff_micro") == integer(row, key, "reconstructed_nav_diff_micro")
                and integer(row, key, "residual_micro") == 0
                and running == [integer(row, key, name) for name in RUNNING_FIELDS], key,
                "накопленная разность не сходится")
        paid = integer(row, key, "paid_diff_micro")
        total_paid += paid
        open_gap += changes[1] - paid
        require(open_gap == integer(row, key, "open_diff_micro"), key, "не сошлись начисления, выплаты и открытый остаток")
        h, m = (holdings[day, model] for model in MODELS)
        q_changed, c_changed = h != m, h.keys() != m.keys()
        require(q_changed == bool_field(row, key, "quantities_different")
                and c_changed == bool_field(row, key, "composition_different"), key,
                "признаки количеств или состава расходятся с позициями")
        quantities_days += q_changed
        compositions_days += c_changed
        rights_days += bool_field(row, key, "rights_different")
        cash_days += integer(row, key, "free_cash_diff_micro") != 0
    point = control(store, year, "last_common_close", end)
    channels = store.row("channels", year, PAIR)
    pairs = store.row("pairs", year, PAIR)
    key = f"{year}/{PAIR}/{end}"
    require(gap == point["nav_diff_micro"] == integer(pairs, key, "nav_micro")
            and end == field(pairs, key, "through") == field(channels, key, "through"), key, "конечная сверка не совпала")
    require(running == [integer(pairs, key, "price_move_micro"), integer(pairs, key, "earned_micro"),
                        -integer(pairs, key, "fees_micro")], key, "годовые слагаемые расходятся с принятой парой")
    expected = dict(quantities_differences=quantities_days, composition_differences=compositions_days,
                    rights_differences=rights_days, free_cash_differences=cash_days, earned_diff_micro=running[1],
                    paid_diff_micro=total_paid, open_diff_micro=open_gap)
    require(all(integer(channels, key, name) == value for name, value in expected.items()), key,
            "годовые счетчики или права расходятся с принятыми каналами")
    h_book, m_book = (store.row("books", year, model) for model in MODELS)
    h_nav, m_nav = (integer(book, key, "nav_micro") for book in (h_book, m_book))
    require(h_nav - m_nav == gap and all(integer(book, key, "transitions") == len(rows) for book in (h_book, m_book)),
            key, "годовые счета расходятся с общей датой")
    later_targets, later_orders, signals = (integer(channels, key, name) for name in
                                           ("later_target_differences", "later_order_differences", "observed_signals"))
    target_changes = sum(row["targets_different"] == "True" and row["signal"] != dates["initial"] for _, row in rows)
    order_changes = sum(row["orders_different"] == "True" and row["signal"] != dates["initial"] for _, row in rows)
    require((later_targets, later_orders, signals) == (target_changes, order_changes, len({r["signal"] for _, r in rows})),
            key, "не совпали счетчики поздних сигналов")
    return dict(year=year, pair=PAIR, through=end, closings=len(rows), quantity_days=quantities_days,
                composition_days=compositions_days, rights_days=rights_days, cash_days=cash_days, observed_signals=signals,
                later_target_days=later_targets, later_order_days=later_orders, price_move_diff_usd=usd(running[0]),
                earned_diff_usd=usd(running[1]), paid_diff_usd=usd(total_paid), open_diff_usd=usd(open_gap),
                negative_fee_diff_usd=usd(running[2]), nav_diff_usd=usd(gap), h_nav_usd=usd(h_nav), m_nav_usd=usd(m_nav),
                residual_usd=0, trace_key=f"trace/{year}/{PAIR}/*", positions_key=f"positions/{year}/H|M/*",
                final_key=f"pairs/{year}/{PAIR}", channels_key=f"channels/{year}/{PAIR}")


def archive_scale(store, year: str) -> dict:
    comparison = store.row("comparison", year, PAIR)
    interval = store.row("intervals", year, PAIR, "6")
    key = f"{year}/{PAIR}"
    mean, threshold = (number(comparison, key, name) for name in ("mean_bp", "threshold_bp"))
    low, high = (number(interval, key, name) for name in ("exact_low_bp", "exact_high_bp"))
    mc_low, mc_high = (number(interval, key, name) for name in ("mc_low_bp", "mc_high_bp"))
    require(number(interval, key, "mean_bp") == mean and mc_low == number(comparison, key, "mc6_low_bp")
            and mc_high == number(comparison, key, "mc6_high_bp"), key, "сводка расходится с принятым интервалом")
    require(0 < mean < threshold and low <= 0 <= high and mc_low <= 0 <= mc_high, key,
            "принятый год не подтверждает заявленное описательное сравнение")
    return dict(year=year, pair=PAIR, mean_bp_per_month=mean, threshold_bp_per_month=threshold,
                exact_block_low_bp=low, exact_block_high_bp=high, mc_block_low_bp=mc_low, mc_block_high_bp=mc_high,
                block_months=6, positive_months=integer(comparison, key, "positive_months"),
                accepted_status=field(comparison, key, "effect"), comparison_key=f"comparison/{key}", interval_key=f"intervals/{key}/6")
