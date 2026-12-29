"""Аудит фаз и цен по сохраненным журналам R109 TEST."""

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product

MODELS = ("H", "B", "M")
BUDGETS = ("0", "1", "2", "ALL")
STEPS = 600
GATES = ("ADMITTED", "SALE_FAILED", "NO_GUARANTEE")
SIDES = ("ALL", "BUY", "SELL")
BUCKETS = ("LT_10", "10_25", "25_50", "GE_50")
COST_FIELDS = ("orders", "fills", "gross", "mark_value", "fee", "slippage")
FLOW_FIELDS = (
    "initial_rows", "initial_shares", "limit_cut_rows", "limit_cut_to_zero_rows", "limit_cut_shares",
    "no_guarantee_rows", "no_guarantee_shares", "conditional_rows", "conditional_shares",
    "sale_cancel_rows", "sale_cancel_shares", "sent_rows", "sent_shares",
    "price_reject_rows", "price_reject_shares", "filled_rows", "filled_shares",
)
PRICE_FIELDS = (
    "sent_rows", "sent_shares", "sent_mark_value", "limit_touch_rows", "adverse_offer_rows",
    "price_reject_rows", "price_reject_shares", "price_reject_mark_value", "price_reject_quote_gap",
    "filled_rows", "filled_shares", "adverse_fill_rows", "adverse_fill_mark_value", "adverse_fill_slippage",
    "cap_micro",
)
LEDGER_FIELDS = ("nav", "paid", "sales", "required", "confirmed", *COST_FIELDS)
ORDER_FIELDS = ("initial", "conditional", "sent", "filled", "mark", "limit", "price", "required")
PREVIOUS_FIELDS = ("nav", "gross", "fee", "slippage")
MICRO_PER_CENT = 10_000
MICRO_PER_USD = 1_000_000


def _integer(row, name, *, minimum=None):
    value = row.get(name)
    if value is None:
        raise ValueError(f"UNKNOWN отсутствует {name}")
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError(f"STOP недопустимое значение {name}")
    return value


def _require(condition, message):
    if not condition:
        raise ValueError(f"STOP {message}")


def ratio(numerator, denominator, scale=1):
    """Точное отношение для CSV, None при нулевом знаменателе."""
    return str(Fraction(numerator * scale, denominator)) if denominator else None


def price_bucket(mark):
    """Корзины по отметке в центах, нижняя граница включена."""
    _require(type(mark) is int and mark > 0, "неположительная отметка")
    if mark < 1000:
        return BUCKETS[0]
    if mark < 2500:
        return BUCKETS[1]
    if mark < 5000:
        return BUCKETS[2]
    return BUCKETS[3]


