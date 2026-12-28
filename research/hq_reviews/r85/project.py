"""Штаб выдает Sol 2 и Sol 3 только ключи сигнальных отметок"""
import csv
from hashlib import sha256
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
MARKS = HERE.parent / "r82/shared/marks.csv"
KEY = ("year", "signal", "security_id", "ordinal")


def project(out):
    if sha256(MARKS.read_bytes()).hexdigest() != "4cd130451ce73330a3a60498aaa2d1aa01e0ca1a7ef1ef3500fc469ddd24d4b9":
        raise ValueError("изменились входы R82")
    epochs = {}
    seen = set()
    with MARKS.open(encoding="utf-8", newline="") as src:
        items = []
        for record in csv.DictReader(src):
            row = tuple(record[col] for col in KEY)
            if row[:3] in seen or row[0] not in ("2019", "2021"):
                raise ValueError(row)
            seen.add(row[:3])
            if row[3]:
                epochs.setdefault(row[:2], []).append(int(row[3]))
            items.append(row)
    if len(epochs) != 24 or any(sorted(v) != list(range(1, 17)) for v in epochs.values()):
        raise ValueError("неполный набор сигналов")
    with out.open("x", encoding="utf-8", newline="") as dst:
        writer = csv.writer(dst, lineterminator="\n")
        writer.writerow(KEY)
        writer.writerows(items)


if __name__ == "__main__":
    project(Path(sys.argv[1]))
