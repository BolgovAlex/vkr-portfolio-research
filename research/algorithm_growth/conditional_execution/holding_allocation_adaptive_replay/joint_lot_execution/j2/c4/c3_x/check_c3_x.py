"""R8 C3-X, проверка принятых байтов до продолжения периода"""

import argparse
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import file_digest, sha256
import importlib
from importlib.util import find_spec
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
from shutil import copyfileobj
from subprocess import check_output
import sys
from tempfile import TemporaryFile
from types import SimpleNamespace


PACKAGE = ("research.algorithm_growth.conditional_execution."
           "holding_allocation_adaptive_replay.joint_lot_execution")
CORE = Path(*PACKAGE.split("."))
LAUNCH = "3dccc0e80b4bf016c3c5bc487a6864156e1df8bc"
REPORT = "7a6e1c5ded2d37e1f98d1b4fd7dcd1352c9cca23"
HQ = "f0346c89994788c95c5e4dded7fb1a3b3fc23a29"
B7 = "6352fd95899014dfae758fdd4697377a27275aaf"
H2_RESULT = "622a3ecdf8d1a218a3b41624b5952fd94f5e6568ba1d59a6ec4774a62fd35447"
RELEASE_CHECKER = "f10073deb87f0de5f1f57927752190a16e1adbab6c03807f19825570922410f1"
ROLES = ("F", "H", "J")
INPUTS = ("candidates.jsonl", "second-decision.json", "second-inputs.json",
          "second-window.npy", "common-book.json")
CHECKED_B7 = ("audit.py", "generate.py", "pinned.py", "radius.py", "inputs.json")


def require(condition, label):
    if not condition:
        raise ValueError(label)


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def git(repo, *args):
    return check_output(("git", "-C", str(repo), *args))


def check_c21(c21):
    require(git(c21, "rev-parse", "HEAD").decode().strip() == LAUNCH, "C21")


def c21_module(c21, name):
    module_name = f"{PACKAGE}.{name}"
    relative = CORE / Path(*name.split(".")).with_suffix(".py")
    path = (c21 / relative).resolve()
    located = find_spec(module_name)
    require(located and located.origin and Path(located.origin).resolve() == path,
            f"C21 import path: {name}")
    expected = git(c21, "show", f"{LAUNCH}:{relative.as_posix()}")
    require(path.read_bytes() == expected, f"C21 source: {name}")
    actual = importlib.import_module(module_name)
    require(Path(actual.__file__).resolve() == path and path.read_bytes() == expected,
            f"C21 loaded source: {name}")
    return actual


def verified_b7(c21, work, *, extract):
    target = work / "b7"
    if extract:
        target.mkdir()
    for name in CHECKED_B7:
        raw = git(c21, "show", f"{B7}:P37_B7/{name}")
        file = target / name
        if extract:
            with file.open("xb") as stream:
                stream.write(raw)
        require(file.read_bytes() == raw, f"B7 {name}")
    sys.path.insert(0, str(target))
    import audit
    import generate
    import pinned

    refs = (target / "inputs.json").read_bytes()
    require(sha256(refs).hexdigest() == pinned.MANIFEST, "12 B7 inputs manifest")
    items = json.loads(refs)
    require(len({i["local"] for i in items}) == len(items) == 12, "12 B7 inputs")
    for item in items:
        locator = item["revision"] + ":" + item["path"]
        require(git(c21, "rev-parse", locator).decode().strip() == item["blob"],
                "B7 input object")
        require(sha256(git(c21, "show", locator)).hexdigest() == item["sha256"],
                "B7 input bytes")
    return audit, generate


def copy_checked(source, target, expected):
    with source.open("rb") as body, target.open("xb") as snapshot:
        copyfileobj(body, snapshot)
    require(checksum(target) == expected, f"snapshot {source.name}")


