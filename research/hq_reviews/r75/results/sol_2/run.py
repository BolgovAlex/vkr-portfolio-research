"""Воспроизведение проверки двух вымышленных префиксов R75"""

import csv
import io
import json
import sys
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import fixture


BASE = "c775398b8cc80eb66cf5989ccf9cc7e0fdd14615"
R75 = "research/hq_reviews/r75"
INVENTORY = f"{R75}/role.sha256"
PIN = "52755b86e6117991fcf35ab274d03e0e2fa7d88ffe09ee87ccc19867f125f8eb"
SESSIONS = "research/hq_reviews/r71/layout/sessions.csv"


class InputIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.details = {"status": status, "key": key, "reason": reason}


def read_input(root, name):
    try:
        return (root / name).read_bytes()
    except FileNotFoundError as error:
        raise InputIssue("UNKNOWN", name, "Нет закрепленного входа") from error


def calendar_check(root):
    inventory = read_input(root, INVENTORY)
    if sha256(inventory).hexdigest() != PIN:
        raise InputIssue("STOP", INVENTORY, "Изменился отпечаток описи")
    expected = {name: digest for digest, name in (line.split() for line in inventory.decode().splitlines())}
    blob = read_input(root, SESSIONS)
    digest = sha256(blob).hexdigest()
    if digest != expected.get(SESSIONS):
        raise InputIssue("STOP", SESSIONS, "Изменился отпечаток календаря")
    reader = csv.DictReader(io.StringIO(blob.decode(), newline=""))
    observed = [(row.get("signal"), row.get("date")) for row in islice(reader, len(adapter.CLOSE_DATES))]
    pinned = [(signal, day) for kind, signal, day in adapter.IDENTITIES if kind == "session"]
    if observed != pinned:
        raise InputIssue("STOP", SESSIONS, "Срез первых 22 закрытий расходится с закрепленным списком")
    return {INVENTORY: PIN, SESSIONS: digest}


def saved_request(directory):
    """Два экземпляра журнала строятся отдельно и читаются после записи"""
    paths = {stage: directory / f"{stage}.json" for stage in ("prefix", "year")}
    for stage, path in paths.items():
        path.write_bytes(adapter.canonical(fixture.make_log(stage)))
    return fixture.request_for(json.loads(paths["prefix"].read_bytes()), json.loads(paths["year"].read_bytes()))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_hashes(path, values):
    path.write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(values.items())), encoding="utf-8")


def usd(micro, places=None):
    value = Decimal(micro) / 1_000_000
    pattern = ",f" if places is None else f",.{places}f"
    return format(value, pattern).replace(",", " ").replace(".", ",")


def money_columns(rows):
    result = []
    for row in rows:
        money = {f"{key.removesuffix('_micro')}_usd": str(Decimal(value) / 1_000_000)
                 for key, value in row.items() if key.endswith("_micro")}
        result.append(dict(row, **money))
    return result


def test_counts(detections):
    keys = ("terminal_nav_detected", "nav_series_detected", "full_prefix_detected")
    totals = {}
    for row in detections:
        group = row["case"] if row["case"] in ("SINGLE_NAV", "SINGLE_NON_NAV", "SHARED_FUTURE_INPUT") else "OFFSET"
        count = totals.setdefault(group, Counter())
        count["cases"] += 1
        for key in keys:
            count[key] += row[key]
    return totals


