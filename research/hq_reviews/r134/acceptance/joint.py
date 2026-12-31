"""Сверка вкладов в капитал и качества прогноза при покупке"""

import csv
import json
import math
from pathlib import Path
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r134 import feed
from r134.results.sol_4.model import Forecaster


def require(test, name):
    if not test:
        raise ValueError(name)


def match(x, y, name, tol=1e-8):
    require(math.isclose(float(x), float(y), rel_tol=0, abs_tol=tol), name)


def one(role, table, **where):
    with (HERE.parent / "results" / role / "output" / (table + ".csv")).open(
        encoding="utf-8"
    ) as f:
        (row,) = [
            r for r in csv.DictReader(f) if all(r[k] == v for k, v in where.items())
        ]
    return row


def amounts(books):
    return {
        b: np.maximum(0, np.asarray(books[b]["x"]) - np.asarray(books[b]["c"]))
        for b in ("H", "B")
    }


def score(y, p, w):
    if sum(w) == 0:
        return None
    return float(np.average((p - y) ** 2, weights=w))


def calendar(root):
    engine = Forecaster(feed.FIELDS)
    previous = None
    rows = []
    for signal in feed.signals(root):
        job = signal["job"]
        pred, outcome = engine.observe(job)
        if previous is not None:
            day, ready, buys = previous
            item = dict(day=day, end=job["day"], ready=ready, next_ready=job["ready"])
            if ready:
                p = outcome.prediction
                require(p.day == day and p.end == job["day"], "дата")
                if p.logit is not None:
                    require(
                        p.trained_through < day and p.status == "OK", "метка обучения"
                    )
                    for b, w in dict(equal=np.ones(len(p.keys)), **buys).items():
                        item[b] = [score(outcome.y, v, w) for v in (p.tenure, p.logit)]
                else:
                    require(p.status == "WARMUP", "статус")
            rows.append(item)
        previous = job["day"], job["ready"], amounts(signal["books"])
    require(len(rows) == 299 and pred.end == feed.END, "правая граница")
    return rows


def interval(values, block=6, count=10000):
    a = np.asarray(values, dtype=float)
    good = np.isfinite(a)
    n = len(a)
    rng = np.random.default_rng(1729)
    starts = rng.integers(n, size=(count, math.ceil(n / block)))
    idx = ((starts[:, :, None] + np.arange(block)) % n).reshape(count, -1)[:, :n]
    den = good[idx].sum(axis=1)
    require(min(den) > 0, "нет оценок в повторе")
    deltas = np.where(good, a, 0)[idx].sum(axis=1) / den
    return [float(v) for v in np.quantile(deltas, [0.025, 0.975])]


def diagnose(rows, period):
    ref = one("sol_4", "brier", period=period, sample="all")
    result = {}
    for b in ("equal", "H", "B"):
        sample = np.array([r.get(b, [None, None]) for r in rows], dtype=float)
        ok = np.all(np.isfinite(sample), axis=1)
        require(ok.sum() > 0, "нет пригодных прогнозов")
        diff = sample[:, 1] - sample[:, 0]
        s, t = map(float, sample[ok].mean(axis=0))
        result[b] = dict(
            paired=int(ok.sum()),
            calendar=len(rows),
            unscored=len(rows) - int(ok.sum()),
            tenure=s,
            logit=t,
            relative_reduction_pct=100 * (s - t) / s,
            delta=t - s,
            interval=interval(diff),
        )
        if b == "equal":
            match(s, ref["tenure"], "стаж")
            match(t, ref["logit"], "логистика")
            match(ok.sum(), ref["days"], "охват")
            same = ok & np.array([r["next_ready"] for r in rows])
            cond = one("sol_4", "brier", period=period, sample="next_ready")
            match(same.sum(), cond["days"], "охват без отказов")
            require(
                float(cond["delta_lower"])
                <= diff[same].mean()
                <= float(cond["delta_upper"]),
                "интервал без отказов",
            )
    return result


def choose(r):
    rule = []
    for exposure, selection in (
        ("q_first_bps", "r_second_bps"),
        ("q_second_bps", "r_first_bps"),
        ("equity_share_bps", "selection_bps"),
    ):
        q, s = float(r[exposure]), float(r[selection])
        match(float(r["fee_bps"]) + q + s, r["total_bps"], "лог-рост")
        rule.append("ranking" if abs(s) > abs(q) else "scale")
    return dict(first=rule[-1], same_order=len(set(rule)) == 1)


