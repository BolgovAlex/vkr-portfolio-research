"""Проверить разложение лог-роста при равной отмеченной сумме из исходных лотов и общего закона P7"""

from argparse import ArgumentParser
from pathlib import Path
from hashlib import sha256
from fractions import Fraction as F
import json
from math import fsum, sqrt
import numpy as np
from scipy.special import stdtrit
from threadpoolctl import threadpool_limits

cli = ArgumentParser(description=__doc__)
cli.add_argument("--stage", type=Path, default=Path(__file__).resolve().parent)
cli.add_argument("--check", action="store_true")
args = cli.parse_args()
stage = args.stage
base = stage.parent
read = lambda f: json.loads(f.read_bytes())
sha = lambda f: sha256(f.read_bytes()).hexdigest()
near = lambda x, y: np.testing.assert_allclose(x, y, atol=2e-13, rtol=0)
p = read(stage / "protocol.json")
out = read(stage / "result.json")
assert (
    sha(stage / "protocol.json")
    == out["protocol_sha256"]
    == "915d2b7e97699ecd423e85d799ee36d80cc8d8c1c46da7d4245d1a8b0a066d82"
)
assert sha(stage / "result.json") == "d1673ef1c48559a27597744b95f4809d26095249b8b1657a92639aa1ac0d3a5a"
files = {
    "p7_protocol": base / "holding_allocation_fill_stress/protocol.json",
    "p7_result": base / "holding_allocation_fill_stress/result.json",
    "p7_code": base / "holding_allocation_fill_stress/run.py",
    "p3_code": base / "holding_allocation_growth_precision/run.py",
    "p2_result": base / "holding_allocation_growth_floor/result.json",
    "input": base / "holding_allocation_transfer/input.json",
    "law": base / "holding_allocation_transfer/law.npz",
}
assert {k: sha(f) for k, f in files.items()} == p["frozen_sha256"] == out["frozen_sha256"]
src = read(files["input"])
p7 = read(files["p7_result"])
case = next(c for c in read(files["p2_result"])["cases"] if c["id"] == "mar2017")
ref = "uniform"
candidate = "sample_covariance_with_growth_floor"
names = [r["security_id"] for r in src["orders"]]
orig = {s: [case["packages"][s]["positive_lots"].get(k, 0) for k in names] for s in [ref, candidate]}
mark = [F(o["mark_usd"]) for o in src["orders"]]
lim = [F(o["limit_usd"]) for o in src["orders"]]
fee = F(src["fee_bps"], 10000)
nav = F(src["capital_usd"])
assert nav == F(src["settled_cash_usd"]) == 100000
small = [a < b for a, b in zip(orig[candidate], orig[ref])]
masks = {
    "none": [False] * len(names),
    "all": [True] * len(names),
    "candidate_fewer": small,
    "candidate_at_least": [not x for x in small],
}
pack = {}
matched_budget = {}
for tag, mask in masks.items():
    marked = {s: sum(q * m for m, q, active in zip(mark, orig[s], mask) if active) for s in orig}
    budget = min(marked.values())
    matched_budget[tag] = F(budget)
    assert F(out["matched_marked_budget_usd"][tag]) == budget
    for s in orig:
        scaler = F(budget, marked[s]) if marked[s] else F(1)
        for mode, scale in [("original", F(1)), ("matched", scaler)]:
            lot = [q * scale if active else F(0) for q, active in zip(orig[s], mask)]
            filled = sum(bool(q) for q in lot)
            cash_left = nav - sum(q * l * (1 + fee) for q, l in zip(lot, lim))
            M = sum(q * m for q, m in zip(lot, mark))
            lsum = sum(q * l for q, l in zip(lot, lim))
            after = cash_left + M
            saved = out["masks"][tag]["cash"][s][mode]
            assert (
                scale,
                filled,
                sum(lot),
                M,
                lsum,
                fee * lsum,
                nav - cash_left,
                cash_left,
                after,
            ) == tuple(
                F(saved[k])
                for k in (
                    "multiplier",
                    "filled_names",
                    "shares",
                    "marked_usd",
                    "limit_notional_usd",
                    "fee_usd",
                    "paid_usd",
                    "settled_cash_usd",
                    "postfill_nav_usd",
                )
            )
            assert cash_left >= 0 and min(lot) >= 0 and all(x <= y for x, y in zip(lot, orig[s]))
            if mode == "matched":
                assert M == budget
            pack[tag, s, mode] = (
                np.array([float(q * m / nav) for q, m in zip(lot, mark)]),
                float(cash_left / nav),
                float(after / nav),
                scale,
            )
