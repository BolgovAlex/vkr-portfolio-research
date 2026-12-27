"""Повтор разложения сохраненных вложений на четырех месяцах разработки"""

import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import PAIRS, analyze


BASE = "85557f0cc3d5abcc589ed5a80bad921c8706eb90"
ANALYSIS = "research/hq_reviews/r65/analysis"
FIXED = "research/hq_reviews/r63/fixed"
WINDOWS = "research/hq_reviews/r25/inputs/windows.csv"
MICRO = 1_000_000


def verify_inputs(root):
    versions = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        actual = sha256((root / relative).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"{relative} - другой SHA-256")
        versions[relative] = actual
    return versions


def windows(root, package_rows):
    signals = {row["signal"] for row in package_rows}
    with (root / WINDOWS).open(newline="", encoding="utf-8") as stream:
        return {row["signal"]: {field: row[field] for field in ("execution", "end")}
                for row in csv.DictReader(stream) if row["signal"] in signals}


def verify_execution_dates(report, calendar):
    for row in report["rows"]:
        signal, actual = row["signal"], row["execution_date"]
        if actual is not None and (signal not in calendar or actual != calendar[signal]["execution"]):
            report["status"] = "STOP"
            report["issues"].append(dict(status="STOP", key=f'orders/{row["model"]}/{signal}/date',
                                         reason="архивная дата расходится с закрепленным календарем"))


def dump_table(path, rows):
    if rows:
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def dump_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def display(value, *, places=2, signed=False):
    if value is None:
        return "-"
    ratio = F(value)
    with localcontext() as context:
        context.prec = 70
        number = D(ratio.numerator) / D(ratio.denominator)
        sign = "+" if signed else ""
        return format(number, f"{sign},.{places}f").replace(",", "\u00a0").replace(".", ",")


def usd(micro, *, places=2, signed=False):
    return display(F(micro, MICRO), places=places, signed=signed)


def dated(value):
    return ".".join(reversed(value.split("-"))) if value is not None else "нет"


def first_inherited(pairs):
    return {
        f"{left}-{right}": {
            step: next((row["signal"] for row in pairs if row["pair"] == f"{left}-{right}" and row[f"inherited_gt_{step}"]), None)
            for step in ("target", "submitted", "executed")
        }
        for left, right in PAIRS
    }