def validate(roles, period, months, nav):
    decomp = {}
    for pair in ("B/H", "H/M", "H/E"):
        r = one("sol_2", "decomposition", period=period, group="ALL", pair=pair)
        a, b = pair.split("/")
        match(r["left_end_usd"], nav[a], pair, 0.006)
        match(r["right_end_usd"], nav[b], pair, 0.006)
        match(r["months"], months, pair)
        match(10000 * math.log(nav[a] / nav[b]), r["total_bps"], pair, 0.0006)
        rule = choose(r)
        decomp[pair] = {
            k: float(r[k])
            for k in (
                "fee_bps",
                "equity_share_bps",
                "selection_bps",
                "total_bps",
                "relative_annual_bp",
            )
        } | rule
    astra = one("astra", "capital", period="STRICT" if months == 270 else "ALL")
    match(astra["interval_relative_log_bp"], decomp["B/H"]["total_bps"], "капитал")
    savings = {}
    for pair, alpha in (("H/B", 0.5), ("M/B", 0.9), ("H/M", 0.5)):
        s = roles["sol_3"]["pairs"][pair][period.lower()]
        a, b = pair.split("/")
        separate = alpha * nav[a] + (1 - alpha) * nav[b]
        saved = float(s["cumulative_saving_usd"])
        match(float(s["combined_final_usd"]) - saved, separate, "касса", 0.018)
        key = "STRICT" if months == 270 else "FULL"
        charge = sum(
            w * float(one("sol_1", "horizons", book=k, horizon=key)["fee_usd"])
            for k, w in [(a, alpha), (b, 1 - alpha)]
        )
        match(charge, s["commission_before_usd"], "общая комиссия", 0.006)
        match(saved, 2 * feed.FEE * float(s["crossed_one_side_usd"]), "неттинг", 0.006)
        require(0 <= saved <= charge, "граница экономии")
        savings[pair] = saved
    return dict(path=decomp, savings_usd=savings)


def run(root):
    roles = {
        f.parent.parent.name: json.loads(f.read_text())
        for f in HERE.parent.glob("results/*/output/summary.json")
    }
    scopes = {r: s["scope"] for r, s in roles.items()}
    for name, n in zip(
        ("astra", "sol_1", "sol_2", "sol_3", "sol_4"),
        (205, 201, 270, 270, 180),
        strict=True,
    ):
        require(
            scopes[name]
            == dict(
                signals=300,
                ready=235,
                strict_signals=270,
                strict_ready=205,
                evaluated=n,
            ),
            name,
        )
    rows = calendar(root)
    periods = {}
    for period, n in [("STRICT", 270), ("FLAT", 300)]:
        k = "STRICT" if n == 270 else "FULL"
        source = HERE.parent / "baseline.csv"
        with source.open() as f:
            paired = [
                r
                for r in csv.DictReader(f)
                if r["case"] == "FEE_3_S0" and int(r["months"]) == n
            ]
        nav = {}
        for r in paired:
            for side in ("left", "right"):
                nav[r[side]] = float(r[side + "_usd"])
        data = validate(roles, period, n, nav)
        s = one("sol_1", "horizons", horizon=k, book="H")
        denominator = float(s["ready_sales"])
        require(denominator > 0, "продажи")
        rate = float(s["ready_exit"]) / denominator
        match(rate, s["ready_exit_fraction"], "доля выхода")
        krows = [r for r in rows if n == 300 or r["end"] <= feed.STRICT_END]
        require(len(krows) == min(n, 299), "календарь")
        data.update(
            signals=n,
            composition_first=rate >= 0.5,
            exit_share=rate,
            brier=diagnose(krows, k.lower()),
        )
        periods[period] = data
    return dict(scope=scopes, periods=periods, stage="DEVELOPMENT", execution="UNKNOWN")


if __name__ == "__main__":
    output = run(Path(sys.argv[1]))
    print(json.dumps(output, indent=2, ensure_ascii=False, allow_nan=False))
