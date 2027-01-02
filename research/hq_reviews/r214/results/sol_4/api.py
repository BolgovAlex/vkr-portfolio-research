"""Калибровка и разложение потерь маргинальных квантилей"""

from decimal import Decimal as D, DecimalException, localcontext
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r214 import feed


CENTRAL = ((25, 75), (10, 90), (5, 95), (1, 99))
PARTS = {
    "lower": tuple(q for q in feed.QUANTILES if q < 50),
    "median": (50,),
    "upper": tuple(q for q in feed.QUANTILES if q > 50),
}
TAIL_LOWER = (1, 5)
TAIL_UPPER = (95, 99)
RIVALS = ("H", "B")
NODES = len(feed.QUANTILES)


def _decimal(value):
    return format(value.copy_abs() if not value else value, "f")


def _number(raw):
    if raw is None or raw == "":
        raise KeyError("MISSING_NUMBER")
    value = D(raw)
    feed.require(value.is_finite(), "NONFINITE_NUMBER")
    return value


def _nodes(c):
    hits, losses = {}, {}
    for model in feed.MODELS:
        hits[model] = {q: _number(c["nodes"][str(q)][model + "_hit"]) for q in feed.QUANTILES}
        losses[model] = {q: _number(c["nodes"][str(q)][model + "_bp"]) for q in feed.QUANTILES}
        series = list(hits[model].values())
        feed.require(all(0 <= x <= 1 for x in series), f"HIT_RANGE_{model}")
        feed.require(all(a <= b for a, b in zip(series, series[1:])), f"HIT_ORDER_{model}")
        feed.require(all(value >= 0 for value in losses[model].values()), f"NEGATIVE_LOSS_{model}")
    for q in feed.QUANTILES:
        limit = (losses["H"][q] + losses["B"][q]) / 2 + feed.TOL
        feed.require(losses["MID"][q] <= limit, "MID_CONVEXITY")
    return hits, losses


def _interval(hits, lo, hi):
    inside = hits[hi] - hits[lo]
    lower = hits[lo]
    upper = 1 - hits[hi]
    nominal = D(hi - lo) / 100
    return {
        "lower_level": lo, "upper_level": hi, "lower_included": False, "upper_included": True,
        "nominal": _decimal(nominal), "inside": _decimal(inside),
        "lower_exit": _decimal(lower), "upper_exit": _decimal(upper),
        "coverage_error_pp": _decimal(100 * (inside - nominal)),
        "imbalance_pp": _decimal(100 * (lower - upper)),
    }


def _model(hits, errors):
    worst_abs = max(map(abs, errors.values()))
    tied = [q for q in feed.QUANTILES if abs(errors[q]) == worst_abs]
    q = tied[0]
    return {
        "mean_abs_hit_error_pp": _decimal(sum(map(abs, errors.values())) / NODES),
        "worst": {
            "level": q, "tied_levels": tied, "hit": _decimal(hits[q]),
            "error_pp": _decimal(errors[q]), "abs_error_pp": _decimal(worst_abs),
        },
        "intervals": {str(hi - lo): _interval(hits, lo, hi) for lo, hi in CENTRAL},
    }


def _winners(values):
    lowest = min(values.values())
    return [model for model, value in values.items() if value == lowest]


def _loss_row(levels, means):
    return {
        "levels": list(levels),
        "mean_bp": {model: _decimal(value) for model, value in means.items()},
        "winners": _winners(means),
    }


def _loss_groups(c, losses):
    groups = {"nine": _loss_row(feed.QUANTILES, feed.losses(c))}
    for key, levels in PARTS.items():
        means = {model: sum(losses[model][q] for q in levels) / len(levels) for model in feed.MODELS}
        groups[key] = _loss_row(levels, means)
    return groups


