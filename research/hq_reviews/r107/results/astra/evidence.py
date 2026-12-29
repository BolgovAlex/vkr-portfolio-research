"""Свидетельства минимальности для текущего пакета по отдельным денежным оценкам"""


def endpoints(problem, required, issue=None):
    """Все покупки по лимитам и ровно указанные продажи"""
    cash_and_claims = problem["opening"]
    values = {}
    for key, row in sorted(problem["rows"].items()):
        sent = row["sent"]
        fill = sent if sent > 0 or key in required else 0
        if fill:
            cash_and_claims -= fill * row["limit"] * (10_003 if fill > 0 else 9_997)
        values[key] = (row["old"] + fill) * row["mark"] * 10_000
    nav = cash_and_claims + sum(values.values())
    if issue is not None:
        return nav - 10 * values[issue]
    return 8 * nav - 10 * sum(values.values()), {k: nav - 10 * v for k, v in values.items()}


def worst(slacks):
    return min((s, k) for k, s in slacks.items())


def describe(record, required, packet, problem, inactive):
    model, step = record["model"], record["step"]
    rows = problem["rows"]
    sales = sorted(k for k in rows if rows[k]["sent"] < 0)
    all_sales = set(sales)
    buys = {k for k in rows if rows[k]["sent"] > 0}
    reserve = sum(rows[k]["sent"] * 10_003 * rows[k]["limit"] for k in buys)
    old = [r["old"] * r["mark"] * 10_000 for r in rows.values()]
    initial = (reserve, 8 * problem["nav"] - 10 * sum(old), problem["nav"] - 10 * max(old))
    if initial != tuple(int(packet[k]) for k in ("reserve", "old80", "old10")):
        raise ValueError(f"STOP controls/{model}/{step}")

    base80, _ = endpoints(problem, set())
    full80, full10 = endpoints(problem, all_sales)
    # Отдельная оценка каждого отказа при полных остальных продажах
    optional10 = full10.copy()
    gains = {}
    for key in sales:
        less80, separate = endpoints(problem, all_sales - {key})
        optional10[key] = separate[key]
        gains[key] = full80 - less80
    if base80 + sum(gains.values()) != full80 or any(g <= 0 for g in gains.values()):
        raise ValueError("STOP aggregate decomposition")

    def bounds(keys):
        s80 = base80 + sum(gains[k] for k in keys)
        s10, issue = worst({k: full10[k] if k in keys else v for k, v in optional10.items()})
        return s80, s10, issue

    free, paid = bounds(set()), bounds(all_sales)
    feasible = min(paid[:2]) >= 0
    chosen = set(required) if required is not None else all_sales
    status = "STOP" if not feasible else ("CONDITIONAL" if chosen else "FREE")
    if (feasible != (required is not None) or status != record["status"]
            or not chosen <= all_sales or (feasible and tuple(sorted(chosen)) != required)
            or bounds(chosen) != (record["s80"], record["s10"], record["issue"])):
        raise ValueError("STOP incompatible answer")

    forced = {k for k in sales if optional10[k] < 0}
    extra = chosen - forced
    unused = all_sales - chosen
    shortage = None
    # Для меньшей мощности после всех вынужденных строк проверяем лучший возможный запас
    if feasible:
        if not forced <= chosen or min(bounds(chosen)[:2]) < 0:
            raise ValueError("STOP insufficient confirmations")
        if extra:
            weakest = min(gains[k] for k in extra)
            shortage = record["s80"] - weakest
            if shortage >= 0:
                raise ValueError("STOP shorter set possible")
        if any((-gains[j], j) < (-gains[i], i) for i in extra for j in unused):
            raise ValueError("STOP exchange or tie")

    def witness(keys):
        return {k: rows[k]["sent"] for k in sorted(keys | buys)}

    issue = record["issue"]
    sell10 = all_sales if issue in chosen else all_sales - {issue}
    if (endpoints(problem, chosen)[0] != record["s80"]
            or endpoints(problem, sell10, issue) != record["s10"]):
        raise ValueError("STOP witness")

    exchanges = {k: sorted(j for j in unused if record["s80"] - gains[k] + gains[j] >= 0)
                 for k in extra} if feasible else {}
    fixed80 = sorted(k for k, choices in exchanges.items() if not choices)
    replaceable = sorted(k for k, choices in exchanges.items() if choices)
    reason = ("II_VIOLATION" if not feasible else "NO_CONFIRMATION" if not chosen
              else "COUNT_BY_80" if extra else "COUNT_BY_10")
    certificate = dict(
        model=model, step=step, status=status, sales=len(sales), sales_out=len(inactive & all_sales),
        required=required, forced10=sorted(forced) if feasible else None,
        fixed80_at_min=fixed80 if feasible else None, replaceable=replaceable if feasible else None,
        additional=sorted(extra) if feasible else None, reason=reason,
        I80=free[0], I10=free[1], I_issue=free[2], II80=paid[0], II10=paid[1], II_issue=paid[2],
        after_forced80=bounds(forced)[0] if feasible else None, best_one_less80=shortage,
        s80=record["s80"], s10=record["s10"], issue=issue,
        fill80=witness(chosen), fill10=witness(sell10))
    details = []
    for key in sales:
        if feasible and key in chosen:
            removed = bounds(chosen - {key})
            if min(removed[:2]) >= 0:
                raise ValueError("STOP redundant confirmation")
        else:
            removed = (None, None, None)
        details.append(dict(model=model, step=step, key=key, active=int(key not in inactive),
                            status=status, quantity=-rows[key]["sent"], gain80=gains[key],
                            optional10=optional10[key], confirmed10=full10[key],
                            forced10=int(key in forced) if feasible else None,
                            chosen=int(key in chosen) if feasible else None,
                            fixed_at_min=int(key in forced or key in fixed80) if feasible else None,
                            substitutes=exchanges.get(key),
                            drop80=removed[0], drop10=removed[1], drop_issue=removed[2]))
    return certificate, details
