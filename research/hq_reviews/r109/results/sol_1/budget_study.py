"""Сопоставление вариантов на одном шаге по опубликованным решениям и остаткам."""

from dataclasses import dataclass

from inputs import BUDGETS, MODELS, STEPS
from limits import PHASES, marked_slacks


MICRO_PER_CENT = 10_000
PAIRS = tuple(zip(BUDGETS, BUDGETS[1:]))
DIFFERENCES = ("target_diff", "initial_diff", "conditional_diff", "sent_diff", "filled_diff", "end_state_diff")


@dataclass(frozen=True)
class Snapshot:
    opening: int
    old: tuple
    marks: tuple
    target: tuple
    initial: tuple
    conditional: tuple | None
    sent: tuple
    filled: tuple
    final_positions: tuple
    cash: int
    claims: tuple

    @property
    def conditional_qty(self):
        return None if self.conditional is None else sum(q for _, q in self.conditional)

    @property
    def sent_buys(self):
        return sum(q for _, q, _ in self.sent if q > 0)

    @property
    def filled_buys(self):
        return sum(q for _, q, _ in self.filled if q > 0)

    @property
    def final_state(self):
        return self.final_positions, self.cash, self.claims

    @property
    def next_input(self):
        return self.final_positions, self.cash + sum(sale + dividend for _, sale, dividend in self.claims)

    @property
    def actual_input(self):
        marks = dict(self.marks)
        return tuple((key, qty, marks[key]) for key, qty in self.old), self.opening


def snapshot(current, orders):
    """Читает вектор одного пакета и его сохраненное конечное состояние."""
    entries = sorted(orders.items())
    phases = current["phases"]
    for phase in PHASES:
        quantity = "old" if phase == "old" else "after"
        price = "close" if phase == "close" else "mark"
        holdings = {k: row[quantity] * row[price] * MICRO_PER_CENT for k, row in entries if row[quantity]}
        p = phases[phase]
        if marked_slacks(p.nav, holdings) != (p.s80, p.s10):
            raise ValueError(f"STOP: не сходится оценка {current['model']}/{current['budget']}/{current['step']} {phase}")

    claims = tuple((k, row["sale"], row["dividend"]) for k, row in entries if row["sale"] or row["dividend"])
    if sum(sale + dividend for _, sale, dividend in claims) != current["claims"]:
        raise ValueError("STOP: не совпали опубликованные требования")
    no_guarantee = current["gate"] == "NO_GUARANTEE"
    conditional = None if no_guarantee else tuple((k, row["conditional"]) for k, row in entries if row["conditional"] > 0)
    return Snapshot(
        opening=current["opening"],
        old=tuple((k, row["old"]) for k, row in entries if row["old"]),
        marks=tuple((k, row["mark"]) for k, row in entries),
        target=tuple((k, row["target"]) for k, row in entries if row["target"]),
        initial=tuple((k, row["initial"], row["limit"]) for k, row in entries if row["initial"]),
        conditional=conditional,
        sent=tuple((k, row["sent"], row["limit"]) for k, row in entries if row["sent"]),
        filled=tuple((k, row["filled"], row["price"]) for k, row in entries if row["filled"]),
        final_positions=tuple((k, row["after"], row["close"]) for k, row in entries if row["after"]),
        cash=current["cash"], claims=claims,
    )


def measure_pair(left, right, a, b):
    same_old, same_marks, same_cash = a.old == b.old, a.marks == b.marks, a.opening == b.opening
    a_qty, b_qty = a.conditional_qty, b.conditional_qty
    known = a_qty is not None and b_qty is not None
    guarantee_known = left["guarantee80"] is not None and right["guarantee80"] is not None
    result = dict(
        model=left["model"], lower_budget=left["budget"], higher_budget=right["budget"], step=left["step"],
        lower_gate=left["gate"], higher_gate=right["gate"],
        same_old=int(same_old), same_marks=int(same_marks), same_opening=int(same_cash),
        same_input=int(same_old and same_marks and same_cash),
        target_diff=int(a.target != b.target), initial_diff=int(a.initial != b.initial),
        conditional_diff=int(a.conditional != b.conditional), sent_diff=int(a.sent != b.sent),
        filled_diff=int(a.filled != b.filled), end_state_diff=int(a.final_state != b.final_state),
        next_input_diff=int(a.next_input != b.next_input) if left["step"] < max(STEPS) else None,
        end_positions_diff=int(a.final_positions != b.final_positions), end_cash_diff=int(a.cash != b.cash),
        end_claims_diff=int(a.claims != b.claims),
        lower_opening_micro=a.opening, higher_opening_micro=b.opening,
        lower_conditional=a_qty, higher_conditional=b_qty, conditional_delta=b_qty - a_qty if known else None,
        lower_sent_buys=a.sent_buys, higher_sent_buys=b.sent_buys, sent_buys_delta=b.sent_buys - a.sent_buys,
        lower_filled_buys=a.filled_buys, higher_filled_buys=b.filled_buys, filled_buys_delta=b.filled_buys - a.filled_buys,
        delta_guarantee80=right["guarantee80"] - left["guarantee80"] if guarantee_known else None,
        delta_guarantee10=right["guarantee10"] - left["guarantee10"] if guarantee_known else None,
    )
    for phase in PHASES:
        x, y = left["phases"][phase], right["phases"][phase]
        result.update({
            f"delta_{phase}80": y.s80 - x.s80, f"delta_{phase}10": y.s10 - x.s10,
            f"lower_relative_{phase}80": int(y.s80 * x.nav < x.s80 * y.nav),
            f"lower_relative_{phase}10": int(y.s10 * x.nav < x.s10 * y.nav),
        })
    return result


