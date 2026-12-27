from collections import defaultdict
from decimal import Decimal


CENT = 10_000
USD = 1_000_000
PARTS = ("nav", "cash", "pending", "rights", "equity")
FLOWS = ("price", "earned", "fees", "net", "released", "paid", "buy", "sell", "turnover")
COUNTS = ("buy_fills", "sell_fills", "buy_shares", "sell_shares")


def parts(account):
    observed = {
        "nav": account["nav_micro"],
        "cash": account["cash_micro"],
        "pending": sum(row["amount_micro"] for row in account["unsettled"]),
        "rights": sum(row["amount_micro"] for row in account["rights"]),
        "equity": sum(q * account["marks_cents"][sid] * CENT for sid, q in account["stock"].items()),
    }
    assert observed["nav"] == sum(observed[k] for k in PARTS if k != "nav")
    return observed


def movements(row):
    day, response = row["date"], row["response"]
    before = row["request"]["account"]
    advance = response["advance"]
    after = advance["account"]
    market = response["market"]
    buys = [x for x in market["fills"] if x["filled"] > 0]
    sells = [x for x in market["fills"] if x["filled"] < 0]
    buy = sum(x["filled"] * x["price_cents"] * CENT for x in buys)
    sell = sum(-x["filled"] * x["price_cents"] * CENT for x in sells)
    buy_fee = sum(x["fee_micro"] for x in buys)
    sell_fee = sum(x["fee_micro"] for x in sells)
    released = sum(x["amount_micro"] for x in before["unsettled"] if x["release"] == day)
    price = sum(q * (market["prices_cents"][sid] - before["marks_cents"][sid]) * CENT
                for sid, q in before["stock"].items())
    paid = sum(x["amount_micro"] for x in response["income"]["paid"])
    earned = sum(x["amount_micro"] for x in response["income"]["earned"])
    fees = buy_fee + sell_fee
    expected = {"nav": price + earned - fees, "cash": released + paid - buy - buy_fee,
                "pending": sell - sell_fee - released, "rights": earned - paid,
                "equity": price + buy - sell}
    old, new = parts(before), parts(after)
    assert {k: new[k] - old[k] for k in PARTS} == expected
    assert (price, earned, paid, fees, buy + sell) == (
        advance["price_micro"], advance["earned_micro"], advance["paid_micro"],
        advance["cost_micro"], advance["turnover_micro"])
    return {"price": price, "earned": earned, "fees": fees, "net": expected["nav"],
            "released": released, "paid": paid, "buy": buy, "sell": sell, "turnover": buy + sell,
            "buy_fills": len(buys), "sell_fills": len(sells), "buy_shares": sum(x["filled"] for x in buys),
            "sell_shares": sum(-x["filled"] for x in sells)}


def window_report(fixture):
    grouped = defaultdict(list)
    for row in fixture.log:
        if row["kind"] in ("decision", "session"):
            grouped[row["signal"]].append(row)
    for signal, rows in grouped.items():
        decision, *sessions = rows
        assert decision["kind"] == "decision" and all(x["kind"] == "session" for x in sessions)
        opening = decision["request"]["account"]
        end = sessions[-1]["response"]["advance"]["account"]
        records = [movements(row) for row in sessions]
        totals = {k: sum(row[k] for row in records) for k in FLOWS + COUNTS}
        first_parts, last_parts = parts(opening), parts(end)
        assert last_parts["nav"] - first_parts["nav"] == totals["net"]
        packet = decision["packet"]
        targets = sum(max(0, target["shares"] - opening["stock"].get(sid, 0))
                      for sid, target in packet["targets"].items())
        ordered = sum(max(0, order["change"]) for order in packet["orders"])
        assert ordered <= targets
        yield {
            "model": fixture.model, "calendar": fixture.profile, "signal": signal,
            "first_session": sessions[0]["date"], "last_session": sessions[-1]["date"],
            "transitions": len(sessions), "decision_sha256": decision["packet_sha256"],
            "window_sha256": sessions[-1]["sha256"], "orders": len(packet["orders"]),
            "reserve_micro": packet["reserve_micro"],
            "reserve_before_cash_cut_micro": packet["evidence"]["reserve_before_cash_cut_micro"],
            "buy_cash_factor": packet["evidence"]["buy_cash_factor"],
            "buy_shares_target": targets, "buy_shares_ordered": ordered,
            "buy_shares_cut": targets - ordered,
            **{f"open_{k}_micro": first_parts[k] for k in PARTS},
            **{f"end_{k}_micro": last_parts[k] for k in PARTS},
            **{f"{k}_micro": totals[k] for k in FLOWS},
            **{k: totals[k] for k in COUNTS},
            "pending_release_unknown": sum(x["release"] is None for x in end["unsettled"]),
            "stock_over_80_days": sum(row["response"]["advance"]["stock_over_80"] for row in sessions),
            "issue_over_10_days": sum(bool(row["response"]["advance"]["issues_over_10"]) for row in sessions),
        }


