from decimal import Decimal
from fractions import Fraction

from adapter import BOOKS, BP, PAIRS, RATES, START, binding, failure, need


def fraction(value):
    return "INF" if value is None else str(value)


def endpoints(data):
    return {m: binding(data["requirements"][m]) for m in BOOKS}


def shared_bound(limits):
    available = [c for c in limits.values() if c is not None]
    return min(available, key=lambda x: (x.limit, x.when, x.model), default=None)


def encode_affine(prefix, line):
    if line is None:
        return {f"{prefix}_0_micro": "NOT_APPLICABLE", f"{prefix}_per_bp_micro": "NOT_APPLICABLE"}
    return {f"{prefix}_0_micro": line.zero_micro, f"{prefix}_per_bp_micro": line.per_bp_micro}


def cash_output(data):
    for model in BOOKS:
        for row in data["accounts"][model]:
            yield {
                **{k: row[k] for k in ("model", "date", "recorded_cash_micro", "recorded_pending_micro", "buy_micro",
                                       "sell_micro", "release_micro", "paid_micro", "cum_buy_micro",
                                       "cum_released_sell_micro", "cum_paid_micro")},
                **encode_affine("cash", row["cash"]), **encode_affine("pending", row["pending"]),
                **encode_affine("opening", row["opening"]),
                **{f"cash_at_{k}bp_micro": row["cash"].at(k) for k in RATES},
                **{f"pending_at_{k}bp_micro": row["pending"].at(k) for k in RATES},
            }


def order_output(data):
    for order in data["orders"]:
        base = order["fee_per_bp_micro"]
        yield {**order, **{f"fee_at_{k}bp_micro": base * k for k in RATES}}


def capacity_output(data):
    for model in BOOKS:
        by_day = {row["date"]: row for row in data["accounts"][model]}
        tape = data["requirements"][model]
        for signal, c in data["reserves"][model].items():
            execution = data["batches"][model, signal]["execution"]
            snapshot, first = (by_day[d] for d in (signal, execution))
            to_signal = [one for one in tape if one.when <= c.when]
            to_execution = [one for one in tape if one.date <= execution]
            prefix, package = binding(to_signal), binding(to_execution)
            yield {
                "model": model, "signal": signal, "execution": execution,
                "recorded_cash_micro": snapshot["recorded_cash_micro"],
                "buy_cost_basis_micro": snapshot["cum_buy_micro"],
                "released_sell_cost_basis_micro": snapshot["cum_released_sell_micro"],
                "gross_pending_micro": snapshot["pending"].zero_micro,
                "buy_execution_micro": first["buy_micro"], "sell_execution_micro": first["sell_micro"],
                "release_on_execution_micro": first["release_micro"], "paid_on_execution_micro": first["paid_micro"],
                **encode_affine("signal_cash", c.available), **encode_affine("limit_reserve", c.required),
                **encode_affine("execution_opening", first["opening"]),
                "signal_limit_bp_exact": fraction(c.limit),
                "prefix_limit_bp_exact": fraction(prefix.limit if prefix else None),
                "through_execution_limit_bp_exact": fraction(package.limit if package else None),
                "prefix_binding": prefix.key if prefix else "NONE",
                "through_execution_binding": package.key if package else "NONE",
                **{f"signal_cash_at_{r}bp_micro": c.available.at(r) for r in RATES},
                **{f"limit_reserve_at_{r}bp_micro": c.required.at(r) for r in RATES},
                **{f"margin_at_{r}bp_micro": c.margin(r) for r in RATES},
                **{f"prefix_at_{r}bp": "STOP" if failure(to_signal, r) else "PASS" for r in RATES},
            }


def witness(constraints, limit):
    if not limit:
        return {"interval_bp": "[0,+INF)", "upper_bp_exact": "INF", "binding": "NONE"}
    at = limit.limit
    after = at + Fraction(1, BP)
    tied = failure(constraints, at)
    broken = failure(constraints, after)
    need(tied is None and broken is not None and limit.margin(at) == 0 and limit.margin(after) < 0,
         limit.key, "Граница не подтверждена двумя ставками")

    def at_rate(rate, failed):
        cash, obligation, headroom = (limit.available.at(rate), limit.required.at(rate), limit.margin(rate))
        return {"rate_bp": rate, "rate_bp_exact": str(rate), "cash_micro": cash, "cash_micro_exact": str(cash),
                "required_micro": obligation, "required_micro_exact": str(obligation),
                "margin_micro": headroom, "margin_micro_exact": str(headroom), "status": "STOP" if failed else "PASS",
                "first_failed": failed.key if failed else "NONE"}

    return {"interval_bp": f"[0,{at}]", "upper_bp": at, "upper_bp_exact": str(at), "binding": limit.key,
            "at_boundary": at_rate(at, tied), "beyond_boundary": at_rate(after, broken)}


