"""Проверки отказа до формирования результатов на поврежденных копиях"""
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent


def run(source):
    checks = []
    for case in ("missing_symbol", "duplicate_case", "limit_change", "snapshot_hash", "single_symbol"):
        with tempfile.TemporaryDirectory() as work:
            folder, out = Path(work)/"input", Path(work)/"result"
            args = []
            if case == "single_symbol":
                shutil.copytree(source/"AMZN", folder/"AMZN")
                args = ["--symbol", "AMZN"]
            else:
                shutil.copytree(source, folder)
            if case == "missing_symbol":
                (folder/"MSFT").rename(Path(work)/"MSFT")
            elif case == "snapshot_hash":
                p = folder/"INTC"/"snapshots.jsonl"
                p.write_bytes(p.read_bytes()+b"\n")
            elif case in ("duplicate_case", "limit_change"):
                p = folder/"AMZN"/"orders.csv"
                with p.open(encoding="utf-8", newline="") as stream:
                    lines = list(csv.reader(stream))
                if case == "duplicate_case":
                    lines[-1] = lines[1]
                else:
                    lines[2][-1] = str(int(lines[2][-1])+100)
                with p.open("w", encoding="utf-8", newline="") as stream:
                    csv.writer(stream, lineterminator="\n").writerows(lines)
            child = subprocess.run([sys.executable, "-I", "-S", "-B", ROOT/"run.py", folder, out, *args],
                                   capture_output=True, text=True)
            if child.returncode != 2:
                raise RuntimeError(case)
            if args:
                manifest = json.loads((out/"manifest.json").read_bytes())
                if (manifest["status"], manifest["cases"], manifest["missing_symbols"]) != (
                        "STOP", 864, ["INTC", "MSFT"]):
                    raise RuntimeError(case)
                reason = "AMZN only, incomplete release"
            else:
                reason = json.loads((out/"stop.json").read_bytes())["reason"]
                if (out/"fills.csv").exists() or ("SHA-256" not in reason and case != "missing_symbol"):
                    raise RuntimeError(case)
            checks.append(dict(case=case, code=2, reason=reason))
    return checks


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), indent=2, sort_keys=True))
