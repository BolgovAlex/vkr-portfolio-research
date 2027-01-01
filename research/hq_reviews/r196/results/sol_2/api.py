from collections import defaultdict
from dataclasses import dataclass

from r196 import feed


@dataclass(frozen=True)
class _Limit:
    name: str
    margin: int
    decrease: tuple
    order: tuple


def _dot(left, right):
    return sum(a * b for a, b in zip(left, right))


def _make_limit(name, margin, decrease):
    order = tuple(sorted(range(len(decrease)), key=lambda i: (-decrease[i], i)))
    return _Limit(name, margin, decrease, order)


def _limits(s, full, r, names, marks, costs):
    den = feed.DEN
    empty_margin = den * full["nav"] - r * full["equity"]
    cross = tuple(r * mark - den * cost for mark, cost in zip(marks, costs))
    limits = [
        _make_limit(
            name,
            full["margins"].get(name, empty_margin),
            tuple(value + ((10 * den + 8 * r) * marks[i] if key == name else 0)
                  for i, (key, value) in enumerate(zip(names, cross))),
        )
        for name in sorted(s["old"])
    ]
    total = tuple((5 * den + r) * mark - 4 * den * cost for mark, cost in zip(marks, costs))
    limits.append(_make_limit("TOTAL", full["margins"]["TOTAL"], total))
    return limits


def _first_miss(limit, caps):
    remaining = limit.margin
    missed = [0] * len(caps)
    for i in limit.order:
        loss = limit.decrease[i]
        if loss <= 0:
            break
        needed = remaining // loss + 1
        missed[i] = min(needed, caps[i])
        if needed <= caps[i]:
            return tuple(missed)
        remaining -= loss * caps[i]
    return None


def _allocate(low, high, count, order):
    remaining = count - sum(low)
    if remaining < 0 or count > sum(high):
        return None
    values = list(low)
    for i in order:
        add = min(remaining, high[i] - low[i])
        values[i] += add
        remaining -= add
        if not remaining:
            break
    return tuple(values)


def _best_tie(limits, caps, seed, marks, costs):
    count = sum(seed)
    order = tuple(sorted(range(len(caps)), key=lambda i: (-marks[i], -costs[i], i)))

    def score(missed):
        return _dot(missed, marks), _dot(missed, costs), missed

    best = seed
    best_score = score(seed)
    boxes = [((0,) * len(caps), caps)]
    while boxes:
        low, high = boxes.pop()
        top = _allocate(low, high, count, order)
        if top is None or score(top) <= best_score:
            continue
        possible = None
        for limit in limits:
            if _dot(limit.decrease, top) > limit.margin:
                best, best_score = top, score(top)
                possible = None
                break
            extreme = _allocate(low, high, count, limit.order)
            if possible is None and _dot(limit.decrease, extreme) > limit.margin:
                possible = extreme
        if possible is None:
            continue
        if score(possible) > best_score:
            best, best_score = possible, score(possible)
        # Делим только коробку с допустимым по счетчику кандидатом на нарушение
        i = next(i for i in order if top[i] != possible[i])
        middle = (low[i] + high[i]) // 2
        left_high = high[:i] + (middle,) + high[i + 1 :]
        right_low = low[:i] + (middle + 1,) + low[i + 1 :]
        halves = ((low, left_high), (right_low, high))
        boxes.extend(reversed(halves) if top[i] <= middle else halves)
    return best


def _filled(names, caps, missed):
    return {name: cap - miss for name, cap, miss in zip(names, caps, missed) if cap > miss}


def _closest_limits(s, full, r, x):
    if min(full["margins"].values()) < 0:
        return dict(x)
    names = tuple(sorted(x))
    caps = tuple(x[name] for name in names)
    marks = tuple(s["marks"][name] * feed.CENT for name in names)
    costs = tuple(feed.cost(s["marks"][name], feed.BAND) for name in names)
    limits = _limits(s, full, r, names, marks, costs)
    candidates = [miss for limit in limits if (miss := _first_miss(limit, caps)) is not None]
    if not candidates:
        return None
    seed = min(candidates, key=sum)
    return _filled(names, caps, _best_tie(limits, caps, seed, marks, costs))


def _closest_exit(s, rule, x):
    required = feed.required(s, rule)
    if any(x.get(name, 0) < quantity for name, quantity in required.items()):
        return dict(x)
    candidates = [
        {key: qty - int(key == name) for key, qty in x.items() if qty > int(key == name)}
        for name in required
    ]
    return min(candidates, key=lambda filled: feed.objective(s, filled), default=None)


