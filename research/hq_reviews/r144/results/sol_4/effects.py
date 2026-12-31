"""Выбор и результат при общем ценовом смещении"""

from math import fsum, log, log1p

from r144 import feed
from r144.results.sol_4.api import GRID, _costs, _outcome, _weights

CONTROLS = ("by_H", "H", "B", "M")


def _log_adjustment(points, initial, arm):
    before = initial[arm]["A"]
    return log1p((points[arm]["A"] - before) / before)


def diagnostic_choice(prediction, points, initial):
    """Читает только прогноз и пересчитанный капитал до исхода"""
    adjustment = _log_adjustment(points, initial, "B") - _log_adjustment(points, initial, "H")
    return feed.choose(fsum((prediction, adjustment))), adjustment


def _check_baseline(row, points, outcomes):
    for arm, p in points.items():
        ref = row["points"][arm]
        if (
            any(abs(p[key] - ref[key]) > feed.EPS for key in ("A", "buys", "sells", "commission"))
            or abs(outcomes[arm] - row["g"][arm]) > feed.EPS
        ):
            raise ValueError("BASELINE_CHECK")


def _turned(row, arm, A, base):
    q, c = _weights(row["points"][arm]), row["c"]
    for weight, old in zip(q, c, strict=True):
        before, after = base * weight - old, A * weight - old
        if before > feed.EPS and after < -feed.EPS or before < -feed.EPS and after > feed.EPS:
            return True
    return False


def dispatch(row):
    """Сохранить основной выбор и пересчитать диагностику до фактического результата"""
    fixed = row["choice"]["mix"]
    controls = {"by_H": row["choice"]["H"], "H": "H", "B": "B", "M": "M"}
    initial = {arm: _costs(row, arm, 0) for arm in feed.ARMS}
    for bp in GRID:
        points = initial if bp == 0 else {arm: _costs(row, arm, bp) for arm in feed.ARMS}
        updated, adjustment = diagnostic_choice(row["pred"]["mix"], points, initial)
        outcomes = {arm: _outcome(row, arm, p["A"]) for arm, p in points.items()}
        if bp == 0:
            _check_baseline(row, points, outcomes)
            if updated != fixed:
                raise ValueError("BASE_CHOICE")
        levels = {arm: log(factor) for arm, factor in outcomes.items()}
        if abs(fsum((levels["B"], -levels["H"], -row["d"], -adjustment))) > feed.EPS:
            raise ValueError("COST_SHIFT_IDENTITY")
        flips = tuple(arm for arm in feed.ARMS if _turned(row, arm, points[arm]["A"], initial[arm]["A"]))
        yield {
            "bp": bp, "fixed": fixed, "diagnostic": updated,
            "effect": levels[updated] - levels[fixed],
            "contrasts": {c: levels[fixed] - levels[arm] for c, arm in controls.items()},
            "active": {c: fixed != arm for c, arm in controls.items()},
            "cost": {key: points[fixed][key] for key in ("commission", "slippage")},
            "flips": flips,
        }


def scope_counts(rows):
    return {
        "months": len(rows), "ready": sum(row["ready"] for row in rows),
        "mix_B": sum(row["choice"]["mix"] == "B" for row in rows),
        "H_B": sum(row["choice"]["H"] == "B" for row in rows),
        "switches": sum(row["choice"]["mix"] != row["choice"]["H"] for row in rows),
    }