def verify_release(args):
    evidence = args.report / CORE / "j2/c3/evidence"
    check_c21(args.c21)
    require(git(args.report, "rev-parse", "HEAD").decode().strip() == REPORT, "C3 report")
    checker = git(args.c21, "show", f"{HQ}:research/hq_reviews/r8/check_c3_release.py")
    require(sha256(checker).hexdigest() == RELEASE_CHECKER, "HQ checker")
    script = args.work / "check_c3_release.py"
    with script.open("xb") as output:
        output.write(checker)
    verification = json.loads(check_output((
        sys.executable, "-B", str(script), "--evidence", str(evidence),
        "--core", str(args.c21 / CORE), "--attempt", str(args.c3),
        "--h2", str(args.c3 / "h2"),
    )))
    require(verification["h2_checked"] and verification["original_checked"]
            and verification["exact_choice"] == "UNKNOWN", "HQ release and H2")
    write(args.work / "release.json", verification)

    # Допускаются только уже закрепленные байты и только заморозка июля
    snapshot = args.work / "frozen"
    snapshot.mkdir()
    freeze = read(evidence / "freeze-sha256.json")
    for name in INPUTS:
        copy_checked(args.c3 / "frozen" / name, snapshot / name,
                     freeze["files_sha256"][name])
    copy_checked(args.c3 / "h2/result.json", args.work / "h2-result.json", H2_RESULT)
    h2 = read(args.work / "h2-result.json")
    proof = read(args.c3 / "independent.json")
    require(h2["status"] == "complete" and h2["source"] == proof["binding"]
            and h2["parity"]["status"] == "matched", "H2 binding")
    provenance = {
        "frozen": freeze["files_sha256"],
        "original_pin_sha256": checksum(args.c3 / "frozen-external-pin.json"),
        "independent_c3_sha256": checksum(args.c3 / "independent.json"),
        "h2_pins": read(evidence / "h2-sha256.json")["files_sha256"],
        "h2_pins_sha256": checksum(evidence / "h2-sha256.json"),
        "h2_review_sha256": checksum(evidence / "h2-review.json"),
    }
    return provenance, read(evidence / "h2-review.json")["positive_h"]


def runtime(reproduce):
    import numpy as np
    import scipy

    pins = reproduce.manifest()
    expected = pins["runtime"]
    actual = {
        "python": platform.python_version(), "system": platform.system(),
        "machine": platform.machine(), "numpy_blas": str(
            np.show_config(mode="dicts")["Build Dependencies"]["blas"]["name"]),
        "scipy_blas": str(scipy.show_config(mode="dicts")["Build Dependencies"]["blas"]["name"]),
        "packages": {name: version(name) for name in expected["packages"]},
    }
    require(all(v == expected[k] for k, v in actual.items()), "P23 environment")
    folders = reproduce.roots(pins, overlay_required=True)
    for name in pins["verify_imports"]:
        actual_path = Path(importlib.import_module(name).__file__).resolve()
        expected_path = reproduce.locate(pins["imports"][name]["path"], folders).resolve()
        require(actual_path == expected_path, "P23 imports")
    sources = {}
    for name, digest in pins["inputs_sha256"].items():
        if name.endswith(".py"):
            require(checksum(reproduce.locate(name, folders)) == digest, "P23 source bytes")
            sources[name] = digest
    return {**actual, "revisions": pins["revisions"], "source_files_sha256": sources}


def forecast_hex(model):
    return [[float(v).hex() for v in column]
            for column in (model.gross, model.net, model.refusal)]


def hex_moments(rows):
    return {name: {tag: None if value is None else float(value).hex()
                   for tag, value in columns.items()}
            for name, columns in rows.items()}


