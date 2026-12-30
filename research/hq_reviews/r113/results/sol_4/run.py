"""Публичный повтор R113 Sol 4 из опубликованных журналов TEST."""

import argparse
import csv
import gzip
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import FLOW_FIELDS, analyze

R113 = Path("research/hq_reviews/r113")
BASE = "3459660cb51494863ab2e47e34324144c61f16c9"
CSV_NAMES = ("costs", "steps", "phases", "rates", "tick_buckets", "blocks", "examples")


def read_rows(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        yield from csv.DictReader(file)


def _scalar(value):
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else float(value)
    return value


def _machine(value):
    if isinstance(value, dict):
        return {key: _machine(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_machine(item) for item in value]
    return _scalar(value)


def write_csv(out, name, rows, exact=False):
    fractions = {field for row in rows for field, value in row.items() if isinstance(value, Fraction)} if exact else set()
    fields = (*rows[0], *(f"{field}_exact" for field in rows[0] if field in fractions))
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            vals = {field: _scalar(value) for field, value in row.items()}
            if exact:
                vals.update({f"{field}_exact": str(row[field]) if row[field] is not None else None
                             for field in row if field in fractions})
            writer.writerow(vals)


def build(root):
    base = root / R113 / "shared"
    status = json.loads((base / "status.json").read_text(encoding="utf-8"))
    return analyze(read_rows(base / "ledger.csv.gz"), read_rows(base / "orders.csv.gz"), status)


def summarize(tables, root):
    phase = {side: Counter() for side in ("BUY", "SELL")}
    for row in tables["phases"]:
        phase[row["side"]].update({name: row[name] for name in FLOW_FIELDS})
    manifest = R113 / "sol_4.sha256"
    steps = tables["steps"]
    overall_limits = [row for row in tables["tick_buckets"] if row["model"] == "ALL" and row["side"] == "ALL"]
    return {
        "base_sha": BASE, "source_manifest": manifest.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / manifest).read_bytes()).hexdigest(),
        "python": "CPython 3.13", "evidence": "SYNTHETIC_ONLY", "money_unit": "micro_USD", "price_unit": "cent",
        "decision_steps": len(steps), "tape_rows": tables["tape_rows"], "blocks": len(tables["blocks"]),
        "first_step": 72, "last_step": 599, "phase_totals": phase,
        "gates": tables["gates"], "technical_stops": tables["technical_stops"],
        "no_guarantee_all_sales_filled": tables["no_guarantee_all_sales_filled"],
        "failed_sales_with_buy_cancellation": tables["failed_sales_with_buy_cancellation"],
        "all_orders": sum(r["orders"] for r in steps), "all_fills": sum(r["fills"] for r in steps),
        "zero_turnover_steps": sum(not r["fills"] for r in steps),
        "combined_rate_rows": [row for row in tables["rates"] if row["block"] == "ALL"],
        "tick_checks": overall_limits,
        "same_integer_offers_changed": sum(r["sent_different_at_exact_10bp_rows"] for r in overall_limits),
        "one_cent_more_boundary_offers": sum(r["sent_at_first_adverse_tick_beyond_limit_rows"] for r in overall_limits),
        "largest_one_cent_cases": [row for row in tables["examples"] if row["example"] == "MAX_ONE_CENT"],
        "market_execution_probability": "UNKNOWN", "real_order_book_depth": "UNKNOWN",
        "real_execution_slippage": "UNKNOWN", "market_years_completed": 0, "market_run": "STOP",
    }


def _int(value):
    return f"{value:,}".replace(",", " ")


def _fmt(value, digits=4):
    if value is None:
        return "UNKNOWN"
    f = Fraction(value)
    v = Decimal(f.numerator) / Decimal(f.denominator)
    return f"{v:,.{digits}f}".replace(",", " ").replace(".", ",")


def _row(*values):
    return "| " + " | ".join(str(value) for value in values) + " |"


