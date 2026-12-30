"""Агрегаты по этапам, издержкам и ценовой сетке из готовых журналов R113."""

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product

from fills import AMOUNTS, MICRO_PER_CENT, MICRO_PER_USD, MODELS, costs, decision_key, inspect_package, integer, require

FIRST, LAST = 72, 599
BLOCKS = tuple(range(44))
STEPS = tuple(range(FIRST, LAST + 1))
SIDES = ("ALL", "BUY", "SELL")
BUCKETS = ("LT_10", "10_25", "25_50", "GE_50")
PHASES = ("desired", "cash_trim", "cash_zero", "initial", "limit_trim", "limit_zero", "no_guarantee",
          "conditional", "sale_cancel", "sent", "price_reject", "filled")
FLOW_FIELDS = tuple(f"{name}_{unit}" for name, unit in product(PHASES, ("rows", "shares")))


def ratio(num, den, scale=1):
    return Fraction(num * scale, den) if den else None


def bucket(mark):
    if mark < 1000:
        return "LT_10"
    if mark < 2500:
        return "10_25"
    if mark < 5000:
        return "25_50"
    return "GE_50"


def _stat(values, fields):
    return {name: values[name] for name in fields}


def _flow(source, quote, gate):
    old, target = integer(source, "old"), integer(source, "target")
    require(old >= 0 and target >= 0, "неверный остаток или целевая позиция")
    desired = target - old
    signed_initial = quote["initial"]
    require(signed_initial == desired if desired <= 0 else 0 <= signed_initial <= desired,
            "исходная подача расходится с целью после кассовой проверки")
    require(integer(source, "after") == old + quote["filled"], "остаток не сходится с исполнением")
    if not desired:
        return None, {}
    amounts = {"desired": abs(desired), **{name: abs(quote[name]) for name in ("initial", "conditional", "sent", "filled")}}
    original, conditional = amounts["initial"], amounts["conditional"]
    no_guarantee = original - conditional if gate == "NO_GUARANTEE" else 0
    amounts.update(cash_trim=abs(desired) - original, limit_trim=original - conditional - no_guarantee,
                   no_guarantee=no_guarantee, sale_cancel=conditional - amounts["sent"],
                   price_reject=amounts["sent"] - amounts["filled"])
    amounts["cash_zero"] = amounts["cash_trim"] if not original else 0
    amounts["limit_zero"] = amounts["limit_trim"] if not conditional else 0
    counts = {}
    for name in PHASES:
        counts[f"{name}_rows"] = int(amounts[name] > 0)
        counts[f"{name}_shares"] = amounts[name]
    return "BUY" if desired > 0 else "SELL", counts


def _check_flow(c):
    require(c["desired_rows"] == c["cash_zero_rows"] + c["initial_rows"], "баланс строк при кассовой отсечке")
    require(c["desired_shares"] == c["cash_trim_shares"] + c["initial_shares"], "баланс акций при кассовой отсечке")
    require(c["initial_rows"] == c["limit_zero_rows"] + c["no_guarantee_rows"] + c["conditional_rows"],
            "баланс строк при проверке лимитов")
    require(c["initial_shares"] == c["limit_trim_shares"] + c["no_guarantee_shares"] + c["conditional_shares"],
            "баланс акций при проверке лимитов")
    for unit in ("rows", "shares"):
        require(c[f"conditional_{unit}"] == c[f"sale_cancel_{unit}"] + c[f"sent_{unit}"], "баланс допуска")
        require(c[f"sent_{unit}"] == c[f"price_reject_{unit}"] + c[f"filled_{unit}"], "баланс ценового исполнения")


def _weighted_summary(values):
    names = ("min", "p10", "p50", "p90", "max")
    if not values:
        return dict.fromkeys(names)
    ordered = sorted(values)
    total = sum(weight for _, weight in ordered)
    result = {"min": ordered[0][0], "max": ordered[-1][0]}
    for p in (10, 50, 90):
        acc = 0
        for value, weight in ordered:
            acc += weight
            if 100 * acc >= p * total:
                result[f"p{p}"] = value
                break
    return {name: result[name] for name in names}


