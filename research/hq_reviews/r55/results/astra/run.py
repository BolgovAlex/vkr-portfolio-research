"""R55 Astra - создание воспроизводимых результатов в новой папке"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from account import FEES, PAIRS, SCOPE, load_books
from effects import DELTA, text
from plot import chart
from report import tables


def run(root, dest):
    books = load_books(root)
    result = tables(books)
    svg = chart(books, result)
    summary = dict(scope=SCOPE, market="US", fee_bp=list(FEES), pairs=list(PAIRS),
                   monthly_delta_bp=text(DELTA), fixed_all_through_bp=str(min(b.cap for b in books.values())),
                   fixed_by_model_bp={m: str(b.cap) for m, b in books.items()},
                   observations_months=2, block_months=6, bootstrap="NOT_RUN",
                   third_package="PREPARATION_ONLY", submission="STOP", continuation="STOP",
                   market_execution="UNKNOWN", actual_credit="UNKNOWN", spendable_cash="UNKNOWN",
                   order_book="UNKNOWN", annual_risk="UNKNOWN", s01_winner="UNKNOWN")
    dest.mkdir(parents=True, exist_ok=False)
    for name, rows in result.items():
        with (dest / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (dest / "threshold.svg").write_text(svg, encoding="utf-8")
    (dest / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    hashes = [f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(dest.iterdir())]
    (dest / "sha256.txt").write_text("".join(hashes), encoding="utf-8")


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