def comparison(windows):
    baseline = {(row["model"], row["signal"]): row for row in windows if row["calendar"] == "standard"}
    for b in (row for row in windows if row["calendar"] == "delayed"):
        a = baseline[b["model"], b["signal"]]
        assert (a["first_session"], a["last_session"]) == (b["first_session"], b["last_session"])
        columns = ["open_nav_micro", *(f"end_{k}_micro" for k in PARTS),
                   *(f"{k}_micro" for k in FLOWS), *COUNTS, "buy_shares_cut"]
        delta = {f"delta_{k}": b[k] - a[k] for k in columns}
        assert delta["delta_end_nav_micro"] - delta["delta_open_nav_micro"] == delta["delta_net_micro"]
        assert delta["delta_net_micro"] == delta["delta_price_micro"] + delta["delta_earned_micro"] - delta["delta_fees_micro"]
        yield {"model": b["model"], "signal": b["signal"], "month_end": b["last_session"], **delta,
               "fee_effect_micro": -delta["delta_fees_micro"]}


def exposures(standard, delayed):
    """Вклад различий во входящих количествах при одном движении цены"""
    left = [row for row in standard.log if row["kind"] == "session"]
    right = [row for row in delayed.log if row["kind"] == "session"]
    total = defaultdict(lambda: {"delta_share_days": 0, "different_days": 0, "price_effect_micro": 0})
    for a, b in zip(left, right, strict=True):
        assert a["date"] == b["date"]
        old_a, old_b = a["request"]["account"], b["request"]["account"]
        end_a = a["response"]["market"]["prices_cents"]
        end_b = b["response"]["market"]["prices_cents"]
        assert all(end_a[sid] == end_b[sid] for sid in end_a.keys() & end_b.keys())
        price_a, price_b = old_a["marks_cents"], old_b["marks_cents"]
        assert all(price_a[sid] == price_b[sid] for sid in price_a.keys() & price_b.keys())
        closes, opens = end_a | end_b, price_a | price_b
        for sid in old_a["stock"].keys() | old_b["stock"].keys():
            diff = old_b["stock"].get(sid, 0) - old_a["stock"].get(sid, 0)
            move = closes[sid] - opens[sid]
            row = total[sid]
            row["delta_share_days"] += diff
            row["different_days"] += bool(diff)
            row["price_effect_micro"] += diff * move * CENT
    return [{"security_id": sid, **row} for sid, row in sorted(total.items())]


def usd(amount):
    return f"{Decimal(amount) / USD:,.6f}".replace(",", " ").replace(".", ",")


