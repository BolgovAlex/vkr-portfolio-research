"""Публикация агрегатов датированных запросов R129"""

import csv
import json
import sys
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import CAPITAL
from query import json_fraction, request
from study import account_totals, calculate, decimal_text, signal_totals


BASE = "be3b54e991d77e6876cff22e77fade0d3c7e0a49"
TASK = Path("research/hq_reviews/r129")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(
            {key: decimal_text(value) if isinstance(value, Fraction) else value for key, value in row.items()}
            for row in rows
        )


def prefixes(root, expected):
    for row in expected:
        first = request(root, row["day"])
        last = request(root, row["day"], after=True)
        if "after" in first or first["decision"] != last["decision"]:
            raise ValueError(f"Сигнал изменился при открытии поздних данных {row['day']}")
        if account_totals(last["decision"], last["after"]) != row:
            raise ValueError(f"Ограниченный запрос расходится с потоком {row['day']}")
        if any(row[key] != value for key, value in signal_totals(first["decision"]).items()):
            raise ValueError(f"Не совпала сверка по входу {row['day']}")
    return "OK"


def summarize(rows, reasons, manifest, check):
    covered = [row for row in rows if row["s04_on_signal"]]
    return {
        "base": BASE, "public_manifest_sha256": manifest,
        "signals": len(rows),
        "members": sum(row["members"] for row in rows),
        "core": sum(row["core"] for row in rows),
        "full": sum(row["full"] for row in rows),
        "core_under_8": sum(row["core"] < 8 for row in rows),
        "core_empty": sum(row["status"] == "EMPTY" for row in rows),
        "full_under_8": sum(row["full"] < 8 for row in rows),
        "without_s04": len(rows) - len(covered),
        "with_s04": len(covered),
        "dates_with_any_price": sum(row["priced"] > 0 for row in rows),
        "dates_with_all_core_prices": sum(row["core"] > 0 and row["core"] == row["priced"] for row in rows),
        "dates_with_any_full_old_path": sum(row["old_valued_weight"] > 0 for row in rows),
        "dates_with_any_common_value": sum(row["transfer_value_weight"] > 0 for row in rows),
        "dates_with_calendar_gaps": sum(row["calendar_gap_keys"] > 0 for row in rows),
        "zero_by_rounding": sum(row["zero_by_rounding"] for row in rows),
        "rounding_dominates_missing_price_dates": sum(row["rounding_weight"] > row["missing_price_weight"] for row in rows),
        "mean_missing_price_usd_with_s04": sum(
            (CAPITAL * row["missing_price_weight"] for row in covered), Fraction(0),
        ) / len(covered),
        "mean_rounding_usd_with_s04": sum((row["rounding_usd"] for row in covered), Fraction(0)) / len(covered),
        "holder_reasons": dict(reasons),
        "first_signal": rows[0], "first_s04": covered[0], "last_signal": rows[-1],
        "bounded_query_check": check,
        "historical_availability": "UNKNOWN",
        "delivery": "UNKNOWN",
        "cash_receipt": "UNKNOWN",
        "market_use": "STOP",
    }


def pct(value):
    return decimal_text(100 * value, 2).replace(".", ",")


def usd(value):
    return decimal_text(value, 2).replace(".", ",")


def section(report):
    first, earliest, last = (report[key] for key in ("first_signal", "first_s04", "last_signal"))
    sample = "\n".join(
        f'| {r["day"]} | {r["core"]} | {r["priced"]} | {pct(r["priced_weight"])}% | '
        f'{pct(r["missing_price_weight"])}% | {pct(r["rounding_weight"])}% | {pct(r["whole_quantity_weight"])}% |'
        for r in (first, earliest, last)
    )
    return f"""# Что ограничивает перевод долей CORE в количество

На {report["signals"]} сигналах отобрано {report["core"]} строк CORE и {report["full"]} строк FULL из {report["members"]} исходных строк. Условия отбора фиксируются на закрытии сигнала. Из 100 000 USD выделяется до 80% на акции и до 10% на каждую метку. Доля без известного условного номинала учитывается отдельно. При известной цене целый предел равен целой части отношения бюджета к цене. Остаток округления считается только по строкам с ценой, без комиссии

| Сигнал | Меток CORE | С ценой | Вес с ценой | Вес без цены | Остаток округления | Стоимость целого количества |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{sample}

Доли в таблице выражены в процентах исходных 100 000 USD на каждую дату. На первом сигнале для CORE выделены 80 000 USD условного бюджета. У этих меток отсутствуют CUSIP и назначения S04. На первом сигнале с S04 оценка есть у {earliest["priced"]} из {earliest["core"]} меток, округление оставляет {usd(earliest["rounding_usd"])} USD. На последнем сигнале без цены осталась {last["missing_price"]} метка, что соответствует {usd(last["missing_price_weight"] * CAPITAL)} USD бюджета. У {last["zero_by_rounding"]} меток с известной ценой бюджет меньше цены одной акции. Остаток округления составляет {usd(last["rounding_usd"])} USD. На {report["with_s04"]} сигналах с S04 средний бюджет без условной цены равен {usd(report["mean_missing_price_usd_with_s04"])} USD на сигнал, средний остаток округления равен {usd(report["mean_rounding_usd_with_s04"])} USD. Это повтор одного масштаба на разных датах

Старый путь проверяется от первой сессии после сигнала по первую сессию после следующего закрытия. На стыке сохраняется старая оценка. Полный путь цены и единицы хотя бы у одной метки подтвержден в архиве на {report["dates_with_any_full_old_path"]} датах. Согласие оценки с новым якорем при полном старом пути есть хотя бы у одной метки на {report["dates_with_any_common_value"]} датах. Последний сигнал 30.11.2021 имеет {last["expected_old_sessions"]} сессии старого пути по 31.12.2021. Вес с известной старой ценой и единицей составляет {pct(last["old_valued_weight"])}%, последующий стык остается UNKNOWN

Первые {report["without_s04"]} сигналов лежат вне поставки S04. Дат с условными ценами для всего ненулевого CORE получилось {report["dates_with_all_core_prices"]}. Средняя цена дала бы арифметическое количество без свидетельства по конкретному выпуску и дате. При бюджете b известное количество q больше нуля требует цены в интервале (b/(q+1), b/q], ноль требует цены выше b. Разные допустимые цены без наблюдения могут дать разные q. Подстановка также оставляет неизвестными единицу старого пути и условия стыка

Запрос на сигнал и отдельный запрос после месяца дали одинаковые зафиксированные доли на трех контрольных датах. Контроль относится к подготовленным архивным входам и отдельным месячным бюджетам. Фактическая доступность версии, поставка и зачисление денег остаются UNKNOWN. Рыночный расчет имеет статус STOP
"""


def main(repo, output, private_root):
    rows, reasons = calculate(private_root)
    samples = [rows[0], next(row for row in rows if row["s04_on_signal"]), rows[-1]]
    check = prefixes(private_root, samples)
    manifest = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    report = summarize(rows, reasons, manifest, check)
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "dates.csv", rows)
    (output / "summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=json_fraction) + "\n", encoding="utf-8",
    )
    (output / "section.md").write_text(section(report), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python3 -I -B run.py REPO OUTPUT R129_DATA")
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    except OSError:
        raise SystemExit("STOP - нет доступа к подготовленным блокам или каталогу результата") from None
    except ValueError as error:
        raise SystemExit(f"STOP - {error}") from None
