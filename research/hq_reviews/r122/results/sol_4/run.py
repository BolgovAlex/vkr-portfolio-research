"""Воспроизвести согласование подач и оценки позиций на входах R122."""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import executions, value

CYCLE = Path("research/hq_reviews/r122")
BASE = "452dc2f89e6f83aee1b94ae9b983a656895ef1be"
INPUTS = ("calendar", "orders", "fills", "packets", "fixture", "marks")
EXAMPLES = (
    ("2019", "H", "407", "2019-01-31", ("2019-01-31", "2019-02-01")),
    ("2020", "H", "3", "2020-02-28", ("2020-02-28", "2020-03-02")),
    ("2020", "H", "245", "2020-02-28", ("2020-03-02", "2020-03-03")),
)


def _read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def _books(shared):
    books = defaultdict(dict)
    for name in INPUTS[:-1]:
        for row in _read(shared / f"{name}.csv"):
            books[row["year"], row["model"]].setdefault(name, []).append(row)
    by_day = defaultdict(list)
    for row in _read(shared / "marks.csv"):
        by_day[row["date"]].append(row)
    for book in books.values():
        book["marks"] = [row for day in book["calendar"] for row in by_day[day["date"]]]
    return dict(sorted(books.items()))


def _fixture(calendar, rows):
    cases = {
        row["date"]: {"year": row["year"], "model": row["model"], "date": row["date"], "prior": {}, "positions": {}}
        for row in calendar
    }
    seen = set()
    for row in rows:
        day, issue = row["date"], row["issue"]
        if (day, issue) in seen or day not in cases:
            raise ValueError(f"fixture: повторный ключ или чужая дата {(day, issue)}")
        seen.add((day, issue))
        state = cases[day]
        if (row["year"], row["model"]) != (state["year"], state["model"]):
            raise ValueError(f"fixture: чужая книга {(day, issue)}")
        for target, source in (("prior", "prior"), ("positions", "closing")):
            qty = int(row[source])
            if qty < 0:
                raise ValueError(f"fixture.{source}: отрицательный остаток {(day, issue)}")
            if qty:
                state[target][issue] = qty
    return cases


def _prices(rows):
    return {
        (row["date"], row["issue"]): None if row["main"] in ("UNKNOWN", "") else Fraction(row["main"])
        for row in rows
    }


def _gap(price, limit, qty):
    if price is None:
        return None, None, None
    per_share = (limit - price) if qty > 0 else (price - limit)
    return per_share, 10_000 * per_share / limit, abs(qty) * per_share


def _order_rows(admitted, orders, marks):
    requests = {(row["date"], row["issue"]): row for row in orders}
    for row in admitted:
        request = requests[row["date"], row["issue"]]
        limit, sent = Fraction(request["limit"]), int(request["qty"])
        main = marks.get((row["execution"], row["issue"]))
        market_unit, market_bp, market_total = _gap(main, limit, sent)
        qty, price, fee = row["qty"], row["price"], row["fee"]
        fill_unit, fill_bp, fill_total = _gap(price, limit, qty)
        net_gap = net_gap_bp = fee_limit_bp = trade_cash = None
        if qty is not None:
            net_gap = fill_total - fee
            limit_nominal = abs(qty) * limit
            net_gap_bp = 10_000 * net_gap / limit_nominal
            fee_limit_bp = 10_000 * fee / limit_nominal
            trade_cash = -qty * price - fee
        yield {
            **row, "side": "BUY" if sent > 0 else "SELL", "submitted_qty": sent, "limit_usd": limit,
            "execution_main_usd": main, "main_gap_usd_per_share": market_unit, "main_gap_bp_of_limit": market_bp,
            "main_gap_usd_on_order_qty": market_total, "fill_gap_usd_per_share": fill_unit,
            "fill_gap_bp_of_limit": fill_bp, "fill_gap_usd_on_filled_qty": fill_total,
            "fee_bp_of_filled_limit_nominal": fee_limit_bp, "fill_gap_less_fee_usd": net_gap,
            "fill_gap_less_fee_bp_of_limit": net_gap_bp, "trade_cash_usd": trade_cash,
        }


