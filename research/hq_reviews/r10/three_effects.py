"""Audit of published paired books at f434111. This script never requests a tape."""
import argparse
import json
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

PINS = {
    "replay": ("d8ef00743e3040e88e91aa6158a90ded84b8ab49006d6656be17796f249e316f",
               "13c51bd7e719fa16cffabe20a18dde3c801ed99af0852318f1f167592e6058c4"),
    "forecast_pair": ("6f7975f7aabcdd901bc7142e7e84c2912cf49a516beb5f1428b2721f16acc372",
                      "7cbe97970a294017f26d3dbd0c68c3a0b031d503423d133d543be7aded1f9e4f"),
    "allocation_control": ("ecc8986166b4a8b723c867c749f67f1dc7979851f442fab6e5fba1c55dd1b5ad",
                           "f1ecfdab7000833ee65cc65cb6f9bbc0ff984be08f6d04e83498fd9265c5bb18"),
}
PATHS = ("0", "1", "2", "2021")
WEIGHTS = (1, 4, 4)
RISKS = ("holding_limit_breach", "selected_moment_breach", "selected_monthly_probability_breach")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(root):
    buffers = {}
    for key, expected in PINS.items():
        folder = root / "research/mop_dynamic_policy" / ("reachable_guard_" + key)
        for file, pin in zip(("result.json", "PROTOCOL.md"), expected, strict=True):
            raw = (folder / file).read_bytes()
            require(sha256(raw).hexdigest() == pin, "digest " + key + "/" + file)
            if file == "result.json":
                buffers[key] = raw
    return [json.loads(v, parse_float=D) for v in buffers.values()]


def cell(arm, k):
    return arm["calendar_2021"] if k == "2021" else arm["market_paths"][k]


def check_months(months, label, difference, signals, stop):
    require([m["start"] for m in months] == sorted(signals), "monthly dates")
    require([m["end"] for m in months] == sorted(signals)[1:] + [stop], "end dates")
    left, right = ("kelly", "equal") if label == "kelly_minus_equal" else ("boosted_market", "history")
    for m in months:
        require(abs(m[left] - m[right] - m[label]) < D("1e-12"), "month delta " + label)
    require(abs(sum(m[label] for m in months) - difference) < D("1e-12"), label)


def log_bp(ratio, n=1):
    return (D(ratio.numerator).ln() - D(ratio.denominator).ln()) * 10000 / n


def verify(replay, forecast, allocation):
    require(replay["setup"] == forecast["setup"] == allocation["setup"], "setup")
    require(replay["setup"]["market_weights"] == {"0": "1/9", "1": "4/9", "2": "4/9"}, "law")
    for doc, key in [(forecast, "replay"), (allocation, "forecast_pair")]:
        name = f"research/mop_dynamic_policy/reachable_guard_{key}/result.json"
        require([i["sha256"] for i in doc["inputs"] if i["path"] == name] == [PINS[key][0]], name)
    exp = forecast["experiments"]["equity_5pct"]
    lower = forecast["experiments"]["equity_2_5pct"]["forecasts"]["boosted_market"]
    arms = {"B": replay["arms"]["equity_5pct"], "history": exp["forecasts"]["history"],
            "equal": allocation["equal"], "no_cap": replay["arms"]["control"],
            "cap25": replay["arms"]["equity_2_5pct"]}
    hashes, ratios = set(), {}
    print("path  B-history  B-equal  B-no_cap  B-cap2.5  [log bp]")
    for k in PATHS:
        ref = cell(arms["B"], k)
        require(ref == cell(exp["forecasts"]["boosted_market"], k) == cell(allocation["kelly"], k),
                "reference mismatch " + k)
        require(cell(arms["cap25"], k) == cell(lower, k), "secondary reference " + k)
        end = "2021-12-31" if k == "2021" else "2020-12-30"
        nav = {}
        for role, arm in arms.items():
            row = cell(arm, k)
            book = row["book"]
            a = book["accounting"]
            require(book["status"] == "complete" and book["missing_input"] is None, role)
            require(book["last_reconciled_date"] == end and set(ref["signals"]) == set(row["signals"]), role)
            require(book["decisions"] == a["independent_signal_batches"] == len(row["signals"]) == 12, role)
            require(book["sessions"] == a["independent_daily_nav_marks"] == 253, role)
            require(Q(a["maximum_nav_error_usd"]) == 0, role)
            nav[role] = Q(a["terminal_nav_usd"])
            require(nav[role] == Q(book["summary"]["terminal_nav_usd"]) == 100000 - Q(book["terminal_loss_usd"]), role)
            require(Q(a["fees_usd"]) == Q(a["traded_notional_usd"]) * Q(3, 10000), role + " fee")
            threshold = D(replay["setup"]["g"])
            for state in row["signals"].values():
                for field, flag in (("holding_moment", RISKS[0]), ("selected_moment", RISKS[1])):
                    require((D(state[field]) > threshold) is state[flag], role + " moment " + field)
            counts = tuple(sum(s[label] for s in row["signals"].values()) for label in RISKS)
            require(counts == tuple(row["counts"][label] for label in RISKS), role + " counts")
            expected = (6, 6, 0) if k != "2021" and role == "no_cap" else (0, 0, 0)
            require(counts == expected, role + " risk")
            hashes.add(book["ledger_sha256"]["daily"])
        ratios[k] = [nav["B"] / nav[arm] for arm in ("history", "equal", "no_cap", "cap25")]
        changes = [log_bp(r) for r in ratios[k]]
        check_months(exp["paired"][k]["months"], "boosting_minus_history", changes[0]/10000, ref["signals"], end)
        check_months(allocation["pairs"][k]["months"], "kelly_minus_equal", changes[1]/10000, ref["signals"], end)
        print(k, *(f"{v:+.7f}" for v in changes))
    require(len(hashes) == 20, "number of distinct daily digests")
    # Sign of weighted log ratio is determined exactly by a rational product.
    products = [u * v**4 * w**4 for u, v, w in zip(*(ratios[k] for k in PATHS[:3]), strict=True)]
    require(all((m - 1) * (y - 1) < 0 for m, y in zip(products, ratios["2021"], strict=True)), "signs")
    means = [log_bp(value, sum(WEIGHTS)) for value in products]
    require(abs(means[0]/10000 - exp["market_weighted_mean_log_growth_boosting_minus_history"]) < D("1e-12"), "ML")
    require(abs(means[1]/10000 - allocation["weighted_M04_log_growth_kelly_minus_equal"]) < D("1e-12"), "weights")
    require(all(ratios[k][0] > 1 and ratios[k][2] > 1 for k in PATHS[:3]), "path signs")
    print("M04", *(f"{v:+.7f}" for v in means))
    print("PASS 20 published books, 4 shared B records, 96 paired monthly deltas (forecast and weights)")
    print("M04 no_cap vs B: holding 18/36 vs 0/36, selected moment 18/36 vs 0/36, monthly probability 0 vs 0")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", nargs="?", type=Path, default=Path("."))
    with localcontext() as ctx:
        ctx.prec = 70
        verify(*read(cli.parse_args().repo))