def classify(order, gate):
    """Проверить опубликованную строку и разложить ее количества и затраты."""
    _require(gate in GATES, "неизвестное состояние допуска")
    initial, conditional, sent, filled = (_integer(order, name) for name in ORDER_FIELDS[:4])
    mark = _integer(order, "mark", minimum=1)
    limit, offer, required = (
        _integer(order, name, minimum=minimum) if order.get(name) is not None else None
        for name, minimum in (("limit", 1), ("price", 1), ("required", 0))
    )
    if gate == "NO_GUARANTEE":
        _require(required is None, "при STOP флаг обязательной продажи пуст")
    else:
        if required is None:
            raise ValueError("UNKNOWN флаг обязательной продажи")
        _require(required in (0, 1), "флаг обязательной продажи")
    _require(required != 1 or initial < 0, "обязательность вне заявки на продажу")

    side_sign = -1 if initial < 0 else 1
    original, allowed, submitted, executed = (value * side_sign for value in (initial, conditional, sent, filled))
    _require(0 <= executed <= submitted <= allowed <= original, "знак или количество на фазах")
    if not initial:
        _require(limit is None and offer is None, "цена или лимит при нулевой исходной подаче")
        return None

    side = "BUY" if side_sign == 1 else "SELL"
    if side == "SELL":
        _require(original == allowed == submitted, "сокращение заявки на продажу")
        obligation = {None: "NO_CERTIFICATE", 0: "OPTIONAL", 1: "REQUIRED"}[required]
    else:
        obligation = "NA"
        if gate == "NO_GUARANTEE":
            _require(allowed == 0, "условная покупка при отсутствии гарантии")
        _require(submitted == (allowed if gate == "ADMITTED" else 0), "покупка при несоблюденных условиях")

    if limit is None:
        raise ValueError("UNKNOWN лимит исходной подачи")
    tick_cap = mark // 1000
    _require(limit == mark + side_sign * tick_cap, "лимит расходится с округлением")
    if submitted and offer is None:
        raise ValueError("UNKNOWN предложение по отправленной заявке")
    _require(submitted or offer is None, "предложение по заявке до подачи")

    no_guarantee = original - allowed if gate == "NO_GUARANTEE" else 0
    limit_cut = original - allowed - no_guarantee
    sale_cancel = allowed - submitted
    reject = submitted - executed
    counts = {
        "initial_rows": 1, "initial_shares": original,
        "limit_cut_rows": int(limit_cut > 0), "limit_cut_to_zero_rows": int(limit_cut > 0 and not allowed),
        "limit_cut_shares": limit_cut,
        "no_guarantee_rows": int(no_guarantee > 0), "no_guarantee_shares": no_guarantee,
        "conditional_rows": int(allowed > 0), "conditional_shares": allowed,
        "sale_cancel_rows": int(sale_cancel > 0), "sale_cancel_shares": sale_cancel,
        "sent_rows": int(submitted > 0), "sent_shares": submitted,
        "price_reject_rows": int(reject > 0), "price_reject_shares": reject,
        "filled_rows": int(executed > 0), "filled_shares": executed,
    }
    cost = {"orders": int(submitted > 0), "fills": int(executed > 0),
            "gross": 0, "mark_value": executed * mark * MICRO_PER_CENT, "fee": 0, "slippage": 0}
    if not submitted:
        return {"side": side, "obligation": obligation, "flow": counts, "cost": cost, "pricing": None}

    assert offer is not None
    gap = side_sign * (offer - mark)
    _require(executed == (submitted if gap <= tick_cap else 0), "исполнение расходится с лимитом или является частичным")
    outcome = "REJECTED" if not executed else ("ADVERSE" if gap > 0 else "FAVORABLE" if gap < 0 else "AT_MARK")
    cents = executed * offer
    cost.update(gross=cents * MICRO_PER_CENT, fee=cents * 3, slippage=executed * gap * MICRO_PER_CENT)
    pricing = {
        **{name: counts[name] for name in ("sent_rows", "sent_shares", "price_reject_rows", "price_reject_shares",
                                          "filled_rows", "filled_shares")},
        "sent_mark_value": submitted * mark * MICRO_PER_CENT,
        "limit_touch_rows": int(offer == limit), "adverse_offer_rows": int(gap > 0),
        "price_reject_mark_value": reject * mark * MICRO_PER_CENT,
        "price_reject_quote_gap": reject * gap * MICRO_PER_CENT,
        "adverse_fill_rows": int(executed > 0 and gap > 0),
        "adverse_fill_mark_value": cost["mark_value"] if gap > 0 else 0,
        "adverse_fill_slippage": cost["slippage"] if gap > 0 else 0,
        "cap_micro": submitted * tick_cap * MICRO_PER_CENT,
    }
    return {
        "side": side, "obligation": obligation, "flow": counts, "cost": cost,
        "pricing": pricing, "bucket": price_bucket(mark), "outcome": outcome,
    }


def _amounts(counter, names):
    return {name: counter[name] for name in names}


def _flow_checks(row):
    _require(row["initial_rows"] == row["limit_cut_to_zero_rows"] + row["no_guarantee_rows"] + row["conditional_rows"],
             "число строк между исходной подачей и условным пакетом")
    _require(row["initial_shares"] == row["limit_cut_shares"] + row["no_guarantee_shares"] + row["conditional_shares"],
             "акции между исходной подачей и условным пакетом")
    for unit in ("rows", "shares"):
        _require(row[f"conditional_{unit}"] == row[f"sale_cancel_{unit}"] + row[f"sent_{unit}"],
                 "условный пакет и выпущенные заявки")
        _require(row[f"sent_{unit}"] == row[f"price_reject_{unit}"] + row[f"filled_{unit}"],
                 "выпущенные заявки и исполнения")


