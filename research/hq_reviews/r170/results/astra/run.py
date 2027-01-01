"""Проверка готовых предложений на сигналах R170 без исходов"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r170 import feed
from r170.results.astra.api import certify


def _check_counts(rows, result):
    for key, stats in result.items():
        books = [r["books"][key] for r in rows if r["ready"]]
        passed = [b for b in books if b["chosen"] is not None]
        positive = sum(
            b["prop_risk"] > feed.BUDGET and sum(b["chosen"]) > 0 for b in passed
        )
        none = sum(b["P"] == 0 for b in passed)
        full = sum(b["U"] == b["P"] > 0 for b in passed)
        waiting = sum(b["U"] == 0 < b["P"] for b in passed)
        feed.require(
            len(books) == stats["active"] == 205 and positive == stats["positive"]
            and len(passed) == none + full + waiting + stats["staged"]
            and stats["stop"] == stats["dual_stop"] + stats["forced_stop"],
            "STOP - сверка счетчиков",
        )
        print(key, dict(no_buy=none, full=full, waiting=waiting, staged=stats["staged"]))


def main(root, out, data):
    feed.require(root.resolve() == Path(__file__).resolve().parents[5], "Корень копии")
    rows = feed.panel(Path(data))
    result = certify(rows)
    _check_counts(rows, result)
    out.mkdir(parents=True, exist_ok=False)
    text = json.dumps({"result": result}, indent=2, allow_nan=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
