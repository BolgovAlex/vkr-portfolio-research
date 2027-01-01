"""Расходы по подтвержденным операциям и границы при утрате очереди TEST"""

from collections import Counter
from pathlib import Path
import sys

reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r204 import feed


SIDES = ("BUY", "SELL")
COST_FIELDS = ("price_gap", "fees", "execution")
MONEY_FIELDS = COST_FIELDS + ("protection", "response", "combined")


def _rows(c, ticket):
    """Читать только известные поля очереди в режиме без бланка"""
    try:
        cap = c["start"]
        orders, approved, fills = (c[k] for k in ("orders", "approved", "fills"))
        step, next_step = c["step"], c["next_step"]
        view = {"orders": orders, "fills": fills, "marks": c["marks"]}
        for observed in (approved, fills):
            feed.require(observed.keys() <= orders.keys(), "лишняя строка")
            if orders.keys() - observed.keys():
                raise ValueError("UNKNOWN нет строки очереди или ответа")
        view["approved"] = {
            k: {key: v[key] for key in ("g", "a") if ticket or key == "g"}
            for k, v in approved.items()
        }
        rows = list(feed.lines(view))
    except KeyError:
        raise ValueError("UNKNOWN нет этапа или поля счета") from None
    feed.require(
        type(cap) is int and cap > 0 and type(step) is int and type(next_step) is int
        and next_step == step + 1,
        "начальный капитал или этап",
    )
    return cap, rows


def _side(n):
    return "BUY" if n > 0 else "SELL" if n < 0 else "HOLD"


def _validate(row, ticket):
    h, t, n, s, g, q, m, limit, price, fee, net, v = (
        row[k] for k in ("h", "t", "n", "s", "g", "q", "m", "limit", "price", "fee", "net", "v")
    )
    feed.require(
        all(type(x) is int for x in (h, t, n, s, g, q, m, fee, net))
        and h >= 0 and t >= 0 and m > 0 and n == t - h
        and (v is None or type(v) is int and v > 0),
        "количество или отметка",
    )
    if n < 0:
        feed.require(n <= s == g <= q <= 0, "очередь продажи")
    else:
        feed.require(0 <= q <= g <= s <= n, "очередь покупки")
    if ticket:
        a = row["a"]
        feed.require(type(a) is int and (a == s if n < 0 else q <= a <= g), "поданная очередь")
    feed.require(
        (s == 0 and limit is None) or (s != 0 and type(limit) is int and limit > 0),
        "лимит",
    )
    if q:
        feed.require(
            type(price) is int and price > 0 and q * (price - limit) <= 0
            and fee == feed.FEE_BP * abs(q) * price
            and net == -q * price * feed.CENT - fee,
            "цена или комиссия ответа",
        )
    else:
        feed.require(price is None and fee == net == 0, "нулевой ответ")


def _movement(row, qty):
    if qty == 0:
        return 0
    if row["v"] is None:
        return None
    return qty * (row["v"] - row["m"]) * feed.CENT


def _sum_known(values):
    result = 0
    for value in values:
        if value is None:
            return None
        result += value
    return result


def _bps(value, capital):
    return None if value is None else str(feed.bp(value, capital))


def _cost_fields(row):
    q = row["q"]
    gap = q * (row["price"] - row["m"]) * feed.CENT if q else 0
    return {"price_gap": gap, "fees": row["fee"], "execution": gap + row["fee"]}


def _reply_status(a, q):
    if not a:
        return "NOT_SENT"
    if not q:
        return "REFUSED"
    return "FILLED" if a == q else "PARTIAL"


def _totals(rows, capital):
    totals = {k: _sum_known(row[k] for row in rows) for k in MONEY_FIELDS}
    return totals | {"bp": {k: _bps(v, capital) for k, v in totals.items()}}


def execution(c):
    """Цена ответа и переоценка недобора, когда поданная очередь известна"""
    capital, rows = _rows(c, ticket=True)
    records = {}
    for row in rows:
        _validate(row, ticket=True)
        s, g, a, q = (row[k] for k in ("s", "g", "a", "q"))
        record = {
            "side": _side(row["n"]),
            "signal": {"sent": s, "mark": row["m"], "limit": row["limit"]},
            "queue": {"after_sales": g, "submitted": a},
            "reply": {
                "qty": q, "price": row["price"], "fee": row["fee"],
                "net": row["net"], "status": _reply_status(a, q),
            },
            "review_mark": row["v"],
            **_cost_fields(row),
            "protection": _movement(row, g - a),
            "response": _movement(row, a - q),
            "combined": _movement(row, g - q),
        }
        record["bp"] = {k: _bps(record[k], capital) for k in MONEY_FIELDS}
        records[row["security"]] = record
    totals = _totals(list(records.values()), capital)
    return {
        "status": "PASS" if totals["combined"] is not None else "UNKNOWN",
        "start": capital,
        **totals,
        "by_side": {
            side: _totals([r for r in records.values() if r["side"] == side], capital)
            for side in SIDES
        },
        "rows": records,
    }


def _interval(lo, hi):
    return {"lo": lo, "hi": hi, "exact": lo if lo == hi else None}


