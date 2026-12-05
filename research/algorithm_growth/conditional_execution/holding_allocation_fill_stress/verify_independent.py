"""Независимый пересчет двух фиксированных мартовских заявок под общими масками исполнения"""

from argparse import ArgumentParser
from fractions import Fraction as F
from hashlib import sha256
from math import sqrt, fsum
from pathlib import Path
import json
import numpy as np
from scipy.special import stdtrit
from threadpoolctl import threadpool_limits

parser = ArgumentParser(description=__doc__)
parser.add_argument("--stage", type=Path, default=Path(__file__).resolve().parent)
parser.add_argument("--check", action="store_true")
args = parser.parse_args()
stage = args.stage
base = stage.parent
read = lambda q: json.loads(q.read_bytes())
digest = lambda q: sha256(q.read_bytes()).hexdigest()
canonical = lambda x: sha256(json.dumps(x, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
near = lambda x, y: np.testing.assert_allclose(x, y, rtol=0, atol=2e-13)
setup = read(stage / "protocol.json")
out = read(stage / "result.json")
assert (
    digest(stage / "protocol.json")
    == "20d800f0aed8f17ecc01e6940158e0c137560c308025e960b4c635d299523443"
    == out["protocol_sha256"]
)
assert (
    digest(stage / "result.json") == "287aceef0f12d6843e4a1b6f11754c8e2f2dbe2821ec3a4aad8eccfdc2d6836e"
)
paths = {
    "p3_protocol": base / "holding_allocation_growth_precision/protocol.json",
    "p3_result": base / "holding_allocation_growth_precision/result.json",
    "p2_result": base / "holding_allocation_growth_floor/result.json",
    "input": base / "holding_allocation_transfer/input.json",
    "law": base / "holding_allocation_transfer/law.npz",
}
assert {k: digest(q) for k, q in paths.items()} == setup["frozen_sha256"] == out["frozen_sha256"]
old = read(paths["p3_result"])
raw = read(paths["input"])
case = next(c for c in read(paths["p2_result"])["cases"] if c["id"] == "mar2017")
p1 = read(base / "holding_allocation_transfer/result.json")
law = np.load(paths["law"])["block_returns"]
nav = F(raw["capital_usd"])
fee = F(raw["fee_bps"], 10_000)
assert nav == F(raw["settled_cash_usd"]) == 100000 and fee == F(3, 10000)
universe = [row["security_id"] for row in raw["orders"]]
marks = [F(row["mark_usd"]) for row in raw["orders"]]
limits = [F(row["limit_usd"]) for row in raw["orders"]]
assert law.shape == (232, len(universe)) and len(set(universe)) == 236 and np.min(law) > -1
control = setup["packages"]["reference"]
candidate = setup["packages"]["candidate"]
lots = {}
for side in (control, candidate):
    pos = case["packages"][side]["positive_lots"]
    assert canonical(pos) == setup["positive_lots_sha256"][side]
    lots[side] = [pos.get(i, 0) for i in universe]
down = np.array(lots[candidate]) < np.array(lots[control])
masks = {
    "none": np.zeros(236, dtype=bool),
    "all": np.ones(236, dtype=bool),
    "candidate_fewer": down,
    "candidate_at_least": ~down,
}
assert np.array_equal(masks["candidate_fewer"] | masks["candidate_at_least"], masks["all"])
portfolios = {}
cash_table = {}
for tag, allowed in masks.items():
    ids = [sym for sym, ok in zip(universe, allowed) if ok]
    assert (
        canonical(sorted(ids)) == setup["masks"][tag]["sorted_allowed_ids_sha256"]
        and len(ids) == setup["masks"][tag]["allowed_names"]
    )
    cash_table[tag] = {}
    for side, qty in lots.items():
        idx = [i for i, (q, yes) in enumerate(zip(qty, allowed)) if q and yes]
        gross_limit = sum((qty[i] * limits[i] for i in idx), F(0))
        paid = gross_limit * (1 + fee)
        marked = sum((qty[i] * marks[i] for i in idx), F(0))
        post = nav - paid + marked
        reserve = sum(q * l for q, l in zip(qty, limits)) * (1 + fee)
        receipt = out["cash_by_mask"][tag][side]
        assert receipt["filled_names"] == len(idx) and receipt["shares"] == sum(qty[i] for i in idx)
        assert (marked, gross_limit, gross_limit * fee, reserve, paid, nav - paid, post) == tuple(
            F(receipt[k])
            for k in (
                "marked_usd",
                "limit_notional_usd",
                "fee_usd",
                "all_orders_initial_reserve_usd",
                "paid_usd",
                "settled_cash_after_cancellation_usd",
                "postfill_nav_usd",
            )
        )
        assert 0 <= paid <= reserve <= nav
        w = np.array([float(qty[i] * marks[i] / nav) for i in idx])
        c = np.array([float(qty[i] * (limits[i] * (1 + fee) - marks[i]) / nav) for i in idx])
        assert np.all(c > 0)
        portfolios[tag, side] = (idx, w, c, float((nav - paid) / nav), float(post / nav))
        cash_table[tag][side] = (marked, paid, receipt["shares"])
for side in lots:
    assert (
        tuple(
            x + y
            for x, y in zip(cash_table["candidate_fewer"][side], cash_table["candidate_at_least"][side])
        )
        == cash_table["all"][side]
    )


def starts(seed, n):
    return np.random.Generator(np.random.PCG64(seed)).integers(0, 232, (n, 12), dtype=np.int64)


def keys(a):
    return {bytes(r) for r in a.astype(np.uint8)}


def tail(x):
    sorted_desc = sorted(x, reverse=True)
    mass = F(len(x), 100)
    full = int(mass)
    return (fsum(sorted_desc[:full]) + float(mass - full) * sorted_desc[full]) / float(mass)


def summarize(samples):
    log, fix, sup = samples.T
    return {
        "mean_net_log_return": float(np.mean(log)),
        "fixed_fill_post_es99": tail(fix),
        "eligible_fractional_envelope_post_es99": tail(sup),
        "envelope_strict_above_10pct": int(np.count_nonzero(sup > 0.10)),
        "borderline_paths": 0,
    }


seen = keys(starts(raw["scenario"]["selection_seed"], 768))
for j in (p1["evaluation_seed"], case["evaluation_seed"]):
    for k in range(16):
        seen.update(keys(starts(j + k, 256)))
schedules = [
    ("p3_full_and_cash_replay", old["first_seed"], old["last_seed"], ["none", "all"]),
    (
        "fresh_common_paths",
        setup["fresh_sample"]["first_seed"],
        setup["fresh_sample"]["last_seed"],
        list(masks),
    ),
]
reports = {}
maxerr = 0
minmargin = 1
with threadpool_limits(1):
    for name, start, end, tags in schedules:
        prev = out[name]
        count = prev["paths"]
        assert (
            count == 65536
            and prev["first_seed"] == start
            and prev["last_seed"] == end
            and end - start == 255
        )
        if name == "fresh_common_paths":
            assert (
                canonical(list(range(start, end + 1))) == setup["fresh_sample"]["seed_schedule_sha256"]
                and len(seen) == 74496
            )
        samples = {k: np.zeros((count, 3)) for k in portfolios if k[0] in tags}
        sig = sha256()
        current = set()
        for k, seed in enumerate(range(start, end + 1)):
            idx = starts(seed, 256)
            sig.update(idx.astype("<i8").tobytes())
            current.update(keys(idx))
            R = np.ones((len(idx), len(universe)))
            for j in range(12):
                R *= 1 + law[idx[:, j]]
            sl = slice(k * 256, (k + 1) * 256)
            for key, mat in samples.items():
                cols, w, c, cash, post = portfolios[key]
                if not cols:
                    continue
                gains = R[:, cols]
                cash_nav = cash + gains @ w
                # Direct P&L after cash settlement and fixed-post-fill NAV
                fixed = 1 - cash_nav / post
                # Best numerator/denominator on the cube is attained by an ordered prefix
                a = (1 - gains) * w
                perm = np.argsort(-(a / c), axis=1)
                prefix_loss = np.take_along_axis(a, perm, axis=1).cumsum(axis=1)
                remaining_nav = 1 - c[perm].cumsum(axis=1)
                sup = np.maximum(0, (prefix_loss / remaining_nav).max(axis=1))
                cert = np.maximum(a + sup[:, None] * c, 0).sum(axis=1) - sup
                maxerr = max(maxerr, float(abs(cert).max()))
                sign = np.maximum(a + 0.1 * c, 0).sum(axis=1) - 0.1
                minmargin = min(minmargin, float(abs(sign).min()))
                assert np.array_equal(sign > 0, sup > 0.1) and np.all(sup >= fixed - 2e-13)
                mat[sl] = np.stack([np.log(cash_nav), fixed, sup], axis=1)
        assert len(current) == 65536 and not current.intersection(seen)
        seen.update(current)
        assert sig.hexdigest() == prev["block_starts_le_i64_sha256"]
        if name == "fresh_common_paths":
            for side in lots:
                near(
                    np.expm1(samples["all", side][:, 0]),
                    np.expm1(samples["candidate_fewer", side][:, 0])
                    + np.expm1(samples["candidate_at_least", side][:, 0]),
                )
        reports[name] = {"draw_digest": sig.hexdigest(), "masks": {}}
        for tag in tags:
            expected = prev["masks"][tag]
            metrics = {}
            for side in lots:
                summary = summarize(samples[tag, side])
                near(list(summary.values()), [expected["packages"][side][k] for k in summary])
                metrics[side] = summary
            delta = samples[tag, candidate][:, 0] - samples[tag, control][:, 0]
            mu = fsum(delta) / count
            half = stdtrit(count - 1, 0.975) * sqrt(
                fsum((x - mu) ** 2 for x in delta) / (count * (count - 1))
            )
            lo, hi = mu - half, mu + half
            near(
                [mu, lo, hi],
                [expected["mean_paired_net_log_delta"], *expected["mc95_paired_net_log_interval"]],
            )
            sign = (
                "structural_zero"
                if tag == "none"
                else "positive"
                if lo > 0
                else "negative"
                if hi < 0
                else "uncertain"
            )
            assert sign == expected["conditional_sign"]
            if name == "p3_full_and_cash_replay" and tag == "all":
                p3r = old["full_new_sample"]
                near(
                    [mu, lo, hi],
                    [
                        p3r["comparison"]["mean_paired_net_log_delta"],
                        *p3r["comparison"]["mc95_paired_net_log_interval"],
                    ],
                )
                for side in lots:
                    near(
                        metrics[side]["eligible_fractional_envelope_post_es99"],
                        p3r["packages"][side]["envelope_post"]["es"],
                    )
            reports[name]["masks"][tag] = dict(sign=sign, mean=mu, mc95=[lo, hi], metrics=metrics)
assert maxerr < 2e-13 and minmargin > 1e-12
assert out["draw_overlap"] == {
    "excluded_distinct_paths": 74496,
    "fresh_distinct_paths": 65536,
    "shared_paths": 0,
}
fresh = reports["fresh_common_paths"]["masks"]
assert out["both_partial_and_full_lower_mc95_positive"] == all(
    fresh[k]["mc95"][0] > 0 for k in ("all", "candidate_fewer", "candidate_at_least")
)
receipt = {
    "protocol_sha256": digest(stage / "protocol.json"),
    "result_sha256": digest(stage / "result.json"),
    "overlap": out["draw_overlap"],
    "max_envelope_equation_residual": maxerr,
    "smallest_distance_from_threshold_residual": minmargin,
    "evaluations": reports,
}
payload = json.dumps(receipt, indent=2, ensure_ascii=False) + "\n"
if args.check:
    if Path(__file__).with_name("independent_result.json").read_text() != payload:
        raise SystemExit("Независимая квитанция не совпала")
    print(sha256(payload.encode()).hexdigest())
else:
    print(payload, end="")
