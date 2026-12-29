"""Независимые денежные оценки и причины отказа для одного пакета"""


def settlement(problem, sales):
    """Все покупки и указанные продажи по лимитам, оценка остатков по отметкам"""
    funds = problem["opening"]
    values = {}
    for key, row in sorted(problem["rows"].items()):
        qty = row["sent"] if row["sent"] > 0 or key in sales else 0
        if qty:
            funds -= qty * row["limit"] * (10_003 if qty > 0 else 9_997)
        values[key] = (row["old"] + qty) * row["mark"] * 10_000
    nav = funds + sum(values.values())
    return 8 * nav - 10 * sum(values.values()), {k: nav - 10 * v for k, v in values.items()}


def inspect(packet, problem, inactive, results):
    model, step = packet["model"], int(packet["step"])
    rows = problem["rows"]
    old = [r["old"] * r["mark"] * 10_000 for r in rows.values()]
    buys = {k for k in rows if rows[k]["sent"] > 0}
    reserve = sum(rows[k]["sent"] * 10_003 * rows[k]["limit"] for k in buys)
    initial = reserve, 8 * problem["nav"] - 10 * sum(old), problem["nav"] - 10 * max(old)
    if initial != tuple(int(packet[k]) for k in ("reserve", "old80", "old10")):
        raise ValueError(f"STOP initial controls/{model}/{step}")

    sales = {k for k in rows if rows[k]["sent"] < 0}
    all80, full = settlement(problem, sales)
    impossible = min(all80, min(full.values())) < 0
    free = full.copy()
    gain, size = {}, {}
    for key in sorted(sales):
        without, separate = settlement(problem, sales - {key})
        gain[key] = all80 - without
        free[key] = separate[key]
        size[key] = -rows[key]["sent"] * rows[key]["mark"] * 10_000
    forced = {k for k in sales if free[k] < 0}
    extra = sorted(sales - forced, key=lambda k: (-gain[k], k))
    largest = sorted(sales, key=lambda k: (-size[k], k))

    def limits(keys):
        s80, _ = settlement(problem, keys)
        s10, issue = min((full[k] if k in keys else free[k], k) for k in rows)
        return s80, s10, issue

    def fill(keys):
        return {k: rows[k]["sent"] for k in sorted(keys | buys)}

    causes, diagnostics, details = [], [], []
    for budget, result in results.items():
        cap = len(sales) if budget == "ALL" else min(int(budget), len(sales))
        allowed = result["status"] != "STOP"
        a = result["required"]
        spare = cap - len(forced)
        best = forced | set(extra[:spare]) if spare >= 0 else set()
        if impossible:
            reason = "IMPOSSIBLE"
        elif spare < 0:
            reason = "LIMIT10"
        elif limits(best)[0] < 0:
            reason = "LIMIT80"
        else:
            reason = "PASS"
        if (reason == "PASS") != allowed:
            raise ValueError(f"STOP reason/{model}/{step}/{budget}")
        if allowed:
            chosen = set(a)
            opts = len(a) - len(forced)
            if (not forced <= chosen or not chosen <= sales or len(a) > cap or
                    a != tuple(sorted(forced | set(extra[:opts]))) or
                    (opts and limits(forced | set(extra[:opts - 1]))[0] >= 0)):
                raise ValueError("STOP minimality")
            if (limits(chosen) != (result["s80"], result["s10"], result["issue"]) or
                    min(result["s80"], result["s10"]) < 0):
                raise ValueError("STOP slacks")
        elif any(v is not None for k, v in result.items() if k != "status"):
            raise ValueError("STOP populated refusal")

        causes.append(dict(model=model, step=step, budget=budget, cap=cap,
                           sales=len(sales), off_list=len(inactive & sales), reason=reason,
                           forced10=sorted(forced) if not impossible else None,
                           need10=len(forced) if not impossible else None,
                           fail_all80=int(all80 < 0), fail_all10=int(min(full.values()) < 0)))
        if budget not in ("1", "2"):
            continue

        pick = set(largest[:cap])
        top80, top10, issue = limits(pick)
        ok = min(top80, top10) >= 0
        if ok and not allowed:
            raise ValueError("STOP feasible counterexample")
        if not allowed:
            label = "BOTH_STOP"
        elif not ok:
            label = "LOST"
        elif len(pick) > len(a):
            label = "EXCESS"
        elif pick == set(a):
            label = "EXACT"
        elif top80 < result["s80"]:
            label = "LOWER80"
        else:
            label = "TIE"
        # Первый префикс крупнейших, если он вообще достаточен при этом бюджете
        shortest = next((tuple(sorted(largest[:j])) for j in range(cap + 1)
                         if min(limits(set(largest[:j]))[:2]) >= 0), None)
        first_ok = shortest is not None
        if first_ok != ok:
            raise ValueError("STOP non-monotone prefix")
        diagnostics.append(dict(
            model=model, step=step, budget=budget, label=label, top=sorted(pick),
            top80=top80 if allowed else None, top10=top10 if allowed else None,
            top_issue=issue if allowed else None, top_pass=int(ok),
            missed10=sorted(forced - pick) if not impossible else None,
            required=a, s80=result["s80"], s10=result["s10"], issue=result["issue"],
            early=shortest, early_exact=int(shortest == a) if allowed else None,
            reserve_micro=reserve,
            extra_rows=len(pick)-len(a) if ok else None,
            extra_value_micro=sum(size[k] for k in pick - set(a)) if ok else None,
            displaced_rows=len(set(a) - pick) if ok else None))
        if label in ("LOST", "EXCESS"):
            for title, keys in (("EXACT", set(a)), ("LARGEST", pick)):
                s80, s10, key10 = limits(keys)
                sell10 = sales if key10 in keys else sales - {key10}
                if min(settlement(problem, sell10)[1].values()) != s10:
                    raise ValueError("STOP witness")
                details.append(dict(model=model, step=step, budget=budget, rule=title,
                                    confirmed=sorted(keys), s80=s80, s10=s10, issue=key10,
                                    fill80=fill(keys), fill10=fill(sell10),
                                    size_micro={k: size[k] for k in sorted(sales)},
                                    gain80=gain, outside=sorted(inactive & sales)))
    return causes, diagnostics, details


