"""Доступность цели и стоимость сокращения до подачи"""

from collections import Counter, defaultdict
from fractions import Fraction

from r203 import feed


DEN = 10_000
FEE_BP = 3
SIGNS = ("POS", "NEG", "ZERO", "UNKNOWN")
CONTROL = "B/2020-04-30"


def _number(amount):
    return int(amount) if amount.denominator == 1 else str(amount)


def _bp(amount, start):
    return str(feed.bp(amount, start)) if amount is not None and start else None


def intent(p):
    """Проверить целевой пакет, используя только сведения на сигнале"""
    reserve, slack = p["reserve"], p["slack"]
    feed.require(all(type(v) is int and v >= 0 for v in (reserve, slack, p["start"])), "деньги плана")
    reserve_scaled = known_target_scaled = 0
    cuts, unpriced = {}, []
    for name, row in sorted(p["positions"].items()):
        held, target, sent, mark, limit = (row[k] for k in ("held", "target", "sent", "m", "limit"))
        feed.require(
            all(type(v) is int for v in (held, target, sent, mark))
            and min(held, target) >= 0 and mark > 0,
            "позиция плана",
        )
        desired = target - held
        feed.require(min(0, desired) <= sent <= max(0, desired), "подача")
        feed.require(
            (not sent and limit is None) or (type(limit) is int and limit > 0),
            "лимит",
        )
        cut = desired - sent
        if cut:
            cuts[name] = {"qty": cut, "notional": abs(cut) * mark}
        if sent > 0:
            reserve_scaled += sent * limit * (DEN + FEE_BP)
        if desired > 0:
            if limit is None:
                unpriced.append(name)
            else:
                known_target_scaled += desired * limit * (DEN + FEE_BP)

    feed.require(reserve_scaled == reserve * DEN, "резерв по лимитам")
    cash = reserve + slack
    known_target = Fraction(known_target_scaled, DEN)
    gap = max(Fraction(0), known_target - cash)
    return {
        "status": feed.UNKNOWN if unpriced else feed.PASS,
        "reserve": reserve,
        "slack": slack,
        "cash": cash,
        "cut_count": sum(abs(row["qty"]) for row in cuts.values()),
        "cut_notional": sum(row["notional"] for row in cuts.values()),
        "cuts": cuts,
        "known_target_reserve": _number(known_target),
        "known_extra_reserve": _number(known_target - reserve),
        "shortfall_lo": _number(gap),
        "shortfall": None if unpriced else _number(gap),
        "target_affordable": False if gap else None if unpriced else True,
        "unpriced_buy_limits": unpriced,
    }


def _form(constant, coeff):
    exact = None if coeff else constant
    if not coeff:
        sign = "POS" if constant > 0 else "NEG" if constant < 0 else "ZERO"
    elif constant > 0 and all(k > 0 for k in coeff.values()):
        sign = "POS"
    elif constant < 0 and all(k < 0 for k in coeff.values()):
        sign = "NEG"
    else:
        sign = "UNKNOWN"
    return dict(constant=constant, coeff=coeff, exact=exact, sign=sign)


def _contribution(qty, mark, close, key):
    if not qty:
        return _form(0, {})
    if close is None:
        return _form(-qty * mark, {key: qty})
    return _form(qty * (close - mark), {})


def _allocation(c, plan):
    lines, coeff = {}, {}
    total = 0
    for row in feed.lines(c):
        name = row["security"]
        n, sent, q, mark, close = (row[k] for k in ("n", "sent", "q", "m", "v"))
        feed.require(type(q) is int and min(0, sent) <= q <= max(0, sent), "количество исполнения")
        feed.require(close is None or (type(close) is int and close > 0), "отметка пересмотра")
        key = f"{c['end']}/{name}"
        cut_qty, rejected_qty = n - sent, sent - q
        cut = _contribution(cut_qty, mark, close, key)
        rejected = _contribution(rejected_qty, mark, close, key)
        total += cut["constant"]
        coeff.update(cut["coeff"])
        lines[name] = {
            "n": n, "sent": sent, "q": q, "m": mark, "v": close,
            "cut_qty": cut_qty, "rejected_qty": rejected_qty, "cut_notional": abs(cut_qty) * mark,
            "cut": cut, "rejected": rejected,
            "cut_bp": _bp(cut["exact"], c["start"]),
            "rejected_bp": _bp(rejected["exact"], c["start"]),
        }

    cut = _form(total, coeff)
    return {
        **plan,
        "cut": cut,
        "cut_bp": _bp(cut["exact"], c["start"]),
        "lines": lines,
    }


