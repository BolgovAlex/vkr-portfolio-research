"""Восстановить native для C1 по двум срезам P19 и замороженной книге A3."""

import argparse
import json
import os
from contextlib import redirect_stdout
from decimal import ROUND_FLOOR, localcontext
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import (
    audit_a3,
    reproduce,
    run,
)
from research.algorithm_growth.conditional_execution.holding_allocation_comparison.allocation import (
    _whole_lots,
)
from threadpoolctl import threadpool_limits

A2_HEAD = "5b81cbbc4220a63685f2fdf659204b7782dbafa3"
A3_ID = "7fbcc770201440928cfe00177004f913"
MANIFEST_SHA256 = "98264fb57a71657d000af4a720d9b8dd8751ad44d496afe312f72cbb6bb5407f"
PROTOCOL_SHA256 = "943b67a85fb0bd6b9dc0b6d33a59ba9362f1eafb25ca05c4cfb6a1bb4aef5d74"
CALENDAR_SHA256 = "fedae96ed7ad0e65e964cc0e29630865a55d000732085b11d0a7f694a056a1cd"
AUDIT_SHA256 = "00fb84dbcf252409fcb9defc510098e712920048c82f262191bd785817124e89"
A3_SHA256 = {
    "attempt.json": "b6354878aeaf59ca31bec825d2a25f5bd9362aebd1de59c191530c6edc7a3564",
    "result.json": "f249f3a00d8612706447cd10ca287dbe1388372ab27b2ce2277a1539766edc90",
    "first-decision.json": "8fe94183c53b4d78fb03373c6b9655e6b6f3226ac426d586e15020bcfd0cbf44",
    "common-book.json": "070e5a15fee7ddbb4f5c8511d0c91a6ee2e799e6bf079c89b5b4e4bcfcd9a631",
    "second-decision.json": "158cb9b142292835204b2d9105b8e8c3909f178d2b91a59875b648a4c0367b07",
}


def require(condition, key):
    if not condition:
        raise ValueError(f"Расхождение C1: {key}")


def json_bytes(value):
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode()


def verify_environment():
    require(Path(run.__file__).resolve().parent == reproduce.HERE, "run.py import")
    require(
        Path(audit_a3.__file__).resolve()
        == Path(__file__).resolve().parents[1] / "audit_a3.py",
        "audit_a3.py import",
    )
    for path, digest in (
        (reproduce.HERE / "manifest.json", MANIFEST_SHA256),
        (reproduce.HERE / "PROTOCOL.md", PROTOCOL_SHA256),
        (run.p19.ROOT / "research/s04_next/month_end_application.csv", CALENDAR_SHA256),
        (Path(audit_a3.__file__), AUDIT_SHA256),
    ):
        require(reproduce.checksum(path) == digest, path.name)
    identity = run.handoff.code_identity()
    require(identity["commit"] == A2_HEAD, "A2 HEAD")
    pins = reproduce.check_inputs()
    return identity, pins


def verified_receipts(frozen, identity):
    data = {}
    for filename, digest in A3_SHA256.items():
        raw = (frozen / filename).read_bytes()
        require(sha256(raw).hexdigest() == digest, filename)
        data[filename] = raw
    docs = {filename: json.loads(raw) for filename, raw in data.items()}
    attempt = docs["attempt.json"]
    require(attempt["id"] == A3_ID, "attempt.id")
    require(
        attempt["phase"] == "freeze" and attempt["code"] == identity, "attempt.code"
    )
    state = docs["result.json"]
    require(
        state["status"] == "blocked_selection" and state["blocker"] == "node_limit",
        "result.blocker",
    )
    for field in ("first_decision", "common_book", "second_decision"):
        require(
            state[f"{field}_sha256"] == A3_SHA256[field.replace("_", "-") + ".json"],
            f"result.{field}_sha256",
        )
    return docs


