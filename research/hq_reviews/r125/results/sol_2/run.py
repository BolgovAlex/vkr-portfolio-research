"""Публикация только разрешенных итогов исторического запроса R125"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from study import calculate


TASK = Path("research/hq_reviews/r125")
BASE = "08b65564c930d092ecaf4208ed66d5c1c1986124"


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()} for row in rows)


def yes_no(value):
    return {True: "да", False: "нет", None: "UNKNOWN"}[value]


def section(data):
    windows = data["windows"]
    first = windows[0]
    last = windows[-1]
    timing = data["pair_timing"]
    check = data["prefix_check"]
    example = data["s03_example"]
    percent = f'{100 * example["s03_change"]:.2f}'.replace(".", ",")
    source_note = " Начальная сторона помечена EXCLUDED." if example["new_start_source_excluded"] else ""
    table = "\n".join(
        f'| {row["asof"]} | {row["start"]} / {row["end"]} | {row["status"]} | {yes_no(row["start_seen"])} '
        f'| {row["end_status"] or "UNKNOWN"} | {yes_no(row["crossing"])} '
        f'| {row["latest_pair_events"].replace(" | ", ", ")} |'
        for row in data["cbe"]
    )
    return f"""# Когда завершенная месячная пара попадает в историю решения

На {len(windows)} датах от {first["asof"]} до {last["asof"]} получены истории AAPL по 60 пар. Одни и те же {data["blocks"]} месячных блоков переиспользуются в соседних окнах. Календарь хранит начало s и закрытие конца e отдельно. Для сигнала t последняя допустимая пара начинается в t-2 и заканчивается в t-1. При ограниченном чтении для первого сигнала использованы ровно {check["tested_starts"]} блоков до старта {check["last_read_start"]} включительно. Все строки совпали с потоковым результатом. Дата {check["rejected_t_minus_1_start"]} допустима как конец пары, запрос с этой датой в качестве старта отвергнут

В первом окне у AAPL есть {first["present"]} стартовых строк и {first["new_factor_known"]} известных коэффициента новой поставки. В последнем окне известны {last["new_factor_known"]} из {last["window_pairs"]}. На паре {example["start"]} / {example["end"]} коэффициент новой поставки остается UNKNOWN.{source_note} Для прежней открытой серии S03 между этими закрытиями ровно {example["sessions"]} сессия XNYS, оба закрытия наблюдались и событие по старой акции отсутствует. Исходный momentum_21 на конечном закрытии измеряет изменение отдельного ряда S03 и составляет {percent}%. Состояние двух оценок хранится раздельно

Пара {timing["start"]} / {timing["end"]} календарно допустима с {timing["first_calendar_eligible"]}. Среди проверенных решений она входит в {timing["tested_windows"]} окон. Первое на {timing["first_tested_signal"]} охватывает старты от {timing["first_window_first_start"]} до {timing["first_window_last_start"]} и завершается концом {timing["first_window_last_end"]}. Последнее на {timing["last_tested_signal"]} охватывает старты от {timing["last_window_first_start"]} до {timing["last_window_last_start"]} и завершается концом {timing["last_window_last_end"]}. На {timing["excluded_after_window"]} старт пары уже вне окна

Для CBE-201211 последняя пара каждого окна показывает разные состояния двух сторон

| Сигнал | Начало / конец пары | Состав на начале | Наблюдалось начало | Статус конца | Событие на интервале | Записи события |
| --- | --- | --- | --- | --- | --- | --- |
{table}

Запись от 30.11.2012 появляется в истории на сигнале 31.12.2012. Она остается видимой на общей границе двух пар. На сигнале 31.01.2013 виден конец декабря с отсутствием метки в составе и запись от 03.12.2012. Декабрьский старт впервые попадает в окно на 28.02.2013 и возвращается как OUTSIDE с пустой строкой и известными календарными датами

Границы определяют допуск завершенной пары в ретроспективный расчет. Исторический момент доступности версии данных, фактическое тождество выпуска и полная доходность держателя остаются UNKNOWN. Применение к торговле, обучению и выбору портфеля имеет статус STOP
"""


def main(repo, output, private_pairs):
    data = calculate(private_pairs)
    windows = data["windows"]
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "windows_aapl.csv", windows)
    write_csv(output / "first_aapl.csv", data["first_aapl"])
    write_csv(output / "cbe.csv", data["cbe"])
    write_csv(output / "pair_1995.csv", [data["pair_timing"]])
    report = {
        "base": BASE,
        "public_manifest_sha256": sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest(),
        "signals": len(windows),
        "pairs_per_signal": 60,
        "distinct_pairs": data["blocks"],
        "aapl_window_slots": sum(row["window_pairs"] for row in windows),
        "aapl_first_window": windows[0],
        "aapl_last_window": windows[-1],
        "pair_1995": data["pair_timing"],
        "prefix_check": data["prefix_check"],
        "first_s03_example": data["s03_example"],
        "historical_availability": "UNKNOWN",
        "full_holder_return": "UNKNOWN",
        "market_use": "STOP",
    }
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(data), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python3 -I -B run.py REPO OUTPUT R125_PAIRS")
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    except OSError:
        raise SystemExit("STOP: ошибка доступа к файлам задачи или каталогу результата") from None
    except ValueError as error:
        raise SystemExit(f"STOP: {error}") from None
