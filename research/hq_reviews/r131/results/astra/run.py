"""Выпуск агрегатов Astra. Прогнозы и исходы не сохраняются"""

import csv
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from threadpoolctl import threadpool_limits

from r131 import feed
from r131.results.astra import evaluate, report


def analyze(root):
    # До полного завершения прогноза итератор следующих закрытий не создается
    forecasts, dates, errors = evaluate.freeze(feed.school(root))
    if len(dates) != len(feed.DAYS):
        raise ValueError("Неполная шкала прогнозов")
    scores = evaluate.match(forecasts, dates, errors, feed.outcomes(root))
    return report.build(dates, forecasts, errors, scores)


def write(out, summary, tables, chapter):
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if rows:
            with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
                w.writeheader()
                w.writerows(rows)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                      encoding="utf-8")
    (out / "section.md").write_text(chapter, encoding="utf-8")


def main(repo, out, data):
    if repo.resolve() != Path(__file__).resolve().parents[5] or out.exists():
        raise ValueError("Требуются корень копии и новый каталог")
    if any(os.getenv(v) != "1" for v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS",
                                         "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")):
        raise ValueError("Требуется один поток вычислительных библиотек")
    with threadpool_limits(limits=1):
        try:
            result = analyze(data)
        except (ValueError, KeyError, OSError) as exc:
            write(out, {"status": "STOP", "reason": type(exc).__name__}, {},
                  "## STOP\n\nНарушена целостность потока или расчета, сравнение UNKNOWN\n")
            raise
    write(out, *result)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
