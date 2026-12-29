"""Сводки по независимым срезам, точные ступени роста номинала требования"""

from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction as Q
from statistics import mean

from study import CASH, CHANGES, CLAIM, LEGS, MODES, USD, evaluate, usd


def micro(s):
    return int(Decimal(s) * USD)


def rounding(targets):
    for model in ("H", "B"):
        for mode in MODES:
            rows = [r for r in targets if r["mode"] == mode and r["model"] == model]
            loss = [micro(r["loss_usd_total"]) for r in rows]
            bp = [Q(10000 * v, micro(r["nav_usd"])) for r, v in zip(rows, loss)]
            need = [micro(r["buy_need_usd"]) for r in rows]
            high = max(bp)
            yield dict(model=model, mode=mode, rows=len(rows), nonzero=sum(v > 0 for v in loss),
                       mean_loss_usd=usd(mean(Q(v) for v in loss)), max_loss_usd=usd(max(loss)),
                       mean_loss_bp=format(mean(bp), ".10f"), max_loss_bp=format(high, ".10f"),
                       max_bp_count=bp.count(high), first_max_bp=rows[bp.index(high)]["month"],
                       max_need_usd=usd(max(need)), min_slack_usd=usd(CASH - max(need)),
                       not_funded=sum(v > CASH for v in need))


def effects(changes):
    def flag(row, field):
        return bool(row[field + "_a"] or row[field + "_b"])

    def switch(row):
        return any(row["action0_" + i] != row["action1_" + i] for i in LEGS)

    for model in ("H", "B"):
        for label in CHANGES:
            items = [r for r in changes if r["model"] == model and r["comparison"] == label]
            for code in ["ALL"] + sorted({r["codes"] for r in items}):
                rows = [r for r in items if code == "ALL" or r["codes"] == code]
                changed = [r for r in rows if r["l1"]]
                out = dict(model=model, comparison=label, codes=code, rows=len(rows),
                           changed=len(changed), both=sum(bool(r["dq_a"] and r["dq_b"]) for r in rows),
                           weight_changes=sum(flag(r, "weight_changed") for r in rows),
                           weight_and_qty=sum(flag(r, "weight_changed") for r in changed),
                           nominal_changes=sum(flag(r, "ideal_changed") for r in rows),
                           side_changes=sum(switch(r) for r in rows),
                           max_l1=max(r["l1"] for r in rows))
                for i in LEGS:
                    delta = [r["dq_" + i] for r in rows]
                    out["up_" + i] = sum(v > 0 for v in delta)
                    out["down_" + i] = sum(v < 0 for v in delta)
                    out["max_abs_" + i] = max(map(abs, delta))
                    out["sum_delta_" + i] = sum(delta)
                yield out


def sides(changes):
    counts = Counter()
    for r in changes:
        for i in LEGS:
            delta = r["dq_" + i]
            direction = "UP" if delta > 0 else "DOWN" if delta < 0 else "SAME"
            counts[r["model"], r["comparison"], i.upper(), r["action0_" + i],
                   r["action1_" + i], direction] += 1
    for (model, label, asset, before, after, direction), count in sorted(counts.items()):
        yield dict(model=model, comparison=label, asset=asset, old_action=before,
                   new_action=after, direction=direction, rows=count)


def annotate(events):
    for model in ("H", "B"):
        rows = [r for r in events if r["model"] == model]
        first = min(r["month"] for r in rows if r["l1"])
        for r in rows:
            r["is_first"] = int(r["month"] == first)
            r["delta_usd"] = usd(sum(r["dq_" + i] * r["mark_" + i] * 10000 for i in LEGS))
        for field in ("l1", "dq_a", "dq_b", "delta_usd"):
            high = max(Decimal(r[field]) for r in rows)
            for r in rows:
                r["max_" + field] = int(Decimal(r[field]) == high)


def curve(events):
    """Конечный набор аналитических порогов. Все совпадающие скачки учитываются вместе"""
    jumps = defaultdict(Counter)
    for r in events:
        model = r["model"]
        if r["first_usd"] != "":
            jumps[micro(r["first_usd"])][model] += 1
        for i in LEGS:
            for k in range(1, r["dq_" + i] + 1):
                level = 100000 * (r["from_" + i] + k) * r["mark_" + i] - micro(r["nav0_usd"])
                if not 0 < level <= CLAIM:
                    raise ValueError("STOP lot step")
                jumps[level][model + "_" + i] += 1
    cumulative = Counter()
    for level in sorted({0, CLAIM, *jumps}):
        cumulative.update(jumps[level])
        yield dict(claim_usd=usd(level), new_h=jumps[level]["H"], new_b=jumps[level]["B"],
                   changed_h=cumulative["H"], changed_b=cumulative["B"],
                   lots_h_a=cumulative["H_a"], lots_h_b=cumulative["H_b"],
                   lots_b_a=cumulative["B_a"], lots_b_b=cumulative["B_b"])


def build(signals) -> dict[str, list[dict]]:
    targets, changes, events = [], [], []
    for signal in signals:
        for model in ("H", "B"):
            snapshots, transitions, event = evaluate(signal, model)
            targets.extend(snapshots)
            changes.extend(transitions)
            events.append(event)
    annotate(events)
    return dict(targets=targets, transitions=changes, thresholds=events,
                rounding=list(rounding(targets)), effects=list(effects(changes)),
                sides=list(sides(changes)), curve=list(curve(events)))
