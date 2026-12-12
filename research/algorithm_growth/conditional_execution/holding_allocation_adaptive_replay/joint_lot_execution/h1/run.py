"""H1 использует только проверенную заморозку A3 на 30.07."""

import gzip
import importlib
import json
import platform
import subprocess
from argparse import ArgumentParser
from dataclasses import asdict
from decimal import Decimal as D
from decimal import localcontext
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from .. import handoff, reproduce, review, run
from ..planning import PASSED
from ..selection import Buy
from . import study

A2 = "5b81cbbc4220a63685f2fdf659204b7782dbafa3"
B2 = "389fa99a707a876f89c303d5f983d2433b7dad94"
PINS = {
    "protocol_J1": "943b67a85fb0bd6b9dc0b6d33a59ba9362f1eafb25ca05c4cfb6a1bb4aef5d74",
    "manifest_A2": "98264fb57a71657d000af4a720d9b8dd8751ad44d496afe312f72cbb6bb5407f",
    "inputs_B2": "877ce4e05b51b8a4b1125140f669669f857d15134cabd1cc08285d0352bb700f",
    "calendar": "fedae96ed7ad0e65e964cc0e29630865a55d000732085b11d0a7f694a056a1cd",
    "Round10": "42168fed5f17d6be8e9ebe7a3e408c478ce13e09d4bd09ad8b53f7d4686ee9ab",
}


def git(*args):
    return subprocess.check_output(["git", "-C", str(reproduce.REPO), *args])


def check_inputs():
    actual = {
        "protocol_J1": reproduce.checksum(reproduce.HERE / "PROTOCOL.md"),
        "manifest_A2": reproduce.checksum(reproduce.HERE / "manifest.json"),
        "inputs_B2": sha256(git("show", f"{B2}:P37_B2/inputs.json")).hexdigest(),
        "calendar": reproduce.checksum(
            reproduce.REPO / "research/s04_next/month_end_application.csv"
        ),
    }
    manifest = reproduce.manifest()
    roots = reproduce.roots(manifest, overlay_required=True)
    for name in manifest["verify_imports"]:
        entry = manifest["imports"][name]
        path = reproduce.locate(entry["path"], roots).resolve(strict=True)
        if Path(importlib.import_module(name).__file__).resolve() != path:
            raise ValueError(f"Подменен импорт {name}")
        if reproduce.checksum(path) != entry["sha256"]:
            raise ValueError(f"Разошелся хеш импорта {name}")
        if name.endswith("round10.m05.year_end_2021.run"):
            actual["Round10"] = entry["sha256"]
    for module, filename in (
        (study.p34, "limit_conditioned_execution/run.py"),
        (study.p27, "marked_budget_frontier/search.py"),
    ):
        src = reproduce.HERE.parent / filename
        key = f"$REPO/{src.relative_to(reproduce.REPO)}"
        if (
            Path(module.__file__).resolve() != src.resolve()
            or reproduce.checksum(src) != manifest["inputs_sha256"][key]
        ):
            raise ValueError(f"Разошелся импорт {filename}")
    if actual != PINS:
        raise ValueError("Разошлись закрепленные хеши входов H1")
    runtime = manifest["runtime"]
    if (platform.python_version(), platform.system(), platform.machine()) != (
        runtime["python"],
        runtime["system"],
        runtime["machine"],
    ):
        raise ValueError("Разошлись Python, ОС или архитектура A2")
    for name, locked in runtime["packages"].items():
        if version(name) != locked:
            raise ValueError(f"Разошлась версия {name}")
    for name in ("numpy", "scipy"):
        blas = importlib.import_module(name).show_config(mode="dicts")[
            "Build Dependencies"
        ]["blas"]["name"]
        if blas != runtime[f"{name}_blas"]:
            raise ValueError(f"Разошелся BLAS {name}")
    code = {}
    for name in handoff.CODE_FILES:
        path = reproduce.HERE / name
        expected = sha256(
            git("show", f"{A2}:{path.relative_to(reproduce.REPO)}")
        ).hexdigest()
        if reproduce.checksum(path) != expected:
            raise ValueError(f"Изменен файл A2 {name}")
        code[name] = expected
    revision = git("rev-parse", "HEAD").decode().strip()
    for path in (Path(__file__), Path(study.__file__)):
        relative = path.resolve().relative_to(reproduce.REPO)
        if path.read_bytes() != git("show", f"{revision}:{relative}"):
            raise ValueError(f"Сначала зафиксируйте {relative}")
    return {"commit": A2, "sha256": code}, {
        "h1_commit": revision,
        "runtime": runtime,
        "sha256": actual,
    }