def _value_rows(valuations, inventory, marks):
    daily = []
    positions = []
    for row in valuations:
        day = row["date"]
        lots = inventory[day]["positions"]
        identity = {field: row[field] for field in ("year", "model", "date")}
        observed = {issue: amount for issue, amount in row["values"].items() if amount is not None}
        daily.append({
            **identity, "position_keys": len(lots), "known_position_keys": len(observed),
            "known_stocks_usd": sum(observed.values(), Fraction(0)), "stocks_usd": row["stocks"],
            "status": "UNKNOWN" if row["stocks"] is None else "VALUED_FIXTURE",
        })
        positions.extend({
            **identity, "issue": issue, "qty": lots[issue], "main_usd_per_share": marks.get((day, issue)),
            "value_usd": amount,
        } for issue, amount in row["values"].items())
    return daily, positions


def _analyze(book):
    calendar, orders, fills, packets, fixture, marks = (book[name] for name in INPUTS)
    admitted = executions(calendar, orders, fills, packets, marks)
    inventory = _fixture(calendar, fixture)
    valuations = value(calendar, list(inventory.values()), marks)
    prices = _prices(marks)
    daily, positions = _value_rows(valuations, inventory, prices)
    return list(_order_rows(admitted, orders, prices)), daily, positions, inventory, prices


def _prefix(book, asof):
    # Только строки, физически записанные в отдельные CSV, поступают в функции
    with TemporaryDirectory() as temp:
        inputs = {}
        for name in INPUTS:
            rows = book[name]
            path = Path(temp) / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(row for row in rows if row["date"] <= asof)
            inputs[name] = _read(path)
    return inputs


def _examples(books):
    output = []
    for year, model, issue, signal, cutoffs in EXAMPLES:
        for asof in cutoffs:
            prefix = _prefix(books[year, model], asof)
            admitted, daily, positions, inventory, marks = _analyze(prefix)
            example = next(r for r in admitted if r["date"] == signal and r["issue"] == issue)
            qty = inventory[asof]["positions"].get(issue, 0)
            amount = next((r["value_usd"] for r in positions if r["date"] == asof and r["issue"] == issue), Fraction(0))
            output.append({
                "year": year, "model": model, "asof": asof, "issue": issue, "signal": signal,
                "execution": example["execution"], "status": example["status"], "submitted_qty": example["submitted_qty"],
                "limit_usd": example["limit_usd"], "filled_qty": example["qty"], "filled_price_usd": example["price"],
                "fee_usd": example["fee"], "execution_main_usd": example["execution_main_usd"],
                "main_gap_bp_of_limit": example["main_gap_bp_of_limit"],
                "main_gap_usd_on_order_qty": example["main_gap_usd_on_order_qty"],
                "main_at_asof_usd": marks.get((asof, issue)), "trade_cash_usd": example["trade_cash_usd"],
                "fixture_prior_qty": inventory[asof]["prior"].get(issue, 0), "fixture_qty": qty, "fixture_value_usd": amount,
                "fixture_stocks_usd": daily[-1]["stocks_usd"],
            })
    return output


def _tight_cases(orders):
    tight = []
    for side in ("BUY", "SELL"):
        recorded = [r for r in orders if r["status"] == "RECORDED" and r["side"] == side]
        for criterion in ("fill_gap_bp_of_limit", "fill_gap_less_fee_usd"):
            bound = min(r[criterion] for r in recorded)
            tight.extend({"criterion": criterion, **r} for r in recorded if r[criterion] == bound)
    absent = [r for r in orders if r["status"] == "NO_RECORD" and r["main_gap_bp_of_limit"] is not None]
    bound = min(abs(r["main_gap_bp_of_limit"]) for r in absent)
    tight.extend({"criterion": "no_record_main_nearest_limit", **r} for r in absent if abs(r["main_gap_bp_of_limit"]) == bound)
    return tight