def chapter(proof, end, effects, detections):
    data = {row["case"]: row for row in effects}
    cash, position, order = (data[key] for key in ("CASH", "POSITION", "DECISION"))
    rows = ["| Изменение при равном NAV | Одна следующая операция | Разность NAV, USD | Доля стартового капитала |",
            "| --- | --- | ---: | ---: |"]
    labels = {
        "CASH": ("Касса и выручка к расчету", f"Покупка {cash['filled_reference']} либо {cash['filled_alternative']} акций"),
        "POSITION": ("Количество по выпускам", "Переоценка двух выпусков"),
        "DECISION": ("Лимит следующей условной заявки", "Исполнение либо отказ"),
    }
    for row in effects:
        label, action = labels[row["case"]]
        rows.append(f"| {label} | {action} | {usd(row['nav_delta_micro'], 3)} | {row['nav_delta_fraction_of_initial']} |")
    consequence = "\n".join(rows)
    names = {"SINGLE_NAV": "Одиночная правка NAV", "SINGLE_NON_NAV": "Одиночная правка другого поля",
             "OFFSET": "Компенсации при прежнем конечном NAV", "SHARED_FUTURE_INPUT": "Одинаковый будущий вход в обеих ветках"}
    table = ["| Подмена | Случаи | Конечный NAV | Ряд NAV | Полный префикс |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for key, count in test_counts(detections).items():
        table.append(f"| {names[key]} | {count['cases']} | {count['terminal_nav_detected']} | "
                     f"{count['nav_series_detected']} | {count['full_prefix_detected']} |")
    matrix = "\n".join(table)
    withheld = sum(row["amount_micro"] for row in end["unsettled"])
    rights = sum(row["amount_micro"] for row in end["rights"])
    return rf"""# Почему конечного NAV недостаточно для проверки префикса

До третьего сигнала сравниваются отдельно сохраненные решения и закрытия. В искусственных журналах по {proof["rows"]} строки, включая два решения и 22 закрытия до 03.02.2020. Январский отпечаток покрывает первые 22 записи до второго решения. Полный отпечаток включает также второе решение и закрытие 3 февраля. Полные структуры сравниваются в исходном порядке. Канонизация сортирует ключи объектов и сохраняет порядок массивов и представление чисел [пример](example.json)

Капитал $V=C+U+R+\sum_i q_i p_i$ складывается из кассы $C$, выручки к расчету $U$, прав $R$ и стоимости акций по ценам $p_i$ в USD. К 03.02 вымышленный счет имеет NAV {usd(end["nav_micro"])} USD, из них {usd(end["cash_micro"], 2)} USD свободной кассы, {usd(withheld, 2)} USD выручки к расчету и {usd(rights, 2)} USD открытых прав. В первом закрытии сохранен отказ с нулевой комиссией. Цены и количества заданы вручную для проверки записи

## Одна следующая операция

Во всех примерах исходный NAV совпадает. Разности рассчитаны как альтернативный вариант минус опорный. Доли измерены от начальных 100 000 USD. Для покупки по цене $p$ в центах комиссия равна $3pq$ микродолларов. При переоценке по той же цене вклад покупаемых акций компенсирует их номинал в расходе кассы

{consequence}

Перенос 10 USD из выручки к расчету в кассу сохраняет NAV и покрывает лимитный резерв {usd(cash["reserve_requested_micro"], 4)} USD для 95 акций. При цене исполнения 100 USD дополнительный расход кассы составляет {usd(abs(cash["payment_flow_delta_micro"]), 2)} USD, из них {usd(abs(cash["nav_delta_micro"]), 2)} USD комиссии. Замена {position["quantity_moved"]} акций на другой выпуск с той же отметкой дает разницу {usd(position["nav_delta_micro"], 2)} USD при следующих ценах 103 и 100 USD. В третьем примере на одинаковом счете заданы две новые условные инструкции. При цене 105 USD лимит 105 USD допускает {order["filled_reference"]} акций, а лимит 104,99 USD дает отказ. Разница NAV равна {usd(order["nav_delta_micro"], 3)} USD комиссии за исполненную покупку [численный расчет](equal_nav.csv)

## Что обнаруживает проверка

В первой и второй строках таблицы изменено по одному полю в каждой из 24 записей по очереди. Ряд NAV содержит все 24 записанных значения, включая счета на решениях. В трех правых столбцах указано число обнаруженных подмен

{matrix}

В контрольной подмене один и тот же искусственный опережающий вход внесен в обе ветки, поэтому даже полное сравнение дает OK. Совпадение записей совместимо и с копированием журнала между ветками. Причинность требует отдельно подтвердить независимое сохранение и физическую границу каждого входа на дату решения. Годовой риск и реальные исходы UNKNOWN, допуск новых команд NOT_GRANTED [подмены](detections.csv)
"""


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = {"base": BASE, "synthetic_only": True, "authorization": "NOT_GRANTED", "decision_calls": 0,
              "optimizer_calls": 0, "trading_runs": 0, "yearly_outcomes": "UNKNOWN", "market_risk": "UNKNOWN"}
    try:
        hashes = calendar_check(root)
        write_hashes(out / "inputs.sha256", hashes)
        with TemporaryDirectory() as temp:
            request = saved_request(Path(temp))
        proof = adapter.process(request)
        if proof["status"] != "OK":
            raise InputIssue(proof["status"], proof["key"], proof["reason"])
        end = fixture.account_from(request["prefix"]["rows"][-1])
        effects = fixture.same_nav_examples(end)
        detections = fixture.detection_checks(request)
        write_json(out / "example.json", {"request": request, "response": proof})
        write_csv(out / "equal_nav.csv", money_columns(effects))
        write_csv(out / "detections.csv", detections)
        (out / "section.md").write_text(chapter(proof, end, effects, detections), encoding="utf-8")
        status.update(status="OK", calendar_sha256=hashes[SESSIONS], proof=proof, end_nav_micro=end["nav_micro"],
                      synthetic_case_statuses=Counter(row["full_status"] for row in detections),
                      detection_totals=test_counts(detections))
    except InputIssue as error:
        status.update(error.details)
        (out / "section.md").write_text(f"# Проверка префикса R75\n\n{status['status']} {status['reason']}\n", encoding="utf-8")
    write_json(out / "status.json", status)
    write_hashes(out / "output.sha256", {path.name: sha256(path.read_bytes()).hexdigest() for path in out.iterdir()})
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    summary = run(Path(sys.argv[1]), Path(sys.argv[2]))
    print(summary["status"], "SYNTHETIC_PREFIX", "YEAR_NOT_GRANTED")
    sys.exit(0 if summary["status"] == "OK" else 1)
