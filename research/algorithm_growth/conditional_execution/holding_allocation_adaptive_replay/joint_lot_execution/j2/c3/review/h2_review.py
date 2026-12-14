"""Проверка H2 по зафиксированной книге, модели P34 и полному перечню C3."""

import argparse
import importlib
import importlib.util
import json
import sys
from decimal import Decimal, localcontext
from fractions import Fraction
from math import fsum, isclose
from pathlib import Path

from reserve_masks_review import (
    RUN,
    STAGE,
    digest,
    explicit_masks,
    inspect_hashes,
    limits_from_signal,
    require,
    rows,
)
from winner_gate_review import Ranked

D = Decimal


def load(path):
    return json.loads(path.read_bytes())


def moments(directory, decision, book, names, prices, limits):
    import numpy as np
    from threadpoolctl import threadpool_limits

    review = importlib.import_module(STAGE + ".review")
    p34 = importlib.import_module(
        STAGE.rsplit(".", 1)[0] + ".limit_conditioned_execution.run"
    )
    with threadpool_limits(1), localcontext() as decimal:
        decimal.prec = 40
        archive, signal = review.load_signal(directory, decision, book)
        context = archive.design_at(signal.day)
        columns = [context[0].index(name) for name in names]
        history, law = (context[i][:, columns] for i in [1, 2])
        first, _, eligible, boundary = p34.first_block_masks(
            history,
            law,
            [Fraction(x, 100) for x in prices],
            [Fraction(x, 100) for x in limits],
        )
        net = (1 + law) * p34.prefix_factors(history, law, 1).mean(
            axis=0
        ) - first * 1.0003
        scale = np.array(prices, dtype=float) / 100
        p = eligible.mean(axis=0)
        a = first.mean(axis=0) * scale
        b = (eligible * first).mean(axis=0) * scale
        f = net.mean(axis=0) * scale
        j = (eligible * net).mean(axis=0) * scale
        h = tuple(
            float(amount) * float(coef) / float(full)
            for amount, full, coef in zip(b, a, f)
        )
        return (
            {"p": p, "a": a, "b": b, "F": f, "H": h, "J": j},
            boundary,
            archive,
            signal,
            context,
        )


def check_risk(h2, order, archive, signal, context, args):
    from threadpoolctl import threadpool_limits

    core = importlib.import_module(STAGE + ".run")
    admission = h2["H_admission"]
    require(
        core.handoff.digest(order) == admission["order_sha256"],
        "H admission order hash",
    )
    if admission["source"] == "J2":
        original = load(args.frozen / "second-admission.json")
        saved = original["admitted"][admission["order_sha256"]]
        require(
            admission["status"] == "admitted"
            and core.handoff.digest(saved["orders"]) == admission["order_sha256"],
            "H reused risk",
        )
        return {
            "source": "J2",
            "states": len(saved["audit"]["submitted_design_states"]),
            "passed": True,
        }

    require(
        admission["source"] == "M05" and admission["status"] == "admitted",
        "H separate risk status",
    )
    require(digest(args.ledger_code) == args.ledger_sha256, "ledger review helper SHA")
    spec = importlib.util.spec_from_file_location("ledger_helper", args.ledger_code)
    ledger = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = ledger
    spec.loader.exec_module(ledger)
    gate = core.GATE
    p19 = core.p19.cash_prefix.DEVELOPMENT
    names, history, law, covariance, _, design, designs_sha = context
    audit = admission["audit"]
    require(
        audit["status"] == core.PASSED and audit["two_order_generators_match"],
        "H M05 flags",
    )
    require(audit["selection_draws_sha256"] == designs_sha, "H risk design SHA")
    with threadpool_limits(1), localcontext() as decimal:
        decimal.prec = 40
        state = ledger.project_states(
            signal.held, signal.prices, signal.nav, signal.cash, order
        )
        design_risk = gate.assess(design, names, covariance, state, archive.profile)
        independent = p19.active_independent_assess(
            names,
            history,
            law,
            covariance,
            state,
            archive.profile,
            archive.config,
            signal.seed,
        )
        ledger.compare_risk_grid(
            design_risk, audit["submitted_design_states"], "H design"
        )
        ledger.compare_risk_grid(
            independent, audit["independent_candidate_before_fallback"], "H independent"
        )
        ledger.check_limits(design_risk, archive.profile, archive.config, False)
        ledger.check_limits(independent, archive.profile, archive.config, True)
        holdings = dict(signal.held)
        for key, quantity, _ in order:
            holdings[key] = holdings.get(key, D(0)) + quantity
        eps = D(archive.policy_settings["encoding_tolerance"])
        weights = {
            key: (q + eps) * signal.prices[key] / signal.nav
            for key, q in holdings.items()
            if q
        }
        require(
            sum(weights.values()) <= D(archive.policy_settings["target_equity_cap"]),
            "H equity cap",
        )
        args_order = (
            weights,
            signal.prices,
            signal.held,
            signal.nav,
            signal.cash,
            D(".0003"),
            signal.band,
        )
        require(
            tuple(gate.replay.nominal_orders(*args_order)) == order, "H first generator"
        )
        require(
            gate.replay.independent_orders(*args_order) == order, "H second generator"
        )
    return {"source": "M05", "states": len(state), "passed": True}