def _book_summary(year, model, orders, daily, positions):
    status = Counter(row["status"] for row in orders)
    fills = [row for row in orders if row["status"] == "RECORDED"]
    return {
        "year": year, "model": model, "first_date": daily[0]["date"], "last_date": daily[-1]["date"],
        "calendar_rows": len(daily), "orders": len(orders), "recorded": status["RECORDED"],
        "no_record": status["NO_RECORD"], "pending": status["PENDING"],
        "mark_matches": sum(row["mark_match"] is True for row in fills),
        "mark_conflicts": sum(row["mark_match"] is False for row in fills),
        "unknown_fill_marks": sum(row["mark_match"] is None for row in fills),
        "buy_recorded": sum(row["side"] == "BUY" for row in fills),
        "sell_recorded": sum(row["side"] == "SELL" for row in fills),
        "buy_fee_usd": sum((row["fee"] for row in fills if row["side"] == "BUY"), Fraction(0)),
        "sell_fee_usd": sum((row["fee"] for row in fills if row["side"] == "SELL"), Fraction(0)),
        "position_rows": len(positions), "unknown_position_values": sum(row["value_usd"] is None for row in positions),
        "unknown_daily_stock_values": sum(row["stocks_usd"] is None for row in daily),
        "final_stocks_fixture_usd": daily[-1]["stocks_usd"],
    }


def _machine(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, list):
        return [_machine(item) for item in value]
    if isinstance(value, dict):
        return {key: _machine(item) for key, item in value.items()}
    return value


def _csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(_machine(rows))


def _display(value, places=2):
    f = Fraction(value)
    formatted = format(Decimal(f.numerator) / Decimal(f.denominator), f",.{places}f")
    return formatted.replace(",", " ").replace(".", ",")


def section(summary):
    ex2019, due2019, ex2020, due2020, buy, hold = summary["asof_examples"]
    tight_h = [
        row for row in summary["tight_cases"] if row["criterion"] == "fill_gap_bp_of_limit" and row["model"] == "H"
    ]
    closest = [row for row in summary["tight_cases"] if row["criterion"] == "no_record_main_nearest_limit"]
    closest_absent = closest[0]
    closest_books = " и ".join(row["model"] for row in closest)
    lines = [
        "# Допуск исполнения и дневная оценка акций",
        "",
        f"В девяти книгах трех отдельных стартов принято {_display(summary['recorded'], 0)} сохраненных исполнений "
        f"из {_display(summary['orders'], 0)} подач. По {summary['no_record']} наступившим заявкам записи исполнения нет. "
        "Договорной лимит сверяется с ценой сделки, основная дневная отметка проверяется отдельно. "
        f"У всех {_display(summary['mark_matches'], 0)} исполнений две цены совпали точно. Комиссия по каждой исполненной строке "
        "равна 3 б.п. от ее номинала",
        "",
        "## Цена и состав на физическом срезе",
        "",
        "| Выпуск H | Срез | Статус подачи | Основная отметка, USD | Акции по условному составу | Стоимость выпуска, USD |",
        "| --- | --- | --- | ---: | ---: | ---: |",
    ]
    for row in (ex2019, due2019, ex2020, due2020, buy, hold):
        lines.append(
            f"| {row['issue']} | {row['asof']} | {row['status']} | {_display(row['main_at_asof_usd'])} "
            f"| {row['fixture_qty']} | {_display(row['fixture_value_usd'])} |"
        )
    lines.extend([
        "",
        f"Для выпуска 407 подано {due2019['submitted_qty']} акции по лимиту {_display(due2019['limit_usd'])} USD. "
        f"Отметка следующей сессии дала {_display(due2019['main_gap_bp_of_limit'], 3)} б.п. от лимита "
        f"и {_display(due2019['main_gap_usd_on_order_qty'])} USD на заявленный объем. Для выпуска 3 при "
        f"{due2020['submitted_qty']} акциях и лимите {_display(due2020['limit_usd'])} USD получено "
        f"{_display(due2020['main_gap_bp_of_limit'], 3)} б.п. и {_display(due2020['main_gap_usd_on_order_qty'])} USD. "
        "Минус означает неблагоприятную для стороны отметку. Количество, цена и комиссия исполнения у обеих "
        "подач UNKNOWN. Нулевая оценка выпусков в таблице следует из пустого остатка условной книги",
        "",
        f"В книге H старта 2020 позиция по выпуску 245 выросла с {buy['fixture_prior_qty']} до "
        f"{buy['fixture_qty']} акций после покупки по {_display(buy['filled_price_usd'])} USD. "
        f"Списание по сохраненной сделке с комиссией составляет {_display(-buy['trade_cash_usd'], 6)} USD. "
        f"На первом закрытии пакет стоил {_display(buy['fixture_value_usd'])} USD, на следующем при тех же акциях "
        f"{_display(hold['fixture_value_usd'])} USD. Изменение на "
        f"{_display(hold['fixture_value_usd'] - buy['fixture_value_usd'])} USD целиком относится к смене отметки",
        "",
        "## Ближайшие границы",
        "",
        "Для покупки запас на акцию равен лимиту за вычетом цены, для продажи цене за вычетом лимита. "
        "Базисные пункты считаются от лимита. Денежный запас исполнения использует исполненное количество, "
        "а сравнение с отметкой использует заявленное. Для оценки расходов из запаса в USD вычитаем комиссию. "
        "Полученная сумма измеряет запас относительно лимита без комиссии",
        "",
        "| Сторона | Исполнение | Выпуск | Книга примера | Запас, б.п. | Запас, USD | Комиссия, USD | Запас после комиссии, USD |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: |",
    ])
    for row in tight_h:
        lines.append(
            f"| {row['side']} | {row['execution']} | {row['issue']} | {row['model']} "
            f"| {_display(row['fill_gap_bp_of_limit'], 3)} | {_display(row['fill_gap_usd_on_filled_qty'])} "
            f"| {_display(row['fee'], 6)} | {_display(row['fill_gap_less_fee_usd'], 6)} |"
        )
    lines.extend([
        "",
        "Оба минимальных запаса в б.п. достигнуты тремя книгами в 2020 году на выпуске 245. "
        f"Из {summary['no_record']} подач без строки исполнения {summary['no_record_adverse_mark']} имеют "
        f"неблагоприятную отметку. Ближе всего к лимиту выпуск {closest_absent['issue']} у "
        f"{closest_books} на {closest_absent['execution']} "
        f"с запасом {_display(closest_absent['main_gap_bp_of_limit'], 3)} б.п. "
        "Одной отметки недостаточно, чтобы установить причину отсутствия исполнения или рыночное проскальзывание",
        "",
        f"Функция оценки вернула {_display(summary['position_rows'], 0)} стоимостей отдельных позиций и "
        f"{_display(summary['calendar_rows'], 0)} дневных сумм на переданном арифметическом составе. Показанные количества "
        "условны и зависят от совпадения архивных единиц R70 и R116. Расчет не подтверждает корпоративные "
        "изменения количества, внешнее исполнение и брокерские остатки. Они остаются UNKNOWN. Новый торговый прогон STOP",
        "",
        "[Подачи и исполнения](orders_checked.csv), [позиции](position_values.csv), "
        "[дневная оценка](daily_values.csv), [физические срезы](asof_examples.csv), [ближайшие случаи](tight_cases.csv)",
    ])
    return "\n".join(lines) + "\n"