def _projection(s, deposit, evaluated):
    cash = s["cash"] + deposit
    old_claims = sum(s["claims"].values())
    sale_claim = evaluated["turnover"] - evaluated["loss"]
    nav = evaluated["nav"]
    equity = evaluated["equity"]
    if nav != cash + old_claims + sale_claim + equity:
        raise ValueError("STOP")
    margins = evaluated["margins"]
    return {
        "nav": nav,
        "cash": cash,
        "old_claims": old_claims,
        "sale_claim": sale_claim,
        "equity": equity,
        "turnover": evaluated["turnover"],
        "loss": evaluated["loss"],
        "margins": margins,
        "limits_ok": min(margins.values()) >= 0,
        "exit_ok": evaluated["exit_ok"],
    }


def _absent(reason):
    return {"count": None, "filled": None, "reason": reason}


def shortfall(s, rule, r, x, deposit=0):
    """Находит первое нарушение по суммарному числу непроданных акций"""
    try:
        feed.validate(s, rule, r, deposit)
        feed.sells(s, x)
        full = feed.evaluate(s, rule, r, x, deposit)
    except ValueError as exc:
        kind, _, reason = str(exc).partition(" ")
        if kind == "UNKNOWN":
            return {"status": "UNKNOWN", "reason": reason, **{
                key: _absent("UNKNOWN") for key in ("any", "limits", "exit")
            }}
        raise ValueError("STOP") from None

    initial = _projection(s, deposit, full)
    cached = {tuple(sorted(x.items())): initial}
    required = feed.required(s, rule)

    def witness(filled, field):
        if filled is None:
            return _absent("NO_FAILURE")
        key = tuple(sorted(filled.items()))
        if key not in cached:
            cached[key] = _projection(s, deposit, feed.evaluate(s, rule, r, filled, deposit))
        projected = cached[key]
        if field == "limits":
            bad = sorted(name for name, margin in projected["margins"].items() if margin < 0)
            if not bad:
                raise ValueError("STOP")
            binding = bad[0]
            reason = "TOTAL" if binding == "TOTAL" else "ISSUE"
        else:
            if projected["exit_ok"]:
                raise ValueError("STOP")
            binding = next(name for name, qty in required.items() if filled.get(name, 0) < qty)
            reason = "EXIT"
        return {
            "count": sum(x.values()) - sum(filled.values()),
            "filled": filled,
            "reason": reason,
            "binding": binding,
            "projection": projected,
            "change": {name: projected[name] - initial[name]
                       for name in ("nav", "cash", "sale_claim", "equity", "loss")},
        }

    limits = witness(_closest_limits(s, full, r, x), "limits")
    exit_case = witness(_closest_exit(s, rule, x), "exit")
    closest = min(
        (row for row in (limits, exit_case) if row["count"] is not None),
        key=lambda row: (row["count"], feed.objective(s, row["filled"])),
        default=_absent("NO_FAILURE"),
    )
    return {"status": "PASS", "full": initial, "any": closest, "limits": limits, "exit": exit_case}


def _breakdown(results):
    known = [row for row in results if row["status"] == "PASS"]
    summary = {}
    for field in ("any", "limits", "exit"):
        counts = [row[field]["count"] for row in known]
        positive = [n for n in counts if n is not None and n > 0]
        summary[field] = {
            "already_failed": counts.count(0),
            "one_share": counts.count(1),
            "more_than_one": sum(n > 1 for n in positive),
            "safe_all": counts.count(None),
            "unknown": len(results) - len(known),
            "positive_range": [min(positive), max(positive)] if positive else None,
        }
    return summary


def study():
    cases = {}
    groups = defaultdict(list)
    for key, s, rule, r, base in feed.cases():
        standard = shortfall(s, rule, r, base)
        liquidation = shortfall(s, rule, r, s["old"])
        cases[key] = {**standard, "liquidation": liquidation}
        groups[str(r)].append((standard, liquidation))
    return {
        "cases": cases,
        "summary": {
            "n_cases": len(cases),
            "by_radius": {
                r: {"base": _breakdown([a for a, _ in rows]),
                    "liquidation": _breakdown([b for _, b in rows])}
                for r, rows in groups.items()
            },
        },
    }