def _money_interval(lo, hi, capital):
    return _interval(lo, hi) | {"lo_bp": _bps(lo, capital), "hi_bp": _bps(hi, capital)}


def _possible(row, capital):
    g, q = row["g"], row["q"]
    combined = _movement(row, g - q)
    if row["n"] < 0:
        queue = _interval(g, g)
        cut_qty, response_qty = _interval(0, 0), _interval(g - q, g - q)
        protection = _interval(0, 0)
        response = _interval(combined, combined)
    else:
        queue = _interval(q, g)
        cut_qty, response_qty = _interval(0, g - q), _interval(0, g - q)
        lo, hi = sorted((0, combined)) if combined is not None else (None, None)
        protection = response = _interval(lo, hi)
    costs = _cost_fields(row)
    return {
        "side": _side(row["n"]),
        "queue": queue,
        "possible_reply_statuses": sorted({_reply_status(a, q) for a in (queue["lo"], queue["hi"])}),
        **costs,
        "bp": {k: _bps(v, capital) for k, v in costs.items()},
        "protection_qty": cut_qty,
        "response_qty": response_qty,
        "protection": _money_interval(protection["lo"], protection["hi"], capital),
        "response": _money_interval(response["lo"], response["hi"], capital),
        "combined": combined,
        "combined_bp": _bps(combined, capital),
    }


def _bound_totals(rows, capital):
    total = {
        k: _money_interval(
            _sum_known(row[k]["lo"] for row in rows),
            _sum_known(row[k]["hi"] for row in rows),
            capital,
        )
        for k in ("protection", "response")
    }
    combined = _sum_known(row["combined"] for row in rows)
    costs = {k: sum(row[k] for row in rows) for k in COST_FIELDS}
    return total | costs | {
        "bp": {k: _bps(v, capital) for k, v in costs.items()},
        "combined": combined,
        "combined_bp": _bps(combined, capital),
    }


def without_ticket(c):
    """Границы по всем целым q <= a <= g без чтения a и protected"""
    capital, rows = _rows(c, ticket=False)
    records = {}
    for row in rows:
        _validate(row, ticket=False)
        records[row["security"]] = _possible(row, capital)
    totals = _bound_totals(list(records.values()), capital)
    quantity_unique = all(row["queue"]["exact"] is not None for row in records.values())
    money_unique = all(totals[k]["exact"] is not None for k in ("protection", "response"))
    return {
        "status": "PASS" if quantity_unique and money_unique else "UNKNOWN",
        "quantity_unique": quantity_unique,
        "money_unique": money_unique,
        **totals,
        "by_side": {
            side: _bound_totals([r for r in records.values() if r["side"] == side], capital)
            for side in SIDES
        },
        "rows": records,
    }


def _count(rows):
    replies = Counter(row["reply"]["status"] for result in rows for row in result["execution"]["rows"].values())
    tickets = [result["without_ticket"] for result in rows]
    return {
        "cases": len(rows),
        "filled": replies["FILLED"],
        "partial": replies["PARTIAL"],
        "refused": replies["REFUSED"],
        "ambiguous_quantity": sum(not r["quantity_unique"] for r in tickets),
        "ambiguous_money": sum(not r["money_unique"] for r in tickets),
        "money_unique_despite_queue": sum(not r["quantity_unique"] and r["money_unique"] for r in tickets),
    }


def _example(cases):
    for key, result in cases.items():
        executed = result["execution"]
        for name, row in executed["rows"].items():
            bounds = result["without_ticket"]["rows"][name]
            if row["side"] != "BUY" or row["reply"]["qty"] == 0 or row["response"] != 0:
                continue
            if bounds["queue"]["exact"] is not None or not bounds["combined"]:
                continue
            lo, hi = bounds["queue"]["lo"], bounds["queue"]["hi"]
            total = bounds["combined"]
            return {
                "id": key, "security": name, "signal_mark": row["signal"]["mark"],
                "review_mark": row["review_mark"],
                "reply": {k: row["reply"][k] for k in ("qty", "price", "fee", "net")},
                "combined": total,
                "alternatives": [
                    {"a": lo, "status": "FILLED", "protection": total, "response": 0},
                    {"a": hi, "status": "PARTIAL", "protection": 0, "response": total},
                ],
            }
    return None


def study():
    """Обработать подготовленные варианты и сохранить вывод при утрате бланка"""
    cases = {}
    for c in feed.cases():
        actual = execution(c)
        bounds = without_ticket(c)
        feed.require(
            all(actual[k] == bounds[k] for k in (*COST_FIELDS, "combined")),
            "цена исполнения и общий недобор",
        )
        for field in ("protection", "response"):
            interval, amount = bounds[field], actual[field]
            if amount is not None and interval["lo"] is not None:
                feed.require(interval["lo"] <= amount <= interval["hi"], "вклад вне границ")
        cases[c["id"]] = {
            "model": c["model"], "queue": c["queue"],
            "execution": actual, "without_ticket": bounds,
        }
    rows = list(cases.values())
    return {
        "cases": cases,
        "summary": {
            "overall": _count(rows),
            "by_model": {m: _count([r for r in rows if r["model"] == m]) for m in feed.MODELS},
            "same_reply_example": _example(cases),
        },
    }