law = np.load(files["law"])["block_returns"]
assert law.shape == (232, len(names))
sample = p["sample"]
seeds = range(sample["first_seed"], sample["last_seed"] + 1)
n = sample["paths"]
assert n == 65536 and (min(seeds), max(seeds)) == (5021169, 5021424)
data = {k: np.empty((n, 2)) for k in pack}
signature = sha256()
max_error = 0
with threadpool_limits(1):
    for i, seed in enumerate(seeds):
        starts = np.random.Generator(np.random.PCG64(seed)).integers(
            0, len(law), (256, 12), dtype=np.int64
        )
        signature.update(starts.astype("<i8").tobytes())
        gross = np.ones((256, len(names)))
        for k in range(12):
            gross *= 1 + law[starts[:, k]]
        sl = slice(i * 256, (i + 1) * 256)
        for key, (w, cash, post, scale) in pack.items():
            end = cash + gross @ w
            assert np.min(end) > 0
            data[key][sl, 0] = np.log(end)
            data[key][sl, 1] = 1 - end / post
assert (
    signature.hexdigest()
    == p7["fresh_common_paths"]["block_starts_le_i64_sha256"]
    == sample["block_starts_le_i64_sha256"]
)


def stats(x):
    a = fsum(x) / len(x)
    m = stdtrit(len(x) - 1, 0.975) * sqrt(fsum((v - a) ** 2 for v in x) / (len(x) * (len(x) - 1)))
    return {"mean": a, "mc95": [a - m, a + m]}


def es(x):
    a = sorted(x, reverse=True)
    m = F(len(a), 100)
    k = int(m)
    return (fsum(a[:k]) + float(m - k) * a[k]) / float(m)


summary = {}
for tag in masks:
    expected = out["masks"][tag]
    old = p7["fresh_common_paths"]["masks"][tag]
    raw_g, raw_u = [data[tag, s, "original"][:, 0] for s in (candidate, ref)]
    matched_g, matched_u = [data[tag, s, "matched"][:, 0] for s in (candidate, ref)]
    D = raw_g - raw_u
    A = matched_g - matched_u
    X = raw_g - matched_g
    Y = raw_u - matched_u
    S = X - Y
    residual = (D - A) - S
    error = float(np.abs(residual).max())
    max_error = max(max_error, error)
    assert error < 2e-13
    if tag in ("none", "all"):
        assert np.array_equal(X, np.zeros_like(X)) and np.array_equal(Y, np.zeros_like(Y))
    if tag == "none":
        assert np.array_equal(D, np.zeros_like(D))
    for s, z in [(candidate, X), (ref, Y)]:
        if pack[tag, s, "matched"][3] == 1:
            assert np.array_equal(z, np.zeros_like(z))
    vals = {
        "original_pair": D,
        "matched_composition": A,
        "candidate_scale": X,
        "reference_scale": Y,
        "scale_difference": S,
        "scale_minus_composition": S - A,
    }
    moments = {k: stats(v) for k, v in vals.items()}
    for k, v in moments.items():
        near([v["mean"], *v["mc95"]], [expected["growth"][k]["mean"], *expected["growth"][k]["mc95"]])
    near(
        [moments["original_pair"]["mean"], *moments["original_pair"]["mc95"]],
        [old["mean_paired_net_log_delta"], *old["mc95_paired_net_log_interval"]],
    )
    risk = {s: {m: es(data[tag, s, m][:, 1]) for m in ("original", "matched")} for s in orig}
    for s in orig:
        near(risk[s]["original"], old["packages"][s]["fixed_fill_post_es99"])
        near(
            [risk[s]["original"], risk[s]["matched"]],
            [
                expected["fixed_fill_post_es99"][s]["original"],
                expected["fixed_fill_post_es99"][s]["matched"],
            ],
        )
    risk_delta = risk[candidate]["matched"] - risk[ref]["matched"]
    near(risk_delta, expected["fixed_fill_post_es99"]["matched_candidate_minus_reference"])
    mu = moments["original_pair"]["mean"]
    ms = moments["scale_difference"]["mean"]
    ma = moments["matched_composition"]["mean"]
    share = ms / mu if mu else None
    if share is None:
        assert expected["signed_scale_share_of_mean_original"] is None
    else:
        near(share, expected["signed_scale_share_of_mean_original"])
    assert expected["predominant_negative_scale_component"] == (mu < 0 and ms < 0 and abs(ms) > abs(ma))
    summary[tag] = {
        "common_marked_usd": str(matched_budget[tag]),
        "moments": moments,
        "risk": risk,
        "matched_risk_difference": risk_delta,
        "signed_share": share,
    }
receipt = {
    "protocol_sha256": sha(stage / "protocol.json"),
    "result_sha256": sha(stage / "result.json"),
    "draws_sha256": signature.hexdigest(),
    "max_identity_error": max_error,
    "masks": summary,
}
payload = json.dumps(receipt, indent=2, ensure_ascii=False) + "\n"
if args.check:
    assert payload == Path(__file__).with_name("independent_result.json").read_text()
    print(sha256(payload.encode()).hexdigest())
else:
    print(payload, end="")
