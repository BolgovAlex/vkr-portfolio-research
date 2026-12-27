"""Повтор разложения квартала и контролей на вымышленных счетах"""

import csv
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import MICRO_PER_USD, analyze
from fixtures import illustrative_year, write_table


BASE_REVISION = "a078041f809e97ed50f547a9735e13ae5aefe3a3"
FIXED = Path("research/hq_reviews/r62/fixed")
QUARTER_END = "2020-03-31"


def inputs(root):
    versions = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        actual = sha256((root / relative).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"{relative} - другой SHA-256")
        versions[relative] = actual
    return versions


def dump_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def dump_tables(folder, tables):
    for name, rows in tables.items():
        if rows:
            with (folder / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)


def run_synthetic():
    with TemporaryDirectory() as work:
        folder = Path(work) / "books"
        schedule, tables = illustrative_year(folder)
        initial, _, conflict_day = schedule.dates[:3]
        end = schedule.dates[-1]
        full = analyze(folder, end)
        zero_change = next(row for row in full["rows"]["daily"] if row["model"] == "H" and row["date"] == conflict_day)
        valuation = next(row for row in tables["positions"] if row["model"] == "H" and row["date"] == conflict_day)
        cents = valuation["cents"]
        valuation["cents"] = "UNKNOWN"
        write_table(folder, "positions", tables["positions"])
        missing = analyze(folder, end)
        valuation["cents"] = cents
        write_table(folder, "positions", tables["positions"])
        repeated = next(row for row in tables["daily"] if row["model"] == "B" and row["date"] == conflict_day)
        write_table(folder, "daily", [*tables["daily"], repeated])
        duplicate = analyze(folder, schedule.dates[3])
    return dict(scope="SYNTHETIC_ONLY", start=initial, full_year={
        "status": full["status"], "end": full["end"], "transitions": full["summary"]["transitions"],
        "log_at_zero_change": zero_change,
    }, missing_held_price={field: missing[field] for field in ("status", "end", "issues")},
        duplicate_after_future_date={field: duplicate[field] for field in ("status", "end", "issues")})


def fmt(value, *, places=2, signed=False):
    mode = "+" if signed else ""
    return format(D(value), f"{mode},.{places}f").replace(",", "\u00a0").replace(".", ",")


def usd(micro, *, signed=False):
    return fmt(D(micro) / MICRO_PER_USD, signed=signed)


def numeric_example(report):
    rows = report["rows"]["security_days"]
    exit_row = next(row for row in rows if row["model"] == "B" and row["position_change"] == "EXIT" and row["price_micro"])
    example_day = next(row for row in report["rows"]["daily"]
                       if row["model"] == "B" and row["date"] == exit_row["date"])
    return exit_row, example_day


