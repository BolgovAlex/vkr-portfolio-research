"""Подмена январского источника с сохранением декабрьской подготовки"""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


MODULE = Path(__file__).resolve().parents[1]
FIRST = "2019-12-31"
NEXT = "2020-01-31"
R21 = "research/hq_reviews/r21/market"
OPISI = ("research/hq_reviews/r20/prefix_files.csv", f"{R21}/manifest.csv")
EXPECTED = {"state.csv", "holdings.csv", "marks.csv", "forecast.json", "faces.json"}


def verify(root, prepared):
    manifest = json.loads((MODULE / "manifest.json").read_bytes())
    with TemporaryDirectory() as temp:
        work = Path(temp)
        source = work / "source"
        for path in (*manifest["input_files_sha256"], *OPISI):
            target = source / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / path, target)
        corrupted = source / R21 / NEXT / "forecast.json"
        with corrupted.open("ab") as stream:
            stream.write(b"\n")
        out = work / "out"
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(MODULE / "prepare.py"), str(source), str(out)],
            capture_output=True, encoding="utf-8", check=False,
        )
        assert result.returncode == 1, (result.stdout, result.stderr)
        assert NEXT in result.stderr and "forecast.json" in result.stderr and "SHA-256" in result.stderr, result.stderr
        assert {p.name for p in out.iterdir()} == {FIRST}
        assert {p.name for p in (out / FIRST).iterdir()} == EXPECTED
        for name in sorted(EXPECTED):
            assert (out / FIRST / name).read_bytes() == (prepared / FIRST / name).read_bytes(), name
        print(result.stderr.strip())
        print(f"PASS {FIRST} all 5 prepared files byte-identical; {NEXT} rejected")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("prepared", type=Path)
    args = cli.parse_args()
    verify(args.root, args.prepared)
