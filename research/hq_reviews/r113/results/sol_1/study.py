"""Сравнение блоков, крайних потерь, допусков и сохраненных траекторий."""

from collections import Counter
from fractions import Fraction
from math import log1p


PAIR_FIELDS = ("target", "initial", "conditional", "sent", "filled", "after")
MONEY_FIELDS = ("nav", "nav_after", "fee", "slippage", "revaluation", "earned", "paid", "sales", "cash", "claims")
TOTALS = (
    "gross", "fee", "slippage", "economic_cost", "earned", "revaluation", "orders", "fills", "buy_orders",
    "buy_fills", "sale_orders", "sale_fills", "buy_refusals", "sale_refusals", "required_refusals",
    "buy_refused_shares", "sale_refused_shares", "retained_exit_shares", "retained_exit_names",
    "protection_cut_shares", "gate_cut_shares", "bought_shares", "sold_shares", "refused_buy_reserve",
    "purchase_price_improvement",
)


def drawdown(rows):
    at_start = rows[0]["step"] - 1
    peak, high_step = rows[0]["nav"], at_start
    largest = dict(max_drawdown=Fraction(0), peak_step=at_start, trough_step=at_start, peak_nav=peak, trough_nav=peak)
    for row in rows:
        value, step = row["nav_after"], row["step"]
        if value > peak:
            peak, high_step = value, step
        loss = Fraction(peak - value, peak)
        if loss > largest["max_drawdown"]:
            largest = dict(max_drawdown=loss, peak_step=high_step, trough_step=step, peak_nav=peak, trough_nav=value)
    return largest


def _common_metrics(rows, start, end):
    admitted = sum(r["gate"] == "ADMITTED" for r in rows)
    return dict(
        first_step=rows[0]["step"], last_step=rows[-1]["step"], log_growth=log1p((end - start) / start),
        loss_micro=start - end, admitted_steps=admitted, admitted_share=Fraction(admitted, len(rows)),
        **drawdown(rows),
    )


def blocks_by_chain(paths):
    from blocks import LENGTH, block

    tables, chains = [], {}
    for model, records in paths.items():
        own = []
        for at in range(0, len(records), LENGTH):
            batch = records[at:at + LENGTH]
            start, end, loss, turnover = block(batch)
            own.append(dict(
                model=model, block=at // LENGTH, start_nav=start, end_nav=end, loss=loss, turnover=turnover,
                **_common_metrics(batch, start, end),
                **{f: sum(r[f] for r in batch) for f in ("gross", "fee", "slippage", "economic_cost")},
            ))
        start, end = own[0]["start_nav"], own[-1]["end_nav"]
        chains[model] = dict(
            start_nav=start, end_nav=end, loss=Fraction(start - end, start), steps=len(records),
            blocks=len(own), mean_block_turnover=sum(r["turnover"] for r in own) / len(own),
            gates=dict(Counter(r["gate"] for r in records)), actions=dict(Counter(r["action"] for r in records)),
            admitted_without_buy=sum(r["gate"] == "ADMITTED" and r["buy_fills"] == 0 for r in records),
            steps_with_buy_refusal=sum(r["buy_refusals"] > 0 for r in records),
            steps_with_sale_refusal=sum(r["sale_refusals"] > 0 for r in records),
            losing_blocks=sum(r["loss"] > 0 for r in own),
            **_common_metrics(records, start, end),
            **{f: sum(r[f] for r in records) for f in TOTALS},
        )
        tables.extend(own)
    return tables, chains


def tails(blocks):
    models = list(dict.fromkeys(r["model"] for r in blocks))
    own = {m: {r["block"]: r for r in blocks if r["model"] == m} for m in models}
    ranks = {
        m: sorted(own[m], key=lambda b: (-own[m][b]["loss"], b))[:5]
        for m in models
    }
    cross = {}
    for model in models:
        for reference in models:
            selected = ranks[reference]
            loss = sum(own[model][b]["loss"] for b in selected)
            cross[model, reference] = dict(
                model=model, reference=reference, blocks=",".join(str(b) for b in selected),
                block_count=len(selected), loss_sum=loss, mean_loss=loss / len(selected),
                loss_sum_micro=sum(own[model][b]["loss_micro"] for b in selected),
            )
    paired = []
    for a, b in (("H", "M"), ("H", "B"), ("B", "M")):
        aa, ba, ab, bb = (cross[key] for key in ((a, a), (b, a), (a, b), (b, b)))
        shared = sorted(set(ranks[a]) & set(ranks[b]))
        row = dict(first=a, second=b, common_count=len(shared), common_blocks=",".join(map(str, shared)))
        for suffix, field in (("", "loss_sum"), ("_micro", "loss_sum_micro")):
            row.update({
                "own_difference" + suffix: aa[field] - bb[field],
                "same_first_set" + suffix: aa[field] - ba[field],
                "change_second_set" + suffix: ba[field] - bb[field],
                "same_second_set" + suffix: ab[field] - bb[field],
                "change_first_set" + suffix: aa[field] - ab[field],
            })
        paired.append(row)
    worst = {m: [own[m][b] for b in ranks[m]] for m in models}
    return list(cross.values()), paired, worst