def verify_signal(archive, day, ledger, held, saved, saved_draws):
    expected_days = {
        boundary for boundary in (run.FIRST, run.SECOND) if boundary <= day
    }
    require(
        max(archive.tape[3]) == day
        and set(archive.windows) == set(archive.tape[2]) == expected_days,
        f"{day} cutoff",
    )
    prices, context, draws = audit_a3.signal_inputs(archive, day, held)
    require(
        prices == {key: D(value) for key, value in saved["prices"].items()},
        f"{day} prices",
    )
    require(
        held == {key: D(value) for key, value in saved["held"].items()}, f"{day} held"
    )
    band = D(archive.settings["limit_band"])
    seed = archive.risk_seeds[day]
    require(
        (str(day), seed, *ledger, band)
        == (
            saved["day"],
            saved["seed"],
            D(saved["nav"]),
            D(saved["cash"]),
            D(saved["band"]),
        ),
        f"{day} signal",
    )
    names, history, law = context[:3]
    window_names, window_prices = archive.windows[day]
    require(
        tuple(names) == tuple(window_names)
        and len(set(names)) == len(names)
        and set(prices) == set(names) | set(held)
        and np.array_equal(history, window_prices),
        f"{day} roster and window",
    )
    require(draws == saved_draws, f"{day} scenarios")
    return (
        prices,
        context,
        {
            "price_keys": len(prices),
            "roster_sha256": sha256(json_bytes(list(names))).hexdigest(),
            "window_shape": list(history.shape),
            "window_sha256": run.p19.trial.array_hash(history),
            "law_shape": list(law.shape),
            "scenarios": draws,
        },
    )


