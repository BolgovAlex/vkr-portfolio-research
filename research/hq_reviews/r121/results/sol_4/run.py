"""Выход Sol 4 для учета сохраненных исполнений R121."""

import argparse
import csv
import json
import sys
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

# Прямой запуск с -I исключает каталог сценария из sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import MODELS
from audit import LAST, MICRO_PER_USD, build

CYCLE = Path("research/hq_reviews/r121")
BASE = "cc4eafe8986c973953b151d8acfbf084f313505e"
UNKNOWN = "UNKNOWN"


def _machine(value):
    if value is None:
        return UNKNOWN
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {key: _machine(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_machine(item) for item in value]
    return value


def _decimal(value, places):
    rate = Fraction(value)
    raw = format(Decimal(rate.numerator) / Decimal(rate.denominator), f",.{places}f")
    return raw.replace(",", " ").replace(".", ",")


def _usd(micro):
    return _decimal(Fraction(micro, MICRO_PER_USD), 6)


def _book_summary(rows, cash):
    out = {}
    for model in MODELS:
        trades = [r for r in rows if r["model"] == model]
        peak = max(
            (row for row in cash if row["model"] == model),
            key=lambda row: row["early_cash_overstatement_at_close_micro"],
        )
        out[model] = {
            "transfer_rows": len(trades),
            "buy_fills": sum(int(row["filled"]) > 0 for row in trades),
            "sell_fills": sum(int(row["filled"]) < 0 for row in trades),
            "refusals": sum(int(row["filled"]) == 0 for row in trades),
            "buy_debit_micro": sum(int(row["buy_micro"]) for row in trades),
            "net_sale_receivable_micro": sum(int(row["sale_micro"]) for row in trades),
            "fee_micro": sum(int(row["fee_micro"]) for row in trades),
            "peak_early_cash_overstatement_date": peak["date"],
            "peak_early_cash_overstatement_micro": peak["early_cash_overstatement_at_close_micro"],
            "peak_pending_gross_micro": peak["pending_gross_at_close_micro"],
            "peak_overstatement_share_of_pending_gross": peak["overstatement_share_of_pending_gross"],
        }
    return out


def summarize(root, result):
    big_b = next(row for row in result["focus"] if row["case"] == "B_MAX_NET_SALE")
    sale_day, release_day = (
        next(row for row in result["cash_effects"] if row["model"] == "B" and row["date"] == day)
        for day in (big_b["execution"], big_b["release"])
    )
    batch_net = sale_day["new_sale_net_micro"]
    batch_gross = sale_day["new_sale_gross_micro"]
    return {
        "base_sha": BASE,
        "input_manifest": (CYCLE / "sol_4.sha256").as_posix(),
        "input_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "last_session": LAST,
        "transfers": len(result["transfers"]),
        "checked_batches": len(result["batch_checks"]),
        "fee_bp_each_side": 3,
        "books": _book_summary(result["transfers"], result["cash_effects"]),
        "cutoffs": result["asof_checks"],
        "focus": result["focus"],
        "b_batch_early_cash_delta_micro": batch_net,
        "b_batch_pending_sale_nominal_micro": batch_gross,
        "b_batch_early_cash_delta_share": Fraction(batch_net, batch_gross),
        "b_sale_release_day_available_at_open_micro": release_day["released_at_open_micro"],
        "b_sale_release_day_outstanding_at_close_micro": release_day["early_cash_overstatement_at_close_micro"],
        "actual_broker_settlement": UNKNOWN,
        "wide_market_run": "STOP",
    }


def section(data):
    focus = {row["case"]: row for row in data["focus"]}
    t = focus["H_T_REFUSAL"]
    b = focus["B_MAX_NET_SALE"]
    purchases = sum(row["buy_fills"] for row in data["books"].values())
    sales = sum(row["sell_fills"] for row in data["books"].values())
    refused = sum(row["refusals"] for row in data["books"].values())
    december_submissions = sum(row["not_due_rows"] for row in data["cutoffs"] if row["asof"] == b["signal"])
    lines = [
        "# Как сохраненные исполнения входят в дневной счет США",
        "",
        f"Из {data['transfers']} сохраненных результатов программа передает {purchases} покупок, {sales} продаж "
        f"и {refused} явных отказа. Знак и размер изменения лота берутся из исполнения. "
        f"Комиссия 3 б.п. проверена на каждой строке, {data['checked_batches']} пакетам сверены число подач и "
        "резерв по покупкам. На дату сделки покупка списывает номинал с комиссией, продажа уменьшает лот "
        "и создает требование на номинал за вычетом комиссии. Поле release задает дату сессии, "
        "с открытия которой выручка становится доступной",
        "",
        "## Отказ T и выручка B",
        "",
        f"У H по выпуску 3 (T) на {t['execution']} сохранена подача на {t['sent']} акции. "
        f"Условное закрытие {_decimal(t['recorded_close_usd_per_share'], 2)} USD выше лимита "
        f"{_decimal(t['limit_usd_per_share'], 2)} USD на {_decimal(t['close_minus_limit_usd_per_share'], 2)} USD на акцию. "
        f"Номинал поданной заявки по лимиту {_decimal(t['requested_nominal_at_limit_usd'], 2)} USD. "
        "Сохраненный исход равен нулю акций, поэтому изменение лота, комиссия и списание кассы равны нулю. "
        "При нулевом исполненном номинале доля от него не определена",
        "",
        f"Наибольшая чистая выручка B по одной продаже относится к выпуску {b['issue']}. На {b['execution']} исполнено "
        f"{-b['filled']} акции по {_decimal(b['recorded_close_usd_per_share'], 2)} USD. Номинал "
        f"{_decimal(b['executed_nominal_usd'], 2)} USD, комиссия {_decimal(b['fee_usd'], 6)} USD, "
        f"чистая выручка {_decimal(b['sale_receivable_usd'], 6)} USD "
        f"({_decimal(100 * b['sale_share_of_executed_nominal'], 2)}% номинала). Эта выручка доступна "
        f"с открытия {b['release']}. Ее досрочное зачисление завысило бы доступную кассу "
        f"на {_decimal(b['early_cash_overstatement_usd_if_sale_released_at_trade'], 6)} USD "
        "с закрытия сделки до расчетного открытия",
        "",
        f"Для всех продаж B в этой же сессии досрочное зачисление завысило бы доступную кассу "
        f"на {_usd(data['b_batch_early_cash_delta_micro'])} USD из номинала "
        f"{_usd(data['b_batch_pending_sale_nominal_micro'])} USD, то есть "
        f"{_decimal(100 * data['b_batch_early_cash_delta_share'], 2)}%. "
        f"На расчетном открытии зачисляется {_usd(data['b_sale_release_day_available_at_open_micro'])} USD, "
        "и завышение от этих требований исчезает. Это изменение доступных денег от торговых проводок. "
        "Дивиденды, прочие деньги и оценка лотов ведутся отдельными модулями",
        "",
        "## Два физически усеченных входа",
        "",
        "| Срез | Книга | Подачи | Доступные результаты | Еще не наступили | Первая плановая сессия будущих подач |",
        "| --- | --- | ---: | ---: | ---: | --- |",
    ]
    for row in data["cutoffs"]:
        values = (
            row["asof"], row["model"], row["submitted_rows"], row["outcome_rows"],
            row["not_due_rows"], row["first_not_due_execution"],
        )
        lines.append("| " + " | ".join(map(str, values)) + " |")
    lines.extend([
        "",
        f"В физическом срезе по {b['signal']} подан пакет на {b['execution']}, файл результатов заканчивается "
        f"ноябрьскими исполнениями. Все {december_submissions} декабрьские подачи остаются в очереди без изменения лотов и кассы. "
        "Отсутствие результата после наступления его даты вызывает явную остановку зависимой книги. "
        "Чистая выручка декабрьских продаж появляется только в полном срезе",
        "",
        "Это восстановление проводок сохраненной модели. Факт выплаты через брокера и внешнее исполнение "
        "остаются UNKNOWN. Новый прогон и расчет широкого рынка STOP",
        "",
        "[Проводки](transfers.csv), [контроль пакетов](batch_checks.csv), [доступная выручка](cash_effects.csv), "
        "[физические срезы](asof_checks.csv), [две записи](focus.csv)",
    ])
    return "\n".join(lines) + "\n"


def run(root, out):
    result = build(root / CYCLE / "shared")
    summary = summarize(root, result)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in result.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: _machine(value) for key, value in row.items()} for row in rows)
    (out / "summary.json").write_text(
        json.dumps(_machine(summary), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
