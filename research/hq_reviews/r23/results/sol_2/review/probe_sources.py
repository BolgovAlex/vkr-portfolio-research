"""Повтор выпуска STOP с недостающим закрепленным архивом."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("cache", type=Path)
    args = parser.parse_args()
    role = args.repo / "research/hq_reviews/r23/results/sol_2"
    control = json.loads((role / "checks/missing_archive.json").read_bytes())
    with tempfile.TemporaryDirectory() as work:
        scratch = Path(work)
        cache = scratch / "cache"
        cache.mkdir()
        for symbol in ("AMZN", "MSFT"):
            name = f"{symbol}.zip"
            (cache / name).symlink_to(args.cache.resolve() / name)
        attempt = scratch / "attempt"
        result = subprocess.run([sys.executable, "-I", "-S", "-B", role / "verify.py", "first", cache, attempt],
                                stdout=subprocess.DEVNULL, check=False)
        assert result.returncode == control["control"]["exit_code"] == 1
        receipt = json.loads((attempt / "attempt.json").read_bytes())
        assert receipt["missing_symbols"] == ["INTC"] and receipt["status"] == "STOP"
        assert receipt["output_status"] == control["output_status"]
        output = attempt / "output"
        hashes = {x.name: sha256(x.read_bytes()).hexdigest() for x in output.iterdir()}
        assert hashes == control["control"]["output_sha256"]
        with (output / "fills.csv").open(newline="") as stopped, (role / "output/fills.csv").open(newline="") as full:
            rows, baseline = list(csv.DictReader(stopped)), list(csv.DictReader(full))
        assert len(rows) == len(baseline) == 2592
        assert [x["case_id"] for x in rows] == [x["case_id"] for x in baseline]
        affected = [row for row in rows if row["case_id"].startswith("INTC-")]
        assert len(affected) == 864 and all(r["status"] == "UNKNOWN" and r["reason"] == "SIGNAL" and not r["gross_usd"]
                                            for r in affected)
        assert all(got == expected for got, expected in zip(rows, baseline) if not got["case_id"].startswith("INTC-"))
    print("PASS verified-source missing ZIP gives STOP, 864 UNKNOWN SIGNAL, all other 1728 fills unchanged, five STOP hashes match")


if __name__ == "__main__":
    main()
