"""Базовые условия R163, одна панель без выгрузки строк"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r163 import feed
from r163.results.astra.api import capacity
from r163.results.astra.report import section


def _verify(rows, result):
    # Независимая форма потребности через выручку и остаток после расчетов
    for f in feed.FEES:
        for book in feed.BOOKS:
            entries = [r["books"][book] for r in rows]
            previous = {mode: 0 for mode in ("sym", "box")}
            for rho in feed.GRID:
                states = result[str(f)][book][str(rho)]
                for mode, prices in (("sym", feed.SYM), ("box", (feed.BUY, feed.HOT))):
                    # Для BOX исходная цена уже учтена монотонностью по покупкам
                    need = 0.0
                    for e in entries:
                        for price in prices:
                            p = e["points"][f, price]
                            d = (1 - rho / 100) * p["proceeds"] - p["A"] * (1 - e["weight"])
                            need = max(need, e["base"][f] * d)
                    flags = states[mode]
                    feed.require(flags == [feed.funded(need, u) for u in feed.GRID],
                                 "STOP баланс расчетов")
                    feed.require(flags[0] and flags == sorted(flags, reverse=True)
                                 and previous[mode] <= sum(flags), "STOP монотонность")
                    previous[mode] = sum(flags)
                feed.require(sum(states["box"]) <= sum(states["sym"]), "STOP вложение")
            feed.require(all(result[str(f)][book]["100"]["box"]), "STOP полный зачет")


def main(root, out, data):
    feed.require(root.resolve() == Path(__file__).resolve().parents[5], "STOP корень")
    out.mkdir(parents=True, exist_ok=False)
    try:
        rows = feed.panel(Path(data))
        result = capacity(rows)
        _verify(rows, result)
        report = {"result": result}
        page = section(result)
    except (ValueError, OSError) as exc:
        status = "UNKNOWN" if "UNKNOWN" in str(exc) else "STOP"
        report = dict(result=None, status=status)
        page = f"### {status}\n\nНе подтверждена полная проверка финансирования"
    (out / "summary.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(page.strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
