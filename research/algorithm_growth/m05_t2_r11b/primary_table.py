"""Сводка R11 по связанным сохраненным выпискам, без вызова расчета книг."""

import argparse
import csv
import importlib.util
import json
import os
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

QUEUE_SHA = "8c65aa808663171e0185d4a519df7e498a2e0a2daad75961c27bba0b7c93eec2"
HQ_CODE_SHA = "7db10e1b7b95386abbc845b8505bb5be114c3e4ffd0da9ad4a1eb567cf8cab69"
FAMILIES = {"series": {"pair_12", "pair_34"}, "separated": {"pair_13", "pair_24"}}
MODE_WEIGHT = {str(i): Fraction(value, 9) for i, value in enumerate((1, 4, 4))}


def require(condition, label):
    if not condition:
        raise ValueError(label)


def assert_digest(path, expected):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected, f"Разошелся SHA-256 {path}")
    return raw


def put_json(path, value):
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, indent=2, sort_keys=True, ensure_ascii=False)
        file.write("\n")


def load_hq(path):
    assert_digest(path, HQ_CODE_SHA)
    spec = importlib.util.spec_from_file_location("r11_t1_update", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bind_queue(table, accepted, queue):
    indexed = {row["key"]: row for row in queue}
    require(len(queue) == len(indexed) == 87, "Пропуск или повтор ключа в очереди T2")
    require(
        set(indexed) == set(table) - set(accepted), "Очередь относится к другим ключам"
    )
    for key, row in indexed.items():
        require(
            row["trace_sha256"] == table[key]["trace_sha256"],
            f"Трасса другого ключа {key}",
        )
        require(row["status_before_T2"] == "UNKNOWN", f"Подмена статуса {key}")
    return indexed


def read_accepted(t1, books, result, keys):
    accepted = {}
    witness_pins = {}
    for key, data in zip(keys, result["results"], strict=True):
        slug = data["book"]
        require(key == "2018-04-30/0/" + slug.replace("-", "/"), "Порядок T1")
        trace = json.loads(
            assert_digest(books / f"{slug}.trace.json", data["trace_sha256"])
        )
        wire = json.loads(
            assert_digest(books / f"{slug}.witness.json", data["witness_sha256"])
        )
        require(
            wire["trace_sha256"] == data["trace_sha256"], f"Выписка другой трассы {key}"
        )
        daily = trace["daily_common"]
        require(
            len(daily) == 253 and wire["dates"] == [row["date"] for row in daily], key
        )
        last = daily[-1]
        require(last["date"] == "2019-05-01" and trace["stop"] is None, key)
        for field in (
            "nav_usd",
            "settled_cash_usd",
            "unsettled_sales_usd",
            "dividend_receivables_usd",
            "marked_positions_usd",
        ):
            require(
                Fraction(last[field]) == Fraction(data[field]),
                f"Терминальная сумма {field}: {key}",
            )
        accepted[key] = data
        witness_pins[key] = data["witness_sha256"]
    require(len(accepted) == 3, f"Нет трех связанных выписок {t1}")
    return accepted, witness_pins


def row_view(key, archive, actual, queue, ordinal):
    date, mode, method, mask = key.split("/")
    nav, equity = Fraction(archive["nav"]), Fraction(archive["E"])
    row = {
        "key": key,
        "queue_order": ordinal,
        "batch": queue["batch"] if queue else "T1",
        "trace_sha256": archive["trace_sha256"],
        "calendar_origin": date,
        "regime": mode,
        "method": method,
        "mask": mask,
        "regime_weight": str(MODE_WEIGHT[mode]),
        "nav_usd": str(nav),
        "equity_usd": str(equity),
        "fees_usd": archive["C"],
        "turnover_from_fees_usd": archive["V"],
        "settled_cash_usd": "",
        "unsettled_sales_usd": "",
        "R_usd": "",
        "loss_after_writeoff_usd": "",
        "slack_before_writeoff_usd": archive["t"],
        "status": "UNKNOWN",
        "basis": "Нет сохраненных trace/witness для ключа и SHA адаптера T2",
    }
    if actual:
        rights = Fraction(actual["dividend_receivables_usd"])
        loss = 100000 - nav + Fraction(26, 125) * equity + rights
        require(loss == Fraction(actual["loss_after_writeoff_usd"]), key)
        row.update(
            settled_cash_usd=actual["settled_cash_usd"],
            unsettled_sales_usd=actual["unsettled_sales_usd"],
            R_usd=str(rights),
            loss_after_writeoff_usd=str(loss),
            status="PASS" if loss <= 10000 else "FAIL",
            basis="Связанная выписка и независимая денежная сверка T1",
        )
    return row


def laws(rows):
    bounds = []
    for date in sorted({row["calendar_origin"] for row in rows}):
        for method in ("kelly", "markowitz"):
            for name, masks in FAMILIES.items():
                lo0, lo1, hi0, hi1 = (Fraction(0) for _ in range(4))
                for row in rows:
                    if (row["calendar_origin"], row["method"]) != (date, method):
                        continue
                    mode = Fraction(row["regime_weight"])
                    if row["mask"] == "base":
                        constant, slope = mode, -mode
                    elif row["mask"] in masks:
                        constant, slope = Fraction(0), mode / 2
                    else:
                        continue
                    if row["status"] == "FAIL":
                        lo0 += constant
                        lo1 += slope
                    if row["status"] in {"FAIL", "UNKNOWN"}:
                        hi0 += constant
                        hi1 += slope
                bounds.append(
                    {
                        "calendar_origin": date,
                        "method": method,
                        "family": name,
                        "lower_intercept": str(lo0),
                        "lower_q_coefficient": str(lo1),
                        "upper_intercept": str(hi0),
                        "upper_q_coefficient": str(hi1),
                    }
                )
    return bounds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "u2", "t1", "t1-books", "hq", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    hq = load_hq(args.hq / "t1_update.py")
    table, results, review = hq.load(args.base, args.u2, args.t1)
    accepted_keys = hq.reconcile(table, results, review)
    accepted, pins = read_accepted(args.t1, args.t1_books, results, accepted_keys)
    queue_raw = assert_digest(args.hq / "t2_queue.csv", QUEUE_SHA)
    queue = list(csv.DictReader(queue_raw.decode().splitlines()))
    indexed = bind_queue(table, accepted, queue)
    order = [*accepted_keys, *indexed]
    ordinal = {key: i for i, key in enumerate(indexed, 1)}
    rows = [
        row_view(
            key, table[key], accepted.get(key), indexed.get(key), ordinal.get(key, "")
        )
        for key in order
    ]
    bound_rows = laws(rows)
    counts = dict(Counter(row["status"] for row in rows))
    require(len(rows) == 90 and len(bound_rows) == 12, "Охват фиксированной постановки")
    args.out.mkdir(mode=0o700)
    with (args.out / "t2_status.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    put_json(args.out / "law_bounds.json", bound_rows)
    first = queue[0]
    put_json(
        args.out / "t2_summary.json",
        {
            "status": "FAIL"
            if counts.get("FAIL")
            else "UNKNOWN"
            if counts.get("UNKNOWN")
            else "PASS",
            "book_counts": counts,
            "total_keys": len(rows),
            "distinct_trace_sha256": len({row["trace_sha256"] for row in rows}),
            "new_ledger_calls": 0,
            "previous_t1_ledger_calls": len(accepted),
            "first_missing_t2_key": first["key"],
            "expected_first_missing_trace_sha256": first["trace_sha256"],
            "t1_witness_pins": pins,
            "queue_sha256": QUEUE_SHA,
        },
    )
    print("Таблица R11", counts)


if __name__ == "__main__":
    main()
