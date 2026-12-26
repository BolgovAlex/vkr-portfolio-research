"""Границы, свидетели и сравнение двух задач при одной стоимости"""

from fractions import Fraction as F

from solve import Problem, cheapest, regions, solve, summarize
from source import MODES, TARGETS, check


def ratio(x):
    return f"{x.numerator}/{x.denominator}"


def witness(problem, fixed, name) -> dict:
    bound, changes = problem.minimum(fixed, name)
    check(not set(changes).intersection(fixed), (name, "fixed"))
    values = {k: item.value for k, item in problem.keys.items()}
    values.update(changes)
    value = problem.forms[name].value(values)
    check((bound is None and value <= 0) or bound == value, (name, "witness"))
    return dict(bound="UNBOUNDED_BELOW" if bound is None else "FINITE",
                minimum_micro=bound, witness_micro=value,
                completion=" ".join(f"{k}={changes[k]}" for k in sorted(changes)))


def unit(problem, front, info, out):
    cost, ds, options = cheapest(front, F(1))
    first = min(options)
    out["unit"].append(dict(**info, min_records=cost.numerator, d=" ".join(map(str, ds)),
                            **summarize(options)))
    for i, option in enumerate(sorted(options)):
        for name, f in problem.forms.items():
            w = witness(problem, option, name)
            check(w["witness_micro"] > 0, (option, name))
            out["margins"].append(dict(**info, option_index0=i, keys=" ".join(option),
                                       claim=name, known_micro=f.known, **w))
    for k in first:
        fixed = set(first)-{k}
        lost = 0
        for name in problem.forms:
            w = witness(problem, fixed, name)
            if w["witness_micro"] <= 0:
                out["drop"].append(dict(**info, removed=k, symbol=problem.keys[k].symbol,
                                        claim=name, **w))
                lost += 1
        check(lost, ("redundant", k))


def schedules(mode, fronts):
    for kind, left, right, x in regions(fronts.values()):
        opt = {goal: cheapest(f, x) for goal, f in fronts.items()}
        for goal, (y, ds, solutions) in opt.items():
            # Каждая пара p,d задает линию p + dx, в точке могут совпасть несколько
            structures = " ".join(f"{fronts[goal].best[d][0]}+{d}x" for d in ds)
            yield dict(mode=mode, goal=goal, region=kind, left=ratio(left),
                       right="INF" if right is None else ratio(right),
                       optimal_cost=structures, sample_x=ratio(x), sample_cost=ratio(y),
                       sample_premium=ratio(opt["FIVE"][0]-opt["LEAD"][0]),
                       **summarize(solutions))


def calculate(keys, claims):
    out = {k: [] for k in ("frontier", "unit", "margins", "drop", "cost", "counts", "losses")}
    stats = {}
    for mode in MODES:
        all_claims = Problem(mode, keys, claims)
        if all_claims.incompatible:
            stats[mode] = dict(status="INCOMPATIBLE", keys=list(all_claims.incompatible))
            continue
        stats[mode] = dict(status="OK")
        for k, loss in all_claims.loss.items():
            fields = {name.lower()+"_micro": amount if amount is not None else "INF"
                      for name, amount in zip(claims, loss, strict=True)}
            forced = [n for n, x in zip(claims, loss, strict=True)
                      if x is None or x >= claims[n].known]
            out["losses"].append(dict(mode=mode, key=k, symbol=keys[k].symbol,
                                      forces_in_claims=" ".join(forced), **fields))
        fronts = {}
        for goal, names in TARGETS.items():
            info = dict(mode=mode, goal=goal)
            problem = Problem(mode, keys, {n: claims[n] for n in names})
            front = solve(problem)
            fronts[goal] = front
            for d in range(len(problem.rights)+1):
                p, sets = front.best.get(d, (None, []))
                out["frontier"].append(dict(**info, d=d, min_prices=p,
                                            status="OK" if sets else "IMPOSSIBLE", **summarize(sets)))
            for p in range(len(problem.prices)+1):
                counts = {f"d{d}": front.counts[d, p] for d in range(len(problem.rights)+1)}
                out["counts"].append(dict(**info, p=p, **counts))
            n = len(problem.rights)
            stats[mode][goal] = dict(status=front.status, claims=names,
                forced_prices=problem.must, neutral_prices=problem.neutral,
                variable_prices=problem.variable, feasible_price_states=front.feasible_price_states,
                right_groups=front.right_groups,
                feasible_prices_all_rights=sum(c for (d, _), c in front.counts.items() if d == n),
                feasible_prices_no_rights=sum(c for (d, _), c in front.counts.items() if d == 0))
            if front.best:
                unit(problem, front, info, out)
        if all(f.best for f in fronts.values()):
            out["cost"].extend(schedules(mode, fronts))
    return out, stats
