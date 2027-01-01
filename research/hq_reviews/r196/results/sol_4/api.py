"""Сравнение трех областей переоценки одного учебного остатка"""

from r196 import feed


MODELS = ("independent", "common", "ticks")


def _first_linear(base, slopes):
    first = min((base[k] // slope + 1 for k, slope in slopes.items() if slope), default=feed.DEN)
    return first if first < feed.DEN else None


def _first_ticks(margins):
    lo, hi = 0, feed.DEN - 1
    if min(margins(hi).values()) >= 0:
        return None
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if min(margins(mid).values()) < 0:
            hi = mid
        else:
            lo = mid
    return hi


def _worst_issue(margins):
    return min((k for k in margins if k != "TOTAL"), key=lambda k: (margins[k], k), default=None)


def _models(p, marks, r):
    # Цены в свидетелях выражены в центах, умноженных на DEN
    den = feed.DEN
    held = p["held"]
    values = {k: qty * marks[k] * feed.CENT for k, qty in held.items()}
    equity, nav = p["equity"], p["nav"]
    base = {k: den * (nav - 10 * v) for k, v in values.items()}
    base["TOTAL"] = den * (4 * nav - 5 * equity)
    independent = {k: equity + 8 * v for k, v in values.items()} | {"TOTAL": equity}
    common = {k: abs(equity - 10 * v) for k, v in values.items()} | {"TOTAL": equity}

    def tick_margins(bp):
        deltas = {k: (marks[k] * bp // den) * qty * feed.CENT for k, qty in held.items()}
        total = sum(deltas.values())
        return {k: base[k] - den * (total + 8 * delta) for k, delta in deltas.items()} | {
            "TOTAL": base["TOTAL"] - den * total
        }

    def margins(model, bp):
        if model == "ticks":
            return tick_margins(bp)
        slopes = independent if model == "independent" else common
        return {k: value - bp * slopes[k] for k, value in base.items()}

    def witness(model, bp, constraint, margin):
        if model == "common":
            rise = constraint == "TOTAL" or equity <= 10 * values[constraint]
            prices = {k: marks[k] * (den + bp if rise else den - bp) for k in held}
        elif model == "ticks":
            prices = {}
            for k in held:
                offset = marks[k] * bp // den
                rise = constraint == "TOTAL" or k == constraint
                prices[k] = den * (marks[k] + offset if rise else marks[k] - offset)
        else:
            prices = {k: marks[k] * (den + bp if constraint in ("TOTAL", k) else den - bp) for k in held}
        return {"constraint": constraint, "prices_cents_x10000": prices, "margin": margin}

    if not p["exit_ok"] or min(base.values()) < 0:
        firsts = dict.fromkeys(MODELS, 0)
    else:
        firsts = {
            "independent": _first_linear(base, independent),
            "common": _first_linear(base, common),
            "ticks": _first_ticks(tick_margins),
        }

    output = {}
    for model in MODELS:
        current = margins(model, r)
        issue = _worst_issue(current)
        limits_ok = min(current.values()) >= 0
        first = firsts[model]
        first_witness = None
        if first is not None:
            bad = margins(model, first)
            if not p["exit_ok"]:
                first_witness = {
                    "constraint": "EXIT", "prices_cents_x10000": {k: den * marks[k] for k in held},
                    "margin": None,
                }
            else:
                failing = _worst_issue(bad)
                constraint = failing if failing is not None and bad[failing] < 0 else "TOTAL"
                first_witness = witness(model, first, constraint, bad[constraint])
        output[model] = {
            "ok": p["exit_ok"] and limits_ok,
            "limits_ok": limits_ok,
            "issue_margin": current[issue] if issue is not None else None,
            "total_margin": current["TOTAL"],
            "issue_witness": witness(model, r, issue, current[issue]) if issue is not None else None,
            "total_witness": witness(model, r, "TOTAL", current["TOTAL"]),
            "first_bad_bp": first,
            "first_bad_witness": first_witness,
        }
    return output


def compare(s, rule, r, x, deposit=0):
    """Проверить фиксированные продажи и границы трех моделей движения цены"""
    try:
        feed.validate(s, rule, r, deposit)
        p = feed.project(s, rule, feed.BAND, x, deposit)
        if p["status"] == "UNKNOWN":
            return {"status": "UNKNOWN", "reason": "MISSING_INPUT", **dict.fromkeys(MODELS)}
        if p["status"] != "PASS" or p["residual"] != 0 or p["nav"] <= 0:
            raise ValueError("STOP")
        return {
            "status": "PASS",
            "repricing_bp": r,
            "sale_band_bp": feed.BAND,
            "exit_ok": p["exit_ok"],
            "remaining_inactive": sorted(p["held"].keys() - set(s["active"])),
            "nav": p["nav"],
            "equity": p["equity"],
            "held": p["held"],
            "turnover": p["turnover"],
            "loss": p["slippage"] + p["fee"],
            **_models(p, s["marks"], r),
        }
    except ValueError as exc:
        if str(exc).startswith("UNKNOWN"):
            return {"status": "UNKNOWN", "reason": "MISSING_INPUT", **dict.fromkeys(MODELS)}
        raise ValueError("STOP") from None


def _counts(reports):
    known = [row for row in reports if row["status"] == "PASS"]
    admitted = {m: sum(r[m]["ok"] for r in known) for m in MODELS}
    return {
        "cases": len(reports),
        "unknown": len(reports) - len(known),
        "admitted": admitted,
        "false_common_to_independent": sum(r["common"]["ok"] and not r["independent"]["ok"] for r in known),
        "false_ticks_to_independent": sum(r["ticks"]["ok"] and not r["independent"]["ok"] for r in known),
        "common_only_vs_ticks": sum(r["common"]["ok"] and not r["ticks"]["ok"] for r in known),
        "ticks_only_vs_common": sum(r["ticks"]["ok"] and not r["common"]["ok"] for r in known),
    }


def _delay(first, smaller):
    if first is None:
        return None
    last = feed.DEN - 1 if smaller is None else smaller - 1
    return {"first": first, "last": last} if first <= last else None


def study():
    """Проверить 72 исходных плана и сравнить допуски на четырех радиусах"""
    cases = {}
    groups = {(rule, bp): [] for bp in sorted(feed.RADII) for rule in feed.RULES}
    plans = {}
    for key, s, rule, r, base in feed.cases():
        if key in cases:
            raise ValueError("STOP")
        report = compare(s, rule, r, base)
        cases[key] = report
        groups[rule, r].append(report)
        if r == 100 and report["status"] == "PASS":
            first = {m: report[m]["first_bad_bp"] for m in MODELS}
            plans[key.rsplit("/", 1)[0]] = {
                "first_bad_bp": first,
                "false_common_bp": _delay(first["independent"], first["common"]),
                "false_ticks_bp": _delay(first["independent"], first["ticks"]),
            }
    if len(cases) != 72 or any(len(group) != 9 for group in groups.values()):
        raise ValueError("STOP")
    return {
        "cases": cases,
        "summary": {
            "by_rule_radius": [
                {"rule": rule, "repricing_bp": bp, **_counts(reports)}
                for (rule, bp), reports in groups.items()
            ],
            "overall": _counts(list(cases.values())),
            "first_bad_by_plan": plans,
            "plans_with_delayed_common_breach": sum(p["false_common_bp"] is not None for p in plans.values()),
            "plans_with_delayed_tick_breach": sum(p["false_ticks_bp"] is not None for p in plans.values()),
        },
    }