def audit(args, hashes):
    inspect_hashes(args.frozen, hashes, args.native)
    require(digest(args.h2) == args.h2_sha256, "external H2 result SHA")
    require(digest(args.proof) == args.proof_sha256, "external review SHA")
    h2 = load(args.h2)
    proof = load(args.proof)
    require(
        h2["kind"] == "p37-h2-archive-study-v1" and h2["source"] == proof["binding"],
        "H2 archive binding",
    )
    require(
        h2["review_sha256"] == args.proof_sha256
        and h2["parity"]["status"] == "matched",
        "H2 F/J parity",
    )
    require(h2["canonical_sha256"] == hashes["candidates.jsonl"], "H2 canonical list")
    require(h2["masks"]["rows"] == 788352, "H2 masks row count")
    require(
        digest(args.h2.parent / "h2-masks.jsonl.gz") == h2["masks"]["gzip_sha256"],
        "H2 masks gzip SHA",
    )
    decision = load(args.frozen / "second-decision.json")
    book = load(args.frozen / "common-book.json")
    names = tuple(sorted(dict(load(args.native))))
    prices, limits, reference, _, _ = limits_from_signal(decision, names)
    data, boundary, archive, signal, context = moments(
        args.frozen, decision, book, names, prices, limits
    )
    require(
        list(names) == h2["ids"]
        and json.loads(json.dumps(boundary)) == h2["limit_boundary"],
        "H2 forecast universe",
    )
    for i, key in enumerate(names):
        saved = h2["forecast_by_id"][key]
        for tag, values in data.items():
            require(
                isclose(float(values[i]), saved[tag], rel_tol=1e-13, abs_tol=1e-12),
                f"H2 per-name {tag}",
            )

    gated = Ranked()
    direct = Ranked()
    eligible = 0
    for _, total, reserve, q, _, control, stage in rows(
        args.frozen / "candidates.jsonl", names
    ):
        if stage != "variance_pass":
            continue
        terms = [(a - b) * v for a, b, v in zip(q, control, data["H"])]
        biggest = max(terms)
        whole = fsum(terms)
        if biggest > 0:
            cancel = terms.index(biggest)
            explicit = fsum(terms[:cancel] + terms[cancel + 1 :])
        else:
            explicit = whole
        key = (-total, reserve, q, tuple(control))
        gated.add(whole - max(0, biggest), key)
        direct.add(explicit, key)
        eligible += 1
    require(
        eligible == decision["selection"]["variance_eligible"], "H2 variance pass count"
    )
    require(
        gated.positive == direct.positive
        and {key for _, key in gated.band} == {key for _, key in direct.band},
        "H2 band",
    )
    h = h2["winners"]["H"]
    expected = tuple(h["lots"])
    require(gated.lots(reference) == expected, "H2 selector winner")
    if gated.band:
        best = min(rank for _, rank in gated.band)
        require(best[3] == tuple(h["matched_lots"]), "H2 nearest matched control")
    require(
        ("selected" if gated.band else "fallback_to_S") == h["status"],
        "H2 selection flag",
    )
    packet = tuple((name, D(lots), D(limit)) for name, lots, limit in h2["H_order"])
    require(
        [(name, qty) for name, qty, _ in packet if qty > 0]
        == [(name, D(q)) for name, q in zip(names, expected) if q],
        "H2 buy order",
    )
    sales = [
        (name, D(q), D(limit)) for name, q, limit in decision["orders"]["S"] if D(q) < 0
    ]
    require([row for row in packet if row[1] < 0] == sales, "H2 same sales")
    witnesses = {}
    lots_by_role = {}
    for role, view in h2["winners"].items():
        lots, control = tuple(view["lots"]), tuple(view["matched_lots"])
        lots_by_role[role] = lots
        if role in "FJ":
            packed = decision["selection"]["packages"][role]
            require(
                lots == tuple(packed["buy_lots"][name] for name in names)
                and control == tuple(packed["matched_lots"][name] for name in names),
                f"H2 parity {role}",
            )
        minimum, mask, outcomes = explicit_masks(lots, control, data[role])
        require(
            isclose(
                minimum,
                view["scores"][role]["minimum_score"],
                rel_tol=1e-13,
                abs_tol=1e-12,
            )
            and (0 if mask is None else mask + 1)
            == view["scores"][role]["worst_mask_index"],
            f"H2 explicit mask {role}",
        )
        require(
            all(
                isclose(a, b, rel_tol=1e-13, abs_tol=1e-12)
                for a, b in zip(
                    outcomes, view["scores"][role]["score_by_mask"], strict=True
                )
            ),
            f"H2 mask arithmetic {role}",
        )
        filled_dollars = fsum(q * float(value) for q, value in zip(lots, data["b"]))
        require(
            isclose(
                filled_dollars,
                view["purchases_by_mask"]["limited"][0],
                rel_tol=1e-13,
                abs_tol=1e-12,
            ),
            f"H2 expected buys {role}",
        )
        witnesses[role] = {
            "worst_mask_minimum_usd": minimum,
            "expected_buy_usd": filled_dollars,
            "expected_filled_lots": fsum(
                q * float(value) for q, value in zip(lots, data["p"])
            ),
            "buy_lots": sum(lots),
            "purchase_mask_cancels_name": mask is not None,
        }
    for key, delta in h2["pairs"].items():
        left, right = (lots_by_role[r] for r in key.split("-"))
        require(
            delta["l1_lots"] == sum(abs(a - b) for a, b in zip(left, right))
            and delta["changed_names"] == sum(a != b for a, b in zip(left, right)),
            f"H2 pair distance {key}",
        )
    risk = check_risk(h2, packet, archive, signal, context, args)
    require(
        digest(args.h2) == args.h2_sha256 and digest(args.proof) == args.proof_sha256,
        "unchanged H2 inputs",
    )
    inspect_hashes(args.frozen, hashes, args.native)
    return {
        "variance_pass_candidates": eligible,
        "positive_h": gated.positive,
        "h_band": len(gated.band),
        "h_admission": risk,
        "forecast": witnesses,
        "f_j_parity": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen", "native", "pins", "h2", "proof", "ledger-code"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("pins-sha256", "h2-sha256", "proof-sha256", "ledger-sha256"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    require(digest(args.pins) == args.pins_sha256, "external pin manifest SHA")
    pins = load(args.pins)
    require(pins["launch_commit"] == RUN, "external pin revision")
    print(json.dumps(audit(args, pins["files_sha256"]), sort_keys=True))


if __name__ == "__main__":
    main()