def assemble(args, generate, positive_h):
    import numpy as np
    from threadpoolctl import threadpool_limits

    planning, review, reproduce, h2_run, selection, j2 = (
        c21_module(args.c21, name)
        for name in ("planning", "review", "reproduce", "h2.run", "selection", "j2.selection")
    )
    saved = read(args.work / "h2-result.json")
    env = runtime(reproduce)
    require(h2_run.code_identity() == saved["code"], "H2 code identity")
    frozen = args.work / "frozen"
    decision = read(frozen / "second-decision.json")
    book = read(frozen / "common-book.json")
    require(book["daily"][-1]["date"] == "2021-07-30", "July cutoff")
    require(h2_run.run.prefix_fingerprint(book) == decision["common_prefix_sha256"],
            "common book")
    with h2_run.replay_dependencies("p19-mode1-base"), threadpool_limits(1), localcontext() as money:
        money.prec = 40
        archive, signal = review.load_signal(frozen, decision, book)
        names, history, law, *_ = archive.design_at(signal.day)
        require(not archive.tape and str(signal.day) == "2021-07-30", "offline signal")
        require(archive.scenarios[str(signal.day)] == decision["scenarios"], "draws")
        native, reference = archive.standard(signal, first=False)
        require(h2_run.digest(asdict(reference)) == h2_run.digest(decision["reference"]),
                "original reference")
        buys, sales = h2_run.buy_universe(signal, native, reference)
        ids = [buy.security_id for buy in buys]
        require(ids == saved["ids"] and len(ids) == 27, "native ID order")
        columns = [names.index(name) for name in ids]
        history, law = history[:, columns], law[:, columns]
        j, f, boundary = planning.forecasts(history, law, buys)
        stats, h2_boundary = h2_run.study.forecast(history, law, buys)
        restored = h2_run.study.moments_by_name(ids, stats)
        require(hex_moments(restored) == hex_moments(saved["forecast_by_id"]),
                "H2 frozen moments float.hex")
        h2_j, h2_f, extra = h2_run.study.forecast_models(stats)
        models = {"F": f, "H": extra["H"], "J": j}
        h2_models = {"F": h2_f, "H": extra["H"], "J": h2_j}
        covariance = np.atleast_2d(np.cov(law, rowvar=False, ddof=1))
    receipt = deepcopy(decision["selection"])
    require(h2_run.digest(boundary) == h2_run.digest(h2_boundary)
            == h2_run.digest(receipt["limit_boundary"])
            == h2_run.digest(saved["limit_boundary"]), "P34 limits")
    require(receipt["canonical_sha256"] == saved["canonical_sha256"], "H2 journal")
    require(Decimal(receipt["cash_usd"]) == signal.cash, "settled cash")
    winners = saved["winners"]
    packages = {role: winners[role]["lots"] for role in ROLES}
    for role in ("F", "J"):
        old = receipt["packages"][role]
        require(packages[role] == [old["buy_lots"][name] for name in ids]
                and winners[role]["matched_lots"] == [old["matched_lots"][name] for name in ids]
                and receipt["winners"][role] == (winners[role]["status"] == "selected")
                and old["total_cents"] == winners[role]["total_cents"]
                and Decimal(old["reserve_usd"]) == Decimal(winners[role]["reserve_usd"]),
                f"C3 and H2 winner {role}")
    receipt["winners"]["H"] = winners["H"]["status"] == "selected"
    receipt["positive_candidates"]["H"] = positive_h
    require(receipt["positive_candidates"] == {"F": 409, "H": 345, "J": 638}, "counts")
    require(h2_run.digest(h2_run.orders(packages["H"], buys, sales))
            == h2_run.digest(saved["H_order"]), "H order")
    # generate.contract принимает selection через api.base
    spec = generate.contract(SimpleNamespace(base=selection), buys, signal.cash,
                             covariance, models, packages, receipt)
    difference = {
        role: [sum(a != b for a, b in zip(left, right, strict=True))
               for left, right in zip(forecast_hex(models[role]), forecast_hex(h2_models[role]),
                                      strict=True)]
        for role in ROLES
    }
    require(set(spec["models"]) == set(spec["machine"]) == set(ROLES), "roles")
    bindings = {
        "runtime": env,
        "search_limits": asdict(j2.DEFAULT_LIMITS),
        "signal_date": str(signal.day),
        "limits_sha256": generate.digest({
            k: receipt[k] for k in ("allowance_cents", "target_cents", "group_budget_cents")}),
        "risk_inputs_sha256": generate.digest(spec["covariance"]),
        "forecast_hex_differences_by_column_Gross_Net_Refusal": difference,
    }
    return spec, bindings


def build(args):
    _, generate = verified_b7(args.c21, args.work, extract=True)
    provenance, positive_h = verify_release(args)
    spec, bindings = assemble(args, generate, positive_h)
    with (args.work / "contract.json").open("xb") as stream:
        stream.write(generate.encode(spec))
    digest = generate.digest(spec)
    write(args.work / "inputs.json", {
        **bindings, "local_verified_inputs": provenance,
        "contract_sha256": digest, "b7_revision": B7,
    })
    print(digest)


def exercise_rejections(audit, generate, spec, journal, expected, worst_mask):
    omitted = deepcopy(spec)
    del omitted["models"]["H"]
    with journal.open("rb") as stream:
        missing = audit.audit(omitted, stream, expected, worst_mask)
        header = stream.readline()
    with TemporaryFile() as short:
        short.write(header)
        short.seek(0)
        truncated = audit.audit(spec, short, expected, worst_mask)
    require(missing == {"status": "UNKNOWN", "reason": "untrusted contract"}, "role mutation")
    require(truncated == {"status": "UNKNOWN", "reason": "journal digest"}, "truncation")

    # Заменяется M одной реальной прошедшей строки другим M из того же канона
    with journal.open("rb") as body, TemporaryFile() as changed:
        replacement = first = offset = tail = None
        body.readline()
        while raw := body.readline():
            row = json.loads(raw)
            if row[-1] != "variance_pass":
                continue
            if first is None:
                first, offset, tail = row, body.tell() - len(raw), body.tell()
            elif row[4] != first[4] and row[4] != first[2]:
                replacement = row[4]
                break
        require(replacement is not None, "control mutation fixture")
        body.seek(0)
        remaining = offset
        while remaining:
            block = body.read(min(remaining, 1 << 20))
            require(block, "control mutation prefix")
            changed.write(block)
            remaining -= len(block)
        first[4] = replacement
        changed.write(generate.encode(first) + b"\n")
        body.seek(tail)
        copyfileobj(body, changed)
        try:
            for _ in audit.candidates(changed, spec):
                pass
        except ValueError as exc:
            require(str(exc) == "journal digest", "control mutation label")
            replaced = {"status": "UNKNOWN", "reason": str(exc)}
        else:
            raise ValueError("control substitution passed")
    return {"role_omitted": missing, "truncated": truncated, "own_M_substituted": replaced}