def section(windows, deltas, exposure, final):
    e = [r for r in deltas if r["model"] == "E"]
    difference = e[-1]["delta_end_nav_micro"]
    price = sum(r["delta_price_micro"] for r in e)
    rights = sum(r["delta_earned_micro"] for r in e)
    fee = sum(r["fee_effect_micro"] for r in e)
    assert difference == price + rights + fee
    assert price == sum(x["price_effect_micro"] for x in exposure)
    cases = {(row["model"], row["calendar"]): row for row in final}
    lines = [
        "## Свободная касса и стоимость портфеля при задержке расчетов",
        "",
        "Два контрольных счета открылись с 100 000 USD и нулевыми позициями. E планировал по 5% капитала в 16 бумагах до округления и ограничения по свободной кассе. C держал деньги без процентов. На 252 вымышленных сессиях цены и события были общими для двух календарей. В первом выручка освобождалась на третьем открытии после продажи, во втором - еще через 63 сессии. Новые сделки оплачивались только свободными деньгами. Погашение права на выплату увеличивало кассу на закрытии, а начисление права увеличивало стоимость счета на дату начисления",
        "",
        "Стоимость счета на закрытии, NAV, равна сумме денег, ожидаемой чистой выручки по продажам, начисленных прав и рыночной стоимости акций. Переоценка дня равна сумме произведений входящего количества на изменение цены с предыдущего закрытия. Из нее, новых начислений и комиссии складывается изменение NAV. Освобождение выручки и выплаты перемещают суммы между строками баланса",
        "",
        "| Счет и календарь | Касса, USD | Выручка в очереди, USD | Права, USD | Акции, USD | NAV, USD |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for model, profile, label in (("E", "standard", "E, обычный"), ("E", "delayed", "E, с задержкой"),
                                  ("C", "standard", "C, обычный"), ("C", "delayed", "C, с задержкой")):
        balance = parts(cases[model, profile]["account"])
        cells = " | ".join(usd(balance[k]) for k in ("cash", "pending", "rights", "equity", "nav"))
        lines.append(f"| {label} | {cells} |")
    lines += [
        "",
        f"При одной конечной цене каждого выпуска NAV счета E с задержкой оказался выше на {usd(difference)} USD. В разности конечных NAV вклад переоценки равен {usd(price)} USD, начисленных прав {usd(rights)} USD, комиссий {usd(fee)} USD. Счет C остался на 100 000 USD в обоих календарях. Эффект количества и срока удержания вошел в переоценку через входящие позиции каждого дня. Комиссии рассчитаны по совершенным в опыте сделкам по ставке 3 б.п. от их номинала",
        "",
        "| Сигнал | Касса обычная, USD | Касса с задержкой, USD | Очередь с задержкой, USD | Покупки до ограничения, акций | Подано с ограничением, акций |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    base = {r["signal"]: r for r in windows if r["model"] == "E" and r["calendar"] == "standard"}
    cuts = [r for r in windows if r["model"] == "E" and r["calendar"] == "delayed" and r["buy_shares_cut"]]
    for row in cuts:
        signal = row["signal"]
        lines.append(f"| {signal} | {usd(base[signal]['open_cash_micro'])} | {usd(row['open_cash_micro'])} | "
                     f"{usd(row['open_pending_micro'])} | {row['buy_shares_target']} | {row['buy_shares_ordered']} |")
    purchased = sum(r["delta_buy_shares"] for r in e)
    fills = sum(r["delta_buy_fills"] + r["delta_sell_fills"] for r in e)
    turnover = sum(r["delta_turnover_micro"] for r in e)
    top = max(exposure, key=lambda row: abs(row["price_effect_micro"]))
    last = cases["E", "delayed"]
    pending_count = sum(x["release"] is None for x in last["account"]["unsettled"])
    lines += [
        "",
        f"Длительная блокировка денег сократила заявки на двух датах. Изменение за весь период составило {purchased} акций в исполненных покупках, {fills} в числе исполнений по бумагам и {usd(turnover)} USD в обороте. Наибольший по модулю вклад в переоценку дал выпуск {top['security_id']} с {usd(top['price_effect_micro'])} USD. Если сложить входящее количество этого выпуска за каждый день, разность между календарями равна {top['delta_share_days']} акций. В конце опыта {pending_count} сумм ожидаемой выручки оставались в счете, а даты их доступности за наблюдаемым календарем остались неизвестными",
        "",
        "Небольшой выигрыш стоимости при меньшей кассе возник на заданной траектории вымышленных цен. Он показывает, что календарь расчетов меняет допустимый следующий пакет и через него риск удержания. Доходность контролей на рынке США остается неизвестной",
        "",
    ]
    return "\n".join(lines)