def _decomposition(losses, rival):
    gain = {q: losses[rival][q] - losses["MID"][q] for q in feed.QUANTILES}
    total = sum(gain.values())
    left_tail = sum(gain[q] for q in TAIL_LOWER)
    right_tail = sum(gain[q] for q in TAIL_UPPER)
    tail = left_tail + right_tail
    sums = {
        "total": total,
        **{key: sum(gain[q] for q in levels) for key, levels in PARTS.items()},
        "lower_tail": left_tail, "upper_tail": right_tail,
        "tails": tail, "outside_tails": total - tail,
    }
    return {
        "denominator_levels": NODES,
        "contribution_bp": {key: _decimal(value / NODES) for key, value in sums.items()},
        "tails_to_total_ratio": _decimal(tail / total) if total else None,
        "ratio_status": "OK" if total else "UNKNOWN",
        "ratio_reason": None if total else "ZERO_TOTAL_GAIN",
    }


def _calculate(c):
    hits, losses = _nodes(c)
    errors = {model: {q: hits[model][q] * 100 - q for q in feed.QUANTILES} for model in feed.MODELS}
    models = {model: _model(hits[model], errors[model]) for model in feed.MODELS}
    calibration_winners = _winners({model: sum(map(abs, err.values())) for model, err in errors.items()})
    groups = _loss_groups(c, losses)
    return {
        "status": "OK", "models": models, "loss_groups": groups,
        "calibration_winners": calibration_winners,
        "metric_conflict": not set(calibration_winners).intersection(groups["nine"]["winners"]),
        "mid_vs": {rival: _decomposition(losses, rival) for rival in RIVALS},
    }


def calibration(c):
    """Посчитать частоты и сравнения только по готовым сводкам"""
    with localcontext(prec=65):
        try:
            return _calculate(c)
        except (KeyError, TypeError):
            return {"status": "UNKNOWN", "reason": "MISSING_NODE_VALUE"}
        except (ValueError, DecimalException) as exc:
            message = str(exc)
            reason = message[5:] if message.startswith("STOP ") else "INVALID_NODE_VALUE"
            return {"status": "STOP", "reason": reason}


def _range(values):
    if not values:
        return {"low": None, "high": None}
    values = tuple(map(D, values))
    return {"low": _decimal(min(values)), "high": _decimal(max(values))}


def _weight_summary(case, source):
    if case["status"] != "OK":
        return {"status": case["status"], "reason": case["reason"]}
    return {
        "status": "OK",
        "active": source["active"],
        "mean_missing_share": source["coverage"]["mean_missing_share"],
        "calibration_winners": case["calibration_winners"],
        "loss_winners": case["loss_groups"]["nine"]["winners"],
        "metric_conflict": case["metric_conflict"],
        "mid_vs": {
            rival: {
                **{name + "_bp": obj["contribution_bp"][name] for name in ("total", "tails", "outside_tails")},
                "tails_to_total_ratio": obj["tails_to_total_ratio"],
            }
            for rival, obj in case["mid_vs"].items()
        },
    }


def _periods(cases, sources):
    result = {}
    for period, (months, active, end) in feed.PERIODS.items():
        weights = {
            weight: _weight_summary(cases[f"{period}/{weight}"], sources.get(f"{period}/{weight}"))
            for weight in feed.WEIGHTS
        }
        usable = [row for row in weights.values() if row["status"] == "OK"]
        if len(usable) < len(feed.WEIGHTS):
            comment = "Часть схем весов осталась без оценки"
        elif all(row["loss_winners"] == ["MID"] for row in usable):
            comment = "MID дает наименьшую среднюю потерю во всех трех схемах"
        elif all(row["loss_winners"] == ["B"] for row in usable):
            comment = "B дает наименьшую среднюю потерю во всех трех схемах по известным исходам"
        else:
            comment = "Победители по средней потере зависят от схемы весов или делят первое место"
        result[period] = {
            "months": months, "active": active, "end": end, "weights": weights, "comment": comment,
            "metric_conflicts": [weight for weight, row in weights.items() if row.get("metric_conflict")],
        }
    return result