def first_step(rows, field):
    return min((row["step"] for row in rows if row[field]), default=None)


def pair_totals(rows):
    comparable = [r for r in rows if r["conditional_delta"] is not None]
    guaranteed = [r for r in rows if r["delta_guarantee80"] is not None]
    result = dict(
        steps=len(rows), same_inputs=sum(r["same_input"] for r in rows),
        comparable_conditional=len(comparable), comparable_guarantee=len(guaranteed),
        fewer_conditional=sum(r["conditional_delta"] < 0 for r in comparable),
        lost_conditional=sum(r["lower_conditional"] is not None and r["higher_conditional"] is None for r in rows),
        gained_conditional=sum(r["lower_conditional"] is None and r["higher_conditional"] is not None for r in rows),
        fewer_sent=sum(r["sent_buys_delta"] < 0 for r in rows),
        fewer_filled=sum(r["filled_buys_delta"] < 0 for r in rows),
        worse_guarantee80=sum(r["delta_guarantee80"] < 0 for r in guaranteed),
        worse_guarantee10=sum(r["delta_guarantee10"] < 0 for r in guaranteed),
        worse_guarantee_union=sum(min(r["delta_guarantee80"], r["delta_guarantee10"]) < 0 for r in guaranteed),
    )
    for field in DIFFERENCES:
        result[field] = sum(row[field] for row in rows)
        result["first_" + field] = first_step(rows, field)
    result["first_changed_next_step"] = min(
        (row["step"] + 1 for row in rows if row["next_input_diff"]), default=None
    )
    for phase in PHASES:
        for cap in ("80", "10"):
            result[f"worse_{phase}{cap}"] = sum(r[f"delta_{phase}{cap}"] < 0 for r in rows)
            result[f"worse_relative_{phase}{cap}"] = sum(r[f"lower_relative_{phase}{cap}"] for r in rows)
        result[f"worse_{phase}_union"] = sum(min(r[f"delta_{phase}80"], r[f"delta_{phase}10"]) < 0 for r in rows)
        result[f"worse_relative_{phase}_union"] = sum(
            bool(r[f"lower_relative_{phase}80"] or r[f"lower_relative_{phase}10"]) for r in rows
        )
    return result


def packet_example(label, pair, orders):
    a = orders[(pair["model"], pair["lower_budget"], pair["step"])]
    b = orders[(pair["model"], pair["higher_budget"], pair["step"])]
    fields = ("mark", "old", "target", "initial", "required", "conditional", "sent", "price", "filled", "after", "close")
    return [
        dict(example=label, model=pair["model"], step=pair["step"], key=key,
             lower_budget=pair["lower_budget"], higher_budget=pair["higher_budget"],
             **{f"{name}_{field}": packet.get(key, {}).get(field)
                for name, packet in (("lower", a), ("higher", b)) for field in fields})
        for key in sorted(a.keys() | b.keys())
    ]


def _find_example(rows, condition):
    return min((r for r in rows if condition(r)), key=lambda r: r["step"], default=None)


def analyze(ledger, orders):
    snapshots = {key: snapshot(ledger[key], packet) for key, packet in orders.items()}
    matched_links = sum(
        snapshots[(model, budget, step)].next_input == snapshots[(model, budget, step + 1)].actual_input
        for model in MODELS for budget in BUDGETS for step in STEPS[:-1]
    )
    link_count = len(MODELS) * len(BUDGETS) * (len(STEPS) - 1)
    if matched_links != link_count:
        raise ValueError("STOP: опубликованные позиции, отметки или открывающая касса не сходятся на стыке")
    detailed, totals = [], []
    for model in MODELS:
        for smaller, larger in PAIRS:
            group = []
            for step in STEPS:
                a, b = (model, smaller, step), (model, larger, step)
                group.append(measure_pair(ledger[a], ledger[b], snapshots[a], snapshots[b]))
            detailed.extend(group)
            for label, rows in (
                ("ALL_INPUTS", group),
                ("SAME_INPUT", [r for r in group if r["same_input"]]),
                ("DIFFERENT_INPUT", [r for r in group if not r["same_input"]]),
            ):
                totals.append(dict(model=model, lower_budget=smaller, higher_budget=larger,
                                   group=label, **pair_totals(rows)))

    same = [r for r in detailed if r["same_input"]]
    own = [r for r in detailed if not r["same_input"]]
    examples = dict(
        same_input_first_sent=_find_example(same, lambda r: r["sent_diff"]),
        divergences_first_fewer_conditional=_find_example(
            own, lambda r: r["conditional_delta"] is not None and r["conditional_delta"] < 0
        ),
        same_input_fewer_sent=_find_example(same, lambda r: r["sent_buys_delta"] < 0),
    )
    example_rows = [
        row for name, pair in examples.items() if pair is not None for row in packet_example(name, pair, orders)
    ]
    return dict(budget_pairs=totals, budget_steps=detailed, budget_examples=example_rows), dict(
        all_pairs=pair_totals(detailed), same_inputs=pair_totals(same), different_inputs=pair_totals(own),
        first_examples=examples, next_inputs_checked=matched_links,
    )
