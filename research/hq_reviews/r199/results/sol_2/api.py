from collections import defaultdict

from r199 import feed


def sheet(s, r, x, request):
    """Проверяет пакет и строит шаблон ответов по всей исходной очереди"""
    if type(request) is not str or not request:
        raise ValueError("STOP")
    try:
        checked = feed.evaluate(s, r, x)
    except ValueError as exc:
        kind, _, reason = str(exc).partition(" ")
        if kind == "UNKNOWN":
            return {
                "status": "UNKNOWN", "reason": reason, "approved": False,
                "orders": {}, "reserve": None, "free": None, "template": None,
            }
        raise ValueError("STOP") from None

    orders = {}
    template = None
    if checked["ok"]:
        orders = {name: [x[name], s["buys"][name][1]] for name in sorted(x)}
        data = {name: None if name in orders else [0, None] for name in sorted(s["buys"])}
        template = {"request": request, "stage": "buys", "data": data}
    breaches = sorted(name for name, margin in checked["margins"].items() if margin < 0)
    if checked["free"] < 0:
        breaches.append("CASH")
    if checked["nav"] <= 0:
        breaches.append("NAV")
    return {
        "status": "PASS",
        "approved": checked["ok"],
        "orders": orders,
        "reserve": checked["reserve"],
        "free": checked["free"],
        "template": template,
        "breaches": breaches,
    }


def _pending(reason):
    return {
        "status": "UNKNOWN", "reason": reason, "accepted": False,
        "reply": None, "spent": None, "free": None, "released": None,
    }


def confirm(s, r, x, request, reply):
    """Проверяет подтверждение перед передачей в учет R184"""
    decision = sheet(s, r, x, request)
    if decision["status"] == "UNKNOWN":
        return _pending(decision["reason"])
    if not decision["approved"]:
        raise ValueError("STOP")
    if reply is None:
        return _pending("NO_REPLY")
    if (
        type(reply) is not dict
        or reply.keys() != {"request", "stage", "data"}
        or reply["request"] != request
        or reply["stage"] != "buys"
        or type(reply["data"]) is not dict
        or reply["data"].keys() != decision["template"]["data"].keys()
    ):
        raise ValueError("STOP")

    approved = decision["orders"]
    data = {}
    spent = 0
    pending = False
    for name in decision["template"]["data"]:
        row = reply["data"][name]
        if row is None:
            pending = True
            continue
        if type(row) is not list or len(row) != 2 or type(row[0]) is not int:
            raise ValueError("STOP")
        quantity, price = row
        if quantity == 0:
            if price is not None:
                raise ValueError("STOP")
        else:
            max_quantity, limit = approved.get(name, (0, 0))
            if not 0 < quantity <= max_quantity or type(price) is not int or not 0 < price <= limit:
                raise ValueError("STOP")
            spent += quantity * price * (feed.CENT + feed.FEE_BP)
        data[name] = [quantity, price]
    if spent > decision["reserve"] or spent > s["cash"]:
        raise ValueError("STOP")
    if pending:
        return _pending("INCOMPLETE_REPLY")
    return {
        "status": "PASS",
        "accepted": True,
        "reply": {"request": request, "stage": "buys", "data": data},
        "spent": spent,
        "free": s["cash"] - spent,
        "released": decision["reserve"] - spent,
    }


def _demo(s, r, x, request, decision):
    if not decision["approved"]:
        return None
    answers = {}
    for mode, divisor in (("full", 1), ("half", 2), ("none", None)):
        data = {}
        for name in decision["template"]["data"]:
            qty, limit = decision["orders"].get(name, (0, None))
            qty = qty // divisor if divisor is not None else 0
            data[name] = [qty, limit if qty else None]
        answers[mode] = confirm(s, r, x, request, {"request": request, "stage": "buys", "data": data})
    return {"sheet": decision, "confirmations": answers}


def study():
    cases = {}
    groups = defaultdict(list)
    demo = None
    request = "TEST-199"
    for key, s, r in feed.cases():
        initial = feed.initial(s)
        removed = min(initial, default=None)
        reduced = {name: qty // 2 for name, qty in initial.items() if name != removed and qty >= 2}
        full = sheet(s, r, initial, request)
        smaller = sheet(s, r, reduced, request)
        empty = sheet(s, r, {}, request)
        case = {
            **full,
            "reduced_x": reduced,
            "reduced": smaller,
            "empty_approved": empty["approved"],
        }
        cases[key] = case
        groups[str(r)].append(case)
        if key == "B/full/100":
            demo = _demo(s, r, reduced, request, smaller)
    return {
        "cases": cases,
        "summary": {
            "n_cases": len(cases),
            "by_radius": {
                r: {
                    "n": len(rows),
                    "original_approved": sum(row["approved"] for row in rows),
                    "reduced_nonempty_approved": sum(
                        row["reduced"]["approved"] and bool(row["reduced"]["orders"]) for row in rows
                    ),
                    "empty_approved": sum(row["empty_approved"] for row in rows),
                }
                for r, rows in groups.items()
            },
            "example_b_full_100": demo,
        },
    }
