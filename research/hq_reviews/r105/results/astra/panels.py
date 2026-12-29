"""Независимые срезы TEST. Ни одного переноса счета или обращения к исходам"""

from fractions import Fraction as F


NAV = 100_000 * 1_000_000
NAIVE = NAV // 10


def states(t, signal, keys):
    """Два состояния до решения на одних и тех же отметках"""
    old = {}
    for shift in range(-2, 6):
        key = keys[(2 * t + shift) % 600]
        old[key] = 900_000 // signal["marks"][key]
    if (signal["step"] != t or len(set(signal["active"])) != 500
            or len(set(old).difference(signal["active"])) != 2
            or set(signal["h"]) | set(signal["b"]) != set(signal["active"][:10])
            or set(signal["h"]) & set(signal["b"]) != set(signal["active"][:6])):
        raise ValueError(f"STOP signal/{t} composition")
    return {"CASH": {}, "OLD": old}


def check(condition, step, name):
    if not condition:
        raise ValueError(f"UNKNOWN TEST/{step}/{name}")


def measure(kelly, signal, model, state, old):
    """При том же NAV по отдельности убрать плату за выход и все комиссии"""
    t = signal["step"]
    keys = signal[model.lower()]
    marks = signal["marks"]
    w = kelly.weights(NAV, old, marks, keys)
    targets = kelly.target(NAV, old, marks, keys)
    inside = {k: v for k, v in old.items() if k in keys}
    without = kelly.target(NAV, inside, marks, keys)
    check(set(w) == set(targets) == set(without) == set(keys)
          and len(set(w.values())) == 1, t, "targets")
    y = w[keys[0]]
    bound = y * NAV
    held = sum(old[k] * marks[k] * 10_000 for k in sorted(old))
    outside = sum(old[k] * marks[k] * 10_000 for k in sorted(old) if k not in keys)
    exit_cost = outside * 3 // 10_000
    check(all(old.get(k, 0) * marks[k] * 10_000 < bound for k in keys), t, "buy region")
    # Здесь все восемь сумм слева от корня. Независимая формула без сортировки
    base = F(NAV * 10_000 + 3 * (held - outside), 100_024)
    check(bound == base - F(3 * outside, 100_024), t, "exit price")
    fee = F(3, 10_000) * (8 * bound - held + 2 * outside)
    check(10 * bound + fee == NAV, t, "fixed point")

    rows = []
    for key in sorted(set(old) | set(keys)):
        mark = marks[key]
        price = mark * 10_000
        qty = old.get(key, 0)
        selected = key in keys
        lot = targets.get(key, 0)
        no_exit = without.get(key, 0)
        naive = NAIVE // price if selected else 0
        check(not selected or (lot == bound // price and no_exit == base // price
                               and qty <= lot <= no_exit <= naive), t, "lots")
        rows.append(dict(step=t, state=state, model=model, key=key,
                         kind="SELECTED" if selected else "EXIT", mark_cent=mark,
                         old=qty, weight=w.get(key, 0), target=lot, change=lot - qty,
                         no_exit=no_exit, naive=naive, naive_change=naive - qty,
                         gap=naive - lot, exit_gap=no_exit - lot,
                         amount_micro=price * lot, shift_micro=(naive - lot) * price))
    lots = sum(row["gap"] for row in rows)
    out_lots = sum(row["exit_gap"] for row in rows)
    final = sum(row["amount_micro"] for row in rows)
    shift = sum(row["shift_micro"] for row in rows)
    no_fee_value = final + shift
    vs_exit = sum(row["exit_gap"] * row["mark_cent"] * 10_000 for row in rows)
    fee_effect = 8 * (NAIVE - bound)
    rounding = 8 * bound - final
    naive_rounding = 8 * NAIVE - no_fee_value
    check(shift == fee_effect + rounding - naive_rounding, t, "decomposition")

    # Снова оценить ограничения у целых целей по их собственному обороту
    def breaches(column):
        cost = sum(3 * r["mark_cent"] * abs(r[column] - r["old"]) for r in rows)
        values = [10_000 * r["mark_cent"] * r[column] for r in rows]
        return (sum(10 * v > NAV - cost for v in values),
                int(10 * sum(values) > 8 * (NAV - cost)))

    individual, joint = breaches("target")
    naive_individual, naive_joint = breaches("naive")
    check(individual == joint == 0, t, "rounded caps")
    package = dict(
        step=t, state=state, model=model, nav_micro=NAV, cash_micro=NAV - held,
        outside_micro=outside, exit_cost_micro=exit_cost, fee_micro=fee,
        weight=y, cap_micro=bound, total_cap_micro=8 * bound,
        no_exit_cap_micro=base, naive_cap_micro=NAIVE, rounded_micro=final,
        naive_rounded_micro=no_fee_value, continuous_drop_micro=fee_effect,
        rounding_micro=rounding, naive_rounding_micro=naive_rounding,
        rounding_delta_micro=rounding - naive_rounding, shift_micro=shift,
        exit_continuous_micro=8 * (base - bound), exit_shift_micro=vs_exit,
        lines=sum(r["gap"] > 0 for r in rows), shares=lots, exit_shares=out_lots,
        naive_over_names=naive_individual, naive_over_total=naive_joint,
        over_names=individual, over_total=joint)
    return w, package, rows


