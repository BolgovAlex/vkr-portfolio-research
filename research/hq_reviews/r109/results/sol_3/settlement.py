"""Сверка прав, выручки к расчету и резерва в опубликованных строках TEST."""

from collections import Counter
from dataclasses import dataclass

CHAINS = tuple(
    (model, budget) for model in ("H", "B", "M") for budget in ("0", "1", "2", "ALL")
)
STEPS = 600
START_CASH = 100_000_000_000
MICRO_PER_CENT = 10_000
BUY_MICRO_PER_CENT = 10_003
SALE_MICRO_PER_CENT = 9_997

CASES = (
    "FULL_SALE",
    "PARTIAL_SALE",
    "SALE_REJECTED",
    "ADDED_TO_POSITION",
    "FIRST_PURCHASE",
    "REPURCHASE",
    "HELD",
    "NO_POSITION",
)
EFFECT_FIELDS = (
    "rows",
    "entitled_rows",
    "dividend_micro",
    "closing_positive_micro",
    "closing_negative_micro",
    "closing_abs_micro",
    "closing_net_micro",
    "inactive_retained_rows",
    "inactive_retained_entitled_rows",
    "inactive_retained_dividend_micro",
)
SCENARIOS = ("dividends", "sales", "both")
CLAIM_FIELDS = (
    "dividends", "sales", "released_dividends", "released_sales", "end_dividends", "end_sales"
)


class EvidenceError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


@dataclass
class Analysis:
    claims: list[dict]
    states: list[dict]
    details: list[dict]
    rights_cases: list[dict]


def numbers(row, fields, label):
    values = {}
    for field in fields:
        value = row.get(field)
        if value is None or value == "":
            raise EvidenceError("UNKNOWN", f"{label} - пустое поле {field}")
        try:
            values[field] = int(value)
        except (TypeError, ValueError) as error:
            raise EvidenceError("STOP", f"{label} - неверное целое поле {field}") from error
    return values


def require(condition, label, reason):
    if not condition:
        raise EvidenceError("STOP", f"{label} - {reason}")


def cash_gaps(opening, reserve, released_dividends, released_sales):
    """Диагностика одного шага при зафиксированных заявках и резерве."""
    require(
        min(opening, reserve, released_dividends, released_sales) >= 0
        and reserve <= opening
        and released_dividends + released_sales <= opening,
        "касса",
        "несогласованные суммы открытия",
    )
    slack = opening - reserve
    without_dividends = slack - released_dividends
    without_sales = slack - released_sales
    without_both = slack - released_dividends - released_sales
    return {
        "slack_micro": slack,
        "slack_without_dividends_micro": without_dividends,
        "slack_without_sales_micro": without_sales,
        "slack_without_both_micro": without_both,
        "deficit_dividends_micro": max(0, -without_dividends),
        "deficit_sales_micro": max(0, -without_sales),
        "deficit_both_micro": max(0, -without_both),
        "both_only": int(min(without_dividends, without_sales) >= 0 and without_both < 0),
    }


def order_case(old, after, sent, filled, seen):
    if sent < 0:
        if not filled:
            return "SALE_REJECTED"
        return "PARTIAL_SALE" if after else "FULL_SALE"
    if filled > 0:
        if old:
            return "ADDED_TO_POSITION"
        return "REPURCHASE" if seen else "FIRST_PURCHASE"
    return "HELD" if old else "NO_POSITION"


def add_order_effect(totals, dividend, bias, inactive_retained):
    totals["rows"] += 1
    totals["entitled_rows"] += int(dividend > 0)
    totals["dividend_micro"] += dividend
    totals["closing_positive_micro"] += max(0, bias)
    totals["closing_negative_micro"] += min(0, bias)
    totals["closing_abs_micro"] += abs(bias)
    totals["closing_net_micro"] += bias
    if inactive_retained:
        totals["inactive_retained_rows"] += 1
        totals["inactive_retained_entitled_rows"] += int(dividend > 0)
        totals["inactive_retained_dividend_micro"] += dividend


def step_key(row, chain_set, step_count):
    model, budget = row.get("model"), row.get("budget")
    if not model or not budget:
        raise EvidenceError("UNKNOWN", "пустой ключ цепочки")
    step = numbers(row, ("step",), (model, budget))["step"]
    key = model, budget, step
    require((model, budget) in chain_set and 0 <= step < step_count, key, "вне сетки")
    return key


