"""Сборка счетчиков только по базовым сигналам R161"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r161 import feed
from r161.results.astra.api import agreement
from r161.results.astra.report import section


def _either(h, b):
    if "YES" in (h, b):
        return "YES"
    return "NO" if h == b == "NO" else "UNKNOWN"


def _details(rows, result) -> dict:
    labels = ("YES", "NO", "UNKNOWN")
    no_choice = dict.fromkeys(labels, 0)
    # Строка - U, столбец - подходит ли хотя бы один из XH и XB
    compatible = {k: dict.fromkeys(labels, 0) for k in labels}
    for s in rows:
        if not s["choice"]:
            no_choice[s["status"]] += 1
        elif s["status"] == "YES":
            u, h, b = (feed.classify(s["regrets"][k]) for k in ("U", "XH", "XB"))
            compatible[u][_either(h, b)] += 1

    # Независимая сверка по концам интервала и готовой метке сигнала
    active = [s for s in rows if s["choice"]]
    feed.require(len(active) == result["choice"], "STOP выбор")
    for k in labels:
        feed.require(result["all_status"][k] == sum(s["status"] == k for s in rows),
                     "STOP календарь")
        feed.require(result["choice_status"][k] == sum(s["status"] == k for s in active),
                     "STOP статусы")
    feed.require(result["choice_status"]["YES"] == sum(s["bound"][1] <= feed.DELTA
                                                        for s in active), "STOP допуск")
    feed.require(result["neither"] == sum(v["NO"] for v in compatible.values()),
                 "STOP пересечение")
    return dict(no_choice=no_choice, compatible=compatible)


def main(root, out, data):
    feed.require(Path(__file__).resolve().parents[5] == root.resolve(), "STOP корень")
    out.mkdir(parents=True, exist_ok=False)
    try:
        rows = feed.panel(Path(data))
        feed.require(all(not s["rho_pct"] and not s["slip_bp"] and
                         "net" not in s and "actual" not in s for s in rows), "STOP режим")
        result = agreement(rows)
        report = dict(result=result, details=_details(rows, result))
        page = section(report)
    except (ValueError, OSError) as exc:
        status = "UNKNOWN" if "UNKNOWN" in str(exc) else "STOP"
        report = dict(result=None, status=status)
        page = f"### {status}\n\nПолная сводка базовых сигналов не подтверждена"
    (out / "summary.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(page.strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