def _model_step(row):
    model, step = row.get("model"), _integer(row, "step", minimum=0)
    _require(model in MODELS and step < STEPS, "ключ вне шкалы TEST")
    return model, step


def _sample_key(row):
    model, step = _model_step(row)
    budget = row.get("budget")
    _require(budget in BUDGETS, "бюджет вне контракта")
    return model, budget, step


def _index(rows, expected, *, previous=False):
    indexed = {}
    for row in rows:
        if previous:
            _require(row.get("mode") == "NEXT", "неизвестный режим прежнего контроля")
            key = _model_step(row)
        else:
            key = _sample_key(row)
        _require(key not in indexed, "повтор строки журнала")
        indexed[key] = row
    if indexed.keys() != set(expected):
        raise ValueError("UNKNOWN неполная шкала шагов TEST")
    return indexed


def _validate_step(row, fv, buy, sell, required, confirmed):
    for name in COST_FIELDS:
        if name in ("orders", "fills"):
            calculated = fv["sent_rows" if name == "orders" else "filled_rows"]
        else:
            calculated = buy[name] + sell[name]
        _require(_integer(row, name) == calculated, f"сверка журнала по {name}")
    _require(_integer(row, "paid", minimum=0) == buy["gross"] + buy["fee"], "списание покупки")
    _require(_integer(row, "sales", minimum=0) == sell["gross"] - sell["fee"], "чистая выручка продажи")
    gate, action = row.get("gate"), row.get("action")
    _require(gate in GATES and action in ("FULL", "CUT", "STOP"), "статус пакета")
    _require((gate == "NO_GUARANTEE") == (action == "STOP"), "статус защиты и допуск")
    if gate == "NO_GUARANTEE":
        _require(row.get("required") is None and row.get("confirmed") is None and not required,
                 "заполненное условие при STOP")
    else:
        _require(_integer(row, "required", minimum=0) == required and
                 _integer(row, "confirmed", minimum=0) == confirmed, "сверка обязательных продаж")
        _require((confirmed == required) == (gate == "ADMITTED"), "допуск расходится с подтверждениями")
        _require((action == "CUT") == (fv["limit_cut_shares"] > 0), "статус сокращения")


def _cost_rates(amounts):
    mark = amounts["mark_value"]
    total = amounts["fee"] + amounts["slippage"]
    result = {"total_cost": total}
    for name in ("gross", "mark_value", "fee", "slippage", "total_cost"):
        micro = total if name == "total_cost" else amounts[name]
        result[f"{name}_usd_exact"] = ratio(micro, MICRO_PER_USD)
        if name in ("fee", "slippage", "total_cost"):
            result[f"{name}_pct_exact"] = ratio(micro, mark, 100)
            result[f"{name}_bp_exact"] = ratio(micro, mark, 10_000)
    return result


def _price_rates(amounts):
    return {
        "touch_share_exact": ratio(amounts["limit_touch_rows"], amounts["sent_rows"]),
        "price_reject_share_exact": ratio(amounts["price_reject_rows"], amounts["sent_rows"]),
        "adverse_offer_share_exact": ratio(amounts["adverse_offer_rows"], amounts["sent_rows"]),
        "adverse_fill_share_exact": ratio(amounts["adverse_fill_rows"], amounts["filled_rows"]),
        "realized_slippage_bp_exact": ratio(amounts["slippage"], amounts["mark_value"], 10_000),
        "adverse_fill_bp_exact": ratio(amounts["adverse_fill_slippage"], amounts["adverse_fill_mark_value"], 10_000),
        "rejected_offer_gap_bp_exact": ratio(amounts["price_reject_quote_gap"], amounts["price_reject_mark_value"], 10_000),
        "effective_cap_bp_exact": ratio(amounts["cap_micro"], amounts["sent_mark_value"], 10_000),
    }