def index_rows(ledger_rows, order_rows, chains, step_count):
    chain_set = set(chains)
    ledger = {}
    orders = {}
    for row in ledger_rows:
        key = step_key(row, chain_set, step_count)
        require(key not in ledger, key, "повтор строки счета")
        ledger[key] = row
    for row in order_rows:
        key = step_key(row, chain_set, step_count)
        security = row.get("key")
        if not security:
            raise EvidenceError("UNKNOWN", f"{key} - пустой ключ выпуска")
        group = orders.setdefault(key, {})
        require(security not in group, (*key, security), "повтор строки выпуска")
        group[security] = row
    return ledger, orders


def inspect_order(row, key, seen):
    item = numbers(
        row, ("old", "sent", "filled", "after", "active", "units", "dividend", "sale", "mark", "close"), key
    )
    old, sent, filled, after = (item[field] for field in ("old", "sent", "filled", "after"))
    active, units, dividend, sale = (item[field] for field in ("active", "units", "dividend", "sale"))
    require(active in (0, 1) and min(old, after, units, dividend, sale) >= 0, key, "знак или флаг")
    require(filled in (0, sent) and after == old + filled, key, "не сходится количество")
    require(item["mark"] > 0 and item["close"] > 0, key, "неположительная отметка")
    require(dividend == old * units, key, "начисление расходится с прежним количеством")
    price = numbers(row, ("price",), key)["price"] if filled else 0
    limit = numbers(row, ("limit",), key)["limit"] if sent > 0 else 0
    require((not filled or price > 0) and (sent <= 0 or limit > 0), key, "неположительная цена")
    require(sale == max(0, -filled) * price * SALE_MICRO_PER_CENT, key, "не сходится чистая выручка")
    item["buy_reserve"] = max(0, sent) * limit * BUY_MICRO_PER_CENT
    item["paid"] = max(0, filled) * price * BUY_MICRO_PER_CENT
    item["closing_bias"] = (after - old) * units
    item["inactive_retained"] = active == 0 and after > 0
    item["case"] = order_case(old, after, sent, filled, seen)
    return item


def claim_detail(identifiers, security, item, last_step):
    step = identifiers["step"]
    has_claim = item["dividend"] > 0 or item["sale"] > 0
    due_step = step + 1 if has_claim else None
    released = has_claim and step < last_step
    if released:
        status = "RELEASED"
    elif has_claim:
        status = "OPEN_AT_END"
    else:
        status = "NO_CLAIM"
    return {
        **identifiers,
        "key": security,
        **{field: item[field] for field in ("case", "active", "old", "sent", "filled", "after")},
        "unit_micro": item["units"],
        "dividend_micro": item["dividend"],
        "sale_micro": item["sale"],
        "closing_bias_micro": item["closing_bias"],
        "due_step": due_step,
        "release_step": due_step if released else None,
        "released_dividend_micro": item["dividend"] if released else 0,
        "released_sale_micro": item["sale"] if released else 0,
        "status": status,
    }


def analyze(ledger_rows, order_rows, *, chains=CHAINS, step_count=STEPS):
    """Выводит расчеты из двух таблиц, сохраняя изоляцию 12 счетов."""
    ledger, orders = index_rows(ledger_rows, order_rows, chains, step_count)
    result = Analysis(claims=[], states=[], details=[], rights_cases=[])
    for model, budget in chains:
        chain = {"model": model, "budget": budget}
        claims = Counter()
        cases = {case: Counter() for case in CASES}
        previous_cash, released_dividends, released_sales = START_CASH, 0, 0
        previous_positions = {}
        seen_purchases = set()
        for step in range(step_count):
            key = model, budget, step
            if key not in ledger or key not in orders:
                raise EvidenceError("UNKNOWN", f"{key} - нет строки счета или среза выпусков")
            state = analyze_step(
                key, ledger[key], orders[key], previous_positions, seen_purchases, cases,
                (previous_cash, released_dividends, released_sales), step_count - 1,
            )
            state_row, details, positions = state
            result.states.append(state_row)
            result.details.extend(details)
            claims["dividends"] += state_row["earned"]
            claims["sales"] += state_row["sales"]
            claims["released_dividends"] += released_dividends
            claims["released_sales"] += released_sales
            previous_positions = positions
            previous_cash = state_row["cash"]
            released_dividends, released_sales = state_row["earned"], state_row["sales"]
        claims["end_dividends"] = released_dividends
        claims["end_sales"] = released_sales
        result.claims.append({**chain, "steps": step_count, **{f: claims[f] for f in CLAIM_FIELDS}})
        for case, totals in cases.items():
            result.rights_cases.append({**chain, "case": case, **{f: totals[f] for f in EFFECT_FIELDS}})
    return result


