from decimal import Decimal

import experiment


BALANCES = ("cash_micro", "stock_micro", "pending_micro", "rights_micro", "nav_micro")
FLOWS = ("price_micro", "earned_micro", "cost_micro", "paid_micro", "turnover_micro")


def balances(account):
    free = account["cash_micro"]
    stock = sum(q * account["marks_cents"][sid] * 10_000 for sid, q in account["stock"].items())
    pending = sum(row["amount_micro"] for row in account["unsettled"])
    rights = sum(row["amount_micro"] for row in account["rights"])
    nav = account["nav_micro"]
    assert free + stock + pending + rights == nav
    return dict(zip(BALANCES, (free, stock, pending, rights, nav), strict=True))


def account_rows(rows):
    initial = rows[0]["request"]["account"]
    assert balances(initial) == dict(zip(BALANCES, (100_000_000_000, 0, 0, 0, 100_000_000_000), strict=True))
    yield {"model": initial["model"], "date": initial["date"], **balances(initial)}
    for row in rows:
        if row["kind"] != "session":
            continue
        advance = row["response"]["advance"]
        end = advance["account"]
        start = row["request"]["account"]
        assert end["nav_micro"] == start["nav_micro"] + advance["price_micro"] + advance["earned_micro"] - advance["cost_micro"]
        yield {"model": end["model"], "date": end["date"], **balances(end)}


def changes(control, comparison):
    model = control[0]["model"]
    a = [r for r in control if r["kind"] == "decision"]
    b = [r for r in comparison if r["kind"] == "decision"]
    both = [(current, old) for current, old in zip(a, b, strict=True)]
    assert all(x["signal"] == y["signal"] for x, y in both)
    first_state = next((x["signal"] for x, y in both if x["request"]["account"] != y["request"]["account"]), None)
    first_orders = None
    for x, y in both:
        current, previous = x["packet"], y["packet"]
        if any(current[k] != previous[k] for k in ("targets", "orders", "reserve_micro")):
            ordered, old_orders = ({r["security_id"]: r["change"] for r in p["orders"]} for p in (current, previous))
            first_orders = {"signal": x["signal"],
                            "changed_orders": {sid: {"with_events": ordered.get(sid, 0), "without_events": old_orders.get(sid, 0)}
                                               for sid in sorted(ordered.keys() | old_orders.keys())
                                               if ordered.get(sid, 0) != old_orders.get(sid, 0)},
                            "with_events_reserve_micro": current["reserve_micro"],
                            "without_events_reserve_micro": previous["reserve_micro"]}
            break
    full, base = ([r for r in rows if r["kind"] == "session"] for rows in (control, comparison))
    assert len(full) == len(base) == 252
    for x, y in zip(full, base, strict=True):
        assert x["date"] == y["date"]
        prices_a, prices_b = (r["response"]["market"]["prices_cents"] for r in (x, y))
        assert all(prices_a[k] == prices_b[k] for k in prices_a.keys() & prices_b.keys())
    flows = [{k: sum(row["response"]["advance"][k] for row in rows) for k in FLOWS} for rows in (full, base)]
    f = full[-1]["response"]["advance"]["account"]
    g = base[-1]["response"]["advance"]["account"]
    delta = {k: flows[0][k] - flows[1][k] for k in FLOWS}
    new_balance, old_balance = balances(f), balances(g)
    assert f["nav_micro"] - g["nav_micro"] == delta["price_micro"] + delta["earned_micro"] - delta["cost_micro"]
    return {"model": model, "first_changed_signal_state": first_state, "first_changed_decision": first_orders,
            "with_events": new_balance, "without_events": old_balance,
            "delta_balance": {k: new_balance[k] - old_balance[k] for k in BALANCES},
            "delta_flows": delta, "closing_rights": f["rights"], "common_used_prices": "IDENTICAL"}


def event_rows(rows, days):
    paid = {}
    for row in rows:
        if row["kind"] == "session":
            for item in row["response"]["income"]["paid"]:
                paid[item["security_id"], item["origin"]] = row["date"]
    for row in rows:
        if row["kind"] != "session" or "joint" not in row["response"]:
            continue
        answer = row["response"]
        joint = answer["joint"]
        pair, dependency = joint["pair"], joint["dependency"]
        date, sid, quantity = (dependency[k] for k in ("date", "security_id", "quantity"))
        earned = [r["amount_micro"] for r in answer["income"]["earned"] if (r["security_id"], r["origin"]) == (sid, date)]
        payment = paid.get((sid, date))
        spent = "INAPPLICABLE" if quantity == 0 else "UNKNOWN"
        if payment is not None and days.index(payment) + 1 < len(days):
            spent = days[days.index(payment) + 1]
        yield {"model": row["model"], **dependency, "earned_micro": sum(earned),
               "planned_date": pair["changes"]["event"]["scheduled_date"] if quantity else "INAPPLICABLE",
               "model_payment_close": payment or ("AFTER_HORIZON" if quantity else "INAPPLICABLE"),
               "first_model_spend": spent, "source_price_status": pair["original"]["close"]["admissible"],
               "source_right_status": pair["original"]["event"]["usability"],
               "effective_price_cents": answer["market"]["prices_cents"].get(sid, "UNUSED"),
               "actual_spendability": "UNKNOWN"}