def _record_price(prices, limits, group, measured, mark):
    prices[group].update(measured["cost"])
    prices[group].update(measured["pricing"])
    rate = Fraction(mark // 1000 * 10_000, mark)
    floor, ceiling = limits.get(group, (rate, rate))
    limits[group] = min(floor, rate), max(ceiling, rate)


def _cost_extremes(items):
    if not items:
        return {"best_slippage_step": None, "best_slippage_bp_exact": None,
                "worst_slippage_step": None, "worst_slippage_bp_exact": None}
    best_step, best = min(items, key=lambda pair: (pair[1], pair[0]))
    worst_step, worst = max(items, key=lambda pair: (pair[1], -pair[0]))
    return {"best_slippage_step": best_step, "best_slippage_bp_exact": str(best * 10_000),
            "worst_slippage_step": worst_step, "worst_slippage_bp_exact": str(worst * 10_000)}


def analyze(ledger_rows, order_rows, previous_rows):
    """Сверить снимки и агрегировать опубликованные строки без перехода счета."""
    chains = tuple(product(MODELS, BUDGETS))
    sample_keys = tuple(product(MODELS, BUDGETS, range(STEPS)))
    ledger = _index(ledger_rows, sample_keys)
    previous = _index(previous_rows, product(MODELS, range(STEPS)), previous=True)
    by_step_flow, by_step_cost, by_flow = (defaultdict(Counter) for _ in range(3))
    by_outcome, prices, limits = defaultdict(Counter), defaultdict(Counter), {}
    required_count, confirmed_count = Counter(), Counter()
    seen, seen_steps, examples = set(), set(), []

    for order in order_rows:
        key = _sample_key(order)
        name = order.get("key")
        if not isinstance(name, str) or not name:
            raise ValueError("UNKNOWN ключ выпуска TEST")
        _require((*key, name) not in seen, "дубликат выпуска на шаге")
        seen.add((*key, name))
        seen_steps.add(key)
        gate = ledger[key]["gate"]
        measured = classify(order, gate)
        if measured is None:
            continue
        model, budget, step = key
        side = measured["side"]
        by_step_flow[key].update(measured["flow"])
        by_step_cost[*key, side].update(measured["cost"])
        by_flow[model, budget, gate, side, measured["obligation"]].update(measured["flow"])
        if measured["obligation"] == "REQUIRED":
            required_count[key] += 1
            confirmed_count[key] += measured["cost"]["fills"]
        if measured["pricing"] is not None:
            bucket = measured["bucket"]
            for group in product(((model, budget), ("ALL", "ALL")), (side, "ALL")):
                chain, bucket_side = group
                _record_price(prices, limits, (*chain, bucket, bucket_side), measured, order["mark"])
            dest = by_outcome[model, budget, gate, side, measured["obligation"], measured["outcome"]]
            dest.update(measured["cost"])
            dest.update(_amounts(measured["flow"], ("sent_shares", "filled_shares", "price_reject_shares")))

        if key == ("H", "1", 32) or (key == ("H", "0", 0) and name in ("T001", "T005")):
            signed_gap = None
            if order["price"] is not None:
                sign = 1 if side == "BUY" else -1
                signed_gap = sign * (order["price"] - order["mark"])
            examples.append({
                "model": model, "budget": budget, "step": step, "key": name, "gate": gate,
                "side": side, "obligation": measured["obligation"],
                **{field: order[field] for field in ORDER_FIELDS[:-1]},
                "price_status": measured.get("outcome", "NOT_OPENED"),
                "quote_gap_cents": signed_gap,
                "quote_gap_pct_exact": ratio(signed_gap, order["mark"], 100) if signed_gap is not None else None,
                "quote_gap_bp_exact": ratio(signed_gap, order["mark"], 10_000) if signed_gap is not None else None,
            })
    if seen_steps != ledger.keys():
        raise ValueError("UNKNOWN отсутствуют строки выпуска на шаге")

    chain_cost, chain_nav, extreme_samples, step_rows = defaultdict(Counter), Counter(), defaultdict(list), []
    for key in sample_keys:
        row = ledger[key]
        model, budget, step = key
        nav = _integer(row, "nav", minimum=1)
        chain_nav[model, budget] += nav
        buy, sell = by_step_cost[*key, "BUY"], by_step_cost[*key, "SELL"]
        total = Counter(buy)
        total.update(sell)
        flow = by_step_flow[key]
        required, confirmed = required_count[key], confirmed_count[key]
        _flow_checks(flow)
        _validate_step(row, flow, buy, sell, required, confirmed)
        if budget != "ALL":
            _require(required <= int(budget), "превышен бюджет обязательных продаж")
        step_rows.append({
            "model": model, "budget": budget, "step": step, "gate": row["gate"], "action": row["action"],
            "required": row["required"], "confirmed": row["confirmed"], "nav": nav,
            **_amounts(flow, FLOW_FIELDS), **_amounts(total, COST_FIELDS),
            "total_cost": total["fee"] + total["slippage"],
            "turnover_nav_exact": ratio(total["gross"], nav),
            "slippage_bp_exact": ratio(total["slippage"], total["mark_value"], 10_000),
        })
        for side, counts in (("ALL", total), ("BUY", buy), ("SELL", sell)):
            chain_cost[model, budget, side].update(counts)
            if counts["mark_value"]:
                extreme_samples[model, budget, side].append((step, Fraction(counts["slippage"], counts["mark_value"])))

    costs, rates, next_rows = [], [], []
    for model, budget in chains:
        for side in SIDES:
            money = _amounts(chain_cost[model, budget, side], COST_FIELDS)
            keys = {"model": model, "budget": budget}
            if side == "ALL":
                costs.append({**keys, **money})
            nav = chain_nav[model, budget]
            observed = extreme_samples[model, budget, side]
            rates.append({
                **keys, "side": side, "steps": STEPS, "zero_turnover_steps": STEPS - len(observed), "nav_sum": nav,
                **money, "turnover_nav_pct_exact": ratio(money["gross"], nav, 100),
                **_cost_rates(money), **_cost_extremes(observed),
            })

        prior = Counter()
        for step in range(STEPS):
            prev = previous[model, step]
            for field in PREVIOUS_FIELDS:
                prior[field] += _integer(prev, field, minimum=None if field == "slippage" else 0)
        current = chain_cost[model, budget, "ALL"]
        comparison = {"model": model, "budget": budget, "steps": STEPS}
        for field in ("gross", "fee", "slippage"):
            comparison.update({f"{field}_r109": current[field], f"{field}_next": prior[field],
                               f"{field}_delta": current[field] - prior[field]})
        net, prior_net = current["fee"] + current["slippage"], prior["fee"] + prior["slippage"]
        next_rows.append({
            **comparison, "total_cost_r109": net, "total_cost_next": prior_net, "total_cost_delta": net - prior_net,
            "turnover_nav_pct_r109_exact": ratio(current["gross"], chain_nav[model, budget], 100),
            "turnover_nav_pct_next_exact": ratio(prior["gross"], prior["nav"], 100),
            "next_mark_value": None, "next_cost_bp": None,
        })

    flows = []
    for (model, budget, gate, side, obligation), counts in sorted(by_flow.items()):
        _flow_checks(counts)
        flows.append({"model": model, "budget": budget, "gate": gate, "side": side, "obligation": obligation,
                      **_amounts(counts, FLOW_FIELDS)})
    outcomes = [
        {"model": model, "budget": budget, "gate": gate, "side": side, "obligation": obligation, "outcome": outcome,
         **_amounts(counts, ("sent_shares", "filled_shares", "price_reject_shares", *COST_FIELDS)),
         **_cost_rates(counts)}
        for (model, budget, gate, side, obligation, outcome), counts in sorted(by_outcome.items())
    ]
    price_rows = []
    for model, budget in (("ALL", "ALL"), *chains):
        for bucket, side in product(BUCKETS, SIDES):
            key = model, budget, bucket, side
            amounts = prices[key]
            floor, ceiling = limits.get(key, (None, None))
            price_rows.append({
                "model": model, "budget": budget, "bucket": bucket, "side": side,
                **_amounts(amounts, (*PRICE_FIELDS, "mark_value", "slippage")),
                **_price_rates(amounts),
                "cap_min_bp_exact": str(floor) if floor is not None else None,
                "cap_max_bp_exact": str(ceiling) if ceiling is not None else None,
            })
    return {
        "costs": costs, "rates": rates, "flows": flows, "steps": step_rows, "outcomes": outcomes,
        "price_buckets": price_rows, "next_comparison": next_rows,
        "examples": sorted(examples, key=lambda r: (r["model"], r["budget"], r["step"], r["key"])),
        "input_order_rows": len(seen),
    }
