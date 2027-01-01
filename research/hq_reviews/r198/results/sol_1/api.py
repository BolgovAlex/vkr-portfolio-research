"""Лимиты и выход по сохраненному закрытию учебного счета."""

from r198 import feed


def _valuation(held, marks, funds, active):
    values = {name: qty * marks[name] * feed.CENT for name, qty in held.items()}
    equity = sum(values.values())
    nav = funds + equity
    maximum = max(values.values(), default=0)
    margin10 = nav - 10 * maximum
    margin80 = 4 * nav - 5 * equity
    inactive = sorted(values.keys() - set(active))
    return {
        "nav": nav,
        "equity": equity,
        "max_value": maximum,
        "largest": sorted(name for name, value in values.items() if value == maximum),
        "margin10": margin10,
        "margin80": margin80,
        "issue_ok": margin10 >= 0,
        "total_ok": margin80 >= 0,
        "caps_ok": nav > 0 and margin10 >= 0 and margin80 >= 0,
        "inactive": inactive,
        "exit_ok": not inactive,
    }, values


def _effect(nav=0, equity=0, maximum=0):
    return {
        "nav": nav, "equity": equity, "max_value": maximum,
        "margin10": nav - 10 * maximum, "margin80": 4 * nav - 5 * equity,
    }


def _shift(before, after, before_values, after_values, parts):
    total = _effect(
        after["nav"] - before["nav"],
        after["equity"] - before["equity"],
        after["max_value"] - before["max_value"],
    )
    feed.require(all(total[k] == sum(part[k] for part in parts.values()) for k in total), "разложение")
    by_name = {}
    for name in sorted(set(before["largest"]) | set(after["largest"])):
        a, b = before_values.get(name, 0), after_values.get(name, 0)
        by_name[name] = {
            "value_before": a, "value_after": b,
            "margin10_before": before["nav"] - 10 * a,
            "margin10_after": after["nav"] - 10 * b,
        }
    first_inactive, last_inactive = set(before["inactive"]), set(after["inactive"])
    return {
        "total": total,
        "parts": parts,
        "largest_before": before["largest"],
        "largest_after": after["largest"],
        "by_name": by_name,
        "exit": {
            "before_ok": before["exit_ok"], "after_ok": after["exit_ok"],
            "removed": sorted(first_inactive - last_inactive),
            "added": sorted(last_inactive - first_inactive),
        },
    }


def _slippage(trades, marks):
    return sum(row["qty"] * (row["price"] - marks[name]) * feed.CENT
               for name, row in trades.items())


def _unknown():
    return {"status": "UNKNOWN", "reason": "MISSING_INPUT", "stages": None}


def limits(s):
    """Проверить два стоимостных лимита и отдельно выход."""
    try:
        feed.validate(s)
    except ValueError as exc:
        if str(exc).startswith("UNKNOWN "):
            return _unknown()
        raise
    except (AttributeError, TypeError):
        # Проверка капитала во входе использует отметки до проверки самого среза
        marks = s.get("marks") if isinstance(s, dict) else None
        if marks is None or (isinstance(marks, dict) and any(p is None for p in marks.values())):
            return _unknown()
        raise ValueError("STOP отметки") from None

    opening_funds = s["cash"] + sum(s["claims"].values())
    earned = sum(qty * s["dividends"][name] for name, qty in s["old"].items())
    credited = sum(s["claims"][key] for key, paid in s["credits"].items() if paid)
    stages, values, close_transitions = {}, {}, {}
    for stage in feed.STAGES:
        trades = feed.trades(s, stage)
        held = feed.positions(s, stage)
        funds = opening_funds + sum(row["net"] for row in trades.values())
        mark, by_mark = _valuation(held, s["marks"], funds, s["active"])
        close, by_close = _valuation(
            held, s["next"]["marks"], funds + earned, s["next"]["active"],
        )
        stages[stage] = {"mark": mark, "close": close}
        values[stage] = by_mark
        valuation = close["equity"] - mark["equity"]
        close_transitions[stage] = _shift(
            mark, close, by_mark, by_close,
            {
                "credit": _effect(),
                "dividends": _effect(nav=earned),
                "repricing": _effect(valuation, valuation, close["max_value"] - mark["max_value"]),
            },
        )

    mark_transitions = {}
    for action, origin, destination in (("sales", "HOLD", "SALES"), ("buys", "SALES", "DONE")):
        before, after = stages[origin]["mark"], stages[destination]["mark"]
        trades = s[action]
        mark_transitions[action] = _shift(
            before, after, values[origin], values[destination],
            {
                "slippage": _effect(nav=-_slippage(trades, s["marks"])),
                "fee": _effect(nav=-sum(trade["fee"] for trade in trades.values())),
                "quantities": _effect(
                    equity=after["equity"] - before["equity"],
                    maximum=after["max_value"] - before["max_value"],
                ),
            },
        )

    return {
        "status": "PASS",
        "stages": stages,
        "credited": credited,
        "earned": earned,
        "mark_transitions": mark_transitions,
        "close_transitions": close_transitions,
    }


def study():
    cases = {key: limits(s) for key, s in feed.cases()}
    found = {key: result["stages"] for key, result in cases.items() if result["status"] == "PASS"}
    counts = {
        stage: {
            moment: {k: sum(stage_views[stage][moment][k] for stage_views in found.values())
                     for k in ("issue_ok", "total_ok", "caps_ok", "exit_ok")}
            for moment in ("mark", "close")
        }
        for stage in feed.STAGES
    }
    tradeoff = []
    for key, view in found.items():
        hold, done = (view[stage]["close"] for stage in ("HOLD", "DONE"))
        if done["nav"] < hold["nav"] and done["margin10"] > hold["margin10"]:
            tradeoff.append(key)
    return {
        "cases": cases,
        "summary": {
            "computed": len(found),
            "counts": counts,
            "done_lower_nav_higher_issue_margin_than_hold": tradeoff,
        },
    }
