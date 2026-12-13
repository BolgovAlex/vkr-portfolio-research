import json
import sys
from argparse import ArgumentParser
from collections import Counter
from dataclasses import replace
from decimal import localcontext
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import numpy as np
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import (
    run,
)
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2 import (
    handoff,
)
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2.run import (
    second_selector,
)
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.test_joint import (
    artificial_archive,
)
from threadpoolctl import threadpool_limits


def genuine_risk_archive(sigma=0.004, mu=0.0007):
    artificial = artificial_archive()
    model = run.p19.ANNUAL
    _, config, rule, seeds = model.STRESS.annual.execution_settings(
        model.paired.load_json(model.STRESS.PROTOCOL)
    )
    rng = np.random.default_rng(42)
    windows = {}
    for day, (names, _) in artificial.windows.items():
        history = np.exp(
            np.cumsum(rng.normal(mu, sigma, size=(253, len(names))), axis=0)
        )
        history *= 100 / history[-1]
        windows[day] = (names, history)
    return replace(
        artificial,
        config=config,
        rule=rule,
        grid=tuple(seeds["grid"]),
        windows=windows,
        profile=config["profiles"]["conservative"],
    )


def reference(root):
    root.mkdir(mode=0o700)
    archive = genuine_risk_archive()
    requests = []

    def source(day):
        assert day in (run.FIRST, run.SECOND)
        requests.append(str(day))
        return archive.through(day)

    ident = handoff.checked_identity()
    handoff.start_attempt(root, ident, "freeze")
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        (root / handoff.JOURNAL).open("xb") as journal,
        second_selector(journal),
        patch.object(run, "handoff", handoff),
        patch.multiple(
            run.p19.cash_prefix,
            FIRST=run.FIRST,
            SECOND=run.SECOND,
            END=run.TERMINAL,
            EXECUTIONS=run.EXECUTIONS,
        ),
        patch.multiple(
            run.GATE,
            ORIGIN=run.FIRST,
            independent_assess=run.p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        money.prec = 40
        result = run.run_stages(source, root, ident)
    handoff.write_receipt(root, "result", {**result, "requested_tape": requests})
    print(
        "REQUESTS", requests, "STATUS", result["status"], "BLOCK", result.get("blocker")
    )
    print(
        "FIRST",
        result.get("first", {}).get("package", {}).get("audit", {}).get("status"),
    )
    select = result.get("second", {}).get("selection", {})
    print(
        "J2",
        select.get("counter_version"),
        select.get("work"),
        select.get("enumerated_vectors"),
    )


def candidate(root, expected):
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.h2 import (
        run as h2,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2 import (
        review as j2_review,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2 import (
        run as j2,
    )

    root.mkdir(mode=0o700)
    calls = {}

    def trace(phase):
        counts = calls[phase] = Counter()

        def watch(frame, event, result):
            if event != "call":
                return
            name = frame.f_code.co_name
            module = frame.f_globals.get("__name__", "")
            if module == run.__name__ and name in (
                "archive_feed",
                "read",
                "prepare_archive",
            ):
                if phase != "freeze" or name == "prepare_archive":
                    raise AssertionError((phase, name))
                if name == "archive_feed":
                    assert frame.f_locals["prepare"] is genuine_risk_archive
                    assert frame.f_locals["boundaries"] == (run.FIRST, run.SECOND)
                if name == "read":
                    assert frame.f_locals["boundary"] in (run.FIRST, run.SECOND)
            if name in ("fixed_risk", "fixed_design", "fixed_draws"):
                raise AssertionError((phase, module, name))
            if name in (
                "retry_certified_design",
                "verify_draws",
                "active_independent_assess",
            ):
                counts[name] += 1
            if module.endswith(".exact_replay.run") and name == "decide":
                counts[
                    "P23:first" if frame.f_locals["use_group"] else "P23:second"
                ] += 1
            if module.endswith(".j2.selection") and name in ("select", "evaluate"):
                counts[f"J2:{name}"] += 1

        sys.setprofile(watch)

    try:
        trace("freeze")
        frozen = root / "frozen"
        result = j2.execute_archive_fixture(frozen, prepare=genuine_risk_archive)
        assert result["status"] == handoff.AWAITING_REVIEW
        assert (
            result["requested_tape"]
            == result["received_tape"]
            == [
                str(run.FIRST),
                str(run.SECOND),
            ]
        )
        assert result["source"] == handoff.ARCHIVE_TEST
        assert calls["freeze"]["retry_certified_design"] == 2
        assert calls["freeze"]["verify_draws"] == 2
        assert calls["freeze"]["P23:first"] == calls["freeze"]["P23:second"] == 1
        assert calls["freeze"]["J2:select"] == 1

        trace("review")
        proof = j2_review.reproduce(frozen, source=handoff.ARCHIVE_TEST)
        proof_path, _ = handoff.write_receipt(root, "independent-review", proof)
        assert (
            calls["review"]["verify_draws"]
            == calls["review"]["retry_certified_design"]
            == 1
        )
        assert calls["review"]["P23:first"] == 0 and calls["review"]["J2:select"] == 1

        trace("H2")
        h_dir = root / "h2"
        h_dir.mkdir(mode=0o700)
        h_identity = h2.code_identity()
        h_result = h2.calculate(
            frozen,
            proof_path,
            proof["binding"]["attempt_id"],
            h_identity,
            h_dir,
            source=handoff.ARCHIVE_TEST,
        )
        handoff.write_receipt(h_dir, "result", h_result)
        assert (
            h_result["status"] == "complete"
            and h_result["parity"]["status"] == "matched"
        )
        assert calls["H2"]["verify_draws"] == calls["H2"]["retry_certified_design"] == 1
        assert calls["H2"]["P23:first"] == 0 and calls["H2"]["J2:evaluate"] == 1
    finally:
        sys.setprofile(None)
    assert all(calls[phase]["active_independent_assess"] > 0 for phase in calls)
    names = (*handoff.FILES, handoff.JOURNAL)
    assert all(
        (expected / name).read_bytes() == (frozen / name).read_bytes() for name in names
    )
    second = handoff.read_json(frozen / "second-decision.json")["selection"]
    first_audit = handoff.read_json(frozen / "first-decision.json")["package"]["audit"]
    final_admission = handoff.read_json(frozen / "second-admission.json")["admitted"]
    assert first_audit["status"] == "passed_design_and_independent_checks"
    assert {row["audit"]["status"] for row in final_admission.values()} == {
        "passed_design_and_independent_checks"
    }
    print(
        json.dumps(
            {
                "commit": proof["binding"]["code"]["commit"],
                "source": result["source"],
                "requested": result["requested_tape"],
                "received": result["received_tape"],
                "first": first_audit["status"],
                "independent_volatility_first": first_audit[
                    "independent_candidate_before_fallback"
                ]["all_fills"]["annualized_volatility"],
                "independent_volatility_second": [
                    row["audit"]["independent_candidate_before_fallback"]["all_fills"][
                        "annualized_volatility"
                    ]
                    for row in final_admission.values()
                ],
                "counter": second["counter_version"],
                "work": second["work"],
                "vectors": second["enumerated_vectors"],
                "canonical": sha256(
                    (frozen / handoff.JOURNAL).read_bytes()
                ).hexdigest(),
                "unchanged_economic_artifacts": len(names),
                "calls": calls,
                "H2": {
                    "status": h_result["status"],
                    "parity": h_result["parity"]["status"],
                    "admission": h_result["H_admission"]["source"],
                },
            },
            sort_keys=True,
        )
    )


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--compare-to", type=Path)
    args = parser.parse_args()
    if args.compare_to is not None:
        candidate(args.out, args.compare_to)
    else:
        reference(args.out)


if __name__ == "__main__":
    main()
