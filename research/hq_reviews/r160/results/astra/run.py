"""Сборка открытых результатов шести TEST"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r160 import feed
from r160.results.astra.api import choose
from r160.results.astra.report import section


def evaluate(s):
    try:
        return choose(s)
    except ValueError as exc:
        status = str(exc).split()[0]
        if status not in {"STOP", "UNKNOWN"}:
            raise
        return {"status": status}


def main(root, out):
    if root.resolve() != Path(__file__).resolve().parents[5]:
        raise ValueError("STOP корень")
    books = feed.cases()
    results = {s.name: evaluate(s) for s in books}
    page = section(books, results)
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(
        json.dumps({"result": results}, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(page.strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
