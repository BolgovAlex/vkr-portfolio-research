"""Воспроизвести агрегаты дневного покрытия S04 из описи R127"""

import csv
import json
import sys
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from itertools import groupby
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from study import calculate


TASK = Path("research/hq_reviews/r127")
BASE = "0ae60260b9727747c706cb16691db4ab6fca12e6"


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def counts(rows):
    return {key: sum(row[key] for row in rows) for key in rows[0] if key not in ("day", "coverage")}


def by_year(rows):
    years = []
    for year, group in groupby(rows, key=lambda row: row["day"][:4]):
        days = list(group)
        years.append({
            "year": year,
            "sessions": len(days),
            "assignment_sessions": sum(row["assignment_issue_days"] > 0 for row in days),
            "daily_sessions": sum(row["daily_issue_days"] > 0 for row in days),
            "sessions_without_supply": sum(row["coverage"] == "NO_S04_SUPPLY" for row in days),
            **counts(days),
        })
    return years


def decimal_text(value):
    return f"{Decimal(value.numerator) / Decimal(value.denominator):.6f}"


def summarize(data, manifest):
    rows = data["rows"]
    sums = counts(rows)
    coverage = Counter(row["coverage"] for row in rows)
    diffs = data["differences"]
    delta_stats = {"mean_abs_usd": "UNKNOWN", "mean_abs_percent_of_previous": "UNKNOWN"}
    if diffs:
        delta_stats = {
            "mean_abs_usd": decimal_text(sum(usd for usd, _ in diffs) / len(diffs)),
            "mean_abs_percent_of_previous": decimal_text(100 * sum(relative for _, relative in diffs) / len(diffs)),
        }
    return {
        "base": BASE,
        "public_manifest_sha256": manifest,
        "sessions": len(rows),
        "first_session": rows[0]["day"],
        "last_session": rows[-1]["day"],
        "first_conditional_session": next((row["day"] for row in rows if row["daily_issue_days"]), "UNKNOWN"),
        "assignment_sessions": sum(row["assignment_issue_days"] > 0 for row in rows),
        "daily_sessions": coverage["CONDITIONAL_ONLY"],
        "added_sessions": sum(row["daily_issue_days"] > 0 and row["assignment_issue_days"] == 0 for row in rows),
        "lost_sessions": sum(row["assignment_issue_days"] > 0 and row["daily_issue_days"] == 0 for row in rows),
        "no_supply_sessions": coverage["NO_S04_SUPPLY"],
        "local_no_rows_sessions": coverage["LOCAL_NO_ROWS"],
        "local_no_price_sessions": coverage["LOCAL_NO_PRICE"],
        "shared_boundary_sessions": sum(row["boundary_two_anchors"] > 0 for row in rows),
        "boundary_comparable": sums["boundary_equal"] + sums["boundary_different"],
        "difference_over_one_cent": sum(usd * 100 > 1 for usd, _ in diffs),
        "difference_at_most_one_cent": sum(usd * 100 <= 1 for usd, _ in diffs),
        **delta_stats, **sums,
        "path_checks": {
            name: data["path_checks"][name]
            for name in ("groups", "assigned", "without_assignment", "complete_dates", "incomplete_dates", "missing_right_edge")
        },
        "path_price_reasons": dict(data["reasons"]),
        "example": data["example"],
        "strict_time_control": data["strict_time_control"],
        "historical_availability": "UNKNOWN",
        "trading_status": "UNKNOWN",
        "market_use": "STOP",
    }


