"""Независимые срезы R104. Все суммы до вывода в миллионных USD"""

from dataclasses import dataclass
from fractions import Fraction as Q

from kelly import MICRO_PER_CENT, target

USD = 1_000_000
CASH = 90_000 * USD
CLAIM = 422_880_000
OLD = (1000, 0)
FIXED = (1000, 2000)
LEGS = ("a", "b")
MODES = ("fixed", "moving", "moving_claim", "fixed_claim")
CHANGES = {
    "marks": ("fixed", "moving"),
    "claim": ("moving", "moving_claim"),
    "fixed_claim": ("fixed", "fixed_claim"),
    "marks_with_claim": ("fixed_claim", "moving_claim"),
}


def usd(micro):
    return format(Q(micro, USD), ".6f")


def ratio(a, b, scale=1):
    return format(scale * Q(a, b), ".10f") if b else ""


def action(q, old):
    return "BUY" if q > old else "SELL" if q < old else "HOLD"


@dataclass(frozen=True)
class Snapshot:
    nav: int
    marks: tuple
    units: tuple
    ideal: tuple
    qty: tuple
    value: tuple
    loss: tuple
    need: int


def budget(qty, old, marks):
    """Цена покрытия всех желаемых покупок по верхним лимитам с комиссией"""
    return sum(max(q - n, 0) * (m * 10010 // 10000) * 10003
               for q, n, m in zip(qty, old, marks, strict=True))


def snapshot(marks, codes, pending=0):
    prices = tuple(m * MICRO_PER_CENT for m in marks)
    nav = CASH + pending + OLD[0] * prices[0]
    qty = target(nav, OLD, codes, marks)
    cap = Q(nav, 10)
    ideal = tuple({"U": cap, "D": Q(0), "N": min(cap, Q(n * p))}[c]
                  for c, p, n in zip(codes, prices, OLD, strict=True))
    value = tuple(q * p for q, p in zip(qty, prices))
    loss = tuple(t - v for t, v in zip(ideal, value))
    if not all(0 <= gap < p for gap, p in zip(loss, prices)):
        raise ValueError("STOP rounding identity")
    return Snapshot(nav, marks, prices, ideal, qty, value, loss, budget(qty, OLD, marks))


def describe(s):
    out: dict[str, int | str] = dict(mark_a=s.marks[0], mark_b=s.marks[1], nav_usd=usd(s.nav),
               cash_usd=usd(CASH), pending_usd=usd(s.nav - CASH - OLD[0] * s.units[0]))
    for i, label in enumerate(LEGS):
        out["target_" + label] = s.qty[i]
        out["action_" + label] = action(s.qty[i], OLD[i])
        out["old_weight_" + label] = ratio(OLD[i] * s.units[i], s.nav)
    for label, amount, actual in (("a", s.ideal[0], s.value[0]), ("b", s.ideal[1], s.value[1]),
                                   ("total", sum(s.ideal), sum(s.value))):
        out["ideal_usd_" + label] = usd(amount)
        out["ideal_weight_" + label] = ratio(amount, s.nav)
        out["value_usd_" + label] = usd(actual)
        out["weight_" + label] = ratio(actual, s.nav)
        out["kept_fraction_" + label] = ratio(actual, amount)
        out["loss_usd_" + label] = usd(amount - actual)
        out["loss_bp_" + label] = ratio(amount - actual, s.nav, 10000)
    out.update(buy_need_usd=usd(s.need), slack_usd=usd(CASH - s.need), funded=int(s.need <= CASH))
    return out


def transition(before, after):
    """Изменение целевого номинала разложено по NAV, весу и дробной части"""
    da, db = (q1 - q0 for q1, q0 in zip(after.qty, before.qty))
    out: dict[str, int | str] = dict(dq_a=da, dq_b=db, l1=abs(da) + abs(db),
               delta_nav_usd=usd(after.nav - before.nav),
               delta_need_usd=usd(after.need - before.need))
    for i, name in enumerate(LEGS):
        w0 = before.ideal[i] / before.nav
        w1 = after.ideal[i] / after.nav
        size = (after.nav - before.nav) * w0
        weight = after.nav * (w1 - w0)
        residual = before.loss[i] - after.loss[i]
        # При изменении цены учитывается также стоимость исходной цели в новых отметках
        reprice = before.qty[i] * (after.units[i] - before.units[i])
        change = (after.qty[i] - before.qty[i]) * after.units[i]
        if change != size + weight + residual - reprice:
            raise ValueError("STOP decomposition")
        for field, value in (("nav_effect", size), ("weight_effect", weight),
                             ("rounding_effect", residual), ("reprice", reprice),
                             ("delta_ideal", after.ideal[i] - before.ideal[i]),
                             ("delta_value", after.value[i] - before.value[i])):
            out[field + "_usd_" + name] = usd(value)
        out["weight_changed_" + name] = int(w0 != w1)
        out["ideal_changed_" + name] = int(after.ideal[i] != before.ideal[i])
        out["from_" + name] = before.qty[i]
        out["to_" + name] = after.qty[i]
        out["action0_" + name] = action(before.qty[i], OLD[i])
        out["action1_" + name] = action(after.qty[i], OLD[i])
    return out


def thresholds(base, raised, codes):
    """Порог первого нового лота для каждой бумаги и всего вектора при росте требования"""
    levels = []
    row = {}
    for i, leg in enumerate(LEGS):
        q = base.qty[i]
        if codes[i] == "D" or (codes[i] == "N" and q == OLD[i]):
            first = None
        else:
            first = 10 * (q + 1) * base.units[i] - base.nav
            levels.append(first)
        gain = raised.qty[i] - q
        if gain < 0 or bool(gain) != (first is not None and first <= CLAIM):
            raise ValueError("STOP claim threshold")
        row["first_" + leg + "_usd"] = usd(first) if first is not None else ""
        row["status_" + leg] = ("D_ZERO" if codes[i] == "D" else "N_HELD") if first is None else "FINITE"
        row["last_reached_" + leg + "_usd"] = usd(10 * raised.qty[i] * base.units[i] - base.nav) if gain else ""
    first = min(levels) if levels else None
    if first is None:
        row.update(first_usd="", first_leg="", before_a="", before_b="", at_a="", at_b="")
    else:
        pre, at = (target(base.nav + r, OLD, codes, base.marks) for r in (first - 1, first))
        if first <= 0 or pre != base.qty or at == pre:
            raise ValueError("STOP threshold witness")
        row.update(first_usd=usd(first), first_leg="+".join(leg.upper() for i, leg in enumerate(LEGS)
                                                          if at[i] > pre[i]),
                   before_a=pre[0], before_b=pre[1], at_a=at[0], at_b=at[1])
    return row


def evaluate(signal, model):
    codes = signal[model.lower()]
    marks = (int(signal["mark_a"]), int(signal["mark_b"]))
    cases = {"fixed": snapshot(FIXED, codes), "moving": snapshot(marks, codes),
             "moving_claim": snapshot(marks, codes, CLAIM), "fixed_claim": snapshot(FIXED, codes, CLAIM)}
    key = dict(month=signal["month"], model=model, codes=codes)
    targets = [dict(**key, mode=mode, **describe(state)) for mode, state in cases.items()]
    changes = {label: dict(**key, comparison=label, **transition(cases[left], cases[right]))
               for label, (left, right) in CHANGES.items()}
    moving, raised = cases["moving"], cases["moving_claim"]
    claim = changes["claim"]
    event = dict(**key, mark_a=marks[0], mark_b=marks[1], nav0_usd=usd(moving.nav),
                 from_a=moving.qty[0], from_b=moving.qty[1], to_a=raised.qty[0], to_b=raised.qty[1],
                 dq_a=claim["dq_a"], dq_b=claim["dq_b"], l1=claim["l1"],
                 **thresholds(moving, raised, codes))
    return targets, list(changes.values()), event