def run(root, out):
    books = _books(root / CYCLE / "shared")
    orders, daily, positions, checks = [], [], [], []
    for (year, model), book in books.items():
        admitted, closed, holdings, _, _ = _analyze(book)
        orders.extend(admitted)
        daily.extend(closed)
        positions.extend(holdings)
        checks.append(_book_summary(year, model, admitted, closed, holdings))
    examples = _examples(books)
    tight = _tight_cases(orders)
    status = Counter(row["status"] for row in orders)
    summary = {
        "base_sha": BASE, "manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "orders": len(orders), "recorded": status["RECORDED"], "no_record": status["NO_RECORD"],
        "pending": status["PENDING"], "mark_matches": sum(b["mark_matches"] for b in checks),
        "no_record_adverse_mark": sum(
            row["status"] == "NO_RECORD" and row["main_gap_bp_of_limit"] is not None and row["main_gap_bp_of_limit"] < 0
            for row in orders
        ),
        "no_record_cause": "UNKNOWN", "broker_execution": "UNKNOWN", "market_rerun": "STOP",
        "position_rows": len(positions), "calendar_rows": len(daily), "books": checks,
        "asof_examples": examples, "tight_cases": tight,
    }
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in (
        ("orders_checked", orders), ("daily_values", daily), ("position_values", positions),
        ("asof_examples", examples), ("tight_cases", tight), ("by_book", checks),
    ):
        _csv(out / f"{name}.csv", rows)
    (out / "summary.json").write_text(json.dumps(_machine(summary), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