def limit_counts(paths):
    from audit import GATES, STAGES, excess

    table = []
    for model, records in paths.items():
        for gate in ("ALL", *GATES):
            rows = records if gate == "ALL" else [r for r in records if r["gate"] == gate]
            previous = None
            for stage in STAGES:
                masks = [excess(r, stage) for r in rows]
                result = dict(model=model, gate=gate, stage=stage, steps=len(rows))
                for name in ("80", "10", "both", "any"):
                    result["over_" + name] = sum(mask[name] for mask in masks)
                    result["new_" + name] = None if previous is None else sum(
                        not a[name] and b[name] for a, b in zip(previous, masks, strict=True)
                    )
                    result["restored_" + name] = None if previous is None else sum(
                        a[name] and not b[name] for a, b in zip(previous, masks, strict=True)
                    )
                previous = masks
                table.append(result)
    return table


def compare_steps(paths, orders, selected):
    from blocks import FIRST, LENGTH

    differences, first = [], {}
    for h, m in zip(paths["H"], paths["M"], strict=True):
        t = h["step"]
        if m["step"] != t or selected["H", t] != selected["M", t]:
            raise ValueError(f"STOP: разные шаги или выделенные восьмерки H и M на {t}")
        old, new = orders["H", t], orders["M", t]
        keys = sorted(old.keys() | new.keys())
        h_holdings = frozenset(key for key, row in old.items() if row["after"] > 0)
        m_holdings = frozenset(key for key, row in new.items() if row["after"] > 0)
        line = dict(
            step=t, block=(t - FIRST) // LENGTH,
            overlap_h_m=len(selected["H", t]), overlap_h_b=len(selected["H", t] & selected["B", t]),
            h_held=len(h_holdings), m_held=len(m_holdings), held_intersection=len(h_holdings & m_holdings),
            same_held_roster=h_holdings == m_holdings,
            h_gate=h["gate"], m_gate=m["gate"],
        )
        for field in PAIR_FIELDS:
            different = [
                (key, old.get(key, {}).get(field, 0), new.get(key, {}).get(field, 0))
                for key in keys if old.get(key, {}).get(field, 0) != new.get(key, {}).get(field, 0)
            ]
            line[field + "_different_keys"] = len(different)
            if different and field not in first:
                key, h_value, m_value = different[0]
                first[field] = dict(step=t, key=key, different_keys=len(different), h=h_value, m=m_value)
        for field in MONEY_FIELDS:
            line[field + "_m_minus_h"] = m[field] - h[field]
            if field in ("nav", "nav_after") and m[field] != h[field] and field not in first:
                first[field] = dict(step=t, h=h[field], m=m[field])
        line["change_in_nav_gap"] = line["nav_after_m_minus_h"] - line["nav_m_minus_h"]
        differences.append(line)
    return differences, first


def trace_first(paths, orders, checked, first):
    steps = sorted({row["step"] for row in first.values()})
    money, lines = [], []
    for step in steps:
        for model in ("H", "M"):
            order_index = model, step
            money.append(next(r for r in paths[model] if r["step"] == step))
            for key, order in sorted(orders[order_index].items()):
                sums = checked[order_index][key]
                lines.append(dict(
                    **{f: order[f] for f in (
                        "model", "step", "key", "selected", "mark", "old", "target", "initial", "limit",
                        "required", "conditional", "sent", "price", "filled", "after", "close",
                    )},
                    **{f: sums[f] for f in ("gross", "paid", "sales", "fee", "slippage", "earned", "revaluation", "after_close")},
                ))
    return money, lines


def analyze(ledger, orders):
    from audit import audit_paths

    paths, checked, selected = audit_paths(ledger, orders)
    blocks, chains = blocks_by_chain(paths)
    tail_table, tail_pairs, worst = tails(blocks)
    stages = limit_counts(paths)
    changes, first = compare_steps(paths, orders, selected)
    first_money, first_orders = trace_first(paths, orders, checked, first)
    receipt = dict(
        chains=chains, technical_stops=0, worst=worst, tails=tail_table, tail_pairs=tail_pairs,
        stage_counts=stages, first_differences=first, first_money=first_money,
        first_orders=first_orders, same_h_m_selection_steps=len(changes),
        same_h_m_holdings_steps=sum(r["same_held_roster"] for r in changes),
        overlap_h_b=dict(sorted(Counter(r["overlap_h_b"] for r in changes).items())),
    )
    return (blocks, tail_table, tail_pairs, stages, [r for records in paths.values() for r in records],
            changes, first_orders), receipt
