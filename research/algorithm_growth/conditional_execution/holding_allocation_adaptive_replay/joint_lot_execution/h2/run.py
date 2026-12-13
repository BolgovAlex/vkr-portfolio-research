"""Отдельный повтор и допуск H2 по проверенной заморозке J2."""

import gzip
import json
from argparse import ArgumentParser
from dataclasses import asdict
from decimal import Decimal as D
from decimal import localcontext
from hashlib import sha256
from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory

import numpy as np
from threadpoolctl import threadpool_limits

from .. import reproduce, review, run
from ..handoff import digest, read_json, write_receipt
from ..j2 import handoff
from ..j2.review import replay_dependencies
from ..planning import PASSED
from ..selection import Buy
from . import study

MASKS = "h2-masks.jsonl.gz"


def code_identity():
    core = handoff.code_identity()
    root = reproduce.REPO.resolve()
    here = Path(__file__).resolve().parent
    if Path(study.__file__).resolve() != here / "study.py":
        raise ValueError("Подменен импорт study H2")
    hashes = {}
    for path in (here / "run.py", here / "study.py"):
        relative = path.relative_to(root).as_posix()
        committed = check_output(
            ("git", "-C", str(root), "show", f"{core['commit']}:{relative}")
        )
        actual = path.read_bytes()
        if actual != committed:
            raise ValueError(f"Файл H2 отличается от HEAD: {path.name}")
        hashes[relative] = sha256(actual).hexdigest()
    return {"j2": core, "h2_files_sha256": hashes}


