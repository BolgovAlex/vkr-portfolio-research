"""Подмена формы строки после расчета"""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


MODULE = Path(__file__).resolve().parents[1]
DAY = "2020-01-31"
SID = "CUSIP.018802108"
ROW = f"M,{DAY},{SID},CELL,0"


def verify(root, calculated):
    with TemporaryDirectory() as temp:
        work = Path(temp)
        for day in ("2019-12-31", DAY):
            shutil.copytree(calculated / day, work / day)
        january = work / DAY / "targets.csv"
        original = january.read_bytes()
        for replacement, reason in ((ROW + ",UNEXPECTED", "число полей"), (ROW[:-1] + "1/0", "target_shares")):
            new = original.replace((ROW + "\n").encode(), (replacement + "\n").encode())
            assert new != original, "нет проверяемого ключа"
            january.write_bytes(new)
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(MODULE / "check.py"), str(root), str(work)],
                capture_output=True, encoding="utf-8", check=False,
            )
            assert result.returncode == 1, (result.stdout, result.stderr)
            assert result.stderr.startswith("STOP") and SID in result.stderr and reason in result.stderr, result.stderr
            print(result.stderr.strip())
    print("PASS corrupted result rows rejected")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("calculated", type=Path)
    args = cli.parse_args()
    verify(args.root, args.calculated)