def small_examples(certify):
    """Два отдельных примера в центах, вне счетчиков статических срезов"""
    def row(old, mark, sent, limit):
        return dict(old=old, mark=mark, sent=sent, limit=limit)

    singles = {"A": row(1, 800, -1, 800), "B": row(1, 700, -1, 700),
               "Z": row(2, 600, -1, 600), "X": row(0, 500, 1, 500)}
    total: dict[str, dict] = {"A": row(1, 900, -1, 850), "B": row(1, 899, -1, 899),
             "X": row(0, 781, 1, 781)}
    total.update({key: row(1, 900, 0, None) for key in "CDEFGHI"})
    result = []
    for label, rows, opening, budgets in (("INDIVIDUAL", singles, 73_000_000, (1, 2)),
                                         ("AGGREGATE", total, 19_010_000, (1,))):
        example = dict(nav=100_000_000, opening=opening, rows=rows)
        sales = {k for k in rows if rows[k]["sent"] < 0}
        ranked = sorted(sales, key=lambda k: (rows[k]["mark"] * rows[k]["sent"], k))
        for budget in budgets:
            exact = certify(example, budget)
            top = set(ranked[:budget])
            a, _ = settlement(example, top)
            b, issue = min((settlement(example, sales if k in top else sales - {k})[1][k], k)
                           for k in rows)
            if exact["status"] == "STOP" or min(a, b) >= 0:
                raise ValueError("STOP synthetic witness")
            result.append(dict(example=label, budget=budget, **exact, top=sorted(top),
                               top80=a, top10=b, top_issue=issue))
    return result