def restore_native(archive, context, held, prices, ledger, decision):
    day = run.SECOND
    seed = archive.risk_seeds[day]
    config, profile, gate = archive.config, archive.profile, run.GATE
    band = D(archive.settings["limit_band"])
    with (
        archive.rights.adapt(),
        patch.object(
            gate,
            "independent_assess",
            run.p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        choose = run.p19.ANNUAL.bounded_orders(
            profile, config, {seed: day}, run.CAP, archive.grid
        )
        _, original, audit = choose(
            context,
            profile,
            config,
            "equal",
            held,
            prices,
            *ledger,
            run.FEE,
            band,
            archive.grid,
            seed,
        )
    require(audit["status"] == run.PASSED, "native.status")
    buys = sorted(row for row in original if row[1] > 0)
    names, quantities, limits = zip(*buys, strict=True)
    require(names == tuple(sorted(set(names))) and all(names), "native IDs")
    require(
        all(
            quantity.is_finite() and quantity == int(quantity)
            for quantity in quantities
        ),
        "native lots",
    )
    marks = [prices[key] for key in names]

    native_nominal = sum(
        mark * quantity for mark, quantity in zip(marks, quantities, strict=True)
    )
    target = (native_nominal * D(".75")).quantize(D(".01"), rounding=ROUND_FLOOR)
    base, _ = _whole_lots(
        [Fraction(quantity) * Fraction(3, 4) for quantity in quantities],
        list(map(Fraction, marks)),
        Fraction(target),
        names,
    )
    control = [row for row in original if row[1] < 0]
    control += [
        (key, D(q), limit)
        for key, q, limit in zip(names, base, limits, strict=True)
        if q
    ]
    reference = decision["reference"]
    require(reference["audit"]["policy_status"] == "baseline", "S policy")
    require(
        control == [(key, D(q), D(limit)) for key, q, limit in reference["orders"]],
        "S orders",
    )
    require(len(control) == 22 and all(q > 0 for _, q, _ in control), "S support")

    cents = [int(mark * 100) for mark in marks]
    require(
        all(D(c) / 100 == mark and c > 0 for c, mark in zip(cents, marks, strict=True)),
        "marks precision",
    )
    original_lots = list(map(int, quantities))
    notionals = [p * q for p, q in zip(cents, original_lots, strict=True)]
    small = set(
        sorted(range(len(names)), key=lambda i: (notionals[i], names[i]))[
            : len(names) // 2
        ]
    )
    groups = [int(i not in small) for i in range(len(names))]
    standard_notionals = [p * q for p, q in zip(cents, base, strict=True)]
    maximum = max(standard_notionals)
    caps = [min(q, maximum // p) for p, q in zip(cents, original_lots, strict=True)]
    require(all(0 <= q <= cap for q, cap in zip(base, caps, strict=True)), "S caps")
    budgets = [
        sum(
            nominal
            for nominal, group in zip(standard_notionals, groups, strict=True)
            if group == i
        )
        for i in (0, 1)
    ]
    total = sum(budgets)
    slack = total // 50
    shifts = sum(min(cap, total // p) + 1 for cap, p in zip(caps, cents, strict=True))
    require((budgets, total, slack) == ([29062, 46073], 75135, 1502), "C1 budgets")
    selection = decision["selection"]
    for field, value in (
        ("group_budget_cents", budgets),
        ("target_cents", total),
        ("allowance_cents", slack),
        ("support_shifts", shifts),
    ):
        require(selection[field] == value, f"selection.{field}")

    law_rows = len(context[2])
    pairs = law_rows * len(names)
    require(
        pairs == selection["limit_boundary"]["start_instrument_pairs"] == 6264,
        "P34 start-instrument pairs",
    )
    return list(zip(names, original_lots, strict=True)), {
        "native_names": len(names),
        "native_names_with_zero_S": base.count(0),
        "S_orders": len(control),
        "P34_law_rows": law_rows,
        "P34_start_instrument_pairs": pairs,
        "group_sizes": [groups.count(0), groups.count(1)],
        "group_budget_cents": budgets,
        "target_cents": total,
        "allowance_cents": slack,
        "support_shifts": shifts,
        "groups_caps_sha256": sha256(
            json_bytes(list(zip(names, cents, groups, caps, base, strict=True)))
        ).hexdigest(),
    }


def extract(docs):
    state = docs["result.json"]
    first = docs["first-decision.json"]
    book = docs["common-book.json"]
    second = docs["second-decision.json"]
    signals = {}
    boundaries = (run.FIRST, run.SECOND)
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        run.archive_feed(boundaries=boundaries) as read,
    ):
        money.prec = 40
        day = run.FIRST
        source_first = read(day)
        _, _, signals[str(day)] = verify_signal(
            source_first,
            day,
            (run.INITIAL, run.INITIAL),
            {},
            first["signal"],
            state["scenarios"][str(day)],
        )
        day = run.SECOND
        source = read(day)
        require(max(source.tape[3]) == day, "30.07 clock cutoff")
        require(len(book["daily"]) == 22, "common-book sessions")
        require(
            [row["date"] for row in book["daily"]] == sorted(map(str, source.tape[3])),
            "common-book dates",
        )
        with redirect_stdout(StringIO()):
            ledger, held, stop = audit_a3.replay_prefix(source, book, first)
        require(stop is None and ledger["date"] == str(day), "common-book cutoff")
        require(
            run.prefix_fingerprint(book) == second["common_prefix_sha256"],
            "common-book fingerprint",
        )
        account = (ledger["nav_usd"], ledger["settled_cash_usd"])
        prices, context, signals[str(day)] = verify_signal(
            source, day, account, held, second["signal"], second["scenarios"]
        )
        native, geometry = restore_native(
            source, context, held, prices, account, second
        )
    return native, geometry, signals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve(strict=True)
    frozen = args.frozen.resolve(strict=True)
    require(
        frozen not in (out, *out.parents) and out not in frozen.parents,
        "output overlaps source A3",
    )
    require(
        out.is_dir()
        and not any((parent / ".git").exists() for parent in (out, *out.parents)),
        "output outside Git",
    )
    paths = (out / "native.json", out / "native-extraction.json")
    require(not any(path.exists() for path in paths), "new output files")
    os.umask(0o077)
    identity, pins = verify_environment()
    docs = verified_receipts(frozen, identity)
    native, geometry, signals = extract(docs)
    native_body = json_bytes(native)
    metadata = {
        "attempt": A3_ID,
        "input_sha256": A3_SHA256,
        "a2_head": A2_HEAD,
        "a2_manifest_sha256": MANIFEST_SHA256,
        "p37_protocol_sha256": PROTOCOL_SHA256,
        "calendar_sha256": CALENDAR_SHA256,
        "audit_a3_sha256": AUDIT_SHA256,
        "round10_sha256": pins["round10_sha256"],
        "a2_revisions": pins["revisions"],
        "runtime": pins["runtime"],
        "runtime_pinned_inputs_checked": len(pins["inputs_sha256"]),
        "runtime_pinned_imports_checked": len(pins["verify_imports"]),
        "signal_slices": signals,
        "native_sha256": sha256(native_body).hexdigest(),
        **geometry,
    }
    metadata_body = json_bytes(metadata)
    for path, raw in zip(paths, (native_body, metadata_body), strict=True):
        with path.open("xb") as stream:
            stream.write(raw)
    print(
        json_bytes(
            {
                "native_sha256": metadata["native_sha256"],
                "metadata_sha256": sha256(metadata_body).hexdigest(),
                **geometry,
            }
        ).decode(),
        end="",
    )


if __name__ == "__main__":
    main()
