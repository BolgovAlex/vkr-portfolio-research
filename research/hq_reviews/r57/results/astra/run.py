"""R57 Astra - эмпирический раздел и воспроизводимые таблицы"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from chapter import defense, figure, section
from observed import DATES, DELTA, FEES, MODES, PAIRS, SCOPE, effects, levels, read_inputs, sensitivity, text
from regions import unknown_tables


def run(root, dest):
    accounts = levels(read_inputs(root))
    data, factors = effects(accounts)
    tables = dict(levels=list(accounts.values()), effects=data, sensitivity=list(sensitivity(factors)))
    tables.update(unknown_tables(factors))
    summary = dict(scope=SCOPE, market="US", dates=DATES, fee_bp=FEES, mode=MODES, pairs=PAIRS,
                   delta_bp=text(DELTA), funding="FIXED", missing_cell="UNKNOWN", z="UNKNOWN",
                   significance="UNKNOWN", selected_strategy="UNKNOWN", bootstrap="NOT_RUN",
                   execution="UNKNOWN", actual_credit="UNKNOWN", spendability="UNKNOWN",
                   submission="STOP", continuation="STOP", new_orders=0, new_executions=0)
    docs = {"section.md": section(tables), "figure.svg": figure(tables), "defense.md": defense(tables),
            "summary.json": json.dumps(summary, indent=2) + "\n"}
    dest.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (dest / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    for name, content in docs.items():
        (dest / name).write_text(content, encoding="utf-8", newline="\n")
    hashes = [f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(dest.iterdir())]
    (dest / "sha256.txt").write_text("".join(hashes), encoding="utf-8")


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
