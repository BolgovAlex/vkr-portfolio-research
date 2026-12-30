"""Детерминированная сдача денежного состояния R122 Sol 2."""

import argparse
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study import calculate


TASK = Path("research/hq_reviews/r122")
BASE = "452dc2f89e6f83aee1b94ae9b983a656895ef1be"
DAILY = (
    "year model date previous_date cash pending rights stocks nav trade_net other buy_gross sale_gross fees "
    "fill_count buy_count sale_count money_total delta_cash delta_pending delta_rights money_change "
    "cash_overstatement cumulative_trade_net cumulative_other tracked_money bridge_error cash_source "
    "pending_source rights_source stocks_source nav_status"
)
FIELDS = {
    "daily": DAILY,
    "nav_checks": "year model date nav reported_nav difference stocks_fixture status",
    "transitions": DAILY + " transition",
    "examples": DAILY + " example",
    "valuation_gap": (
        "year model date masked_issue cash pending rights trade_net other stocks nav reference_stocks "
        "reference_nav nav_status scenario"
    ),
    "prefix_checks": "year model through dates fills last_fill withheld_fills status",
}


def fraction_json(value):
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    raise TypeError(f"Недопустимый тип результата: {type(value).__name__}")


def usd(value):
    if value is None:
        return "UNKNOWN"
    scaled = value * 10**9
    if scaled.denominator != 1:
        return str(value)
    dollars, part = divmod(abs(scaled.numerator), 10**9)
    decimal = f"{part:09d}".rstrip("0").ljust(2, "0")
    prefix = "-" if scaled < 0 else ""
    return f"{prefix}{dollars},{decimal}"


def section(summary):
    comparison = []
    starts = []
    for row in summary["examples"]:
        if row["example"] == "YEAR_CASH_OVERSTATEMENT":
            cells = (row["cash"], row["pending"], row["rights"], row["money_total"], row["cash_overstatement"])
            comparison.append("| " + " | ".join(map(str, (row["date"], row["model"], *(usd(v) for v in cells)))) + " |")
        elif row["example"] == "H_FIRST_PACKAGE":
            cells = (row["buy_gross"], row["fees"], row["trade_net"], row["cash"], row["other"], row["nav"])
            starts.append("| " + " | ".join(map(str, (row["date"], *(usd(v) for v in cells)))) + " |")
    h = summary["largest_other_h"]
    b = summary["largest_other_all"]
    sale = next(row for row in summary["examples"] if row["example"] == "SALE_WITH_PENDING")
    release = next(row for row in summary["examples"] if row["example"] == "PENDING_DECLINE_WITHOUT_FILL")
    missing, recovered = summary["valuation_gap"][1:]
    return f"""# Денежная часть портфеля между сигналами

Девять книг R70 начинаются отдельно, с 100 000 USD и пустым портфелем. На каждом закрытии касса C, выручка к расчету P и дивидендные требования R берутся из датированных наблюдений accounts. В общей программе стоимость акций поступает от функции value. В изолированной проверке роли она взята из сохраненного поля marked_positions_usd. Контроль NAV читается после вычисления и не участвует в получении состояния. Сложение четырех компонент дало совпадение NAV на {summary["nav_control"].get("MATCH", 0)} датах. Сверка стоимости акций с исходным контролем при таком входе остается частью общей сборки. [Отчетные денежные компоненты](../../../shared/accounts.csv), [контроль стоимости и NAV](../../../shared/controls.csv)

## Денежный переход

Для дня t чистый поток сделок равен сумме номинала продаж минус номинал покупок и комиссии обеих сторон. Остаточный поток other равен изменению C + P + R за вычетом этого чистого потока. Начиная со 100 000 USD, накопленные чистые сделки и остатки переходов дали отчетную сумму денег и требований на всех {summary["bridge_check"].get("MATCH", 0)} датах. Это арифметическая сверка денежного перехода. Атрибуция остатка конкретному начислению или выплате из нее не следует

Первые пакеты H в стартах 2019 и 2021 подтверждают разделение цены и комиссии. В обе даты ожидаемая выручка и права равны нулю, остаточный поток тоже равен нулю

| Дата | Номинал покупок, USD | Комиссия, USD | Чистый поток, USD | Касса после покупок, USD | Остаточный поток, USD | NAV, USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(starts)}

Компоненты менялись на {summary["transitions"].get("WITHOUT_FILL", 0)} датах без записи исполнения. Наибольший по модулю остаток H возник {h["date"]} в старте {h["year"]}. Касса выросла на {usd(h["delta_cash"])} USD, требования на {usd(h["delta_rights"])} USD, изменение выручки к расчету и чистый поток сделок равны нулю. Остаточный поток составил {usd(h["other"])} USD. Наибольший среди всех книг остаточный поток составил {usd(b["other"])} USD у {b["model"]} на {b["date"]}. Он соответствует приросту отчетных требований при неизменной кассе и выручке к расчету

В B 1 декабря 2020 года при продажах выручка к расчету выросла на {usd(sale["delta_pending"])} USD. Между 3 и 4 декабря без новых записей исполнения касса выросла на {usd(release["delta_cash"])} USD, а выручка к расчету уменьшилась на ту же величину. Остаточный поток этого перехода равен нулю. Совпадение компонентов показывает перенос в отчетных суммах. Дата расчета конкретного исполнения из агрегатов не устанавливается

## Цена подмены кассы

Если за кассу принять C + P + R, сумма завышается ровно на P + R. Ниже даты с наибольшим завышением по книгам каждого самостоятельного года. Это сравнение денежных компонент сохраненного счета

| Дата | Книга | Отчетная касса, USD | Выручка к расчету, USD | Требования, USD | Совокупная сумма, USD | Завышение, USD |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(comparison)}

## Локальный пропуск оценки

В авторском тесте для H на {missing["date"]} убрана оценка выпуска {missing["masked_issue"]}. Касса {usd(missing["cash"])} USD, поток сделок {usd(missing["trade_net"])} USD и остаточный поток {usd(missing["other"])} USD сохраняются. Стоимость акций и NAV в этот день остаются UNKNOWN. При поступлении следующей оценки на {recovered["date"]} NAV снова вычисляется и составляет {usd(recovered["nav"])} USD. Вход к пропущенной дате остается неизвестным. Совпали {summary["prefix"].get("MATCH", 0)} физически ограниченных префиксов, каждый со своим стартом

Программа возвращает отчетную кассу, ожидаемую выручку, права и независимый от контрольного NAV расчет стоимости счета при наличии оценки акций. Расшифровка остаточного потока и фактическая расходуемость денег требуют отдельных датированных проводок. Истинный дневной состав R70 между сигналами и результат для широкого рынка остаются UNKNOWN. Новый торговый цикл сохраняет STOP
"""


def write_result(repo, output):
    result, summary = calculate(repo / TASK / "shared")
    summary["base"] = BASE
    summary["input_manifest_sha256"] = hashlib.sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    output.mkdir(parents=True, exist_ok=True)
    for name, fields in FIELDS.items():
        with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields.split(), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()}
                             for row in result[name])
    (output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True,
                                                    default=fraction_json) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    write_result(args.repo, args.output)


if __name__ == "__main__":
    main()