def section(report, first):
    if report["status"] != "OK":
        return "# Вложения и заявки по сохраненным решениям\n\nПодтвержденная часть и диагностические ключи сохранены в расчетах\n"

    comparison = [row for row in report["pairs"] if row["pair"] == "B-M"]
    table = []
    for row in comparison:
        values = [display(row[field]) for field in (
            "distance_held_bp", "distance_goal_bp", "distance_order_bp", "distance_fill_bp",
            "distance_target_change_bp", "distance_executed_change_bp",
        )]
        values.extend([display(row["stock_gap_fill_bp"], signed=True), display(row["composition_distance_fill_bp"])])
        table.append("| " + " | ".join([dated(row["signal"]), *values]) + " |")

    initial = [row for row in report["pair_security_rows"] if row["pair"] == "B-M" and row["signal"] == comparison[0]["signal"]]
    share_example = max(initial, key=lambda row: abs(row["share_gap_order"]))
    money_example = max(initial, key=lambda row: abs(row["stock_gap_order_micro"]))
    packages = report["rows"]
    cash_book = max(packages, key=lambda row: row["funding_gap_micro"])
    example_rows = [row for row in report["security_rows"] if row["model"] == cash_book["model"]
                    and row["signal"] == cash_book["signal"]]
    cash_example = max(example_rows, key=lambda row: row["cash_cut_shares"])
    january = comparison[1]
    february = comparison[2]
    all_pair_dates = "\n".join(
        f'| {name} | {dated(values["target"])} | {dated(values["submitted"])} | {dated(values["executed"])} |'
        for name, values in first.items()
    )
    cut = sum(row["cash_cut_keys"] for row in packages)
    refused = sum(row["limit_refusals"] for row in packages)
    refusal_dates = ", ".join(dated(signal) for signal in sorted({row["signal"] for row in packages if row["limit_refusals"]}))
    exit_count = sum(row["exits_known"] for row in packages)
    submitted = sum(row["order"] != 0 for row in report["security_rows"])
    return f"""# Как изменили вложения выбор количества, касса и ценовые лимиты

Сопоставлены 12 пакетов трех стратегий США на данных разработки по 30 апреля 2020 года. У каждой книги в знаменателе собственный NAV на дату решения. Количество до решения, целевое количество, остаток после подачи и остаток с учетом исполнения оценены по одной цене сигнала. Оборот измерен суммой абсолютных изменений количества по этим ценам. Для резерва покупок использованы сохраненные лимиты и комиссия 3 б.п.

Расстояние между книгами - сумма модулей разностей долей отдельных акций в начальном NAV. Суммарная доля акций и состав раскрывают разные стороны этого расстояния. Для первого показателя ниже приведена знаковая разность долей всех акций после исполнений. Для второго позиции нормированы на стоимость акций внутри каждой книги, затем взята сумма модулей разностей долей. Диапазон этой условной меры состава составляет от 0 до 20 000 б.п.

| Сигнал | До решения, б.п. | Цель, б.п. | После отсечки, б.п. | После исполнения, б.п. | Различие целевых изменений, б.п. | Различие исполненных изменений, б.п. | Разрыв долей акций после исполнения, б.п. | Различие состава после исполнения, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(table)}

На первом общем счете все книги начали с 100 000 USD и нулевых позиций. У B и M разница появилась в целевом составе. При сравнении поданных количеств наибольшее отличие по числу акций пришлось на {share_example["security_id"]}, {share_example["share_gap_order"]:+d} шт. B минус M при цене {usd(share_example["mark_cents"] * 10_000)} USD, или {usd(share_example["stock_gap_order_micro"], signed=True)} USD. Наибольшее отличие по номиналу пришлось на {money_example["security_id"]}, {money_example["share_gap_order"]:+d} шт. при цене {usd(money_example["mark_cents"] * 10_000)} USD, или {usd(money_example["stock_gap_order_micro"], signed=True)} USD. Число акций здесь служит для проверки лотов, а масштаб вложений измеряется в долях капитала

Касса сократила {cut} целевых покупок. Из {submitted} подач {refused} остались без исполнения из-за ценового лимита на сигнале {refusal_dates}. Исполнены все {exit_count} обязательных выходов. Для каждой сокращенной покупки порог рассчитан на сохраненном пакете. Если T - целевое число покупаемых акций, R - общий резерв покупок по лимитам с комиссией, K - свободная касса, то поданное количество равно ⌊TK/R⌋ при K < R. Следующая акция в строке с подачей O появляется при K = ⌈(O + 1)R/T⌉ в миллионных USD

Например, у {cash_book["model"]} на сигнале {dated(cash_book["signal"])} полный резерв составлял {usd(cash_book["reserve_goal_micro"], places=6)} USD при кассе {usd(cash_book["cash_micro"], places=6)} USD. По {cash_example["security_id"]} заявка сократилась со {cash_example["target_change"]} до {cash_example["order"]} акций. При сохраненных целях и лимитах подача {cash_example["order"] + 1} акций требует общей кассы {usd(cash_example["cash_first_more_micro"], places=6)} USD. Эту границу задают цены сигнала и общий резерв

Унаследованная разница сравнивается с расстоянием между двумя изменениями за шаг. Это отдельная величина, поскольку норма разности векторов нелинейна. Ниже указана первая дата, когда унаследованное расстояние стало больше различия новых изменений

| Пара | До кассовой отсечки | По поданным изменениям | По исполненным изменениям |
| --- | --- | --- | --- |
{all_pair_dates}

Альтернативное определение нового изменения через исполненный пакет меняет ответ для B и M. На 31 января прежние позиции дают {display(january["distance_held_bp"])} б.п. расхождения. Целевые изменения этих книг различались на {display(january["distance_target_change_bp"])} б.п., исполненные - на {display(january["distance_executed_change_bp"])} б.п. Переход через границу произошел уже при отсечке по кассе. На 28 февраля поданные изменения еще различались сильнее прежних позиций, а после отказов расстояние новых изменений составило {display(february["distance_executed_change_bp"])} б.п. при унаследованных {display(february["distance_held_bp"])} б.п.

Эти величины описывают сохраненные позиции и объемы условного исполнения. Связь между механизмом выбора количества, качеством прогноза и итоговым логарифмическим преимуществом остается отдельным вопросом
"""


def main(root, output):
    versions = verify_inputs(root)
    report = analyze(root / ANALYSIS, root / FIXED)
    calendar = windows(root, report["rows"])
    verify_execution_dates(report, calendar)
    dates = first_inherited(report["pairs"])
    output.mkdir(parents=True, exist_ok=False)
    for name, key in (("packages", "rows"), ("securities", "security_rows"), ("pairs", "pairs"),
                      ("pair_securities", "pair_security_rows")):
        dump_table(output / f"{name}.csv", report[key])
    dump_json(output / "receipt.json", dict(
        base_revision=BASE, input_sha256=versions, status=report["status"], issues=report["issues"],
        scope="STORED_DEVELOPMENT_DECISIONS", packages=len(report["rows"]), security_keys=len(report["security_rows"]),
        windows=calendar, first_inherited_larger=dates,
        decision_prices="SIGNAL_ONLY",
        execution_prices="LIMIT_CHECK_AND_FEE_ONLY",
        strict={"status": "STOP", "first_unavailable_session": "2020-03-02"},
        year={"status": "STOP", "last_common": "2020-04-30", "attempts": "CLOSED", "new_admission": "NOT_GRANTED"},
        causal_forecast_effect={"status": "UNKNOWN"},
    ))
    (output / "section.md").write_text(section(report, dates), encoding="utf-8")


if __name__ == "__main__":
    root_arg, output_arg = map(Path, sys.argv[1:])
    main(root_arg, output_arg)
