"""Воспроизведение результатов Sol 2 из утвержденной описи R124"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FIELDS, tape
from study import EXAMPLE_DAY, FIRST_SIGNAL, LAST_SIGNAL, STATES, calculate


BASE = "114dcdf53a891c2d0795091e985fd3c07a99e99f"
TASK = Path("research/hq_reviews/r124")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: "UNKNOWN" if value is None else value for key, value in row.items()})


def flat(row):
    values = row["values"]
    return {
        "day": row["day"],
        "ticker": row["ticker"],
        "state": row["state"],
        "observed": row["observed"],
        **{field: None if values is None else values[field] for field in FIELDS},
    }


def describe(data, manifest):
    windows = data["windows"]
    changed = [row for row in windows if row["aapl_changed_rows"]]
    return {
        "base": BASE,
        "input_manifest_sha256": manifest,
        "signal_count": len(windows),
        "first_signal": windows[0],
        "last_signal": windows[-1],
        "feature_month_count": len(data["feature_days"]),
        "feature_month_start": data["feature_days"][0],
        "feature_month_end": data["feature_days"][-1],
        "read_month_blocks": data["month_blocks"],
        "aapl_field_day": EXAMPLE_DAY,
        "aapl_fields_from_early": data["aapl_patch"],
        "aapl_changed_signals": [row["asof"] for row in changed],
        "aapl_changed_rows_total": sum(row["aapl_changed_rows"] for row in changed),
        "aapl_first_unchanged_after_patch": next(
            row["asof"] for row in windows if row["asof"] > changed[0]["asof"] and not row["aapl_changed_rows"]
        ),
        "mbi_entry": [{key: value for key, value in row.items() if key != "values"} for row in data["mbi_entry"]],
        "mbi_first_window_with_member": next(
            row["asof"] for row in windows if row["mbi_outside"] < row["months"]
        ),
        "month_counts": {
            ticker: {
                state: sum(
                    row["months"] for row in data["periods"] if row["ticker"] == ticker and row["state"] == state
                )
                for state in STATES
            }
            for ticker in ("AAPL", "MBI")
        },
        "reentry": data["hum_reentry"],
        "historical_availability": "UNKNOWN",
        "training_labels": "UNKNOWN",
        "execution_price": "UNKNOWN",
        "market_use": "STOP",
    }


def section(data, report):
    windows = data["windows"]
    first = windows[0]
    mbi = report["month_counts"]["MBI"]
    gap = report["reentry"]
    missing_after_return = ", ".join(gap["missing_fields_at_return"])
    table = "\n".join(
        f'| {row["asof"]} | {row["first_day"]} / {row["last_day"]} | '
        f'{row["aapl_full"]} / {row["aapl_with_early_full"]} | {row["mbi_outside"]} |'
        for row in [*windows[:3], windows[-1]]
    )
    return f"""# Предыстория архивной метки на дату решения

Для {report["signal_count"]} дат решений от {first["asof"]} до {windows[-1]["asof"]} переданы окна по 60 последовательных месячных закрытий. Для сигнала в месяце t берутся закрытия от t-61 до t-2 включительно. Месяц t-1 уже завершен к сигналу и исключен из признаков этого окна. В окнах использовано {report["feature_month_count"]} различных месячных срезов признаков. В пакетном проходе каждый нужный блок прочитан один раз и переиспользован в соседних окнах

| Сигнал | Первое / последнее закрытие в окне | Полных месяцев AAPL до / после дополнения | Месяцев без MBI в составе |
| --- | --- | ---: | ---: |
{table}

Для AAPL на {report["aapl_field_day"]} архивное закрытие отмечено, в базе известны 8 из 11 полей. Допущенный ранний слой дает относительный объем {str(data["aapl_patch"]["relative_volume_20"]).replace(".", ",")}, годовую волатильность Parkinson {str(data["aapl_patch"]["parkinson_21_annualized"]).replace(".", ",")} и ATR к цене {str(data["aapl_patch"]["atr_14_pct"]).replace(".", ",")}. Одна строка из 60 переходит из PARTIAL в FULL. Число полных месяцев растет с {first["aapl_full"]} до {first["aapl_with_early_full"]}, число частичных снижается с {first["aapl_partial"]} до {first["aapl_with_early_partial"]}. На {report["aapl_first_unchanged_after_patch"]} эта строка выходит из окна

MBI присутствует на сигнальном закрытии {first["asof"]} со всеми 11 полями и отсутствует в каждом из 60 месяцев предыстории на эту дату. Первое окно с ее строкой получается для сигнала {report["mbi_first_window_with_member"]}. Среди {report["feature_month_count"]} различных закрытий признаков MBI отсутствует в составе на {mbi["OUTSIDE"]}, на {mbi["PARTIAL"]} имеет часть полей, на {mbi["EMPTY"]} входит в состав со всеми полями UNKNOWN и на {mbi["FULL"]} имеет все поля. Например, в ноябре и декабре 1999 MBI есть в составе со всеми полями UNKNOWN. Границы остальных интервалов указаны в periods.csv

В первом окне метка {gap["ticker"]} присутствует на {gap["last_seen"]}, выпадает из состава на {gap["outside_months"]} месяца с {gap["first_outside"]} по {gap["last_outside"]} включительно и возвращается {gap["returned"]}. В строке возврата неизвестно поле {missing_after_return}. Тождество выпуска и причина разрыва остаются UNKNOWN

Расчет относится к версии состава S03 и 11 заранее зафиксированным полям. OUTSIDE означает отсутствие строки в составе, EMPTY означает строку с 11 неизвестными полями. Историческая доступность версии признаков, метки обучения и исполнимые цены остаются UNKNOWN. Применение слоя к торговым решениям имеет статус STOP
"""


def main(repo, output):
    task = repo / TASK
    shared = task / "shared"
    dates = [row["day"] for row in tape.read(shared / "dates.csv") if row["day"] <= LAST_SIGNAL]
    data = calculate(dates, shared)
    windows = data["windows"]
    if windows[-1]["asof"] != LAST_SIGNAL or len(windows) != 300:
        raise ValueError("Для публикации требуется ровно 300 сигналов R124")

    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "windows.csv", windows)
    write_csv(output / "periods.csv", data["periods"])
    write_csv(output / "first_history.csv", [flat(row) for history in data["first_history"].values() for row in history])
    write_csv(output / "mbi_entry.csv", [flat(row) for row in data["mbi_entry"]])
    original_aapl = data["first_history"]["AAPL"][0]
    write_csv(output / "aapl_fields.csv", [
        dict(asof=FIRST_SIGNAL, day=EXAMPLE_DAY, ticker="AAPL", field=field,
             before=original_aapl["values"][field], after=value, source="early")
        for field, value in data["aapl_patch"].items()
    ])
    report = describe(data, sha256((task / "sol_2.sha256").read_bytes()).hexdigest())
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(data, report), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование python3 -I -B run.py REPO OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
