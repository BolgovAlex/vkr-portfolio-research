"""Выбор TEST по сохраненному плану и отдельная сверка конечных количеств"""

from fractions import Fraction

from r105.results.astra import kelly
from r105.results.sol_1 import markowitz
from r185 import feed

PAIRS = ("B-H", "H-M", "B-M")


def _field(obj, key):
    feed.require(obj is not None, "нет блока", "UNKNOWN")
    feed.require(isinstance(obj, dict), "формат блока")
    feed.require(obj.get(key) is not None, "нет поля " + key, "UNKNOWN")
    return obj[key]


def _rating(data, active):
    order = _field(data, "ranked")
    values = _field(data, "score_bp")
    feed.exact(values, active)
    feed.require(isinstance(order, list) and all(type(k) is str for k in order), "рейтинг")
    feed.require(len(order) == len(active) and set(order) == set(active), "состав рейтинга")
    feed.require(len(order) >= 8, "нет восьмерки", "UNKNOWN")
    scores = {}
    for key in order:
        raw = _field(values, key)
        feed.require(isinstance(raw, str), "тип оценки")
        try:
            scores[key] = Fraction(raw)
        except (ValueError, ZeroDivisionError):
            raise ValueError("STOP формат оценки") from None
    for a, b in zip(order, order[1:]):
        feed.require((-scores[a], a) < (-scores[b], b), "порядок рейтинга")
    return order, scores


def _reason(rank, score, qty, source):
    if rank is None:
        return "Старая позиция вне активного списка, цель нулевая"
    if rank > 8:
        return f"Место {rank} по {source} за пределами восьмерки"
    reason = f"Место {rank} по {source} в первой восьмерке"
    if score < 0:
        reason += ", оценка отрицательна, фильтра по знаку нет"
    if not qty:
        reason += ", после округления нет целой акции"
    return reason


def _method(ctx, name, choice, ratings):
    source = "B" if name == "B" else "H"
    feed.require(_field(choice, "ranking") == source, "источник рейтинга")
    order, scores = ratings[source]
    selected = _field(choice, "selected")
    feed.require(selected == order[:8], "выбранные имена")
    goal = _field(choice, "target")
    feed.exact(goal, selected)
    ranks = {k: i for i, k in enumerate(order, 1)}
    rows = {}
    for k in sorted(ranks.keys() | ctx["old"].keys()):
        qty = feed.integer(goal.get(k, 0))
        price = ctx["marks"][k] * feed.CENT
        rows[k] = {
            "rank": ranks.get(k),
            "score_bp": str(scores[k]) if k in scores else None,
            "target": qty,
            "reason": _reason(ranks.get(k), scores.get(k), qty, source),
            "value": qty * price,
            "turnover": abs(qty - ctx["old"].get(k, 0)) * price,
        }
    negative = [k for k in selected if scores[k] < 0]
    equity = sum(r["value"] for r in rows.values())
    ninth = order[8] if len(order) > 8 else None
    return {
        "selected": selected.copy(),
        "negative_names": negative,
        "negative_value": sum(rows[k]["value"] for k in negative),
        "equity": equity,
        "equity_pct": format(Fraction(100 * equity, ctx["nav"]), ".6f"),
        "turnover": sum(r["turnover"] for r in rows.values()),
        "boundary": {
            "last_in": order[7],
            "first_out": ninth,
            "gap_bp": str(scores[order[7]] - scores[ninth]) if ninth else None,
        },
        "rows": rows,
    }


def _composition(a, b):
    left, right = sum(a.values()), sum(b.values())
    if not left or not right:
        return None
    distance = sum(abs(Fraction(a.get(k, 0), left) - Fraction(b.get(k, 0), right))
                   for k in a.keys() | b.keys())
    return format(50 * distance, ".6f")


def _pair(a, b, nav):
    def values(method):
        return {k: r["value"] for k, r in method["rows"].items()}

    delta = a["equity"] - b["equity"]
    rows = {}
    for k, left in a["rows"].items():
        right = b["rows"][k]
        if left["target"] != right["target"]:
            rows[k] = {
                "qty_delta": left["target"] - right["target"],
                "equity_delta": left["value"] - right["value"],
                "turnover_delta": left["turnover"] - right["turnover"],
            }
    return {
        "equity_delta": delta,
        "equity_delta_pp": format(Fraction(100 * delta, nav), ".6f"),
        "turnover_delta": a["turnover"] - b["turnover"],
        "composition_pct": _composition(values(a), values(b)),
        "contributions": rows,
    }