def capacity_summary(data, limits):
    common = [c for group in data["requirements"].values() for c in group]
    return {"common": witness(sorted(common, key=lambda c: (c.when, c.model)), shared_bound(limits)),
            "books": {m: witness(data["requirements"][m], limits[m]) for m in BOOKS}}


def amounts(prefix, micro):
    return {f"{prefix}_micro": micro, f"{prefix}_usd": Fraction(micro, 1_000_000),
            f"{prefix}_pct_initial": Fraction(100 * micro, START)}


def fees_output(data):
    for m in BOOKS:
        src, constraints = data["totals"][m], data["requirements"][m]
        last = data["accounts"][m][-1]
        for rate in RATES:
            buy, sell = (src[k] // BP * rate for k in ("buy_micro", "sell_micro"))
            total = buy + sell
            stopped = failure(constraints, rate)
            failed_reserve = failure(data["reserves"][m].values(), rate)
            yield {
                "model": m, "rate_bp": rate, "submitted": src["submitted"], "filled": src["filled"],
                "rejected": src["submitted"] - src["filled"],
                **amounts("buy_fee", buy), **amounts("sell_fee", sell), **amounts("total_fee", total),
                **amounts("fee_change_from_3bp", total - src["commission_micro"]),
                "fixed_flow_end_cash_micro": last["cash"].at(rate),
                "fixed_flow_end_pending_micro": last["pending"].at(rate),
                "algebra_status": "OK", "reserve_status": "STOP" if failed_reserve else "PASS",
                "all_cash_constraints_status": "STOP" if stopped else "PASS",
                "first_inadmissible_signal": failed_reserve.date if failed_reserve else "NONE",
                "first_cash_failure": stopped.key if stopped else "NONE",
                "adaptive_path_status": "OBSERVED_CONDITIONAL_3BP" if rate == 3 else "UNKNOWN",
            }


def pair_output(data, limits, fees):
    fees = {(row["model"], row["rate_bp"]): row for row in fees}
    joint = shared_bound(limits)
    for left, right in PAIRS:
        a, b = data["totals"][left], data["totals"][right]
        label = f"{left}-{right}"
        price, rights = (a[k] - b[k] for k in ("price_micro", "earned_micro"))
        pref = price + rights
        slope = (a["buy_micro"] + a["sell_micro"] - b["buy_micro"] - b["sell_micro"]) // BP
        bound = shared_bound({left: limits[left], right: limits[right]})
        if slope:
            rate_equal = Fraction(pref, slope)
            if rate_equal < 0:
                root_status = "NEGATIVE_RATE"
            elif joint and rate_equal > joint.limit:
                root_status = "OUTSIDE_COMMON_CAPACITY"
            else:
                root_status = "INSIDE_COMMON_CAPACITY"
            pair_feasible = rate_equal >= 0 and (bound is None or rate_equal <= bound.limit)
            root = str(rate_equal)
        else:
            root_status = "ALL_RATES_EQUAL" if pref == 0 else "NO_EQUALITY"
            root = "ALL" if pref == 0 else "NONE"
            pair_feasible = pref == 0
        need(pref - 3 * slope == a["end_nav_micro"] - b["end_nav_micro"], label, "Разложение разности NAV при 3 б.п. не замкнулось")
        for rate in RATES:
            fee_gap = fees[left, rate]["total_fee_micro"] - fees[right, rate]["total_fee_micro"]
            need(fee_gap == rate * slope, label, "Разность комиссий расходится с номиналом")
            yield {
                "pair": label, "rate_bp": rate,
                **amounts("price_gap", price), **amounts("rights_gap", rights),
                **amounts("fee_effect", -fee_gap), **amounts("fixed_total_gap", pref - fee_gap),
                "fee_gap_per_bp_micro": slope, "equal_rate_bp_exact": root,
                "equal_rate_bp": rate_equal if slope else root,
                "equal_rate_status": root_status, "equal_rate_pair_fundable": pair_feasible,
                "pair_limit_bp_exact": fraction(bound.limit if bound else None),
                "common_limit_bp_exact": fraction(joint.limit if joint else None),
                "algebra_status": "OK",
                "pair_reserve_status": "PASS" if all(fees[m, rate]["reserve_status"] == "PASS" for m in (left, right)) else "STOP",
                "common_reserve_status": "PASS" if all(fees[m, rate]["reserve_status"] == "PASS" for m in BOOKS) else "STOP",
                "adaptive_path_status": "OBSERVED_CONDITIONAL_3BP" if rate == 3 else "UNKNOWN",
            }


def verify_control(data, published, pairs):
    for model in BOOKS:
        actual = data["totals"][model]
        source = published["accounts"][model]
        for name, value in actual.items():
            need(value == source[name], f"measures.json/{model}/{name}", "Не совпала закрепленная годовая сумма")
        need(source["unattributed_micro"] == 0 and source["transitions"] == len(data["dates"]) - 1
             and source["end"] == data["dates"][-1], f"measures.json/{model}", "Контроль относится к другому горизонту")
    for row in pairs:
        if row["rate_bp"] != 3:
            continue
        name = row["pair"]
        source = published["pairs"][name]
        for a, b in (("price_gap_micro", "price_gap_micro"), ("rights_gap_micro", "earned_gap_micro"),
                     ("fee_effect_micro", "commission_effect_micro"), ("fixed_total_gap_micro", "final_nav_gap_micro")):
            need(row[a] == source[b], f"measures.json/{name}/{b}", "Разность расходится с закрепленным контролем")


def example(data, cap):
    model, signal = cap.model, cap.date
    execution = data["batches"][model, signal]["execution"]
    keys = [r for r in data["orders"] if r["model"] == model and r["signal"] == signal]
    dates = {r["release"] for r in keys if r["filled"] < 0}
    need(len(dates) == 1, cap.key, "Для примера требуется единая сохраненная дата расчетов")
    release = next(iter(dates))
    by_day = {r["date"]: r for r in data["accounts"][model]}
    observed = by_day[execution]
    items = []
    for f in (3, 10):
        cash = cap.available.at(f)
        reserve = cap.required.at(f)
        purchase = observed["buy_micro"]
        proceeds = observed["sell_micro"]
        purchase_fee = purchase * f // BP
        sale_fee = proceeds * f // BP
        items.append({"rate_bp": f, "signal_cash_micro": cash, "limit_reserve_micro": reserve,
                      "signal_margin_micro": cash - reserve, "execution_open_cash_micro": observed["opening"].at(f),
                      "buy_micro": purchase, "buy_fee_micro": purchase_fee, "sell_gross_micro": proceeds,
                      "sell_fee_micro": sale_fee, "sell_net_release_micro": proceeds - sale_fee,
                      "execution_end_cash_micro": observed["cash"].at(f), "execution_pending_micro": observed["pending"].at(f),
                      "release_open_cash_micro": by_day[release]["opening"].at(f)})
    return {"model": model, "signal": signal, "execution": execution, "release": release, "limit_bp_exact": str(cap.limit),
            "gross_limit_micro": cap.required.zero_micro, "paid_at_execution_close_micro": observed["paid_micro"], "rows": items}


def usd(micro, places=2):
    amount = Decimal(micro.numerator) / Decimal(micro.denominator) if isinstance(micro, Fraction) else Decimal(micro)
    return format(amount / 1_000_000, f",.{places}f").replace(",", " ").replace(".", ",").replace("-", "−")


def fmt(value, places):
    return format(value, f".{places}f").replace(".", ",").replace("-", "−")


def chapter(limits, fees, pairs, sample):
    book = {(r["model"], r["rate_bp"]): r for r in fees}
    chosen = {(r["pair"], r["rate_bp"]): r for r in pairs}
    a, b = sample["rows"]
    bm3, bm10 = (chosen["B-M", q] for q in (3, 10))
    common = shared_bound(limits)
    start = [
        "## Комиссия и доступность кассы для сохраненных пакетов",
        "",
        "Книги B, H и M сравниваются на 252 переходах с 31 декабря 2019 года по 30 декабря 2020 года. На сохраненном условном пути комиссия составляла 3 б.п. с каждой стороны. Для оценки затрат использованы те же условные цены и 409 исполнений из 431 поданной заявки. Ставка 10 б.п. соответствует основному допущению исследования. Комиссии отказанных заявок равны нулю, но перед исполнением лимитный резерв включает все поданные покупки",
        "",
        "Обозначим ставку в б.п. через f. На закрытии касса равна стартовым деньгам плюс уже выплаченные дивиденды минус накопленный номинал покупок с комиссией плюс номинал только освобожденной выручки за вычетом комиссии. Продажа увеличивает расчетную очередь до открытия в указанную дату. Выплата на данном закрытии не финансирует покупки на той же сессии. При f = 3 эта формула точно воспроизвела кассу и очередь на всех 756 закрытиях. При любой ставке обе суммы выражаются как линейные функции f. Для нового пакета касса на сигнале должна покрывать сумму поданных покупок по лимитам, умноженную на (1 + f / 10 000)",
        "",
        "| Счет | Комиссия 3 б.п., USD | Комиссия 10 б.п., USD | Верхняя ставка, б.п. | Ограничивающий сигнал |",
        "|---|---:|---:|---:|---|",
    ]
    for m in BOOKS:
        start.append(f"| {m} | {usd(book[m,3]['total_fee_micro'])} | {usd(book[m,10]['total_fee_micro'])} | "
                     f"{fmt(limits[m].limit, 6)} | {limits[m].date} |")
    start += [
        "",
        f"Наклон каждого кассового запаса неположителен, поэтому общая область ставок задается пересечением отрезков. Для всех трех книг она равна [0 до {fmt(common.limit, 6)}] б.п. Верхнюю границу задает резерв B на {common.date}. На точной границе касса равна резерву. При прибавлении 0,0001 б.п. возникает дефицит. При 10 б.п. H и M сохраняют кассовую возможность подать прежние пакеты, а B впервые останавливается на этом сигнале",
        "",
        "| Момент и сумма для пакета B | 3 б.п., USD | 10 б.п., USD |",
        "|---|---:|---:|",
    ]
    for label, key in (
        ("Свободная касса 30.11", "signal_cash_micro"), ("Лимитный резерв 30.11", "limit_reserve_micro"),
        ("Запас кассы 30.11", "signal_margin_micro"), ("Номинал покупок 01.12", "buy_micro"),
        ("Комиссия покупок 01.12", "buy_fee_micro"), ("Комиссия продаж 01.12", "sell_fee_micro"),
        ("Чистая выручка к открытию 04.12", "sell_net_release_micro"),
    ):
        start.append(f"| {label} | {usd(a[key], 6)} | {usd(b[key], 6)} |")
    start += [
        "",
        f"На сигнале 30 ноября при 10 б.п. B недостает {usd(-b['signal_margin_micro'], 6)} USD для резерва. По последующим условным ценам стоимость исполненных покупок с комиссией составила бы {usd(b['buy_micro'] + b['buy_fee_micro'], 6)} USD и укладывалась бы в рассчитанную сумму на открытии 1 декабря. Эти цены недоступны на момент подачи. Выручка по продажам 1 декабря освобождается лишь на открытии 4 декабря и не финансирует этот пакет",
        "",
        f"Исходный денежный отрыв B от M при 3 б.п. равен {usd(bm3['fixed_total_gap_micro'], 6)} USD. Он состоит из {usd(bm3['price_gap_micro'])} USD переоценки, {usd(bm3['rights_gap_micro'], 3)} USD прав и {usd(bm3['fee_effect_micro'], 6)} USD разницы комиссий. При 10 б.п. алгебраический отрыв на неизменных исполнениях составляет {usd(bm10['fixed_total_gap_micro'], 6)} USD, или {fmt(bm10['fixed_total_gap_pct_initial'], 6)}% от начальных 100 000 USD. Равенство B и M получилось бы при {fmt(bm10['equal_rate_bp'], 6)} б.п., а B и H при {fmt(chosen['B-H',10]['equal_rate_bp'], 6)} б.п. Обе ставки выше области доступности. У H и M равенство требовало бы отрицательной ставки",
        "",
        "Различие между оплатой известных исполнений, предварительным резервом и расчетом нового пакета определяет границу вывода. Положительная арифметическая разница при 10 б.п. относится к фиксированным сделкам на данных разработки. Результат адаптивной политики при этой ставке неизвестен, поскольку прежний пакет B нельзя подать на его сохраненном счете",
        "",
    ]
    return "\n".join(start)
