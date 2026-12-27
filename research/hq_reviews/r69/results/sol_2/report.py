from decimal import Decimal


BALANCES = ("cash_micro", "equity_micro", "pending_micro", "rights_micro", "nav_micro")


def balances(account):
    free = account["cash_micro"]
    equity = sum(q * account["marks_cents"][sid] * 10_000 for sid, q in account["stock"].items())
    pending = sum(row["amount_micro"] for row in account["unsettled"])
    rights = sum(row["amount_micro"] for row in account["rights"])
    nav = account["nav_micro"]
    assert free + equity + pending + rights == nav
    return dict(zip(BALANCES, (free, equity, pending, rights, nav), strict=True))


def reconciliations(records):
    initial = records[0]["request"]["account"]
    windows = {r["signal"] for r in records if r["kind"] == "decision"}
    seen = set()
    b = balances(initial)
    yield {"model": initial["model"], "signal": initial["date"], "date": initial["date"], "phase": "START",
           "joint_security_id": "", "quantity_before_joint": "", "quantity_after_joint": "", "joint_applied": "",
           "open_cash_micro": b["cash_micro"], "released_micro": 0, "paid_micro": 0, "price_micro": 0,
           "earned_micro": 0, "fee_micro": 0, "turnover_micro": 0, "before_stock_units": 0, "after_stock_units": 0,
           **{f"before_{k}": value for k, value in b.items()}, **{f"after_{k}": value for k, value in b.items()}}
    for row in records:
        if row["kind"] != "session":
            continue
        req, ans = row["request"], row["response"]
        start, end = req["account"], ans["advance"]["account"]
        advance, day, signal = ans["advance"], row["date"], row["signal"]
        a, b = balances(start), balances(end)
        first = signal not in seen
        assert signal in windows
        seen.add(signal)
        joint = ans.get("joint")
        dep = joint["dependency"] if joint else None
        phase = "JOINT" if dep else "WINDOW_OPEN" if first else "DAILY"
        released = sum(x["amount_micro"] for x in start["unsettled"] if x["release"] == day)
        before_cash = a["cash_micro"] + released
        buy = sum(fill["filled"] * fill["price_cents"] * 10_000 + fill["fee_micro"]
                  for fill in ans["market"]["fills"] if fill["filled"] > 0)
        assert b["cash_micro"] == before_cash - buy + advance["paid_micro"]
        assert b["nav_micro"] == a["nav_micro"] + advance["price_micro"] + advance["earned_micro"] - advance["cost_micro"]
        if first:
            assert start["date"] == signal
        yield {"model": row["model"], "signal": signal, "date": day, "phase": phase,
               "joint_security_id": dep["security_id"] if dep else "",
               "quantity_before_joint": dep["quantity"] if dep else "",
               "quantity_after_joint": end["stock"].get(dep["security_id"], 0) if dep else "",
               "joint_applied": dep["applied"] if dep else "",
               "open_cash_micro": before_cash, "released_micro": released, "paid_micro": advance["paid_micro"],
               "price_micro": advance["price_micro"], "earned_micro": advance["earned_micro"],
               "fee_micro": advance["cost_micro"], "turnover_micro": advance["turnover_micro"],
               "before_stock_units": sum(start["stock"].values()), "after_stock_units": sum(end["stock"].values()),
               **{f"before_{k}": value for k, value in a.items()}, **{f"after_{k}": value for k, value in b.items()}}


def year(rows):
    end = rows[-1]
    flows = {k: sum(row[k] for row in rows) for k in ("price_micro", "earned_micro", "fee_micro", "paid_micro", "turnover_micro")}
    delta = end["after_nav_micro"] - rows[0]["after_nav_micro"]
    assert delta == flows["price_micro"] + flows["earned_micro"] - flows["fee_micro"]
    return {**flows, "nav_change_micro": delta, "transitions": len(rows) - 1,
            "last_date": end["date"], "window_entries": sum(r["phase"] == "WINDOW_OPEN" for r in rows),
            "joint_dates": sum(r["phase"] == "JOINT" for r in rows),
            "closing": {k: end[f"after_{k}"] for k in BALANCES}}


def differences(a, b):
    overlaps = list(zip(a, b, strict=True))
    assert all(x["date"] == y["date"] for x, y in overlaps)
    extremal = {}
    for field in ("after_cash_micro", "after_nav_micro"):
        x, y = max(overlaps, key=lambda pair: abs(pair[0][field] - pair[1][field]))
        extremal[field] = {"date": x["date"], "signed_micro": x[field] - y[field],
                           "absolute_micro": abs(x[field] - y[field])}
    return extremal


