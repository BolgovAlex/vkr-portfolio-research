"""Перенос принятого июльского списка C3 в точный контракт B8."""

import argparse
import json
import os
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from math import lcm
from operator import itemgetter
from pathlib import Path

C3_X_CONTRACT_SHA256 = (
    "b89a9dfe4f52c61d4dd71d32d225e3e7ed9e014fd5ab0871fccae77815312778"
)
C3_X_GATE_SHA256 = "b3fdca19974a14f597045a782983e9195e5336a74b42f8614586e73d85b71de0"
C3_CANON_SHA256 = "e030937c0917296990d9518c9caddd21e4fcd914f0cc5064d508e72111397ec8"
POSITIVE_COUNTS = {"F": 409, "H": 345, "J": 638}
STAGES = {
    "cash_rejected": "cash_rejected",
    "reference_unfunded": "reference_unfunded",
    "matched_control": "matched_controls",
    "variance_rejected": "variance_rejected",
    "variance_pass": "variance_eligible",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def encode(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def read_pinned(path, expected, label):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected, label)
    return json.loads(raw)


def verified_contract(work):
    contract = read_pinned(
        work / "contract.json", C3_X_CONTRACT_SHA256, "SHA контракта C3-X"
    )
    gate = read_pinned(
        work / "machine_gate.json", C3_X_GATE_SHA256, "SHA квитанции C3-X"
    )
    source = contract["source"]
    require(
        gate["status"] == "VERIFIED"
        and gate["machine_match"] is True
        and gate["input_error"] is False
        and gate["contract_sha256"]
        == gate["externally_expected_sha256"]
        == C3_X_CONTRACT_SHA256
        and gate["canonical_sha256"] == source["canonical_sha256"] == C3_CANON_SHA256
        and gate["machine_positive_counts"] == POSITIVE_COUNTS,
        "Допуск C3-X",
    )
    require(
        source["status"] == "selected"
        and source["complete"] is True
        and source["canonical_version"] == "j2-candidates-v1"
        and source["canonical_rows"] == source["enumerated_vectors"]
        and source["variance_eligible"] == gate["rows"],
        "Полнота C3",
    )
    return contract


def scaled(values):
    unit = lcm(*(value.denominator for value in values))
    return [int(value * unit) for value in values], unit


def validate_vector(lots, caps):
    return len(lots) == len(caps) and all(
        type(size) is int and 0 <= size <= cap
        for size, cap in zip(lots, caps, strict=True)
    )


def scan(path, source, ids, caps, marks, reserves, reserve_unit):
    """Сверить полный журнал, сохраняя исходный M только для variance_pass."""
    digest, counts, rows = sha256(), Counter(), []
    with path.open("rb") as stream:
        header = stream.readline()
        digest.update(header)
        size = len(header)
        require(
            json.loads(header) == [source["canonical_version"], ids],
            "Версия или ID канона C3",
        )
        for line in stream:
            digest.update(line)
            size += len(line)
            total, cash, lots, funded, control, stage = json.loads(line)
            require(stage in STAGES, "Стадия канона C3")
            counts[stage] += 1
            if stage != "variance_pass":
                continue
            require(
                funded is True
                and type(total) is int
                and total > 0
                and lots != control
                and validate_vector(lots, caps)
                and validate_vector(control, caps),
                "Лоты или касса variance_pass",
            )
            a = tuple(lots)
            b = tuple(control)
            require(
                total
                == sum(q * mark for q, mark in zip(a, marks, strict=True))
                == sum(q * mark for q, mark in zip(b, marks, strict=True)),
                "Номинал q или M",
            )
            reserve = sum(q * price for q, price in zip(a, reserves, strict=True))
            require(
                reserve
                == Fraction(cash) * reserve_unit
                == sum(q * price for q, price in zip(b, reserves, strict=True)),
                "Резерв q или M",
            )
            rows.append(((-total, reserve, a), b))
    require(
        digest.hexdigest() == source["canonical_sha256"]
        and size == source["canonical_bytes"],
        "SHA канона C3",
    )
    require(
        sum(counts.values()) == source["canonical_rows"]
        and all(counts[stage] == source[field] for stage, field in STAGES.items()),
        "Счетчики канона C3",
    )
    rows.sort(key=itemgetter(0), reverse=True)
    return rows


def write_rows(path, rows, selected):
    digest, size, ranks, previous = sha256(), 0, {}, None
    with path.open("xb") as stream:
        for rank, (key, control) in zip(
            range(len(rows) - 1, -1, -1), rows, strict=True
        ):
            require(previous is None or previous > key, "Строгий порядок ключей B8")
            previous = key
            lots = key[2]
            for role, expected in selected.items():
                if lots == expected:
                    ranks[role] = rank
            line = encode([lots, control]) + b"\n"
            stream.write(line)
            digest.update(line)
            size += len(line)
    require(set(ranks) == set(selected), "Ранги F или J отсутствуют")
    return size, digest.hexdigest(), ranks


def convert(work, out):
    out = out.resolve()
    require(
        not out.exists() and not any((part / ".git").exists() for part in out.parents),
        "Нужен новый приватный каталог вне Git",
    )
    spec = verified_contract(work)
    ids, caps, marks, limits = spec["names"], [], [], []
    for mark, limit, _, cap in spec["orders"]:
        marks.append(mark)
        limits.append(Fraction(limit) * Fraction(10003, 10000))
        caps.append(cap)
    require(
        ids == sorted(set(ids))
        and len(ids) == len(caps)
        and all(type(x) is int and x > 0 for x in marks)
        and all(type(x) is int and x >= 0 for x in caps)
        and all(price > 0 for price in limits)
        and validate_vector(spec["S"], caps),
        "Порядок имен, лоты S или параметры заявки",
    )
    selected = {}
    for role, (lots, fallback, count) in spec["machine"].items():
        require(
            fallback is False and count == POSITIVE_COUNTS[role], "Машинный выбор C3-X"
        )
        require(validate_vector(lots, caps), "Машинные лоты C3-X")
        if role in ("F", "J"):
            selected[role] = tuple(lots)
    require(set(spec["machine"]) == set(POSITIVE_COUNTS), "Роли C3-X")
    nets = [
        Fraction.from_float(float.fromhex(value))
        for role in ("H", "J")
        for value in spec["models"][role][1]
    ]
    require(
        all(len(spec["models"][role][1]) == len(ids) for role in ("H", "J"))
        and spec["threshold"] == (1e-9).hex(),
        "Коэффициенты H/J или двоичный порог C3-X",
    )
    reserves, reserve_unit = scaled(limits)
    rows = scan(
        work / "frozen/candidates.jsonl",
        spec["source"],
        ids,
        caps,
        marks,
        reserves,
        reserve_unit,
    )
    out.mkdir(mode=0o700)
    size, rows_sha, ranks = write_rows(out / "rows.jsonl", rows, selected)
    shared = {
        "format": "P37-B8-v1",
        "complete": True,
        "stage": "variance_pass",
        "order": "worst-first",
        "source_sha256": C3_X_GATE_SHA256,
        "count": len(rows),
        "bytes": size,
        "rows_sha256": rows_sha,
        "ids": ids,
        "S": spec["S"],
        "caps": caps,
        "marks": marks,
        "reserves": reserves,
        "reserve_unit": reserve_unit,
        "F_rank": ranks["F"],
        "J_rank": ranks["J"],
    }
    produced = {}
    thresholds = {
        "decimal": Fraction(1, 10**9),
        "binary64": Fraction.from_float(float.fromhex(spec["threshold"])),
    }
    n = len(ids)
    for threshold, epsilon in thresholds.items():
        values, unit = scaled([*nets, epsilon])
        body = encode(
            {
                **shared,
                "H": values[:n],
                "J": values[n : 2 * n],
                "unit": unit,
                "e": values[-1],
                "threshold": threshold,
            }
        )
        (out / f"{threshold}.json").write_bytes(body)
        produced[threshold] = sha256(body).hexdigest()
    receipt = {
        "status": "CONVERTED",
        "canonical_sha256": C3_CANON_SHA256,
        "canonical_rows": spec["source"]["canonical_rows"],
        "canonical_bytes": spec["source"]["canonical_bytes"],
        "c3_x_contract_sha256": C3_X_CONTRACT_SHA256,
        "source_sha256": C3_X_GATE_SHA256,
        "positive_counts": POSITIVE_COUNTS,
        "count": len(rows),
        "bytes": size,
        "rows_sha256": rows_sha,
        "F_rank": ranks["F"],
        "J_rank": ranks["J"],
        "produced_manifest_sha256": produced,
    }
    (out / "conversion.json").write_bytes(encode(receipt) + b"\n")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--c3-x-work", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        receipt = convert(args.c3_x_work, args.out)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"UNKNOWN: {error}\n")
    print(encode(receipt).decode("ascii"))


if __name__ == "__main__":
    main()