def buy_universe(signal, native, reference):
    """Восстановить положительные исходные покупки и границы как в A2."""
    original_buys = sorted(row for row in native[1] if row[1] > 0)
    sales = tuple(row for row in native[1] if row[1] < 0)
    if sales != tuple(row for row in reference.orders if row[1] < 0):
        raise ValueError("Штатная обработка изменила продажи")
    original = {key: int(q) for key, q, _ in original_buys}
    baseline = {key: int(q) for key, q, _ in reference.orders if q > 0}
    if not baseline.keys() <= original.keys() or len(original) != len(original_buys):
        raise ValueError("Штатные покупки не входят в исходную поддержку")
    ranking = sorted(
        original, key=lambda key: (signal.prices[key] * original[key], key)
    )
    small = set(ranking[: len(ranking) // 2])
    maximum = max((q * signal.prices[key] for key, q in baseline.items()), default=D(0))
    buys = []
    for key, _, limit in original_buys:
        mark = signal.prices[key]
        if mark <= 0 or int(mark * 100) != mark * 100:
            raise ValueError(f"Некорректная сигнальная цена {key}")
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


def compare(actual, expected, key, *, approximate=False):
    if approximate:
        error = abs(actual - expected)
        if error <= study.TOLERANCE:
            return error
    elif actual == expected:
        return 0.0
    raise ValueError(f"H2 расходится с J2: {key}")


def parity(receipt, winners, buys, sales, submission, binding):
    frozen = submission["selection"]
    for field in (
        "counter_version",
        "complete",
        "status",
        "reason",
        "work",
        "group_roots",
        "group_shifts",
        "group_trials",
        "group_leaves",
        "pair_trials",
        "nominal_rejected",
        "target_cents",
        "group_budget_cents",
        "allowance_cents",
        "cash_usd",
        "enumerated_vectors",
        "cash_rejected",
        "paired_buckets",
        "matched_controls",
        "variance_rejected",
        "variance_eligible",
        "canonical_version",
        "canonical_rows",
        "canonical_bytes",
        "canonical_sha256",
    ):
        compare(receipt[field], frozen[field], field)
    compare(
        receipt["canonical_sha256"], binding["candidate_sha256"], "candidate_sha256"
    )
    if winners is None:
        if frozen.get("packages"):
            raise ValueError("H2 завершился без проверенных решений J и F")
        return {"status": "matched_without_choices"}
    names = tuple(buy.security_id for buy in buys)
    errors = []

    for role in ("J", "F"):
        detail = winners[role]
        old = frozen["packages"][role]
        compare(tuple(old["buy_lots"]), names, f"{role}.ids")
        compare(detail["lots"], tuple(old["buy_lots"].values()), f"{role}.lots")
        compare(tuple(old["matched_lots"]), names, f"{role}.matched_ids")
        compare(
            detail["matched_lots"],
            tuple(old["matched_lots"].values()),
            f"{role}.matched_lots",
        )
        compare(detail["total_cents"], old["total_cents"], f"{role}.total")
        compare(D(detail["reserve_usd"]), D(old["reserve_usd"]), f"{role}.reserve")
        compare(
            digest(orders(detail["lots"], buys, sales)),
            binding["order_sha256_by_role"][role],
            f"{role}.order",
        )
        compare(
            receipt["positive_candidates"][role],
            frozen["positive_candidates"][role],
            f"{role}.positive_candidates",
        )
        compare(
            detail["status"] == "selected", frozen["winners"][role], f"{role}.winner"
        )
        for field in ("variance", "matched_variance"):
            compare(detail[field], old[field], f"{role}.{field}", approximate=True)
        for model, tag, dollars in (
            ("J", "limit_conditioned", "limited"),
            ("F", "full_execution", "forced"),
        ):
            score = detail["scores"][model]
            previous = old[tag]
            mask = score["worst_mask_index"]
            prefix = f"{role}.{model}"
            compare(
                None if not mask else names[mask - 1],
                previous["worst_cancelled_id"],
                f"{prefix}.mask",
            )
            amounts = detail["purchases_by_mask"][dollars]
            for actual, key in (
                (score["minimum_score"], "worst_gap_usd"),
                (score["score_by_mask"][0], "gap_without_cancellation_usd"),
                (amounts[0], "expected_buys_usd"),
                (amounts[mask], "expected_buys_after_worst_mask_usd"),
            ):
                errors.append(
                    compare(actual, previous[key], f"{prefix}.{key}", approximate=True)
                )
            for i, name in enumerate(names):
                for actual, key in (
                    (score["score_by_mask"][i + 1], "gap_by_cancelled_id_usd"),
                    (score["contribution_by_id"][i], "gap_contribution_by_id_usd"),
                ):
                    errors.append(
                        compare(
                            actual,
                            previous[key][name],
                            f"{prefix}.{key}.{name}",
                            approximate=True,
                        )
                    )
    for role, lots in (
        ("M", winners["J"]["matched_lots"]),
        ("S", tuple(buy.reference_lots for buy in buys)),
    ):
        compare(
            digest(orders(lots, buys, sales)),
            binding["order_sha256_by_role"][role],
            f"{role}.order",
        )
    return {"status": "matched", "max_error_usd": max(errors, default=0.0)}


def admit_h(archive, signal, reference, packet, admission):
    key = digest(packet)
    if key in admission["admitted"]:
        previous = admission["admitted"][key]
        if digest(previous["orders"]) != key or previous["audit"]["status"] != PASSED:
            raise ValueError("Заявка H не совпала с проверенным допуском J2")
        return {"source": "J2", "status": "admitted", "order_sha256": key}
    candidate, reason = archive.admit(signal, packet, reference)
    if candidate is None:
        return {
            "source": "M05",
            "status": "rejected",
            "order_sha256": key,
            "reason": reason,
        }
    if (
        candidate.orders != packet
        or candidate.audit["status"] != PASSED
        or not candidate.audit["two_order_generators_match"]
    ):
        raise ValueError("Самостоятельный допуск H разошелся с заявкой")
    return {
        "source": "M05",
        "status": "admitted",
        "order_sha256": key,
        "audit": candidate.audit,
    }


def verified_freeze(frozen, proof, attempt_id, identity, *, source):
    proof_hash = reproduce.checksum(proof)
    bound = handoff.require_review(frozen, proof, identity["j2"], source=source)
    compare(bound["attempt_id"], attempt_id, "attempt_id")
    if reproduce.checksum(proof) != proof_hash:
        raise ValueError("Внешняя квитанция J2 изменилась во время проверки")
    return bound, proof_hash


def _calculate_verified(frozen, identity, out, bound, proof_hash):
    submission = read_json(frozen / "second-decision.json")
    book = read_json(frozen / "common-book.json")
    compare(
        run.prefix_fingerprint(book), submission["common_prefix_sha256"], "common_book"
    )
    compare(book["daily"][-1]["date"], str(run.SECOND), "cutoff")
    archive, signal = review.load_signal(frozen, submission, book)
    context = archive.design_at(signal.day)
    compare(archive.scenarios[str(signal.day)], submission["scenarios"], "scenarios")
    native, reference = archive.standard(signal, first=False)
    compare(digest(asdict(reference)), digest(submission["reference"]), "reference")
    buys, sales = buy_universe(signal, native, reference)
    recorded = submission["selection"]
    if not recorded.get("complete") or not recorded.get("packages"):
        raise ValueError("Заморозка J2 не содержит полного отбора для H2")
    names = tuple(buy.security_id for buy in buys)
    columns = [context[0].index(key) for key in names]
    law = context[2][:, columns]
    stats, boundary = study.forecast(context[1][:, columns], law, buys)
    compare(boundary, recorded["limit_boundary"], "P34.boundary")
    for probability, name in zip(stats.probability, names, strict=True):
        compare(
            1 - probability,
            recorded["refusal_probability"]["limit_conditioned"][name],
            f"P34.p.{name}",
            approximate=True,
        )
    path = out / MASKS
    summary = sha256()
    rows = 0
    with (
        path.open("xb") as file,
        gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as stream,
    ):

        def emit(row):
            nonlocal rows
            line = (
                json.dumps(
                    row,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                )
                + "\n"
            ).encode()
            summary.update(line)
            stream.write(line)
            rows += 1

        receipt, winners, pairs = study.search(
            buys,
            signal.cash,
            np.atleast_2d(np.cov(law, rowvar=False, ddof=1)),
            stats,
            emit=emit,
        )
    agreement = parity(receipt, winners, buys, sales, submission, bound)
    compare(rows, receipt["enumerated_vectors"], "observer.rows")
    result = {
        "kind": (
            "p37-h2-synthetic-study-v1"
            if bound["source"] == handoff.SYNTHETIC
            else "p37-h2-archive-study-v1"
        ),
        "status": "complete",
        "source": bound,
        "code": identity,
        "review_sha256": proof_hash,
        "ids": names,
        "forecast_by_id": study.moments_by_name(names, stats),
        "limit_boundary": boundary,
        "canonical_sha256": receipt["canonical_sha256"],
        "selection_arithmetic": receipt["selection_arithmetic"],
        "exact_selection_status": receipt["exact_selection_status"],
        "masks": {
            "format": "p37-h2-masks-v1: UTF-8 compact sorted JSONL + LF, gzip mtime 0",
            "rows": rows,
            "sha256": summary.hexdigest(),
            "gzip_sha256": reproduce.checksum(path),
        },
        "parity": agreement,
        "winners": winners,
        "pairs": pairs,
    }
    packet = orders(winners["H"]["lots"], buys, sales)
    accepted = admit_h(
        archive, signal, reference, packet, read_json(frozen / "second-admission.json")
    )
    result["H_order"] = packet
    result["H_admission"] = accepted
    if accepted["status"] != "admitted":
        result["status"] = "blocked_h_admission"
    return result


def calculate(frozen, proof, attempt_id, identity, out, *, source, expected=None):
    checked = verified_freeze(frozen, proof, attempt_id, identity, source=source)
    if expected is not None and checked != expected:
        raise ValueError("Проверенная заморозка J2 изменилась перед H2")
    with (
        replay_dependencies(source),
        localcontext() as money,
        threadpool_limits(limits=1),
    ):
        money.prec = 40
        result = _calculate_verified(frozen, identity, out, *checked)
    if verified_freeze(frozen, proof, attempt_id, identity, source=source) != checked:
        raise ValueError("Проверенная заморозка J2 изменилась во время H2")
    return result


def calculate_synthetic(frozen, proof, attempt_id, identity, out):
    return calculate(frozen, proof, attempt_id, identity, out, source=handoff.SYNTHETIC)


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--archive", action="store_true")
    mode.add_argument("--synthetic", action="store_true")
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--j2-review", required=True, type=Path)
    parser.add_argument("--attempt-id", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out, frozen = args.out.resolve(), args.frozen.resolve()
    if out.is_relative_to(frozen) or any(
        (parent / ".git").exists() for parent in (out, *out.parents)
    ):
        parser.error("Храните новый расчет H2 отдельно от заморозки и Git")
    source = handoff.ARCHIVE if args.archive else handoff.SYNTHETIC
    identity = code_identity()
    reproduce.check_inputs()
    inputs = (frozen, args.j2_review, args.attempt_id, identity)
    checked = verified_freeze(*inputs, source=source)
    out.mkdir(mode=0o700)
    try:
        with TemporaryDirectory(dir=out) as directory:
            staging = Path(directory)
            result = calculate(*inputs, staging, source=source, expected=checked)
            reproduce.check_inputs()
            if (
                code_identity() != identity
                or verified_freeze(*inputs, source=source) != checked
            ):
                raise ValueError("Комплект или среда J2 изменились во время H2")
            (staging / MASKS).rename(out / MASKS)
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError) as exc:
        write_receipt(out, "result", {"status": "blocked", "reason": str(exc)})
        raise
    _, checksum = write_receipt(out, "result", result)
    print(result["status"], checksum)
    if result["status"] != "complete":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