def selection(s):
    """Только открытый план, одинаковый для всех стадий одного решения"""
    book, scores, choices = (_field(s, k) for k in ("book", "scores", "choices"))
    ctx = feed.snapshot(book)
    step = feed.integer(_field(scores, "last_label_step"))
    feed.require(step == ctx["step"] - 1, "горизонт оценок")
    active = book["history"][-1]["active"]
    ratings = {k: _rating(_field(scores, k), active) for k in ("H", "B")}
    methods = {
        m: _method(ctx, m, _field(choices, m), ratings) for m in feed.MODELS
    }
    pairs = {
        p: _pair(methods[p[0]], methods[p[2]], ctx["nav"]) for p in PAIRS
    }
    return {"methods": methods, "pairs": pairs}


def _rounding(ctx, report):
    """Сначала точные разности, в конце округление денежных полей до миллионной USD"""
    nav, old, marks = ctx["nav"], ctx["old"], ctx["marks"]
    prices = {k: v * feed.CENT for k, v in marks.items()}
    amounts = {}
    base = {}
    for m, method in report["methods"].items():
        weights = markowitz.weights if m == "M" else kelly.weights
        w = weights(nav, old, marks, tuple(method["selected"]))
        amounts[m] = {k: nav * share for k, share in w.items()}
        for k, v in amounts[m].items():
            feed.require(v // prices[k] == method["rows"][k]["target"], "округление цели")
        base[m] = {
            "equity": sum(amounts[m].values()),
            "turnover": sum(abs(amounts[m].get(k, 0) - old.get(k, 0) * prices[k])
                            for k in w.keys() | old.keys()),
        }

    pairs = {}
    for p, pair in report["pairs"].items():
        a, b = p.split("-")
        effect = {"continuous_composition_pct": _composition(amounts[a], amounts[b])}
        for key in ("equity", "turnover"):
            delta = base[a][key] - base[b][key]
            effect["continuous_" + key + "_delta"] = round(delta)
            effect["rounding_" + key + "_delta"] = round(pair[key + "_delta"] - delta)
        pairs[p] = effect
    return {
        "continuous": {m: {k: round(v) for k, v in d.items()} for m, d in base.items()},
        "pairs": pairs,
    }


def _closed(mode, report, ctx):
    """Только для study после фиксации плана. Сравнение на одном режиме продаж"""
    methods = {}
    value = {}
    for m in feed.MODELS:
        state = feed.closed(m, mode)
        result = state["close"]["result"]
        final = feed.snapshot(result["book"])
        feed.require(final["step"] == ctx["step"] + 1 and final["nav"] == result["nav"],
                     "шаг или капитал закрытия")
        target = {k: v["target"] for k, v in report["methods"][m]["rows"].items()
                  if v["target"]}
        # Конечная оценка и чистый поток сделок, включая выручку в требованиях
        value[m] = {k: q * final["marks"][k] * feed.CENT for k, q in final["old"].items()}
        for side in ("sales", "buys"):
            for k, trade in state[side][side].items():
                value[m][k] = value[m].get(k, 0) + trade["net"]
        methods[m] = {
            "status": state["sales"]["guard"]["status"],
            "held": final["old"],
            "target_reached": final["old"] == target,
            "nav": final["nav"],
        }

    pairs = {}
    for p, pair in report["pairs"].items():
        a, b = p.split("-")
        x, y = methods[a]["held"], methods[b]["held"]
        diff = {k: x.get(k, 0) - y.get(k, 0) for k in sorted(x.keys() | y.keys())
                if x.get(k, 0) != y.get(k, 0)}
        planned = {k: v["qty_delta"] for k, v in pair["contributions"].items()}
        contributions = {
            k: value[a].get(k, 0) - value[b].get(k, 0)
            for k in sorted(value[a].keys() | value[b].keys())
            if value[a].get(k, 0) != value[b].get(k, 0)
        }
        nav_delta = methods[a]["nav"] - methods[b]["nav"]
        feed.require(sum(contributions.values()) == nav_delta, "вклады на закрытии")
        pairs[p] = {
            "qty_delta": diff,
            "target_difference_preserved": diff == planned,
            "equity_delta_at_signal": sum(q * ctx["marks"][k] * feed.CENT for k, q in diff.items()),
            "nav_delta": nav_delta,
            "nav_contributions": contributions,
        }
    return {"methods": methods, "pairs": pairs}


def study():
    s = feed.plan("H")
    report = selection(s)
    ctx = feed.snapshot(s["book"])
    report["rounding"] = _rounding(ctx, report)
    report["closed"] = {mode: _closed(mode, report, ctx) for mode in feed.MODES}
    return report