def buy_universe(signal, native, reference):
    raw = sorted(row for row in native[1] if row[1] > 0)
    sales = tuple(row for row in reference.orders if row[1] < 0)
    if sales != tuple(row for row in native[1] if row[1] < 0):
        raise ValueError("Штатная обработка изменила продажи")
    baseline = {key: int(q) for key, q, _ in reference.orders if q > 0}
    original = {key: int(q) for key, q, _ in raw}
    if len(original) != len(raw) or not baseline.keys() <= original.keys():
        raise ValueError("Штатные покупки не входят в исходную поддержку")
    ranking = sorted(
        original, key=lambda key: (signal.prices[key] * original[key], key)
    )
    small = set(ranking[: len(ranking) // 2])
    maximum = max((q * signal.prices[key] for key, q in baseline.items()), default=D(0))
    buys = []
    for key, _, limit in raw:
        mark = signal.prices[key]
        if mark * 100 != int(mark * 100):
            raise ValueError(f"Цена {key} должна выражаться целыми центами")
        buys.append(
            Buy(
                key,
                int(mark * 100),
                limit,
                int(key not in small),
                min(original[key], int(maximum // mark)),
                baseline.get(key, 0),
            )
        )
    return tuple(buys), sales


def orders(lots, buys, sales):
    return sales + tuple(
        (buy.security_id, D(q), buy.limit)
        for buy, q in zip(buys, lots, strict=True)
        if q
    )


def equal(actual, expected, key, *, approximate=False):
    delta = abs(actual - expected) if approximate else 0
    agrees = delta <= study.TOLERANCE if approximate else actual == expected
    if not agrees:
        raise ValueError(f"Расхождение с A3: {key}: {actual} / {expected}")
    return delta


def parity(search, buys, sales, submission):
    for key in (
        "complete",
        "target_cents",
        "allowance_cents",
        "group_budget_cents",
        "support_shifts",
        "visited_nodes",
        "enumerated_vectors",
        "cash_rejected",
        "paired_buckets",
        "variance_eligible",
    ):
        equal(search[key], submission["selection"][key], key)
    equal(str(search["cash_usd"]), submission["selection"]["cash_usd"], "cash_usd")
    j_selected = search["winners"]["J"]["status"] == "selected"
    equal(
        "selected" if j_selected else "no_robust_candidate",
        submission["selection"]["status"],
        "status",
    )
    equal(
        None if j_selected else "no_gated_gap_above_threshold",
        submission["selection"]["reason"],
        "reason",
    )
    errors = []
    for role, detail in search["winners"].items():
        if role == "H":
            continue
        original = submission["selection"]["packages"][role]
        names = [buy.security_id for buy in buys]
        equal(list(original["buy_lots"]), names, f"{role}.ids")
        for field in ("lots", "matched_lots"):
            source = "buy_lots" if field == "lots" else field
            equal(
                detail[field],
                tuple(original[source][name] for name in names),
                f"{role}.{field}",
            )
        equal(
            handoff.digest(orders(detail["lots"], buys, sales)),
            submission["order_sha256_by_role"][role],
            f"{role}.order",
        )
        equal(detail["total_cents"], original["total_cents"], f"{role}.total")
        equal(detail["reserve_usd"], D(original["reserve_usd"]), f"{role}.reserve")
        equal(
            detail["status"] == "selected",
            submission["selection"]["winners"][role],
            f"{role}.winner",
        )
        equal(
            search["positive_candidates"][role],
            submission["selection"]["positive_candidates"][role],
            f"{role}.positive_candidates",
        )
        for field in ("variance", "matched_variance"):
            equal(detail[field], original[field], f"{role}.{field}", approximate=True)
        for model, tag, dollars in (
            ("F", "full_execution", "forced"),
            ("J", "limit_conditioned", "limited"),
        ):
            score = detail["scores"][model]
            old = original[tag]
            mask = score["worst_mask_index"]
            mask_id = None if not mask else names[mask - 1]
            equal(mask_id, old["worst_cancelled_id"], f"{role}/{model}.mask")
            for value, key in (
                (score["minimum_score"], "worst_gap_usd"),
                (score["score_by_mask"][0], "gap_without_cancellation_usd"),
                (detail["purchases_by_mask"][dollars][0], "expected_buys_usd"),
                (
                    detail["purchases_by_mask"][dollars][mask],
                    "expected_buys_after_worst_mask_usd",
                ),
            ):
                errors.append(
                    equal(value, old[key], f"{role}/{model}.{key}", approximate=True)
                )
            for index, name in enumerate(names):
                errors.append(
                    equal(
                        score["score_by_mask"][index + 1],
                        old["gap_by_cancelled_id_usd"][name],
                        f"{role}/{model}.mask.{name}",
                        approximate=True,
                    )
                )
                errors.append(
                    equal(
                        score["contribution_by_id"][index],
                        old["gap_contribution_by_id_usd"][name],
                        f"{role}/{model}.contribution.{name}",
                        approximate=True,
                    )
                )
    matched = search["winners"]["J"]["matched_lots"]
    equal(
        handoff.digest(orders(matched, buys, sales)),
        submission["order_sha256_by_role"]["M"],
        "M.order",
    )
    equal(
        handoff.digest(orders(search["reference_lots"], buys, sales)),
        submission["order_sha256_by_role"]["S"],
        "S.order",
    )
    return {"status": "matched", "max_error_usd": max(errors, default=0)}


def admit_h(archive, signal, reference, packet, a3_admission):
    key = handoff.digest(packet)
    if key in a3_admission["admitted"]:
        candidate = a3_admission["admitted"][key]
        if (
            handoff.digest(candidate["orders"]) != key
            or candidate["audit"]["status"] != PASSED
        ):
            raise ValueError("Пакет H не совпал с принятым допуском A3")
        return {
            "source": "A3",
            "status": "admitted",
            "order_sha256": key,
            "reason": None,
        }
    candidate, reason = archive.admit(signal, packet, reference)
    if candidate is None:
        return {
            "source": "M05",
            "status": "rejected",
            "order_sha256": key,
            "reason": reason,
        }
    if candidate.orders != packet or candidate.audit["status"] != PASSED:
        raise ValueError("Допуск M05 изменил пакет H")
    return {
        "source": "M05",
        "status": "admitted",
        "order_sha256": key,
        "reason": None,
        "audit": candidate.audit,
    }


def calculate(frozen, proof, attempt_id, identity, out):
    a3_result = handoff.read_json(frozen / "result.json")
    if a3_result["status"] != handoff.AWAITING_REVIEW:
        raise ValueError(
            f"Заморозка A3 не выпущена: {a3_result['status']}/{a3_result.get('blocker')}"
        )
    binding = handoff.require_review(frozen, proof, identity)
    if handoff.read_json(frozen / "attempt.json")["id"] != attempt_id:
        raise ValueError("Использована другая попытка A3")
    submission = handoff.read_json(frozen / "second-decision.json")
    common = handoff.read_json(frozen / "common-book.json")
    if run.prefix_fingerprint(common) != submission["common_prefix_sha256"]:
        raise ValueError("Разошелся отпечаток общей книги")
    if common["daily"][-1]["date"] != str(run.SECOND):
        raise ValueError("Общая книга не заканчивается 30.07")
    archive, signal = review.load_signal(frozen, submission, common)
    if (
        archive.profile
        != {
            "var_confidence": 0.99,
            "annual_loss_limit": 0.10,
            "drawdown_limit": 0.15,
            "drawdown_breach_budget": 0.05,
            "annual_volatility_limit": 0.15,
        }
        or (archive.config["selection_paths"], archive.config["evaluation_paths"])
        != (768, 4096)
        or D(archive.policy_settings["fraction"]) != D(".75")
        or D(archive.policy_settings["target_equity_cap"]) != D(".20")
    ):
        raise ValueError("Разошелся профиль или параметры исходного J1")
    context = archive.design_at(signal.day)
    if archive.scenarios[str(signal.day)] != submission["scenarios"]:
        raise ValueError("Разошлись зерна или пути М05")
    native, reference = archive.standard(signal, first=False)
    if handoff.digest(asdict(reference)) != handoff.digest(submission["reference"]):
        raise ValueError("Разошелся штатный пакет S")
    buys, sales = buy_universe(signal, native, reference)
    names = [buy.security_id for buy in buys]
    columns = [context[0].index(key) for key in names]
    law = context[2][:, columns]
    stats, boundary = study.forecast(context[1][:, columns], law, buys)
    equal(boundary, submission["selection"]["limit_boundary"], "P34.boundary")
    for i, key in enumerate(names):
        equal(
            1 - stats.probability[i],
            submission["selection"]["refusal_probability"]["limit_conditioned"][key],
            f"P34.p.{key}",
            approximate=True,
        )
    summary = sha256()
    path = out / "vectors.jsonl.gz"
    with (
        path.open("xb") as file,
        gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=0) as stream,
    ):

        def emit(row):
            data = (
                json.dumps(
                    row,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                    allow_nan=False,
                )
                + "\n"
            ).encode()
            summary.update(data)
            stream.write(data)

        result = study.search(
            buys,
            signal.cash,
            np.atleast_2d(np.cov(law, rowvar=False, ddof=1)),
            stats,
            emit,
        )
    result["vectors"] = {
        "format": "UTF-8 JSONL, sorted keys, exact decimal reserve as string, LF",
        "order": ["total_cents", "reserve_usd numeric", "lots lexicographic"],
        "sha256": summary.hexdigest(),
        "gzip_sha256": reproduce.checksum(path),
    }
    result["ids"] = names
    result["by_name"] = study.moments_by_name(names, stats)
    result["limit_boundary"] = boundary
    result["a3"] = {
        "attempt_id": attempt_id,
        "handoff": binding,
        "proof_sha256": reproduce.checksum(proof),
    }
    if result["status"] == "complete":
        result["a3_parity"] = parity(result, buys, sales, submission)
        packet = orders(result["winners"]["H"]["lots"], buys, sales)
        result["H_orders"] = packet
        result["H_admission"] = admit_h(
            archive,
            signal,
            reference,
            packet,
            handoff.read_json(frozen / "second-admission.json"),
        )
    if handoff.require_review(frozen, proof, identity) != binding:
        raise ValueError("Заморозка A3 изменилась во время H1")
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--a3-review", required=True, type=Path)
    parser.add_argument("--attempt-id", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if any((parent / ".git").exists() for parent in (out, *out.parents)):
        parser.error("Храните расчетные файлы H1 вне рабочей копии Git")
    out.mkdir()
    handoff.write_receipt(
        out,
        "attempt",
        {
            "frozen": str(args.frozen.resolve()),
            "attempt_id": args.attempt_id,
            "a2": A2,
            "b2": B2,
        },
    )
    try:
        identity, metadata = check_inputs()
        handoff.write_receipt(out, "versions", metadata)
        with (
            localcontext() as money,
            threadpool_limits(limits=1),
            patch.object(
                run.GATE,
                "independent_assess",
                run.p19.cash_prefix.DEVELOPMENT.active_independent_assess,
            ),
        ):
            money.prec = 40
            result = calculate(
                args.frozen, args.a3_review, args.attempt_id, identity, out
            )
        _, digest = handoff.write_receipt(out, "result", result)
        print(result["status"], digest)
        if (
            result["status"] != "complete"
            or result["H_admission"]["status"] != "admitted"
        ):
            raise SystemExit(2)
    except (
        ArithmeticError,
        AssertionError,
        KeyError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ) as error:
        handoff.write_receipt(
            out, "error", {"type": type(error).__name__, "detail": str(error)}
        )
        raise


if __name__ == "__main__":
    main()
