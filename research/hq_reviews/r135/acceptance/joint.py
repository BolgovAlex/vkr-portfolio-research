"""Парные проверки на одном потоке сигналов и исходов США"""

import csv
import json
import sys
from pathlib import Path
from math import isclose, fsum
import numpy as np
from scipy.stats import rankdata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from r135 import feed
from r135.results.astra import api as trees
from r135.results.sol_1 import api as linear
from r135.results.sol_2 import api as account
from r135.results.sol_3 import api as reserve
from r135.results.sol_4 import api as controls


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def check(a, b):
    require(
        isclose(a, b, abs_tol=1e-11, rel_tol=1e-11), "Разногласие с отдельным расчетом"
    )


def reference(role, name):
    with (ROOT / "results" / role / "output" / name).open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def rho(x, y):
    if None in y or not np.ptp(x) or not np.ptp(y):
        return None
    return float(np.corrcoef(rankdata(x), rankdata(y))[0, 1])


def blocks(n, k):
    starts = np.random.default_rng(1729).integers(0, n, (10000, (n + k - 1) // k))
    return ((starts[:, :, None] + np.arange(k)) % n).reshape(10000, -1)[:, :n]


def estimate(values, indices):
    a = np.asarray(values, dtype=float)
    sample = a[indices]
    counts = np.isfinite(sample).sum(1)
    if not np.any(counts):
        return None
    means = np.nansum(sample, 1)[counts > 0] / counts[counts > 0]
    lo, hi = np.quantile(means, [0.025, 0.975])
    return dict(
        n=int(np.isfinite(a).sum()),
        mean=float(np.nanmean(a)),
        lower=float(lo),
        upper=float(hi),
        draws=len(means),
    )


def decision(difference, mass, vs_low, vs_keep):
    if None in (difference, mass, vs_low, vs_keep):
        return {"transfer": "UNKNOWN", "recommend": "UNKNOWN"}
    passed = difference < 0 and mass < 0
    return {
        "transfer": "PASS" if passed else "FAIL",
        "recommend": "CANDIDATE" if passed and min(vs_low, vs_keep) >= 0 else "REJECT",
    }


def cost_check(row):
    checked = 0
    for name in row["moves"]:
        cost = account.compare(row, name, "keep")["sale_fee"]
        saving = reserve.buffer(row, name)["future_saving"]
        require((saving is None) == (cost is None), "Поддержка будущих расходов")
        if cost is not None:
            require(abs(cost + saving) < 1e-15, "Знак или размер последующего расхода")
            checked += 1
    return checked


def run(root):
    controls_at = {}

    def predict(s):
        controls_at[s["day"]] = controls.predict(s)
        return trees.predict(s) | linear.predict(s)

    strict = []
    costs = known = ready = 0
    for row in feed.walk(root, predict):
        ready += int(row["ready"])
        costs += len(row["moves"])
        known += cost_check(row)
        if row["end"] <= feed.STRICT_END:
            strict.append(row)
    require(len(controls_at) == 300 and len(strict) == 270, "Календарь")
    scope = dict(
        signals=len(controls_at),
        ready=ready,
        strict_signals=len(strict),
        strict_ready=sum(int(r["ready"]) for r in strict),
        strict_rank_ok=sum(int(r["rank_ok"]) for r in strict),
        strict_link_ok=sum(int(r["link_ok"]) for r in strict),
    )
    for role in ("astra", "sol_1", "sol_2", "sol_3", "sol_4"):
        result = json.loads(
            (ROOT / "results" / role / "output/summary.json").read_text(
                encoding="utf-8"
            )
        )
        require(
            all(result["scope"][k] == v for k, v in scope.items()), "Границы " + role
        )
    brier = {k: [] for k in ("vol_only", "age_vol", "tenure", "logit")}
    ranks = {k: [] for k in feed.RANK}
    action = {}
    sizes = []
    for r in strict:
        require(r["rank_ok"] == r["link_ok"], "Общий прогрев")
        if not r["rank_ok"]:
            continue
        scores = r["scores"]
        for k in ranks:
            ranks[k].append(rho(scores[k], r["actual"]))
        forecasts = controls_at[r["day"]] | {k: -scores[k] for k in ("tenure", "logit")}
        require(r["lost"] is not None, "Нет заданной метки")
        for k in brier:
            brier[k].append(float(np.mean((forecasts[k] - r["lost"]) ** 2)))
        for k in ("low_vol", "keep", "tenure"):
            comparison = account.compare(r, "logit", k)
            for metric in ("lost_value", "lost_mass", "growth"):
                action.setdefault((k, metric), []).append(comparison[metric])
        sizes.append(reserve.buffer(r, "logit")["moved"])

    def calendar(values):
        it = iter(values)
        return [next(it) if r["rank_ok"] else None for r in strict]

    require(len(sizes) == 180, "Число прогнозов")
    idx = blocks(len(strict), 6)
    d = dict(
        scope=scope,
        costs=dict(checked=known, unknown=costs - known),
        brier={},
        spearman={},
        trees_minus={},
        action_bp={},
        logit_move=dict(
            positive=sum(s > 0 for s in sizes),
            above_tol=sum(s > feed.TOL for s in sizes),
            mean_bp=fsum(sizes) * 1e4 / len(sizes),
        ),
    )
    ref = next(
        r
        for r in reference("sol_4", "brier.csv")
        if (r["period"], r["weight"], r["sample"]) == ("strict", "equal", "all")
    )
    for k, v in brier.items():
        d["brier"][k] = fsum(v) / len(v)
        check(d["brier"][k], float(ref[k]))
    for k, v in ranks.items():
        d["spearman"][k] = estimate(calendar(v), idx)
        if k != "trees":
            diff = [
                None if a is None or b is None else a - b
                for a, b in zip(ranks["trees"], v, strict=True)
            ]
            d["trees_minus"][k] = estimate(calendar(diff), idx)
    refs = reference("sol_2", "intervals.csv")
    for (k, name), values in action.items():
        series = calendar([v * 1e4 if v is not None else None for v in values])
        for length in (6, 3, 12):
            q = estimate(series, idx if length == 6 else blocks(len(strict), length))
            source = next(
                r
                for r in refs
                if (r["period"], r["pair"], r["metric"], int(r["block_months"]))
                == ("STRICT", "logit/" + k, name, length)
            )
            require(int(source["pairs"]) == q["n"] == 180, "Парные даты")
            for key in ("mean", "lower", "upper"):
                check(q[key], float(source[key + "_bps"]))
            if length == 6:
                d["action_bp"].setdefault("logit_minus_" + k, {})[name] = q
    a = d["action_bp"]["logit_minus_low_vol"]
    h = d["action_bp"]["logit_minus_keep"]
    d["decision"] = decision(
        a["lost_value"]["upper"],
        a["lost_mass"]["mean"],
        a["growth"]["mean"],
        h["growth"]["mean"],
    )
    d["scenario_saved_fee_bp"] = -h["lost_value"]["mean"] * feed.FEE
    return d


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), indent=2, sort_keys=True, allow_nan=False))
