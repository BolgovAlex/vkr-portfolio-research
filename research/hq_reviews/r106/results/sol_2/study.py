"""Статическая сверка четырех исполнений каждого сохраненного пакета."""

from fractions import Fraction


CENT = 10_000
SELL_NET_PER_CENT = 9_997
MODELS = ("H", "B", "M")
CASES = ("NONE", "SELL", "BUY", "ALL")


def feasible(result):
    return result["s80"] >= 0 and result["s10"] >= 0


def largest_value(result):
    return (result["nav"] - result["s10"]) // 10


def evaluations(problem, position):
    orders = {issue: row["sent"] for issue, row in problem["rows"].items() if row["sent"]}
    sales = {issue: quantity for issue, quantity in orders.items() if quantity < 0}
    buys = {issue: quantity for issue, quantity in orders.items() if quantity > 0}
    fills = dict(NONE={}, SELL=sales, BUY=buys, ALL=orders)
    prices = {issue: problem["rows"][issue]["limit"] for issue in orders}
    return {case: position(problem, part, {issue: prices[issue] for issue in part}) for case, part in fills.items()}


def unsold_breaches(problem, sell):
    """Те же акции по той же отметке, с меньшим знаменателем NAV."""
    return [issue for issue, row in sorted(problem["rows"].items())
            if row["sent"] >= 0 and sell["nav"] < 10 * row["old"] * row["mark"] * CENT]


def one_missing_sale(problem, all_filled):
    """Вывести чувствительность к одной удержанной акции из линейных запасов."""
    if not feasible(all_filled):
        return {}
    candidates = {}
    for issue, row in sorted(problem["rows"].items()):
        if row["sent"] >= 0:
            continue
        retained = row["mark"] * CENT
        avoid_cost = retained - row["limit"] * SELL_NET_PER_CENT
        issue_after = (row["old"] + row["sent"] + 1) * retained
        s80 = all_filled["s80"] + 8 * avoid_cost - 10 * retained
        own = all_filled["nav"] + avoid_cost - 10 * issue_after
        if s80 < 0 or own < 0:
            candidates[issue] = dict(s80=s80, own_s10=own, nav_gain=avoid_cost)
    return candidates


def one_share_witness(problem, issue, expected, position):
    filled = {key: row["sent"] for key, row in problem["rows"].items() if row["sent"]}
    filled[issue] += 1
    if not filled[issue]:
        del filled[issue]
    prices = {key: problem["rows"][key]["limit"] for key in filled}
    result = position(problem, filled, prices)
    if result["s80"] != expected["s80"] or (expected["own_s10"] < 0) != (result["s10"] < 0):
        raise ValueError(f"STOP witness/{issue}")
    return dict(issue=issue, filled=filled, prices=prices, expected=expected, result=result)


def decimal(value, digits=6):
    """Округлить один раз для вывода, половины по модулю вверх."""
    value = Fraction(value)
    scale = 10 ** digits
    quotient, remainder = divmod(abs(value.numerator) * scale, value.denominator)
    quotient += int(remainder * 2 >= value.denominator)
    whole, fractional = divmod(quotient, scale)
    sign = "-" if value < 0 and quotient else ""
    return f"{sign}{whole}.{fractional:0{digits}d}"


def usd(micro):
    return decimal(Fraction(micro, 1_000_000))


def model_totals(model, case, pairs):
    count = len(pairs)
    base_nav = [base["nav"] for base, _ in pairs]
    results = [result for _, result in pairs]
    fee = [res["fee"] for res in results]
    slippage = [res["slippage"] for res in results]
    delta_stock = [res["stock"] - base["stock"] for base, res in pairs]
    delta_largest = [largest_value(res) - largest_value(base) for base, res in pairs]

    def original_bp(amounts):
        return decimal(sum(Fraction(value, nav) for value, nav in zip(amounts, base_nav)) * 10_000 / count)

    def share_bp(value):
        diff = sum(Fraction(value(res), res["nav"]) - Fraction(value(base), base["nav"]) for base, res in pairs)
        return decimal(diff * 10_000 / count)

    return dict(
        model=model, case=case, decisions=count, feasible=sum(feasible(res) for res in results),
        breach80=sum(res["s80"] < 0 for res in results), breach10=sum(res["s10"] < 0 for res in results),
        fee_usd_sum=usd(sum(fee)), slippage_usd_sum=usd(sum(slippage)),
        stock_value_delta_usd_sum=usd(sum(delta_stock)), max_issue_value_delta_usd_sum=usd(sum(delta_largest)),
        fee_bp_mean=original_bp(fee), slippage_bp_mean=original_bp(slippage),
        stock_value_delta_bp_mean=original_bp(delta_stock), max_issue_value_delta_bp_mean=original_bp(delta_largest),
        stock_share_delta_bp_mean=share_bp(lambda row: row["stock"]),
        max_issue_share_delta_bp_mean=share_bp(largest_value),
    )