def allocation(c):
    """Добавить цену сокращения к следующему пересмотру из той же книги"""
    return _allocation(c, intent(c))


def _summary(rows):
    signs = Counter(row["cut"]["sign"] for row in rows)
    return {
        "n": len(rows),
        "position_rows": sum(len(row["lines"]) for row in rows),
        "valuation_days": sum(row["valuation_days"] for row in rows),
        "cut_decisions": sum(bool(row["cut_count"]) for row in rows),
        "cut_lines": sum(len(row["cuts"]) for row in rows),
        "unknown_buy_limits": sum(len(row["unpriced_buy_limits"]) for row in rows),
        "funding_unknown": sum(row["status"] == feed.UNKNOWN for row in rows),
        "target_affordable": sum(row["target_affordable"] is True for row in rows),
        "known_shortfall": sum(row["shortfall"] not in (0, None) for row in rows),
        "shortfall_proved": sum(row["target_affordable"] is False for row in rows),
        "cut_unpriced": sum(len(row["cut"]["coeff"]) for row in rows),
        "cut_inexact": sum(row["cut"]["exact"] is None for row in rows),
        "cut_sign": {key: signs[key] for key in SIGNS},
        "overlap_lines": sum(
            bool(line["cut_qty"] and line["rejected_qty"]) for row in rows for line in row["lines"].values()
        ),
    }


def _by(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return {key: _summary(group) for key, group in sorted(groups.items())}


def _extremes(points):
    return {
        "saving": min(
            (p for p in points if p["amount"] < 0), key=lambda p: (p["amount"], p["id"], p.get("security", "")),
            default=None,
        ),
        "loss": min(
            (p for p in points if p["amount"] > 0), key=lambda p: (-p["amount"], p["id"], p.get("security", "")),
            default=None,
        ),
    }


def study():
    """Сначала оценить планы, затем открыть исполнение и пересмотр"""
    plans = feed.plans()
    intents = {key: intent(p) for key, p in plans.items()}
    replies, endings = feed.replies(), feed.endings()
    feed.require(len(plans) == 36 and plans.keys() == replies.keys() == endings.keys(), "состав")

    cases, by_decision, by_security, overlap = {}, [], [], []
    for key in sorted(plans):
        c = feed.combine(plans[key], replies[key], endings[key])
        feed.require(c["id"] == key, "ключ")
        result = _allocation(c, intents[key])
        cases[key] = dict(
            result, book=c["book"], signal=c["signal"], end=c["end"],
            phase=c["phase"], start=c["start"], valuation_days=len(c["days"]),
        )
        base = {"id": key, "phase": c["phase"]}
        if result["cut"]["exact"] is not None:
            by_decision.append(dict(base, amount=result["cut"]["exact"], bp=result["cut_bp"]))
        for name, row in result["lines"].items():
            if row["cut_qty"] and row["cut"]["exact"] is not None:
                by_security.append(dict(base, security=name, amount=row["cut"]["exact"], bp=row["cut_bp"]))
            if row["cut_qty"] and row["rejected_qty"]:
                overlap.append(dict(base, security=name))

    values = tuple(cases.values())
    return {
        "cases": cases,
        "summary": {
            "overall": _summary(values),
            "by_book": _by(values, "book"),
            "by_phase": _by(values, "phase"),
            "cut_extremes": {"decisions": _extremes(by_decision), "securities": _extremes(by_security)},
            "overlap": overlap,
            "control_id": CONTROL,
        },
    }