def payments(records):
    sessions = [row for row in records if row["kind"] == "session"]
    next_open = {a["date"]: b["date"] for a, b in zip(sessions, sessions[1:])}
    paid = {(x["security_id"], x["origin"]): row["date"] for row in sessions for x in row["response"]["income"]["paid"]}
    result = []
    for row in sessions:
        begin = row["request"]["account"]
        end = row["response"]["advance"]["account"]
        for item in row["response"]["income"]["earned"]:
            if not item["amount_micro"]:
                continue
            sid, origin = item["security_id"], item["origin"]
            settled = paid.get((sid, origin))
            result.append({
                "model": row["model"], **item, "prior_quantity": begin["stock"][sid], "final_quantity": end["stock"].get(sid, 0),
                "after_exit": sid not in end["stock"], "joint": "joint" in row["response"],
                "calculated_payment_close": settled or "AFTER_HORIZON", "first_usable_open": next_open.get(settled, "UNKNOWN"),
                "actual_spendability": "UNKNOWN",
            })
    return result


def usd(micro, places=6):
    return format(Decimal(micro) / 1_000_000, f",.{places}f").replace(",", " ").replace(".", ",").replace("-", "−")


def chapter(models, spread, paid):
    e, c = models["E"], models["C"]
    cash, nav = spread["after_cash_micro"], spread["after_nav_micro"]
    first = min((row for row in paid if row["first_usable_open"] != "UNKNOWN"), key=lambda row: row["first_usable_open"])
    exit_right = next(r for r in paid if r["after_exit"])
    lines = [
        "## Независимость контрольных счетов и доступность денежных средств",
        "",
        "Два контрольных счета начинаются со 100 000 USD и нулевых позиций. E использует целые акции и целевое распределение по 5% капитала на каждый из 16 активных выпусков. C держит деньги без процентов. Календарь у обоих общий. Каждый следующий сигнал получает количества акций, свободную кассу, выручку в расчетах и права только от предыдущего закрытия своей книги",
        "",
        "До решения проверяются подписи состава и отметок сигнала. Полный пакет фиксируется до запроса среза исполнения. На особой дате обе стороны подтверждают один ключ и количество до событий. Начисление и цена принимаются только вместе. При отказе запись закрытия отсутствует, а последнее полное состояние сохраняется. Проверка журнала независимо проходит календарь каждой копии и сверяет записанные смены количества, выручку, права и движение кассы арифметически",
        "",
        "| Счет на 30.12.2020 | Переоценка, USD | Начисления, USD | Комиссии, USD | Касса, USD | NAV, USD |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for m, result in (("E", e), ("C", c)):
        sums = [result["price_micro"], result["earned_micro"], result["fee_micro"],
                result["closing"]["cash_micro"], result["closing"]["nav_micro"]]
        lines.append("| " + " | ".join([m, *(usd(value) for value in sums)]) + " |")
    lines += [
        "",
        f"В вымышленном опыте стоимость E изменилась на {usd(e['nav_change_micro'])} USD. Разница стоимости между счетами по модулю была наибольшей {nav['date']} и составила {usd(nav['absolute_micro'])} USD. Наибольшее различие свободной кассы достигло {usd(cash['absolute_micro'])} USD на {cash['date']}. Два независимых повторения на одинаковом вымышленном источнике дали одинаковые значения кассы и NAV на каждом закрытии",
        "",
        f"Первое положительное поступление в примере составило {usd(first['amount_micro'], 2)} USD. Оно добавлено к кассе на закрытии {first['calculated_payment_close']} и впервые доступно на открытии {first['first_usable_open']}. Право по {exit_right['security_id']} на {usd(exit_right['amount_micro'], 2)} USD начислено {exit_right['origin']} на входящие {exit_right['prior_quantity']} акций и сохранилось после полной продажи. В расчетном календаре его выплата пришлась на закрытие {exit_right['calculated_payment_close']}. На границе года E сохраняет {usd(e['closing']['rights_micro'], 2)} USD требований в NAV",
        "",
        "При контрольном удалении одного совместного события из обеих записей совпадение двух копий не заменило проверку календарной описи. Подмена будущего среза оставила более ранние записи неизменными и остановила расчет на зависимой дате. Эти проверки подтверждают согласованность модельного учета. Реальная дата зачисления, расходуемость денег, исполнение на бирже и результат годового сравнения E и C требуют отдельных подтверждений",
        "",
    ]
    return "\n".join(lines)