def study(packages, position):
    rows = []
    pairs = {(model, case): [] for model in MODELS for case in CASES}
    metrics = (
        "decisions", "all_ok", "none_ok", "buy_bad_when_all_ok",
        "buy_only80_when_all_ok", "buy_only10_when_all_ok", "buy_both_when_all_ok",
        "sell_bad10_when_none_ok", "sell_other_when_none_ok", "sell_other_issues_when_none_ok",
        "sell_changed_critical_when_none_ok", "one_missing_sale_when_all_ok",
        "one_missing_sale_breach80_when_all_ok", "one_missing_sale_breach10_when_all_ok",
    )
    counts = {model: dict.fromkeys(metrics, 0) for model in MODELS}
    witnesses = {model: {} for model in MODELS}
    for model, step, problem, control in packages:
        results = evaluations(problem, position)
        none, sell, buy, all_filled = (results[case] for case in CASES)
        reserve = sum(row["sent"] * row["limit"] * 10_003 for row in problem["rows"].values() if row["sent"] > 0)
        if (reserve, none["s80"], none["s10"]) != control:
            raise ValueError(f"STOP controls/{model}/{step}")
        for case, result in results.items():
            rows.append(dict(model=model, step=step, case=case, **result))
            pairs[model, case].append((none, result))
        count = counts[model]
        known = witnesses[model]
        count["decisions"] += 1
        if feasible(all_filled):
            count["all_ok"] += 1
            if not feasible(buy):
                count["buy_bad_when_all_ok"] += 1
                side = "both" if buy["s80"] < 0 and buy["s10"] < 0 else ("only80" if buy["s80"] < 0 else "only10")
                count[f"buy_{side}_when_all_ok"] += 1
                known.setdefault("buy_bad_when_all_ok", dict(step=step, buy=buy, all=all_filled))
            candidates = one_missing_sale(problem, all_filled)
            if candidates:
                count["one_missing_sale_when_all_ok"] += 1
                for metric, field in (("breach80", "s80"), ("breach10", "own_s10")):
                    violations = [issue for issue, changes in candidates.items() if changes[field] < 0]
                    if violations:
                        count[f"one_missing_sale_{metric}_when_all_ok"] += 1
                        name = f"one_missing_sale_{metric}"
                        if name not in known:
                            issue = violations[0]
                            witness = one_share_witness(problem, issue, candidates[issue], position)
                            known[name] = dict(step=step, all=all_filled, **witness)
        if feasible(none):
            count["none_ok"] += 1
            if sell["s10"] < 0:
                count["sell_bad10_when_none_ok"] += 1
                count["sell_changed_critical_when_none_ok"] += int(sell["issue"] != none["issue"])
                other = unsold_breaches(problem, sell)
                if other:
                    count["sell_other_when_none_ok"] += 1
                    count["sell_other_issues_when_none_ok"] += len(other)
                    issue = other[0]
                    value = problem["rows"][issue]["old"] * problem["rows"][issue]["mark"] * CENT
                    known.setdefault("sell_other_when_none_ok",
                                     dict(step=step, issue=issue, position_micro=value, none=none, sell=sell,
                                          issue_before=none["nav"] - 10 * value, issue_after=sell["nav"] - 10 * value))
    totals = [model_totals(model, case, scopes) for (model, case), scopes in pairs.items() if scopes]
    return rows, totals, counts, witnesses
