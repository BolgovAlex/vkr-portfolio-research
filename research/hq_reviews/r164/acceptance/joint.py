"""Оплата покупки в два этапа и следующая оценка по всем месяцам"""

from pathlib import Path
import json
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r164 import feed
from r164.feed import require
from r143.results.sol_1.api import block_indices
from r164.results.astra.api import scale
from r164.results.sol_1.api import attribution
from r164.results.sol_2.api import growth
from r164.results.sol_3.api import settlement
from r164.results.sol_4.api import execution


def contribution(x):
    """Вклады месяцев в среднее и границы интервала на общем календаре"""
    n = len(x)
    indices = block_indices(n, 6)
    order = np.argsort(x[indices].sum(axis=1) / n, kind="stable")
    rows = [x / n]
    for q in (0.025, 0.975):
        j = (len(order) - 1) * q
        i = int(j)
        counts = [np.bincount(indices[order[k]], minlength=n) for k in (i, i + 1)]
        rows.append((counts[0] * (1 - (j - i)) + counts[1] * (j - i)) * x / n)
    return np.array(rows)


def supported(matrix):
    """Любая комбинация с единичной нормой коэффициентов затрагивает все пять групп"""
    return all(
        np.linalg.svd(matrix[:, k::5], compute_uv=False)[-1]
        > 8 * np.sqrt(matrix.shape[1]) * feed.EPS
        for k in range(5)
    )


def main_intervals(rows, summary):
    table = {}
    contributions = []
    for book in ("H", "M"):
        x = np.array(
            [
                feed.contrast(r["books"][book], feed.PRIMARY, "cut", feed.PRIMARY)
                for r in rows
            ]
        )
        z = feed.interval(x)
        require(z["n"] == 270, "Неполное окно")
        if min(z["support"]) < 5:
            return None
        values = np.array([z[k] for k in ("mean", "low", "high")])
        part = contribution(x)
        require(np.max(np.abs(part.sum(axis=1) - values)) < 1e-14, "Вклады месяцев")
        contributions.extend(part)
        m, lo, hi = values
        if m >= feed.DELTA and lo > 0:
            status = "ADVANTAGE"
        elif m <= -feed.DELTA and hi < 0:
            status = "CONTROL_ADVANTAGE"
        elif -feed.DELTA < lo and hi < feed.DELTA:
            status = "CLOSE"
        else:
            status = "INCONCLUSIVE"
        require(summary[book]["cut"] == status, "Статус основного сравнения")
        table[book] = dict(
            zip(
                ("mean", "low", "high"),
                (round(float(v) * 1e4, 3) for v in values),
                strict=True,
            )
        )
    return table if supported(np.array(contributions)) else None


def signal_only(rows):
    return tuple(
        dict(
            row,
            books={
                b: {k: e[k] for k in ("cash", "W", "delayed", "cut", "plans")}
                for b, e in row["books"].items()
            },
        )
        for row in rows
    )


def reconcile(a, one, two, three, four):
    n = a["delayed"]
    require(all(t["delayed"] == n for t in (one, two, three, four)), "Перенос")
    require(
        a["smaller"] == 0
        and a["both"] == three["both"]
        and three["pending"] == four["pending"],
        "Масштаб и части",
    )
    require(
        0
        == three["full_cash"]
        <= three["half_cash"]
        <= three["no_cash"]
        <= four["pending"],
        "Касса",
    )
    require(
        all(
            0 <= four[k] <= four["pending"]
            for k in ("cash", "direction", "issue", "total")
        ),
        "Запрещенная цена",
    )
    worst = one["worst"]
    require(
        sum(worst.values()) == 270
        and all(worst[k] == two[k] for k in ("positive", "negative")),
        "Сравнение с сокращением",
    )
    require(
        one["free"]["positive"] - one["lost_positive"] == worst["positive"],
        "Монотонность цены",
    )
    return dict(
        delayed=n,
        larger_than_wait=a["larger"],
        both=a["both"],
        pending=four["pending"],
        cut=two["cut"],
        wait=two["wait"],
        cheaper_wait_wins=two["cheaper_wait_wins"],
        signs=worst,
        lost_positive=one["lost_positive"],
        half_short=three["half_cash"],
        half_stop_despite_cash=four["pending"] - three["half_cash"],
        full_short=three["full_cash"],
        above_limit={k: four[k] for k in ("cash", "direction", "issue", "total")},
    )


def calculate(root):
    rows = feed.panel(root, with_close=True)
    signals = signal_only(rows)
    roles = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
    interfaces = (
        scale(signals),
        attribution(rows),
        growth(rows),
        settlement(signals),
        execution(signals),
    )
    for role, output in zip(roles, interfaces, strict=True):
        saved = json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )
        require(output == saved["result"], "Несовпадение " + role)
        if role == "sol_2":
            checks = saved["checks"]
    main = {}
    for book in feed.BOOKS:
        for bp in feed.BPS:
            row = reconcile(*(d[book][str(bp)] for d in interfaces))
            if bp == feed.PRIMARY:
                main[book] = row
                row["cut_blocks"] = checks[book][str(bp)]["cut_blocks"]
    return dict(
        months=len(rows),
        fee_bp=10,
        price_bp=feed.PRIMARY,
        primary=main,
        split_cut_log_bp=main_intervals(rows, main),
    )


if __name__ == "__main__":
    print(
        json.dumps(
            calculate(Path(sys.argv[1])), indent=2, sort_keys=True, allow_nan=False
        )
    )