def analyze_step(key, ledger, orders, previous_positions, seen, cases, previous_money, last_step):
    model, budget, step = key
    identifiers = {"model": model, "budget": budget, "step": step}
    fields = ("opening", "reserve", "paid", "cash", "earned", "sales", "claims", "nav", "nav_after")
    money = numbers(ledger, fields, key)
    action, gate = ledger.get("action"), ledger.get("gate")
    if not action or not gate:
        raise EvidenceError("UNKNOWN", f"{key} - отсутствует действие или допуск")
    require(action in ("FULL", "CUT", "STOP"), key, "неизвестное действие")
    require(gate in ("ADMITTED", "SALE_FAILED", "NO_GUARANTEE"), key, "неизвестный допуск")
    require((action == "STOP") == (gate == "NO_GUARANTEE"), key, "несогласованный допуск")
    if gate != "ADMITTED":
        require(money["reserve"] == 0, key, "резерв при заблокированных покупках")

    previous_cash, released_dividends, released_sales = previous_money
    require(
        money["opening"] == previous_cash + released_dividends + released_sales,
        key, "не сходится погашение на открытии",
    )
    gaps = cash_gaps(money["opening"], money["reserve"], released_dividends, released_sales)
    old_positions = {}
    new_positions = {}
    effects = Counter()
    step_cases = {case: Counter() for case in CASES}
    sums = Counter()
    details = []
    for security, row in sorted(orders.items()):
        item = inspect_order(row, (*key, security), security in seen)
        old, after = item["old"], item["after"]
        if old:
            old_positions[security] = old
        if after:
            new_positions[security] = after
        if item["filled"] > 0:
            seen.add(security)
        dividend, bias, inactive = item["dividend"], item["closing_bias"], item["inactive_retained"]
        add_order_effect(effects, dividend, bias, inactive)
        add_order_effect(step_cases[item["case"]], dividend, bias, inactive)
        sums["earned"] += dividend
        sums["sales"] += item["sale"]
        sums["paid"] += item["paid"]
        sums["reserve"] += item["buy_reserve"]
        sums["marked_open"] += old * item["mark"] * MICRO_PER_CENT
        sums["marked_close"] += after * item["close"] * MICRO_PER_CENT
        if dividend or item["sale"] or bias:
            details.append(claim_detail(identifiers, security, item, last_step))

    missing = previous_positions.keys() - orders.keys()
    if missing:
        raise EvidenceError("UNKNOWN", f"{key} - нет прежней позиции {min(missing)}")
    require(old_positions == previous_positions, key, "не сходится перенос количеств")
    for field in ("earned", "sales", "paid", "reserve"):
        require(sums[field] == money[field], key, f"итог по выпускам расходится с {field}")
    require(money["paid"] <= money["reserve"], key, "списание превышает резерв")
    require(money["cash"] == money["opening"] - money["paid"], key, "не сходится свободная касса")
    require(money["claims"] == money["earned"] + money["sales"], key, "не сходится остаток требований")
    require(money["nav"] == money["opening"] + sums["marked_open"], key, "не сходится оценка открытия")
    require(
        money["nav_after"] == money["cash"] + money["claims"] + sums["marked_close"],
        key, "не сходится оценка закрытия",
    )
    for case, totals in step_cases.items():
        cases[case].update(totals)
    case_fields = ("rows", "entitled_rows", "dividend_micro", "closing_net_micro")
    state = {
        **identifiers, "action": action, "gate": gate, **money,
        "previous_cash_micro": previous_cash,
        "released_dividends_micro": released_dividends,
        "released_sales_micro": released_sales,
        **gaps,
        **{f: effects[f] for f in EFFECT_FIELDS if f != "dividend_micro"},
        **{
            f"{case.lower()}_{field}": totals[field]
            for case, totals in step_cases.items()
            for field in case_fields
        },
    }
    return state, details, new_positions
