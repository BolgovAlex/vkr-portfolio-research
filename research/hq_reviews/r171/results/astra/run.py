"""Проверка по готовым сигналам и независимый подсчет основной подгруппы"""

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r171 import feed
from r171.results.astra.api import certify


def _primary(rows, counts):
    """Без масок и готового признака omit, прямо по дробным позициям H"""
    totals = dict(omitted_breach=0, subgroup=0, subgroup_ok=0, subgroup_stop=0, subgroup_unknown=0)
    for row in rows:
        if not row["ready"]:
            continue
        book = row["books"]["H"]
        p = book["chosen"]
        if not any(p):
            continue
        i = max(range(len(p)), key=p.__getitem__)
        omitted = tuple(feed.ZERO if k == i else x for k, x in enumerate(p))

        def safe(u):
            state: dict[str, Any] = feed.previous.partial(book, u)
            risk = feed.previous.risk(row["paths"], state["y"]) + state["fee"]
            return risk <= feed.BUDGET

        if not safe(omitted):
            totals["omitted_breach"] += 1
            if safe((feed.ZERO,) * len(p)) and safe(p):
                totals["subgroup"] += 1
                status = book["route"]["status"]
                if status in ("BASE", "ROUTE"):
                    totals["subgroup_ok"] += 1
                elif status == "UNKNOWN":
                    totals["subgroup_unknown"] += 1
                else:
                    totals["subgroup_stop"] += 1
    feed.require(all(counts[k] == v for k, v in totals.items()), "STOP - основная проверка")


def main(root, out, data):
    feed.require(root.resolve() == Path(__file__).resolve().parents[5], "Корень копии")
    rows = feed.panel(Path(data))
    result = certify(rows)
    _primary(rows, result["H"])
    for counts in result.values():
        feed.require(
            counts["active"] == 205 == counts["certified"] + counts["stop"] + counts["unknown"],
            "STOP - охват",
        )
    out.mkdir(parents=True, exist_ok=False)
    text = json.dumps({"result": result}, indent=2, allow_nan=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main(*map(Path, sys.argv[1:]))
    except Exception:
        raise SystemExit("STOP - не удалось подтвердить порядок покупок") from None
