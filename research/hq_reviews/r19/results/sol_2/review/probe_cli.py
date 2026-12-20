#!/usr/bin/env python3
"""Independent CLI checks for the R19 Sol 2 archive verifier."""
import copy
import csv
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import independent


def matrix(path):
    with path.open(newline="") as stream:
        return {(r["book"], r["layer"]): r for r in csv.DictReader(stream)}


def consult(cli, path, scope, out, expected_code):
    p = subprocess.run(
        [sys.executable, "-I", "-B", str(cli), "--tables", str(path),
         "--scope", scope, "--out", str(out)],
        text=True, capture_output=True,
    )
    assert p.returncode == expected_code, (scope, out.name, p.returncode, p.stdout, p.stderr)
    return matrix(out / "archive_checks.csv")


def main():
    repo = Path(sys.argv[1]).resolve()
    cli = repo / independent.MODULE / "archive_check.py"
    comparison, identity, _, original, slice_ = independent.verify(repo)
    expected = {(book, field): (n_full, n_cut, expected_sha)
                for book, field, n_full, n_cut, expected_sha in comparison}

    output = cli.parent / "output"
    published = matrix(output / "archive_checks.csv")
    assert published.keys() == expected.keys()
    for key, row in published.items():
        n_full, n_cut, fingerprint = expected[key]
        assert row["observed_sha256"] == row["expected_sha256"] == fingerprint
        assert int(row["source_rows"]) == int(row["input_rows"]) == n_full
        assert int(row["checked_rows"]) == n_cut and row["status"] == "PASS"
    historical = matrix(output / "stopped_identity.csv")
    assert set(historical) == {("M", f) for f in independent.FIELDS}
    for (_, field), row in historical.items():
        assert row["status"] == "STOP" and row["matched_hashes"] == "0" and row["expected_hashes"] == "1"
        assert row["observed_sha256"] == identity[field] and row["expected_sha256"] == expected["M", field][2]
    print("PASS checked independent tuples against both published matrices")
    with tempfile.TemporaryDirectory(prefix="r19-cli-review.") as d:
        scratch = Path(d)

        def run(name, branches, edit, *, scope="archive", failure=None, check=None):
            data = copy.deepcopy(branches)
            edit(data)
            path = scratch / f"{name} owned input.json"
            path.write_text(json.dumps({"branches": data}, ensure_ascii=False), encoding="utf-8")
            result = consult(cli, path, scope, scratch / name, int(failure is not None))
            assert result.keys() == expected.keys(), name
            assert all(row["status"] == "PASS" for key, row in result.items() if key != failure), (name, result)
            if failure is None:
                for key, row in result.items():
                    n_full, n_cut, fingerprint = expected[key]
                    assert row["observed_sha256"] == row["expected_sha256"] == fingerprint, (name, key)
                    assert int(row["source_rows"]) == n_full, (name, key)
                    assert int(row["input_rows"]) == (n_full if scope == "archive" else n_cut), (name, key)
                    assert int(row["checked_rows"]) == n_cut, (name, key)
                    assert row["order_status"] == "PASS" and row["hash_status"] == "PASS", (name, key)
            else:
                row = result[failure]
                assert row["status"] == "STOP", (name, row)
                assert check is None or check(row), (name, row)
            print("PASS", name)

        run("actual_archive_path", original, lambda _: None)
        run("actual_cut_path", slice_, lambda _: None, scope="cut")

        def reorder_properties(data):
            h = data[independent.BOOKS["H"]]
            h["daily"][1] = dict(reversed(list(h["daily"][1].items())))
            key = independent.ORIGIN
            h["signals"][key] = dict(reversed(list(h["signals"][key].items())))

        run("json_row_properties_are_not_row_order", original, reorder_properties)

        def alter_excluded_value(data):
            r = data[independent.BOOKS["H"]]["daily"][-1]
            assert r["date"] == independent.TAIL
            r["nav_usd"] = "90000000"

        run("actual_key_cut_does_not_read_excluded_value", original, alter_excluded_value)

        def replace_last_with_excluded_key(data):
            r = data[independent.BOOKS["H"]]["daily"][-1]
            assert r["date"] == independent.CUTOFF
            r["date"] = independent.TAIL

        run("rejected_30_to_31_one_row_no_duplicate", slice_, replace_last_with_excluded_key,
            scope="cut", failure=("H", "daily"),
            check=lambda row: row["order_status"] == "STOP"
            and all(key in row["order_difference"] + row["reason"] for key in (independent.CUTOFF, independent.TAIL)))
        run("rejected_30_to_31_in_archive_duplicate", original, lambda data: (
            data[independent.BOOKS["H"]]["daily"][-2].__setitem__("date", independent.TAIL)
        ), failure=("H", "daily"), check=lambda row: row["order_status"] == "STOP")

        def reorder_batches(data):
            r = data[independent.BOOKS["B"]]["submitted"]
            r[0], r[1] = r[1], r[0]

        run("rejected_submitted_batch_order", original, reorder_batches, failure=("B", "submitted"),
            check=lambda row: row["order_status"] == "STOP" and row["hash_status"] == "STOP")

        def reorder_same_day_orders(data):
            items = data[independent.BOOKS["B"]]["submitted"][0][2]
            items[0], items[1] = items[1], items[0]

        run("rejected_submitted_same_day_order", original, reorder_same_day_orders, failure=("B", "submitted"),
            check=lambda row: row["order_status"] == "STOP" and row["hash_status"] == "STOP")

        def reorder_signal_dates(data):
            h = data[independent.BOOKS["H"]]
            h["signals"] = dict(reversed(list(h["signals"].items())))

        run("rejected_signal_order_with_matching_hash", original, reorder_signal_dates, failure=("H", "signals"),
            check=lambda row: row["order_status"] == "STOP" and row["hash_status"] == "PASS")

        def alter_money(data):
            d = data[independent.BOOKS["M"]]["daily"][1]
            d["nav_usd"] = format(Decimal(d["nav_usd"]) + Decimal("0.01"), "f")

        run("rejected_one_cent_money_difference", original, alter_money, failure=("M", "daily"),
            check=lambda row: row["order_status"] == "PASS" and row["hash_status"] == "STOP"
            and "nav_usd" in row["value_difference"])

        run("rejected_missing_daily_row", original,
            lambda data: data[independent.BOOKS["M"]]["daily"].pop(2),
            failure=("M", "daily"), check=lambda row: row["order_status"] == "STOP")

        malformed = copy.deepcopy(original)
        malformed[independent.BOOKS["H"]] = None
        bad_path = scratch / "malformed branch.json"
        bad_path.write_text(json.dumps({"branches": malformed}), encoding="utf-8")
        mix = consult(cli, bad_path, "archive", scratch / "malformed_branch", 1)
        assert mix.keys() == expected.keys()
        assert all(row["status"] == ("STOP" if book == "H" else "PASS")
                   for (book, _), row in mix.items())
        print("PASS malformed H preserves independent B and M coverage")

        existing = scratch / "actual_archive_path"
        before = {p.name: p.read_bytes() for p in existing.iterdir()}
        proc = subprocess.run([sys.executable, "-I", "-B", str(cli), "--tables", str(bad_path),
                               "--out", str(existing)], text=True, capture_output=True)
        assert proc.returncode != 0
        assert before == {p.name: p.read_bytes() for p in existing.iterdir()}
        print("PASS existing report not overwritten by unsuccessful retry")

    print("PASS 13 independent CLI probes, including a matching hash with wrong row order")


if __name__ == "__main__":
    main()
