"""Парный разбор утвержденных журналов R93 и R97"""

from r97_sol3_book import InputIssue, claim_details, inspect_book, require


AMOUNTS = ("earned", "paid", "open", "released", "unavailable", "cumulative_released")
COMPOSITIONS = ("earned", "paid", "open", "released")


def _daily_diff(left, right):
    rows = []
    for stamp, before in left.days.items():
        after = right.days[stamp]
        a, b = before.amounts(), after.amounts()
        row = {"date": stamp}
        for name in AMOUNTS:
            row.update({f"base_{name}_micro": a[name], f"changed_{name}_micro": b[name],
                        f"{name}_diff_micro": b[name] - a[name]})
        for name in COMPOSITIONS:
            old, new = getattr(before, name), getattr(after, name)
            row.update({f"base_{name}_claims": len(old), f"changed_{name}_claims": len(new),
                        f"{name}_composition_diff": old != new})
        rows.append(row)
    return rows


def _claim_diff(base, changed):
    a, b = claim_details(base), claim_details(changed)
    rows = []
    for key in sorted(a.keys() | b.keys(), key=lambda key: (key[1], key[0])):
        old, new = a.get(key), b.get(key)
        row = {"security_id": key[0], "origin": key[1],
               "base_present": old is not None, "changed_present": new is not None}
        example = old if old is not None else new
        for field in example:
            if field not in ("security_id", "origin"):
                row["base_" + field] = old[field] if old is not None else None
                row["changed_" + field] = new[field] if new is not None else None
        row["amount_diff_micro"] = (new["amount_micro"] if new is not None else 0) - (
            old["amount_micro"] if old is not None else 0)
        rows.append(row)
    return rows


def _first(rows, field):
    return next((row["date"] for row in rows if row[field]), None)


def analyze(base, changed):
    """Сравнение двух книг на общей границе, суммы R97 минус R93 в микро-USD"""
    try:
        left, right = inspect_book(base, "base"), inspect_book(changed, "changed")
        require((left.year, left.model) == (right.year, right.model), "pair", "YEAR_OR_MODEL_MISMATCH")
        require(left.days and right.days, "daily", "NO_COMMON_CONFIRMED_TRANSITION", "UNKNOWN")
        require(left.through == right.through and tuple(left.days) == tuple(right.days),
                "pair.through", "CONFIRMED_SESSIONS_DIFFER")
    except InputIssue as error:
        return {"status": error.status, "issues": [error.issue]}

    rows = _daily_diff(left, right)
    final = rows[-1]
    totals = {
        "earned_diff_micro": sum(row["earned_diff_micro"] for row in rows),
        "paid_diff_micro": sum(row["paid_diff_micro"] for row in rows),
        "open_diff_micro": final["open_diff_micro"],
        "cumulative_released_diff_micro": final["cumulative_released_diff_micro"],
        "unavailable_diff_micro": final["unavailable_diff_micro"],
        **{f"first_{name}_date": _first(rows, f"{name}_diff_micro") for name in AMOUNTS},
        **{f"first_{name}_composition_date": _first(rows, f"{name}_composition_diff") for name in COMPOSITIONS},
        "earned_composition_only_days": sum(row["earned_composition_diff"] and row["earned_diff_micro"] == 0
                                            for row in rows),
        "open_composition_only_days": sum(row["open_composition_diff"] and row["open_diff_micro"] == 0
                                          for row in rows),
        "paid_composition_only_days": sum(row["paid_composition_diff"] and row["paid_diff_micro"] == 0
                                          for row in rows),
    }
    return {"status": "OK", "year": left.year, "model": left.model, "through": left.through,
            "totals": totals, "rows": rows, "claim_rows": _claim_diff(left, right)}