def stats(group):
    def peak(field):
        top = max(s[field] for s in group)
        steps = [s["step"] for s in group if s[field] == top]
        return {"value": top, "first": steps[0], "ties": len(steps)}

    def count(field):
        return sum(s[field] > 0 for s in group)

    def first(field):
        return next((s["step"] for s in group if s[field] > 0), None)

    return dict(
        packages=len(group), changed=count("shares"), lines=sum(s["lines"] for s in group),
        shares=sum(s["shares"] for s in group), first=first("shares"),
        peak_shares=peak("shares"), peak_shift_micro=peak("shift_micro"),
        peak_continuous_micro=peak("continuous_drop_micro"),
        peak_rounding_micro=peak("rounding_micro"),
        min_cap_micro=min(s["cap_micro"] for s in group),
        max_cap_micro=max(s["cap_micro"] for s in group),
        mean_continuous_micro=sum(s["continuous_drop_micro"] for s in group) / len(group),
        mean_shift_micro=F(sum(s["shift_micro"] for s in group), len(group)),
        mean_rounding_micro=sum(s["rounding_micro"] for s in group) / len(group),
        with_exit=count("exit_cost_micro"), exit_changed=count("exit_shares"),
        exit_shares=sum(s["exit_shares"] for s in group), first_exit=first("exit_shares"),
        peak_exit_shift_micro=peak("exit_shift_micro") if count("exit_shares") else None,
        max_exit_cost_micro=max(s["exit_cost_micro"] for s in group),
        max_exit_continuous_micro=max(s["exit_continuous_micro"] for s in group),
        naive_over_names=count("naive_over_names"), naive_over_total=count("naive_over_total"),
        over_names=count("over_names"), over_total=count("over_total"))


def holding(kelly, cert, table, constants):
    """Восемь одновременных изломов и отдельная плата за выход"""
    nav = 100_003_000_000
    selected = tuple(f"T{i:03}" for i in range(8))
    old = dict.fromkeys((*selected, "T599"), 100)
    marks = dict.fromkeys(old, 10_000)
    w = kelly.weights(nav, old, marks, selected)
    lots = kelly.target(nav, old, marks, selected)
    check(all(x == F(10_000, 100_003) for x in w.values()) and
          lots == dict.fromkeys(selected, 100), "HOLD", "ties")
    _, proof = cert.check(table, constants, nav, old, marks, w, "HOLD", "TIES")
    return dict(nav_micro=nav, outside_micro=10_000_000_000,
                exit_cost_micro=3_000_000, lots_each=100, weight_each=w[selected[0]],
                upper_each=proof[0]["upper"], aggregate=0)


def rounding_sale(kelly, cert, table, constants):
    """Контрпример к переносу потолка на округленные количества при продаже"""
    nav = 100_000_060_300
    selected = tuple(f"T{i:03}" for i in range(8))
    old = dict.fromkeys(selected, 100)
    marks = dict.fromkeys(selected, 10_000)
    old["T007"] = 101
    marks["T007"] = 10_100
    w = kelly.weights(nav, old, marks, selected)
    lots = kelly.target(nav, old, marks, selected)
    cert.check(table, constants, nav, old, marks, w, "SALE", "TIES")
    amount = nav * w["T000"]
    cost = sum(3 * marks[k] * abs(old[k] - lots[k]) for k in selected)
    excess = [lots[k] * marks[k] * 10_000 - F(nav - cost, 10) for k in selected]
    check(amount == 10_000_000_000 and lots["T007"] == 99 and
          excess[:7] == [30] * 7 and sum(excess) < 0, "SALE", "rounded caps")
    return dict(nav_micro=nav, cap_micro=amount, continuous_cost_micro=nav - 10 * amount,
                rounded_cost_micro=cost, excess_micro=max(excess),
                over_names=sum(x > 0 for x in excess), over_total=0)


def study(fixture, kelly, cert):
    table, constants = cert.normalized()
    packages, targets, trace, multipliers = [], [], [], []
    for t in range(600):
        signal = fixture.signal(t)
        for state, old in states(t, signal, fixture.KEYS).items():
            for model in ("H", "B"):
                w, package, rows = measure(kelly, signal, model, state, old)
                packages.append(package)
                targets.extend(rows)
                if model == "H" and t < 2:
                    scenarios, checks = cert.check(table, constants, NAV, old, signal["marks"],
                                                   w, t, state)
                    trace.extend(scenarios)
                    multipliers.extend(checks)
    groups = {f"{s}_{m}": stats([r for r in packages if r["state"] == s and r["model"] == m])
              for s in ("CASH", "OLD") for m in ("H", "B")}
    nine = F(9 * 9, 100)
    check(F(9, 100) <= F(1, 10) and nine > F(4, 5), "NINE", "aggregate")
    summary = dict(steps=600, packages=len(packages), groups=groups,
                   changed=sum(r["shares"] > 0 for r in packages),
                   shares=sum(r["shares"] for r in packages),
                   naive_over_names=sum(r["naive_over_names"] for r in packages),
                   naive_over_total=sum(r["naive_over_total"] for r in packages),
                   naive_breach_matches_gap=all(r["naive_over_names"] == r["lines"]
                                                for r in packages),
                   exit_changed=sum(r["exit_shares"] > 0 for r in packages),
                   exit_shares=sum(r["exit_shares"] for r in packages),
                   peak_shift_micro=max(r["shift_micro"] for r in packages),
                   normalized=constants, ticket_rows=len(targets),
                   scenarios=len(trace), multipliers=len(multipliers),
                   holding=holding(kelly, cert, table, constants),
                   rounding_sale=rounding_sale(kelly, cert, table, constants),
                   nine_unchanged=dict(each=F(9, 100), total=nine, turnover=0,
                                       individual="PASS", aggregate="STOP"))
    return summary, {"packages": packages, "targets": targets,
                     "scenarios": trace, "multipliers": multipliers}
