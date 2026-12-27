"""Перечень ключей без цен для проверки полноты на входе"""
import csv
from hashlib import sha256
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
FIELDS = "year signal date security_id ordinal event_rows".split()


def project(dest):
    proofs = {path: h for h, path in (line.split("  ", 1) for line in
              (HQ / "r82/sol_4.sha256").read_text().splitlines())}
    dest.mkdir()
    for year in ("2019", "2021"):
        source = HQ / f"r80/panel/closes_{year}.csv"
        if sha256(source.read_bytes()).hexdigest() != proofs[str(source.relative_to(HQ.parents[1]))]:
            raise ValueError(source.name)
        target = dest / f"keys_{year}.csv"
        with source.open(newline="") as src, target.open("x", encoding="utf-8", newline="") as f:
            out = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
            out.writeheader()
            seen = set()
            for row in csv.DictReader(src):
                key = row["date"], row["security_id"]
                if row["year"] != year or key in seen or not row["signal"] < row["date"]:
                    raise ValueError(key)
                seen.add(key)
                out.writerow({k: row[k] for k in FIELDS})
            if len({d for d, _ in seen}) != 252:
                raise ValueError(year)
        print(year, len(seen), "keys")


if __name__ == "__main__":
    project(Path(sys.argv[1]))