def thesis(report):
    if report["status"] != "OK":
        return "# Вклад отдельных акций в разницу роста портфелей\n\nРазложение ограничено принятым общим участком. Причина остановки сохранена в расчете\n"
    data = report["summary"]
    concentration = data["concentration"]
    rows = report["rows"]
    exit_row, example_day = numeric_example(report)
    example_date = ".".join(reversed(exit_row["date"].split("-")))
    table = []
    sensitivity = []
    for pair, row in data["pairs"].items():
        terms = [usd(row[field], signed=True) for field in ("price_micro", "earned_micro", "commission_micro", "net_micro")]
        terms.extend(fmt(row[field], signed=True) for field in ("simple_bp", "net_log_bp"))
        table.append("| " + " | ".join([pair, *terms]) + " |")
        numbers = []
        for group in ("securities", "sessions"):
            by_unit = concentration[pair][group]
            numbers.extend(fmt(by_unit[unit]["top3_abs_share_pct"], places=1) for unit in ("micro", "log_bp"))
        keep_sign = all(unit["all_single_removals_keep_sign"]
                        for group in concentration[pair].values() for unit in group.values())
        sensitivity.append("| " + " | ".join([pair, *numbers, "Сохраняется" if keep_sign
                                             else "Меняется у одной бумаги и одной сессии"]) + " |")
    pair_bm = data["pairs"]["B-M"]
    bm_stock = concentration["B-M"]["securities"]["micro"]["top"][0]
    bm_windows = [row for row in rows["pair_windows"] if row["pair"] == "B-M"]
    drop_hm_stock = concentration["H-M"]["securities"]["micro"]["top"][0]
    drop_hm_day = next(item for item in concentration["H-M"]["sessions"]["micro"]["top"] if item["key"] == "2020-03-20")
    hm_day = concentration["H-M"]["sessions"]
    initial_cash = data["books"]["B"]["start_cash_micro"]
    return f"""# Вклад отдельных акций в разницу роста портфелей

На данных разработки с 31 декабря 2019 года по 31 марта 2020 года сопоставлены три условных счета США с тремя решениями и комиссией 3 б.п. H обозначает Келли с историческим прогнозом, B - Келли с бустингом, M - календарный Марковиц с историческим прогнозом. Сверены {len(rows["daily"])} оценки и {sum(book["submissions"] for book in data["books"].values())} подач, из которых {sum(book["refusals"] for book in data["books"].values())} остались без исполнения

Ценовой вклад выпуска равен количеству акций на предыдущем закрытии, умноженному на изменение цены. При полном выходе берется цена исполнения, при сохранении акций - согласованная отметка закрытия. К этому вкладу прибавлено право, начисленное на количество до сделки, и вычтена комиссия. Выплата переводит уже учтенное требование в кассу. Исполнения открыли {sum(book["opens"] for book in data["books"].values())} позиций и полностью закрыли {sum(book["exits"] for book in data["books"].values())}. Например, {example_date} B закрыл позицию из {exit_row["shares_before"]} акций {exit_row["security_id"]} после снижения цены с {usd(exit_row["previous_cents"] * 10_000)} до {usd(exit_row["close_cents"] * 10_000)} USD. Ее ценовой вклад составил {usd(exit_row["price_micro"], signed=True)} USD, с комиссией {usd(exit_row["net_micro"], signed=True)} USD. Ценовой вклад новых покупок в день входа равен нулю

| Разность | Цена, USD | Права, USD | Комиссия, USD | Итого, USD | Простые б.п. | Лог. б.п. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(table)}

Преимущество B над M составило {usd(pair_bm["net_micro"])} USD. Цены дали {usd(pair_bm["price_micro"])} USD в пользу B. Начисления и комиссия сократили разрыв. После сигналов 31 декабря, 31 января и 28 февраля вклады окон составили соответственно {", ".join(usd(row["net_micro"], signed=True) for row in bm_windows)} USD. Основной положительный вклад получен в феврале

Для перевода денежной суммы в логарифмические б.п. каждый вклад за день умножен на один коэффициент 10 000 ln(W/V)/(W−V) внутри книги. Здесь V и W - NAV предыдущего и текущего закрытий. При W = V используется предел 10 000/V, поэтому ненулевые встречные вклады продолжают взаимно погашаться. Начальные {usd(initial_cash)} USD целиком в кассе, что дает 0,1 простого б.п. на доллар результата за квартал. В дневном логарифме свободная касса входит в предыдущий NAV вместе с ожидаемой выручкой, правами и акциями. Например, за сессию до продажи {example_date} у B было {usd(example_day["nav_before_micro"])} USD NAV, включая {usd(example_day["cash_before_micro"])} USD свободной кассы. Множитель для этой сессии составил {fmt(example_day["log_bp_per_usd"], places=5)} лог. б.п. на USD. В разности H-M крупнейший по модулю день в USD пришелся на {hm_day["micro"]["top"][0]["key"]}, в лог. б.п. - на {hm_day["log_bp"]["top"][0]["key"]}

| Разность | Три выпуска, % абсолютной суммы USD | Три выпуска, % абсолютной суммы лог. б.п. | Три сессии, % абсолютной суммы USD | Три сессии, % абсолютной суммы лог. б.п. | Знак при вычитании одного вклада |
| --- | ---: | ---: | ---: | ---: | --- |
{chr(10).join(sensitivity)}

Доля рассчитана по сумме модулей трех крупнейших вкладов относительно суммы модулей по всем выпускам либо сессиям. Знак преимущества B сохранялся при вычитании любого одного вклада выпуска или одной сессии. В частности, без денежного вклада {bm_stock["key"]} остаток разности B-M составляет {usd(bm_stock["remainder"], signed=True)} USD. Разность H-M меняет знак без вклада {drop_hm_stock["key"]} или отдельно без вклада {drop_hm_day["key"]}, остатки составляют {usd(drop_hm_stock["remainder"], signed=True)} и {usd(drop_hm_day["remainder"], signed=True)} USD соответственно

Вычитания относятся к аддитивному разложению фиксированного счета при условной оценке и мартовских плановых выплатах. Их интерпретация ограничена тремя решениями на данных разработки. Фактические исполнения и даты доступности выплат остаются неизвестными
"""


def main(root, output):
    versions = inputs(root)
    report = analyze(root / FIXED, QUARTER_END)
    output.mkdir(parents=True, exist_ok=False)
    dump_tables(output, report["rows"])
    dump_json(output / "summary.json", {key: value for key, value in report.items() if key != "rows"})
    dump_json(output / "synthetic.json", run_synthetic())
    dump_json(output / "receipt.json", dict(
        base_revision=BASE_REVISION, input_sha256=versions, quarter={
            "status": report["status"], "end": report["end"], "scope": "DEVELOPMENT_PLAN_CLOSE",
        }, strict={"status": "STOP", "reason": "срок FE и полнота событий для строгого перехода не подтверждены"},
        actual_execution_and_payments={"status": "UNKNOWN"},
        annual={"status": "NOT_GRANTED", "slots": 72, "called": 0},
    ))
    (output / "section.md").write_text(thesis(report), encoding="utf-8")


if __name__ == "__main__":
    root_arg, output_arg = map(Path, sys.argv[1:])
    main(root_arg, output_arg)
