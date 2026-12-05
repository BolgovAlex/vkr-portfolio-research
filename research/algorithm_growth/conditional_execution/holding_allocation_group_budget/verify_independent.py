"""Проверить выбор групповых целых заявок и риск их фиксированного исполнения"""

from argparse import ArgumentParser
from fractions import Fraction as F
from itertools import product
from math import fsum, sqrt
from hashlib import sha256
from pathlib import Path
import json
import numpy as np
from scipy.special import stdtrit
from threadpoolctl import threadpool_limits


def rounding(w, mark, cap, dollar, names):
    capmark = [m * c for m, c in zip(mark, cap)]
    marked = [max(F(0), min(top, F(str(a)) * dollar)) for a, top in zip(w, capmark)]
    residual = dollar - sum(marked)
    for i in sorted(range(len(mark)), key=lambda i: (-marked[i], i)):
        if residual == 0:
            break
        delta = min(residual, capmark[i] - marked[i]) if residual > 0 else max(residual, -marked[i])
        marked[i] += delta
        residual -= delta
    assert residual == 0
    shares = [x / y for x, y in zip(marked, mark)]
    lower = [x.numerator // x.denominator for x in shares]
    room = (dollar - sum(m * q for m, q in zip(mark, lower))) * 100
    assert room.denominator == 1
    max_c = int(room)
    sort_ids = sorted(
        (i for i, s in enumerate(shares) if s % 1 and mark[i] * 100 <= max_c),
        key=lambda i: (-(shares[i] % 1), names[i]),
    )
    # Boolean suffix DP in cents verifies reachability and priority at equal cash
    possible = np.zeros((len(sort_ids) + 1, max_c + 1), dtype=bool)
    possible[-1, 0] = True
    for i in range(len(sort_ids) - 1, -1, -1):
        cost = int(mark[sort_ids[i]] * 100)
        possible[i] = possible[i + 1]
        possible[i, cost:] |= possible[i + 1, :-cost]
    best = int(np.nonzero(possible[0])[0][-1])
    for k, i in enumerate(sort_ids):
        cost = int(mark[i] * 100)
        if cost <= best and possible[k + 1, best - cost]:
            lower[i] += 1
            best -= cost
    assert best == 0
    return lower


def draws(s, n):
    return np.random.Generator(np.random.PCG64(s)).integers(0, 232, (n, 12))


def terminal(law, idx):
    gross = np.ones((len(idx), law.shape[1]))
    for s in idx.T:
        gross *= 1 + law[s]
    return gross


def keys(a):
    return {bytes(r) for r in a.astype(np.uint8)}


def tail(loss):
    a = sorted(loss, reverse=True)
    mass = F(len(a), 100)
    k = int(mass)
    return (fsum(a[:k]) + float(mass - k) * a[k]) / float(mass)


def paired(x):
    mu = fsum(x) / len(x)
    half = stdtrit(len(x) - 1, 0.975) * sqrt(fsum((v - mu) ** 2 for v in x) / (len(x) * (len(x) - 1)))
    return mu, [mu - half, mu + half]


def near(a, b):
    np.testing.assert_allclose(a, b, atol=2e-13, rtol=0)


cli = ArgumentParser(description=__doc__)
cli.add_argument("--stage", type=Path, default=Path(__file__).resolve().parent)
cli.add_argument("--selection-only", action="store_true")
cli.add_argument("--check", action="store_true")
args = cli.parse_args()
stage = args.stage
h = stage.parent
read = lambda f: json.loads(f.read_bytes())
H = lambda f: sha256(f.read_bytes()).hexdigest()
C = lambda a: sha256(json.dumps(a, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
p = read(stage / "protocol.json")
sel = read(stage / "selection.json")
assert (
    H(stage / "protocol.json")
    == sel["protocol_sha256"]
    == "9ac788437f121ecbacf0f000777e51be7a507f32e0043bcd71061c599b2e859d"
)
sh = H(stage / "selection.json")
assert sh == "a3949991c202ee8c21308a9f100b3a6a97d3e875ea3b2cbc83ead1ec3e9cceb2"
files = {
    "input_sha256": h / "holding_allocation_transfer/input.json",
    "law_sha256": h / "holding_allocation_transfer/law.npz",
    "p1_result_sha256": h / "holding_allocation_transfer/result.json",
    "p2_result_sha256": h / "holding_allocation_growth_floor/result.json",
    "p2_solver_sha256": h / "holding_allocation_growth_floor/constrained.py",
    "p3_protocol_sha256": h / "holding_allocation_growth_precision/protocol.json",
    "p7_protocol_sha256": h / "holding_allocation_fill_stress/protocol.json",
}
assert all(H(f) == p[k] for k, f in files.items())
inp = read(files["input_sha256"])
law = np.load(files["law_sha256"])["block_returns"]
p2 = next(c for c in read(files["p2_result_sha256"])["cases"] if c["id"] == "mar2017")
orders = inp["orders"]
names = [r["security_id"] for r in orders]
M = [F(r["mark_usd"]) for r in orders]
L = [F(r["limit_usd"]) for r in orders]
raw = [r["quantity"] for r in orders]
nav = F(inp["capital_usd"])
fee = F(inp["fee_bps"], 10000)
pay = [l * (1 + fee) for l in L]
base = [3 * q // 4 for q in raw]
globalcap = max(q * m for q, m in zip(base, M))
caps = [min(q, globalcap // m) for m, q in zip(M, raw)]
assert globalcap == F("248.13") and dict(zip(names, caps)) == p2["growth_floor_optimization"]["lot_caps"]
assert C({s: q for s, q in zip(names, base) if q}) == p["baseline_positive_lots_sha256"]
ix = sorted(range(len(names)), key=lambda i: (raw[i] * M[i], names[i]))
groups = {"small_capacity": ix[:118], "large_capacity": ix[118:]}
masks = {**groups, "all": list(range(len(names)))}
budgets = {k: sum(base[i] * M[i] for i in ids) for k, ids in masks.items()}
selection_draws = draws(inp["scenario"]["selection_seed"], 768)
assert (
    C(selection_draws.tolist()) == inp["archive_selection_digest"] == sel["design_start_indices_sha256"]
)
with threadpool_limits(1):
    net = terminal(law, selection_draws) - np.array([float(l / m) for l, m in zip(pay, M)])
    centered = law - law.mean(0)
    cov = centered.T @ centered / (len(law) - 1)
    fracs = (1.0, 0.75, 0.5, 0.25, 0.0)
    mixtures = {}
    certs = {}
    for key, ids in groups.items():
        B = budgets[key]
        nm = [names[i] for i in ids]
        m = [M[i] for i in ids]
        c = [caps[i] for i in ids]
        b = [base[i] for i in ids]
        receipt = sel["groups"][key]
        assert (
            nm == receipt["names"]
            and c == receipt["global_lot_caps"]
            and C(sorted(nm)) == p["groups"][key]["sorted_ids_sha256"]
        )
        assert B == F(p["groups"][key]["marked_usd"]) == F(receipt["marked_budget_usd"])
        basew = np.array([float(q * v / B) for q, v in zip(b, m)])
        u = np.array([float(min(1, q * v / B)) for q, v in zip(c, m)])
        cert = receipt["continuous"]
        w = np.array(cert["weights"])
        assert abs(fsum(w) - 1) < 1e-13 and min(w) >= -1e-15 and max(w - u) <= 1e-15
        X = net[:, ids] * float(B / nav)
        W0 = 1 + X @ basew
        dx = X @ (w - basew)
        W = W0 + dx
        g = np.log1p(dx / W0).mean()
        near(g, cert["design_growth_gap"])
        assert g >= -1e-12
        S = cov[np.ix_(ids, ids)]
        objective = w @ S @ w
        lam = cert["growth_multiplier"]
        assert lam >= 0
        grad = 2 * S @ w - lam * (X / W[:, None]).mean(0)
        rank = np.argsort(grad)
        pivot = min(len(u) - 1, int(np.searchsorted(u[rank].cumsum(), 1 - 1e-15)))
        t = grad[rank[pivot]]
        lower = objective - lam * max(g, 0) + t + np.minimum(grad - t, 0) @ u - grad @ w
        near(lower, cert["variance_lower_bound"])
        near(objective, cert["variance"])
        certs[key] = float(objective - lower)
        assert certs[key] <= np.max(abs(S)) * 1e-7
        for f, row in zip(fracs, receipt["candidates"], strict=True):
            assert row["mix_fraction"] == f
            lot = rounding(f * w + (1 - f) * basew, m, c, B, nm) if f else b
            assert lot == row["lots"] and all(0 <= q <= cap for q, cap in zip(lot, c))
            mixtures[key, f] = lot
    good = []
    distinct = set()
    for mix, row in zip(product(fracs, fracs), sel["combinations"], strict=True):
        assert mix == tuple(row["mixes"][k] for k in groups)
        q = np.zeros(len(names), int)
        for (k, ids), f in zip(groups.items(), mix):
            q[ids] = mixtures[k, f]
        q = q.tolist()
        amt = {tag: sum(q[i] * M[i] for i in ids) for tag, ids in masks.items()}
        gaps = {}
        for tag, ids in masks.items():
            assert amt[tag] == F(row["marked_usd"][tag]) and budgets[tag] - amt[tag] == F(
                row["marked_gap_usd"][tag]
            )
            w0 = np.array([float(base[i] * M[i] / nav) for i in ids])
            dx = np.array([float((q[i] - base[i]) * M[i] / nav) for i in ids])
            gap = float(np.log1p((net[:, ids] @ dx) / (1 + net[:, ids] @ w0)).mean())
            near(gap, row["design_mean_log_gaps"][tag])
            gaps[tag] = gap
        assert all(0 <= a <= c for a, c in zip(q, caps)) and row["within_global_caps"]
        cost = sum(qi * l for qi, l in zip(q, pay))
        assert cost == F(row["reserved_usd"])
        w = np.array([float(qi * m / budgets["all"]) for qi, m in zip(q, M)])
        var = w @ cov @ w
        near(var, row["variance"])
        errs = (
            [k + ":marked_budget" for k in groups if amt[k] != budgets[k]]
            + [k + ":design_growth" for k in masks if gaps[k] < 0]
            + (["cash_reserve"] if cost > nav else [])
        )
        assert (
            errs == row["rejection_reasons"]
            and (not errs) == row["strictly_admissible"]
            and (q != base) == row["distinct_from_baseline"]
        )
        if not errs:
            good.append((float(var), -gaps["all"], mix, tuple(q)))
            if q != base:
                distinct.add(tuple(q))
    assert (
        len(good) == sel["strictly_admissible_combinations"] == 6
        and len(distinct) == sel["strictly_admissible_distinct_packages"] == 5
    )
    chosen = min(good)
    mix = chosen[2]
    lots = list(chosen[3])
    assert mix == tuple(sel["chosen"]["mixes"].values()) == (0.75, 0.75)
    positive = {k: q for k, q in zip(names, lots) if q}
    assert (
        positive == sel["positive_lots"]
        and C(positive)
        == sel["positive_lots_sha256"]
        == "d82044ce6acc5a2103b2fb4dcaedd3439583a6b2740493e57643277e6dca170a"
    )
    selection = {
        "selection_sha256": sh,
        "lots_sha256": C(positive),
        "groups_marked_usd": {k: str(float(v)) for k, v in budgets.items()},
        "continuous_certificate_gap": certs,
        "combinations": len(sel["combinations"]),
        "admissible": len(good),
        "distinct_alternatives": len(distinct),
        "winning_mix": mix,
    }
    if args.selection_only:
        print(json.dumps(selection, indent=2))
        raise SystemExit(0)
    # Оценка начинается только после фиксации целых лотов и независимой проверки настроечной сетки
    out = read(stage / "result.json")
    assert (
        H(stage / "result.json") == "ffb6ca4bab679dbc14e7b6c29591486ca06f14f6f0466a4d7c60d4e3b1c9a159"
        and out["selection_sha256"] == sh
    )
    ev = out["evaluation"]
    prior = keys(selection_draws)
    for start in (read(files["p1_result_sha256"])["evaluation_seed"], p2["evaluation_seed"]):
        for j in range(16):
            prior.update(keys(draws(start + j, 256)))
    for sample in (
        read(files["p3_protocol_sha256"])["sample"],
        read(files["p7_protocol_sha256"])["fresh_sample"],
    ):
        for seed in range(sample["first_seed"], sample["last_seed"] + 1):
            prior.update(keys(draws(seed, 256)))
    sample = p["evaluation"]
    seeds = range(sample["first_seed"], sample["last_seed"] + 1)
    assert C(list(seeds)) == sample["seed_schedule_sha256"]
    sig = sha256()
    fresh = set()
    gross = []
    for seed in seeds:
        b = draws(seed, 256)
        fresh.update(keys(b))
        sig.update(b.astype("<i8").tobytes())
        gross.append(terminal(law, b))
    assert (
        len(fresh) == ev["paths"] == 16384
        and not fresh.intersection(prior)
        and sig.hexdigest() == ev["block_starts_le_i64_sha256"]
    )
    gross = np.concatenate(gross)
    metrics = {}
    for tag, ids in masks.items():
        got = ev["masks"][tag]
        logs = {}
        es = {}
        cnt = {}
        for side, z in [("uniform", base), ("group_budget", lots)]:
            row = got["packages"][side]
            m = sum(z[i] * M[i] for i in ids)
            l = sum(z[i] * L[i] for i in ids)
            paid = l * (1 + fee)
            post = nav - paid + m
            assert m == budgets[tag] and (
                sum(z[i] > 0 for i in ids),
                sum(z[i] for i in ids),
                m,
                l,
                l * fee,
                paid,
                nav - paid,
                post,
                sum(q * price for q, price in zip(z, pay)),
            ) == tuple(
                F(row[k])
                for k in (
                    "filled_names",
                    "shares",
                    "marked_usd",
                    "limit_notional_usd",
                    "fee_usd",
                    "paid_usd",
                    "settled_cash_after_cancellation_usd",
                    "postfill_nav_usd",
                    "all_orders_initial_reserve_usd",
                )
            )
            w = np.array([float(z[i] * M[i] / nav) for i in ids])
            wealth = float((nav - paid) / nav) + gross[:, ids] @ w
            logs[side] = np.log(wealth)
            loss = 1 - wealth / float(post / nav)
            es[side] = tail(loss)
            assert min(np.abs(loss - 0.1)) > 1e-12
            cnt[side] = int(np.count_nonzero(loss > 0.1))
            near([es[side], logs[side].mean()], [row["fixed_post_es99"], row["mean_net_log"]])
            assert row["strict_above_10pct"] == cnt[side] and row["borderline"] == 0
        mu, ci = paired(logs["group_budget"] - logs["uniform"])
        red = es["uniform"] - es["group_budget"]
        near([mu, *ci, red], [got["paired_mean_net_log_delta"], *got["mc95"], got["es99_reduction"]])
        conds = {
            "lower_mc95_nonnegative": ci[0] >= 0,
            "es99_nonincreasing": red >= 0,
            "strict_exceedance_probability_at_most_1pct": 100 * cnt["group_budget"] <= len(gross),
        }
        assert conds == got["conditions"] and all(conds.values()) == got["passes"]
        metrics[tag] = {
            "mean_growth_change": mu,
            "mc95": ci,
            "fixed_es99_reduction": red,
            "fixed_es99": es,
            "strict_above_10pct": cnt,
            "passes": all(conds.values()),
        }
    assert all(x["passes"] for x in metrics.values()) == ev["passes_all_masks"]
receipt = {
    "protocol_sha256": H(stage / "protocol.json"),
    "result_sha256": H(stage / "result.json"),
    "selection": selection,
    "earlier_distinct_draws": len(prior),
    "fresh_distinct_draws": len(fresh),
    "fresh_draws_sha256": sig.hexdigest(),
    "metrics": metrics,
}
payload = json.dumps(receipt, indent=2, ensure_ascii=False) + "\n"
if args.check:
    assert payload == Path(__file__).with_name("independent_result.json").read_text()
    print(sha256(payload.encode()).hexdigest())
else:
    print(payload, end="")