def payment_example(rows):
    signal, following = "2020-06-30", "2020-07-01"
    current = experiment.decision(rows, signal)["request"]["account"]
    receipt = next(item for item in current["rights"] if (item["security_id"], item["origin"]) == ("SYN.016", "2020-06-05"))
    assert receipt["planned"] == "2020-07-13"
    next_open_release = sum(x["amount_micro"] for x in current["unsettled"] if x["release"] == following)
    before = balances(current)
    moved = receipt["amount_micro"]
    return {"signal": signal, "next_open": following, "security_id": receipt["security_id"], "origin": receipt["origin"],
            "planned_close": receipt["planned"], "hypothetical_close": signal,
            "amount_micro": moved, "scheduled_open_cash_micro": current["cash_micro"] + next_open_release,
            "hypothetical_open_cash_micro": current["cash_micro"] + next_open_release + moved,
            "scheduled_eod_rights_micro": before["rights_micro"],
            "hypothetical_eod_rights_micro": before["rights_micro"] - moved,
            "scheduled_signal_nav_micro": before["nav_micro"], "hypothetical_signal_nav_micro": before["nav_micro"],
            "positions_and_prices": "FIXED", "hypothetical_scope": "SYNTHETIC_PRO_FORMA"}


def usd(micros, digits=6):
    return format(Decimal(micros) / 1_000_000, f",.{digits}f").replace(",", " ").replace(".", ",")


def chapter(summaries, events, alternate):
    e, c = summaries["E"], summaries["C"]
    old, new = e["without_events"], e["with_events"]
    change = e["delta_flows"]
    first = e["first_changed_decision"]
    first_event = next(r for r in events if r["model"] == "E" and r["date"] == "2020-01-08")
    lines = [
        "## Независимые счета и доступность денежных выплат",
        "",
        "В вымышленном опыте оба счета открываются с 100 000 USD и нулевыми позициями. E задает целевые доли 16 активных выпусков по 5% до округления, затем ограничивает покупки свободной кассой. C оставляет весь капитал в деньгах без процентов. На общем календаре у каждого счета свои заявки и очереди выручки и прав. На каждой из 252 сессий размер права определяется количеством акций до событий и сделок",
        "",
        "Стоимость счета на закрытии складывается из свободной кассы, акций по ценам закрытия, выручки в очереди расчетов и непогашенных прав. Изменение стоимости за день равно переоценке входящих акций плюс новые права минус комиссии. Перечисление ранее начисленного права в кассу меняет ее доступность без изменения стоимости. Выручка по продаже входит в доступную сумму только на своем открытии расчетов, а дивиденд после выплаты на закрытии можно расходовать с последующей сессии",
        "",
        "| Счет на 30.12.2020 | Касса, USD | Акции, USD | Выручка в очереди, USD | Права, USD | Стоимость, USD |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for label, state in (("E с тремя событиями", new), ("E без трех событий", old),
                         ("C с тремя событиями", c["with_events"]), ("C без трех событий", c["without_events"])):
        lines.append("| " + " | ".join([label, *[usd(state[k]) for k in BALANCES]]) + " |")
    lines += [
        "",
        f"На общих вымышленных ценах три дополнительных события увеличили конечную стоимость E на {usd(e['delta_balance']['nav_micro'])} USD. Начисленные права за период выросли на {usd(change['earned_micro'])} USD. Из-за перемены количеств переоценка уменьшилась на {usd(-change['price_micro'])} USD, а комиссии выросли на {usd(change['cost_micro'])} USD. Первое изменение сохраненного пакета произошло на сигнале {first['signal']}. До него право от 8 января на {first_event['quantity']} акций принесло {usd(first_event['earned_micro'], 2)} USD. Новый пакет добавил покупку одной акции SYN.000 и убрал продажу одной акции SYN.004",
        "",
        f"Например, право по SYN.016, начисленное 5 июня, составило {usd(alternate['amount_micro'], 2)} USD. В исходном календаре его выплата запланирована на закрытии 13 июля. При тех же ценах и позициях перевод этой суммы в кассу на закрытии 30 июня увеличил бы доступную сумму на открытии 1 июля с {usd(alternate['scheduled_open_cash_micro'])} до {usd(alternate['hypothetical_open_cash_micro'])} USD. Стоимость счета на сигнале в обоих случаях равна {usd(alternate['scheduled_signal_nav_micro'])} USD. Пример показывает перенос одной суммы между строками баланса при неизменных пакетах",
        "",
        f"К концу горизонта у E осталось {usd(new['rights_micro'], 2)} USD в правах с датой выплаты 8 января 2021 года. Из них {usd(new['rights_micro'] - old['rights_micro'], 2)} USD возникли из дополнительного декабрьского события. У C по всем трем событиям остаток был нулевым, поэтому ни цена, ни ставка этих событий не меняли счет. Его капитал сохранился на 100 000 USD во всех 252 переходах",
        "",
        "Полнота проверена по датам решений, ежедневным переходам, ключам трех совместных событий и повторной проводке. Когда из обеих копий журнала C удалили событие 8 января, одинаковые итоговые хеши и стоимость сохранились между копиями, а сверка с ожидаемым событием выявила пропуск. Это учетная проверка на вымышленных входах. Рыночное сравнение двух политик и распределение годового риска требуют отдельно допущенных данных и траекторий",
        "",
    ]
    return "\n".join(lines)