def _rate_summary(fills):
    money = Counter()
    ratios = []
    signs = Counter()
    for row in fills:
        money.update({field: row[field] for field in AMOUNTS})
        money["absolute_slippage"] += abs(row["slippage"])
        direction = (row["gap"] > 0) - (row["gap"] < 0)
        signs[direction] += 1
        ratios.append((Fraction(row["gap"], row["mark"]), row["mark_value"]))
    money["total_cost"] = money["fee"] + money["slippage"]
    result = {
        "fills": len(fills), "adverse_rows": signs[1], "at_mark_rows": signs[0], "favorable_rows": signs[-1],
        "rate_status": "OK" if fills else "UNKNOWN", "rate_reason": "" if fills else "NO_FILLED_VALUE",
    }
    for field in (*AMOUNTS, "absolute_slippage", "total_cost"):
        amount = money[field]
        result[field] = amount
        result[f"{field}_usd"] = Fraction(amount, MICRO_PER_USD)
        if field not in ("gross", "mark_value"):
            result[f"{field}_pct"] = ratio(amount, money["mark_value"], 100)
            result[f"{field}_bp"] = ratio(amount, money["mark_value"], 10_000)
    for label, vector in (("signed", ratios), ("absolute", [(abs(x), w) for x, w in ratios])):
        for name, value in _weighted_summary(vector).items():
            result[f"{label}_{name}_pct"] = value * 100 if value is not None else None
            result[f"{label}_{name}_bp"] = value * 10_000 if value is not None else None
    return result