def section(s):
    example = s["example"]
    base = s["path_price_reasons"].get("UNKNOWN_BASIS", 0)
    missing = s["path_price_reasons"].get("MISSING_ARCHIVE_BAR", 0)
    dates = s["path_checks"]
    mean_usd = s["mean_abs_usd"].replace(".", ",")
    mean_relative = s["mean_abs_percent_of_previous"].replace(".", ",")
    example_text = "Условный пример переноса имеет статус UNKNOWN"
    if example.get("transfer_one_share") == "STOP":
        example_text = (
            f"В реальном контрольном случае для одной условной акции по якорю {example['previous_anchor']} "
            f"номинальная оценка есть на закрытии {example['last_close_before_boundary']} и на правом краю "
            f"{example['shared_session']}. На этой же сессии якорь {example['next_anchor']} дает другой "
            "допустимый записанный номинал. Общая база единиц остается UNKNOWN, "
            "перенос одной акции в шкалу нового якоря останавливается со статусом STOP. "
            "Возврат двух условных цен совпал при чтении только блоков до границы архивного запроса"
        )
    return f"""# Что дневной слой добавляет к назначенным оценкам S04

Проверены {s["sessions"]} сессии XNYS с {s["first_session"]} по {s["last_session"]}. Ключ оценки состоит из якоря, выпуска и сессии. Путь начинается в первой сессии после сигнала и включает первую сессию после следующего месячного закрытия с общим пределом 31.12.2021. На первой сессии цена пути сверяется с назначением того же якоря

| Мера покрытия | Только назначения | Дневной слой | Прирост |
| --- | ---: | ---: | ---: |
| Сессии хотя бы с одной условной ценой | {s["assignment_sessions"]} | {s["daily_sessions"]} | {s["added_sessions"]} |
| Разные пары выпуск и сессия | {s["assignment_issue_days"]} | {s["daily_issue_days"]} | {s["added_issue_days"]} |

У всех {dates.get("complete_dates", 0)} из {dates.get("groups", 0)} путей есть строки на каждой ожидаемой дате. Из {s["path_records"]} строк пути условный номинал известен у {s["daily_anchor_issue_days"]}. У {base} отсутствует подтвержденная ценовая база, у {missing} отсутствует пригодная архивная отметка. Эти локальные пропуски остаются UNKNOWN. Еще {s["no_supply_sessions"]} сессий лежат до начала поставки S04, первая условная оценка относится к {s["first_conditional_session"]}

На {s["shared_boundary_sessions"]} стыках у {s["boundary_two_anchors"]} пар выпуск и сессия сохранились оба соседних якоря. Есть {s["boundary_comparable"]} численно сопоставимых пар, из них {s["boundary_equal"]} равны и {s["boundary_different"]} различаются. У {s["boundary_noncomparable"]} сравнение неизвестно. Для различающихся пар среднее абсолютное расхождение составляет {mean_usd} USD или {mean_relative}% от старого номинала в среднем по парам. В {s["difference_at_most_one_cent"]} случаях расхождение не превышает одного цента, в {s["difference_over_one_cent"]} превышает. Это диагностика записанных значений в двух базах

На повторяющихся ключах замена старого якоря новым изменила бы число у {s["boundary_different"]} пар. Потерь известных оценок и превращений UNKNOWN в число при такой перезаписи {s["overwrite_removes_known"] + s["overwrite_adds_unsupported"]}. На стыках двух покрытых якорей еще у {s["known_old_without_new_row"]} ключей условная цена есть только на старой стороне при отсутствии записи на новой, у {s["known_new_without_old_row"]} - только на новой при отсутствии старой записи. Использование соседнего якоря для этих ключей создало бы цену для отсутствующей строки

{example_text}

Историческая доступность версии, торговый статус и исполнение остаются UNKNOWN. Позднее получение статуса или версии после условной границы не проходит проверку времени. Результат ограничен архивными номиналами S04 на покрытом составе, применение к рыночному счету имеет статус STOP
"""


def main(repo, output, private_root):
    data = calculate(private_root)
    manifest = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    report = summarize(data, manifest)
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "calendar.csv", data["rows"])
    write_csv(output / "annual.csv", by_year(data["rows"]))
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(report), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python3 -I -B run.py REPO OUTPUT R127_DATA")
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    except OSError:
        raise SystemExit("STOP - нет доступа к файлам задачи или каталогу результата") from None
    except ValueError as error:
        raise SystemExit(f"STOP - {error}") from None