def _display(value, scale=1):
    return f"{D(value) * scale:.3f}".replace(".", ",")


def _panel(cases):
    rows = []
    for period in feed.PERIODS:
        for weight in feed.WEIGHTS:
            case = cases[f"{period}/{weight}"]
            cols = [f"{period} / {weight}"]
            if case["status"] != "OK":
                rows.append([*cols, *([case["status"]] * 5)])
                continue
            models = case["models"]
            best_rival_gain = min(D(case["mid_vs"][r]["contribution_bp"]["total"]) for r in RIVALS)
            rows.append([
                *cols,
                *(_display(models[m]["mean_abs_hit_error_pp"]) for m in feed.MODELS),
                _display(models["MID"]["intervals"]["90"]["inside"], 100),
                _display(best_rival_gain),
            ])
    primary = cases["STRICT/EQUAL"]
    if primary["status"] == "OK":
        gain = _display(primary["mid_vs"]["H"]["contribution_bp"]["total"])
        h, mid = (_display(primary["models"][m]["mean_abs_hit_error_pp"]) for m in ("H", "MID"))
        answer = (
            f"В STRICT при равных весах MID снижает потерю против H на {gain} б.п. "
            f"Средний модуль ошибки попаданий равен {mid} п.п. у MID и {h} п.п. у H"
        )
    else:
        answer = "Сопоставление на основном отрезке с равным весом бумаг неизвестно"
    return {
        "title": "Сопоставление калибровки и потерь смеси MID",
        "answer": answer,
        "columns": [
            "Окно и веса", "Модуль ошибки H, п.п.", "Модуль ошибки B, п.п.", "Модуль ошибки MID, п.п.",
            "Покрытие 90% у MID, %", "Выигрыш MID у лучшего H/B, б.п.",
        ],
        "rows": rows,
        "note": "Известные исходы с равной массой активных месяцев. Модуль усреднен по девяти квантилям. "
                "ALL объединяет STRICT и LATE",
    }


def study():
    ids = {f"{period}/{weight}" for period in feed.PERIODS for weight in feed.WEIGHTS}
    try:
        cases_in = feed.cases()
    except FileNotFoundError:
        cases_in = []
    sources = {c["id"]: c for c in cases_in}
    feed.require(len(sources) == len(cases_in) and sources.keys() <= ids, "CASES")
    cases = {}
    for key in sorted(ids):
        c = sources.get(key)
        if c is None:
            cases[key] = {"status": "UNKNOWN", "reason": "MISSING_CASE"}
            continue
        period, weight = key.split("/")
        if (c["months"], c["active"], c["end"]) != feed.PERIODS[period] or (c["period"], c["weight"]) != (period, weight):
            cases[key] = {"status": "STOP", "reason": "PERIOD_OR_WEIGHT"}
            continue
        cases[key] = calibration(c)

    by_period = _periods(cases, sources)
    strict = [cases[f"STRICT/{w}"] for w in feed.WEIGHTS if cases[f"STRICT/{w}"]["status"] == "OK"]
    statuses = {c["status"] for c in cases.values()}
    return {
        "cases": cases,
        "summary": {
            "status": "STOP" if "STOP" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "OK",
            "strict_ranges": {
                "weights_available": len(strict),
                "mid_gain_bp": {
                    rival: _range([row["mid_vs"][rival]["contribution_bp"]["total"] for row in strict])
                    for rival in RIVALS
                },
                "mid_tail_gain_bp": {
                    rival: _range([row["mid_vs"][rival]["contribution_bp"]["tails"] for row in strict])
                    for rival in RIVALS
                },
                "mid_mean_abs_hit_error_pp": _range([row["models"]["MID"]["mean_abs_hit_error_pp"] for row in strict]),
                "mid_90_coverage": _range([row["models"]["MID"]["intervals"]["90"]["inside"] for row in strict]),
            },
            "by_period": by_period,
        },
        "panel": _panel(cases),
    }