def render_section(summary, tables):
    buy, sell = (summary["phase_totals"][side] for side in ("BUY", "SELL"))
    stages = []
    for field, label in (
        ("desired", "Исходная разница цели и остатка"),
        ("cash_trim", "Сокращение при кассовой проверке"),
        ("initial", "Подача после кассовой проверки"),
        ("limit_trim", "Сокращение при проверке лимитов"),
        ("no_guarantee", "Заблокировано из-за отсутствия гарантии"),
        ("conditional", "Условно разрешено"),
        ("sale_cancel", "Отменено до подачи из-за обязательной продажи"),
        ("sent", "Отправлено"),
        ("price_reject", "Отклонено по цене"),
        ("filled", "Исполнено"),
    ):
        stages.append(_row(label, *(_int(c[f"{field}_{unit}"]) for c in (buy, sell) for unit in ("rows", "shares"))))
    table_stages = "\n".join(stages)

    labels = {"LT_10": "< 10", "10_25": "10 - <25", "25_50": "25 - <50", "GE_50": "≥ 50"}
    table_limits = "\n".join(
        _row(labels[row["bucket"]], _int(row["initial_rows"]), _int(row["zero_adverse_cap_rows"]),
             _fmt(row["effective_cap_mean_pct"], 6), _fmt(row["effective_cap_mean_bp"]),
             _int(row["sent_rows"]), _int(row["sent_price_refused_rows"]), _int(row["sent_different_at_exact_10bp_rows"]))
        for row in summary["tick_checks"]
    )
    table_costs = "\n".join(
        _row(row["model"], _fmt(row["gross_usd"], 2), _fmt(row["fee_usd"], 2),
             _fmt(row["slippage_usd"], 2), _fmt(row["slippage_pct"], 6), _fmt(row["slippage_bp"]),
             _fmt(row["absolute_slippage_bp"]), _fmt(row["total_cost_bp"]))
        for row in summary["combined_rate_rows"] if row["side"] == "ALL"
    )
    all_sales = sum(summary["no_guarantee_all_sales_filled"].values())
    failed_step = next(r for r in tables["examples"] if r["example"] == "FAILED_REQUIRED" and r["required"] == 1)
    failed = next(r for r in tables["steps"] if (r["model"], r["step"]) == (failed_step["model"], failed_step["step"]))
    no_guarantee = next(r for r in tables["examples"] if r["example"] == "NO_GUARANTEE_FILLED_SALES")
    saved_sales = next(r for r in tables["steps"] if (r["model"], r["step"]) == (no_guarantee["model"], no_guarantee["step"]))
    widest = summary["largest_one_cent_cases"][0]
    return f"""# Лимиты, фактические подачи и издержки учебного исполнения R113

Три сохраненные цепочки H, B и M содержат по 528 шагов, с 72 по 599. Цены, прогнозы и состояния относятся к вымышленной ленте TEST. Проверено {_int(summary['tape_rows'])} строк по выпускам и {_int(summary['decision_steps'])} решений

## От цели до сделки

| Фаза | Строки покупок | Акции покупок | Строки продаж | Акции продаж |
| --- | ---: | ---: | ---: | ---: |
{table_stages}

Баланс акций на каждой фазе точный. Сокращенная частично строка остается в следующем наборе. В числовом балансе строк сокращение считается снятием только при переходе количества в ноль. Поля initial, conditional и sent у каждой продажи совпадают. На {_int(all_sales)} шагах STOP без гарантии при наличии исходных покупок были исполнены все поданные продажи. Например, {saved_sales['model']} на шаге {saved_sales['step']} отправил и исполнил {saved_sales['sell_filled_rows']} продаж, а все {saved_sales['buy_initial_rows']} исходные покупки остались заблокированы. STOP в этих шагах означает заранее определенное защитное действие

При отказе обязательной продажи сохраняются уже состоявшиеся продажи. На шаге {failed_step['step']} у {failed_step['model']} поступило предложение {failed_step['price']} центов по обязательной продаже {failed_step['key']} при лимите {failed_step['limit']}. Предложение на {_fmt(Fraction(failed_step['gap'] * 10_000, failed_step['mark']))} б.п. хуже отметки превысило эффективную границу {_fmt(failed_step['effective_cap_bp'])} б.п. Ценовой отказ оставил без исполнения {abs(failed_step['sent'])} акций этой продажи. После условной проверки было {_int(failed['buy_conditional_shares'])} акций покупок, весь объем отменен до подачи. Число других исполненных продаж равно {failed['sell_filled_rows']}. У отмененных до подачи покупок цена предложения не раскрывалась. [Примеры](examples.csv), [этапы по моделям и обязательности](phases.csv), [сверка шагов](steps.csv)

## Сдвиг цены исполнения и комиссия

Для исполненного подписанного количества q, цены p и отметки m в центах валовой оборот равен Σ|q|p, объем по отметкам равен Σ|q|m. Знаковое проскальзывание равно Σq(p − m), сумма абсолютного отклонения равна Σ|q(p − m)|. Положительное знаковое отклонение ухудшает счет. Центовые суммы умножаются на 10 000 для миллионных USD. Комиссия равна 3 миллионным USD на цент оборота

Доли затрат делятся на объем по отметкам только исполненных количеств. Для процентов отношение умножается на 100, для базисных пунктов на 10 000. Средневзвешенный сдвиг использует вес |q|m. В {_int(summary['zero_turnover_steps'])} шагах оборот равен нулю, доля издержек UNKNOWN

| Модель | Оборот, USD | Комиссия, USD | Знаковое проскальзывание, USD | Проскальзывание, % | Проскальзывание, б.п. | Абсолютный сдвиг, б.п. | Комиссия плюс проскальзывание, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{table_costs}

В учебных данных преимущество по цене над отметкой покрывает комиссию у H и M. У B их сумма положительна. Знак агрегата не говорит о знаке каждой сделки. В [разрезе покупки и продажи](rates.csv) есть доллары, доли, минимумы, максимумы и взвешенные 10-й, 50-й и 90-й процентили знакового и абсолютного отклонения. В [таблице блоков](blocks.csv) приведены NAV до первого и после последнего шага, потеря со знаком и оборот. Оборот блока равен валовому обороту за 12 шагов, деленному на средний NAV до решения. Блоки описывают непрерывный учебный счет

## Лимит 10 б.п. и ценовая сетка

Для отметки m в центах допустимое неблагоприятное отклонение k равно floor(m/1000). Лимит покупки равен m + k, продажи m − k. Достижимая граница составляет 100k/m процентов или 10 000k/m б.п. В таблице она взвешена по объему по отметкам всех ненулевых initial, включая снятые до подачи

| Отметка, USD | Initial | Нулевой предел | Средний предел, % | Средний предел, б.п. | Отправлено | Ценовых отказов | Иной ответ при точных 10 б.п. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{table_limits}

При фиксированной отметке один цент расширяет предел на 10 000/m б.п. Наименьшая отметка {_fmt(Fraction(widest['mark'], 100), 2)} USD относится к {widest['key']} на шаге {widest['step']}. Ей соответствует максимальное расширение {_fmt(widest['extra_cent_gain_bp'])} б.п. Эти покупки сняты до подачи. По ним геометрия лимита известна, предложения нет

На одинаковых целочисленных предложениях неблагоприятное отклонение x в центах тоже целое. Неравенство x ≤ floor(m/1000) равносильно 1 000x ≤ m, то есть точной границе 10 б.п. Среди {_int(summary['all_orders'])} отправленных заявок расхождений {_int(summary['same_integer_offers_changed'])}. В корзине от 50 USD все восемь строк остались до подачи. Еще {_int(summary['one_cent_more_boundary_offers'])} предложений находятся ровно на один цент за действующим лимитом. Это арифметическая чувствительность уже наблюденных предложений. [Корзины по моделям и сторонам](tick_buckets.csv), [денежная сверка](costs.csv)

Лента TEST задает цену предложения и двоичный исход заявки. Реальная очередь, глубина стакана, частичное исполнение и рыночное проскальзывание UNKNOWN. Пройденных программой рыночных лет здесь 0, рыночный расчет STOP
"""


def run(root, out):
    tables = build(root)
    summary = summarize(tables, root)
    out.mkdir(parents=True, exist_ok=False)
    for name in CSV_NAMES:
        write_csv(out, name, tables[name], exact=name in ("rates", "tick_buckets", "blocks"))
    (out / "summary.json").write_text(json.dumps(_machine(summary), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(render_section(summary, tables), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
