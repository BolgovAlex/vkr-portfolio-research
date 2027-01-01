"""Панель R158 только до открытия исходов"""

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r158 import feed
from r158.results.astra.api import frontier
from r158.results.astra.checks import check_signal
from r158.results.astra.report import section


def summarize(rows):
    feed.require(len(rows) == 270 and sum(s["ready"] for s in rows) == 205, "Календарь")
    verified = Counter()
    for s, day, end in zip(rows, feed.DAYS[:-1], feed.DAYS[1:], strict=True):
        feed.require((s["day"], s["end"]) == (day, end) and s["t"] == 0.001
                     and not {"actual", "net"}.intersection(s), "Вход без последующих исходов")
        verified.update(check_signal(s))
    counts = frontier(rows)
    feed.require(all(counts[k] == v for k, v in verified.items())
                 and counts["floor"] + counts["chord"] <= counts["optional"] <= 205
                 and counts["boosted"] <= counts["optional"] - counts["floor"],
                 "Согласование счетчиков")
    return {"result": counts}


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    try:
        rows = feed.panel(Path(data))
        result = summarize(rows)
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError, StopIteration):
        (out / "summary.json").write_text('{"result": {}, "status": "STOP"}\n', encoding="utf-8")
        (out / "section.md").write_text(
            "STOP - нарушение входа или проверки границ, вывод UNKNOWN\n", encoding="utf-8")
        raise SystemExit("STOP") from None
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