def public_result(result, spec, saved, decision, digest):
    require(set(result["roles"]) == set(ROLES), "role coverage")
    aggregate = {}
    for role in ROLES:
        detail = result["roles"][role]
        machine = detail["J2"]
        h2 = saved["winners"][role]["scores"][role]
        priority = machine["ties_in_priority_order"][0]
        machine_score = Fraction(machine["D_G_B_A_e"][0])
        if role == "H":
            require(machine_score == Fraction(h2["minimum_score"])
                    and priority == spec["names"][h2["worst_mask_index"] - 1],
                    "H2 machine score or mask")
        else:
            model = {"F": "full_execution", "J": "limit_conditioned"}[role]
            original = decision["selection"]["packages"][role][model]
            require(machine_score == Fraction(original["worst_gap_usd"])
                    and priority == original["worst_cancelled_id"], f"C3 machine score or mask {role}")
        outcomes = {}
        for kind in ("J2", "dyadic", "decimal"):
            picked = detail[kind]
            outcomes[kind] = {
                "decision_sha256": digest([picked["lots"], picked["fallback"]]),
                "fallback": picked["fallback"],
                "mask_priority_sha256": digest(picked["ties_in_priority_order"]),
                "mask_count": len(picked["ties_in_priority_order"]),
                "D_G_B_A_e": picked["D_G_B_A_e"],
                "radius": picked["radius"],
                "attained": picked["attained"],
            }
        aggregate[role] = {k: v for k, v in detail.items() if k not in outcomes} | outcomes
    return aggregate


def check(args):
    check_c21(args.c21)
    worst_mask = c21_module(args.c21, "selection").worst_mask
    require(runtime(c21_module(args.c21, "reproduce")) == read(args.work / "inputs.json")["runtime"],
            "runtime differs from the frozen contract")
    audit, generate = verified_b7(args.c21, args.work, extract=False)
    expected_bytes = args.expected_receipt.read_bytes()
    require(sha256(expected_bytes).hexdigest() == args.expected_receipt_sha256,
            "independent receipt bytes")
    expected_receipt = json.loads(expected_bytes)
    expected = expected_receipt["contract_sha256"]
    contract = args.work / "contract.json"
    spec = read(contract)
    require(set(spec["models"]) == set(spec["machine"]) == set(ROLES), "roles")
    require(contract.read_bytes() == generate.encode(spec) and checksum(contract) == expected,
            "independent contract hash")
    journal = args.work / "frozen/candidates.jsonl"
    require(spec["source"]["canonical_sha256"] == expected_receipt["source"]["canonical_sha256"],
            "independent canonical hash")
    input_hashes = expected_receipt["input_sha256"]
    for name in INPUTS:
        if name != journal.name:
            require(checksum(args.work / "frozen" / name) == input_hashes[name],
                    f"independent input: {name}")
    require(checksum(args.work / "h2-result.json") == H2_RESULT == input_hashes["h2/result.json"],
            "H2 input at check")
    with journal.open("rb") as stream:
        result = audit.audit(spec, stream, expected, worst_mask)
    write(args.work / "private-audit.json", result)
    require(result["status"] == "VERIFIED", result.get("reason", "B7 calculation"))
    require(result["rows"] == 472804, "eligible coverage")
    counts = {role: result["roles"][role]["positive"][0] for role in ROLES}
    require(counts == {"F": 409, "H": 345, "J": 638}, "machine positive counts")
    roles = public_result(result, spec, read(args.work / "h2-result.json"),
                          read(args.work / "frozen/second-decision.json"), generate.digest)
    negatives = exercise_rejections(audit, generate, spec, journal, expected, worst_mask)
    receipt = {
        "status": "VERIFIED", "machine_match": True, "input_error": False,
        "canonical_sha256": spec["source"]["canonical_sha256"],
        "contract_sha256": checksum(contract), "externally_expected_sha256": expected,
        "expected_receipt_sha256": args.expected_receipt_sha256,
        "machine_positive_counts": counts, "rows": result["rows"], "roles": roles,
        "negative_controls": negatives,
    }
    write(args.work / "machine_gate.json", receipt)
    print("VERIFIED", counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--c21", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("build")
    prepare.add_argument("--report", type=Path, required=True)
    prepare.add_argument("--c3", type=Path, required=True)
    verify = commands.add_parser("check")
    verify.add_argument("--expected-receipt", type=Path, required=True)
    verify.add_argument("--expected-receipt-sha256", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    args.work = args.work.resolve(strict=True)
    require(args.work.stat().st_mode & 0o777 == 0o700, "private work directory")
    (build if args.command == "build" else check)(args)


if __name__ == "__main__":
    main()