def _ticks(rows):
    initial_cents = sum(abs(r["initial"]) * r["mark"] for r in rows)
    cap_cents = sum(abs(r["initial"]) * (r["mark"] // 1000) for r in rows)
    caps = [Fraction(r["mark"] // 1000, r["mark"]) for r in rows]
    sent = [r for r in rows if r["sent"]]
    result = {
        "initial_rows": len(rows), "initial_shares": sum(abs(r["initial"]) for r in rows),
        "initial_mark_value": initial_cents * MICRO_PER_CENT,
        "zero_adverse_cap_rows": sum(r["mark"] < 1000 for r in rows),
        "exact_nominal_cap_rows": sum(r["mark"] % 1000 == 0 for r in rows),
        "effective_cap_mean_pct": ratio(cap_cents, initial_cents, 100),
        "effective_cap_mean_bp": ratio(cap_cents, initial_cents, 10_000),
        "sent_rows": len(sent), "sent_price_refused_rows": sum(not r["filled"] for r in sent),
        "sent_touch_rows": sum(r["price"] == r["limit"] for r in sent),
        "sent_different_at_exact_10bp_rows": sum((r["gap"] * 1000 <= r["mark"]) != bool(r["filled"]) for r in sent),
        "sent_at_first_adverse_tick_beyond_limit_rows": sum(r["gap"] == r["mark"] // 1000 + 1 for r in sent),
        "sent_rate_reason": "" if sent else "NO_SENT",
        "min_mark_cents": min((r["mark"] for r in rows), default=None),
        "max_one_cent_gain_bp": max((Fraction(10_000, r["mark"]) for r in rows), default=None),
    }
    for label, value in (("min", min(caps, default=None)), ("max", max(caps, default=None))):
        result[f"effective_cap_{label}_pct"] = value * 100 if value is not None else None
        result[f"effective_cap_{label}_bp"] = value * 10_000 if value is not None else None
    return result


def _audit_step(ledger, gate, rows, sums):
    require(gate == ledger["gate"], "допуск расходится с ledger")
    action = ledger["action"]
    require(action in ("CUT", "FULL", "STOP") and (action == "STOP") == (gate == "NO_GUARANTEE"),
            "действие защиты расходится с допуском")
    required = sum(row["required"] == 1 for row in rows)
    confirmed = sum(row["required"] == 1 and bool(row["filled"]) for row in rows)
    if gate == "NO_GUARANTEE":
        require(ledger["required"] == ledger["confirmed"] == "", "поля подтверждений должны быть пустыми при STOP")
    else:
        require(integer(ledger, "required") == required and integer(ledger, "confirmed") == confirmed,
                "числа обязательных продаж расходятся с ledger")
        trimmed = any(r["initial"] != r["conditional"] for r in rows)
        require((action == "CUT") == trimmed, "действие CUT расходится с условным пакетом")
    require(integer(ledger, "orders") == sum(bool(r["sent"]) for r in rows), "число подач расходится с ledger")
    require(integer(ledger, "fills") == sum(bool(r["filled"]) for r in rows), "число исполнений расходится с ledger")
    require(all(integer(ledger, name) == value for name, value in sums.items()), "денежные суммы расходятся с ledger")
    require(integer(ledger, "paid") == sum(r["gross"] + r["fee"] for r in rows if r["filled"] > 0),
            "списание расходится с покупками")
    require(integer(ledger, "sales") == sum(r["gross"] - r["fee"] for r in rows if r["filled"] < 0),
            "выручка расходится с продажами")
    return required, confirmed


def _example_row(example, model, step, key, gate, row):
    return {
        "example": example, "model": model, "step": step, "key": key, "gate": gate,
        **{name: row[name] for name in ("initial", "conditional", "sent", "filled", "mark", "limit",
                                         "required", "price", "gap")},
        "price_state": "OPENED" if row["sent"] else "NOT_OPENED",
        "effective_cap_bp": ratio(row["mark"] // 1000, row["mark"], 10_000) if row["initial"] else None,
        "extra_cent_gain_bp": ratio(1, row["mark"], 10_000) if row["initial"] else None,
    }


def analyze(ledger_rows, orders, status):
    expected = tuple(product(MODELS, STEPS))
    ledger, grouped = {}, defaultdict(list)
    for row in ledger_rows:
        key = decision_key(row)
        require(key not in ledger and row["budget"] == "1", "дубликат или неверный бюджет ledger")
        ledger[key] = row
    if ledger.keys() != set(expected):
        raise ValueError("UNKNOWN неполные шаги ledger TEST")
    for row in orders:
        key = decision_key(row)
        require(key in ledger and row["budget"] == "1", "заявка вне закрепленного шага или бюджета")
        grouped[key].append(row)
    if grouped.keys() != ledger.keys():
        raise ValueError("UNKNOWN нет опубликованных заявок и позиций на шаге")

    costs_table, step_table = [], []
    phase_groups, price_groups, realized = defaultdict(Counter), defaultdict(list), defaultdict(list)
    gate_count, all_initial, annotated = defaultdict(Counter), [], {}
    for model, step in expected:
        block = (step - FIRST) // 12
        records = grouped[model, step]
        gate, rows = inspect_package(records)
        sums = dict(zip(AMOUNTS, costs(records), strict=True))
        required, confirmed = _audit_step(ledger[model, step], gate, rows, sums)
        gate_count[model][gate] += 1
        sides = {"BUY": Counter(), "SELL": Counter()}
        for source, row in zip(records, rows, strict=True):
            side, flow = _flow(source, row, gate)
            if side is None:
                continue
            sides[side].update(flow)
            obligation = "NA"
            if side == "SELL":
                obligation = {None: "NO_CERTIFICATE", 0: "OPTIONAL", 1: "REQUIRED"}[row["required"]]
            phase_groups[model, gate, side, obligation].update(flow)
            if row["initial"]:
                all_initial.append((model, step, source["key"], gate, row))
                for m, sell_or_buy in product(("ALL", model), ("ALL", side)):
                    price_groups[m, bucket(row["mark"]), sell_or_buy].append(row)
            if row["filled"]:
                for s in ("ALL", side):
                    realized[model, block, s].append(row)
                    realized[model, "ALL", s].append(row)
        for flow in sides.values():
            _check_flow(flow)
        buy, sell = sides["BUY"], sides["SELL"]
        annotated[model, step] = (records, rows)
        costs_table.append({"model": model, "step": step, **sums})
        step_table.append({
            "model": model, "step": step, "block": block, "action": ledger[model, step]["action"], "gate": gate,
            "required": required if gate != "NO_GUARANTEE" else None,
            "confirmed": confirmed if gate != "NO_GUARANTEE" else None,
            **{f"buy_{name}": buy[name] for name in FLOW_FIELDS},
            **{f"sell_{name}": sell[name] for name in FLOW_FIELDS},
            "all_sales_filled": int(sell["sent_rows"] > 0 and sell["sent_rows"] == sell["filled_rows"]),
            "orders": integer(ledger[model, step], "orders"), "fills": integer(ledger[model, step], "fills"),
        })
    require({model: dict(rows) for model, rows in gate_count.items()} == status["gates"] and status["stopped"] == [],
            "статус завершенных цепочек расходится с журналами")

    phases = [
        {"model": model, "gate": gate, "side": side, "obligation": obligation, **_stat(c, FLOW_FIELDS)}
        for (model, gate, side, obligation), c in sorted(phase_groups.items())
    ]
    for row in phase_groups.values():
        _check_flow(row)
    rates = [
        {"model": model, "block": block, "side": side, **_rate_summary(realized[model, block, side])}
        for model, block, side in product(MODELS, ("ALL", *BLOCKS), SIDES)
    ]
    limits = [
        {"model": model, "bucket": band, "side": side, **_ticks(price_groups[model, band, side])}
        for model, band, side in product(("ALL", *MODELS), BUCKETS, SIDES)
    ]
    blocks = []
    rate_index = {(row["model"], row["block"]): row for row in rates if row["side"] == "ALL"}
    for model, block in product(MODELS, BLOCKS):
        start = FIRST + 12 * block
        end = start + 11
        opening_nav = integer(ledger[model, start], "nav")
        closing_nav = integer(ledger[model, end], "nav_after")
        nav_sum = sum(integer(ledger[model, t], "nav") for t in range(start, end + 1))
        require(opening_nav > 0 and nav_sum > 0, "неположительный NAV блока")
        gross = rate_index[model, block]["gross"]
        blocks.append({
            "model": model, "block": block, "first_step": start, "last_step": end,
            "nav_before": opening_nav, "nav_after": closing_nav, "sum_nav_before": nav_sum,
            "gross": gross, "loss_signed": 1 - Fraction(closing_nav, opening_nav),
            "turnover_two_sided": Fraction(12 * gross, nav_sum),
        })

    protected = [r for r in step_table if r["gate"] == "NO_GUARANTEE" and r["all_sales_filled"] and r["buy_initial_rows"]]
    cascades = [r for r in step_table if r["gate"] == "SALE_FAILED" and r["buy_sale_cancel_rows"]]
    strong = min((item[4]["mark"] for item in all_initial), default=None)
    strongest = [_example_row("MAX_ONE_CENT", m, t, key, gate, row)
                 for m, t, key, gate, row in all_initial if row["mark"] == strong]
    examples = list(strongest)
    for label, candidates in (("NO_GUARANTEE_FILLED_SALES", protected),
                               ("FAILED_REQUIRED", [r for r in cascades if r["sell_filled_rows"]])):
        root = min(candidates, key=lambda row: (row["step"], row["model"]), default=None)
        if root is not None:
            m, t, gate = root["model"], root["step"], root["gate"]
            raw, rows = annotated[m, t]
            examples.extend(_example_row(label, m, t, source["key"], gate, row)
                            for source, row in zip(raw, rows, strict=True) if row["initial"])

    return {
        "costs": costs_table, "steps": step_table, "phases": phases, "rates": rates,
        "tick_buckets": limits, "blocks": blocks, "examples": examples,
        "no_guarantee_all_sales_filled": dict(sorted(Counter(row["model"] for row in protected).items())),
        "failed_sales_with_buy_cancellation": dict(sorted(Counter(row["model"] for row in cascades).items())),
        "tape_rows": sum(map(len, grouped.values())), "gates": status["gates"], "technical_stops": status["stopped"],
    }
