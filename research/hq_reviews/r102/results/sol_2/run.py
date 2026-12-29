"""Датированные срезы и независимый учебный счет на 300 месяцах"""

import csv
from collections import Counter
from dataclasses import asdict, replace
from decimal import Decimal
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from account import START, SYMBOLS, USD, Instruction, Position, State, advance, checkpoint, initial, prescribed, replay, restore
from adapter import SAMPLES, after_index, after_metrics, as_of, calendar, for_orders, frozen_views, read_rows
from reuse_r101 import HORIZONS, timeline


BASE = "4afdfa727c84db6fefa8a0b36273502a7303264c"


def month_row(row, cal, views, evidence, issues):
    month, after = row["month"], row["return_month"]
    signal, _ = cal[month]
    snap = views[signal]
    d = after_metrics(snap, evidence.get(signal), issues.get(signal), cal[after][0])
    known = snap.rows is not None
    p_mark = sum(key.p_status == "P" for key in snap.keys) if known else None
    return dict(
        month=month, return_month=after, rows=snap.rows, p_count=p_mark,
        confirmed_next=d["confirmed_next"], unknown_next=d["unknown_next"],
        blocked_for_orders=snap.rows-len(for_orders(snap)) if known else None,
        signal=signal, snapshot_status=snap.status, snapshot_reason=snap.reason,
        order_status="STOP", order_reason="ISSUE_IDENTITY_UNCONFIRMED",
        unknown_p=sum(key.p_status == "UNKNOWN" for key in snap.keys) if known else None,
        source_conflicts=sum(key.conflict == 1 for key in snap.keys) if known else None,
        missing_next=d["missing_next"], next_session=d["next_session"], after_month_end=d["after_month_end"],
        after_status=d["after_status"], after_reason=d["after_reason"],
    )


def snapshot_examples(cal, views):
    for month in SAMPLES:
        date, _ = cal[month]
        snap = views[date]
        for key in snap.keys:
            yield dict(month=month, **asdict(key), snapshot_status=snap.status, p_status=key.p_status,
                       order_allowed=int(key.order_allowed), order_status="STOP", reasons="|".join(key.reasons))


def horizon_counts(grid, cal, views):
    for h in HORIZONS:
        rows = [r for r in grid if r[f"y{h}"] == "1"]
        count = Counter()
        full = Counter()
        for row in rows:
            coin = cal.get(row["month"])
            if coin is None:
                continue
            count["calendar"] += 1
            view = views[coin[0]]
            if view.status != "OK" or not view.keys:
                continue
            count["signal"] += 1
            eligible = sum(key.p_status == "P" for key in view.keys)
            count["p"] += eligible > 0
            count["p16"] += eligible >= 16
            count["p200"] += eligible >= 200
            full[row["return_month"][:4]] += 1
        yield dict(years=h, required=len(rows), first_month=rows[0]["month"], last_month=rows[-1]["month"],
                   market_status="UNKNOWN", archive_calendar_months=count["calendar"],
                   reconstructed_months=count["signal"], missing_reconstruction_months=len(rows)-count["signal"],
                   evidence_p_months=count["p"], p16_months=count["p16"], p200_months=count["p200"], complete_reconstruction_years=sum(n == 12 for n in full.values()),
                   test_months=300 if h == 25 else None, market_months_executed_r102=0)


def test_account(months):
    start = initial("1996-12")
    terminal, rows, orders = replay(start, prescribed(months))
    reference = START + 51_980_000 + (len(months)//12 - 1)*52_280_000
    if len(months) != 300 or rows[-1]["nav_micro"] != reference or any(r["status"] != "OK" for r in rows):
        raise AssertionError("Учебный счет расходится с закрытой формулой")
    cut = 12*12
    saved, pre, placed = replay(start, prescribed(months), limit=cut)
    serial = json.dumps(checkpoint(saved), ensure_ascii=False, allow_nan=False)
    restored = restore(json.loads(serial))
    rear, post, rest = replay(restored, prescribed(months[cut:]))
    if (terminal, rows, orders) != (rear, pre+post, placed+rest):
        raise AssertionError("Продолжение после сериализации расходится")
    return terminal, rows, orders, json.loads(serial)


def demonstrations():
    priced = {"TEST_A": Instruction(2, 1000, 1000, 1000), "TEST_B": Instruction(2, 2000, 2000, 2000)}
    state = replace(initial("2021-06"), cash_micro=55*USD)
    _, budget, clipped = advance(state, "2021-07", priced)
    sale_state = State("2021-06", 3*USD, (Position("TEST_A", 10, 1000), Position("TEST_B", 0, 2000)))
    requests = {"TEST_A": Instruction(0, 1000, 999, 1000), "TEST_B": Instruction(1, 2000, 2000, 2000)}
    _, denied, limit = advance(sale_state, "2021-07", requests)
    requests["TEST_A"] = replace(requests["TEST_A"], execution_cents=1000)
    _, pending, orders = advance(sale_state, "2021-07", requests)
    if (clipped[1]["allocation"], limit[0]["execution"], orders[1]["allocation"]) != (
            "CASH_CLIPPED", "LIMIT_REJECTED", "NO_RESERVE"):
        raise AssertionError("Нарушена кассовая или лимитная граница")
    return dict(budget={"day": budget, "orders": clipped}, sale_limit={"day": denied, "orders": limit},
                sale_unavailable={"day": pending, "orders": orders})


def future_check(cal, views, series_file, months):
    signal = cal["2020-01"][0]
    kept = tuple(row for row in read_rows(series_file) if row["signal"] == signal)
    poisonous = ({"signal": cal["2020-02"][0]}, {"signal": cal["2021-12"][0]})
    base = views[signal]
    if as_of(signal, kept, base.rows) != base or as_of(signal, [*kept, *poisonous], base.rows) != base:
        raise AssertionError("Будущие поля повлияли на состав на дату")
    start = initial("1996-12")
    length = 144
    if replay(start, prescribed(months), length) != replay(start, prescribed(months[:length])):
        raise AssertionError("Будущее повлияло на ранее записанный счет")
    return dict(status="PASS", signal=signal, keys=base.rows, test_prefix_months=length)


def write_csv(path, rows):
    rows = iter(rows)
    first = next(rows)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=first.keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerow(first)
        writer.writerows(rows)


def render_demo(ledger, orders):
    packet = dict(symbols=SYMBOLS, ledger=ledger, orders=orders)
    raw = json.dumps(packet, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    html = (HERE / "demo_template.html").read_text(encoding="utf-8")
    script = (HERE / "demo.js").read_text(encoding="utf-8")
    return html.replace("{{DATA}}", raw).replace("{{SCRIPT}}", script)


def count(amount):
    return f"{amount:,}".replace(",", " ") if amount is not None else "н/д"


def money(amount, digits=2):
    if amount is None:
        return "н/д"
    return f"{Decimal(amount)/USD:,.{digits}f}".replace(",", " ").replace(".", ",")


def section(months, windows, terminal, rows, probes, sums):
    table = "\n".join(f"| {r['month']} | {count(r['rows'])} | {count(r['p_count'])} | {count(r['confirmed_next'])} | "
                      f"{count(r['blocked_for_orders'])} |" for r in months if r["month"] in SAMPLES)
    horizons = "\n".join(f"| {r['years']} | {r['required']} | {r['archive_calendar_months']} | "
                         f"{r['reconstructed_months']} | {r['missing_reconstruction_months']} |"
                         for r in windows)
    last = rows[-1]
    clipped = probes["budget"]["orders"][1]
    problem = next((r for r in months if r["unknown_next"]), None)
    if problem is None:
        missing = "В проверяемых строках P с явным флагом 0 следующего закрытия не найдено"
    else:
        missing = (f"Явный пропуск следующего закрытия затрагивает {problem['unknown_next']} ключ P "
                   f"на сигнале {problem['signal']}. Этот ключ сохраняется в исходном снимке")
    return f"""### От датированного снимка к непрерывному учебному счету

Адаптер сначала фиксирует ключи реконструкции на дату сигнала вместе с периодом включения, длинами предыстории, группами признаков и флагами качества. Поддержку P получает ряд с 253 допустимыми парами закрытий подряд без отмеченного конфликта. Проверка календаря и признака закрытия следующей сессии присоединяется отдельно по ключу даты и ряда. Отсутствие будущей отметки не меняет срез на сигнале. Ни устойчивый выпуск, ни версия источника, доступная на дату, не подтверждены. Поэтому все ключи заблокированы для заявок

| Сигнал | Строки состава | Строки P | Есть следующая отметка у P | Заблокировано для заявок |
| --- | ---: | ---: | ---: | ---: |
{table}

На 300 датах есть {count(sums['rows'])} строк состава, {count(sums['p_count'])} из них удовлетворяют P. У {count(sums['confirmed_next'])} строк P есть следующее закрытие по маске архива. {missing}. Наличие закрытия не устанавливает цену исполнения или доступные признаки в исторической версии. Декабрьская дата {terminal.signal} остается контрольной, инструкции на январь 2022 не выпускаются

| Лет | Нужно решений | Месяцы календаря архива | Месяцы реконструированного состава | Не хватает месяцев состава |
| --- | ---: | ---: | ---: | ---: |
{horizons}

Месяцы календаря показывают границы сырья, а реконструированный состав учитывает 11 известных срезов до основных 300. Наличие P на дате подтверждает подходящую длину ценовой предыстории ряда. Достаточность для обучения, идентификация выпуска и число лет рыночного счета в рамках длинной программы остаются UNKNOWN

Учебный переход сначала погашает назначенные на месяц поступления и права. Резерв покупки количества $q$ по лимиту $L$ в центах равен $qL(10000+3)$ микро-USD. Резервы распределяются по очереди TEST_A, TEST_B из подтвержденной кассы открытия. В отдельной пробе при {money(probes['budget']['day']['opening_cash_micro'])} USD покупка двух A резервирует 20,006 USD, для B остаются деньги на {clipped['submitted']} из {clipped['desired']} акций. Продажа A по 9,99 USD при лимите 10 USD отклоняется. При цене ровно 10 USD выручка 99,97 USD относится к следующему месяцу, покупка B в этой пробе остается без резерва

За 300 месяцев при постоянных ценах права составили {money(sums['earned_micro'])} USD, комиссия {money(sums['fees_micro'])} USD. При сохранении стоимости $V=C+A+R+S$ прирост TEST равен начисленным правам за вычетом комиссий. Первый год добавляет 51,98 USD, каждый из последующих 24 лет добавляет 52,28 USD при заданных количествах. Конечный NAV {money(last['nav_micro'])} USD включает кассу {money(last['cash_micro'])} USD, акции на {money(last['stocks_micro'])} USD, продажи к расчету {money(last['sales_micro'])} USD и права {money(last['rights_micro'])} USD. В декабре остаются {last['TEST_A_closing']} A и {last['TEST_B_closing']} B, поступления января в кассу конца года не переносятся

После сериализации декабря 2008 дальнейший учет совпал с непрерывным до микро-USD. Удаление будущих строк на дату и отсечение будущих учебных инструкций сохраняют префиксы. Все финансовые цифры относятся к TEST, фактическое исполнение, рыночная доходность и готовность длинного управления остаются UNKNOWN

[Диагностика по месяцам](months.csv), [срезы на дату](snapshots.csv), [состояние TEST](ledger.csv), [заявки TEST](orders.csv), [автономное демо](demo.html)
"""


def run(root, output):
    base = root / "research/hq_reviews"
    grid = timeline(list(read_rows(base / "r101/shared/timeline.csv")))
    source = base / "r102/reference"
    cal = calendar(source / "calendar.csv")
    series_file = source / "series.csv.gz"
    views = frozen_views(cal, read_rows(series_file))
    after, issues = after_index(views, read_rows(source / "after.csv.gz"))
    scope = [r for r in grid if r["y25"] == "1"]
    months = [month_row(r, cal, views, after, issues) for r in scope]
    clock = [r["return_month"] for r in scope]
    end, ledger, orders, saved = test_account(clock)
    windows = list(horizon_counts(grid, cal, views))
    controls = demonstrations()
    isolation = future_check(cal, views, series_file, clock)
    totals = {key: sum(row[key] for row in months if row[key] is not None)
              for key in ("rows", "p_count", "confirmed_next", "unknown_next", "missing_next", "blocked_for_orders")}
    totals.update({key: sum(row[key] for row in ledger) for key in ("earned_micro", "fees_micro")})
    terminal = views[cal["2021-12"][0]]
    summary = dict(base_sha=BASE, role="sol_2", months=len(months), aggregate=totals, windows=windows,
                   sample_months=[r for r in months if r["month"] in SAMPLES],
                   terminal_snapshot=dict(signal=terminal.signal, rows=terminal.rows, order_status="STOP",
                                          market_account_status="UNKNOWN", next_decision=False),
                   test_scope="SYNTHETIC_ONLY", test_order_rows=len(orders), test_end=checkpoint(end),
                   test_end_nav_micro=ledger[-1]["nav_micro"], checkpoint_replay=dict(status="PASS", month=saved["month"]),
                   probes=controls, isolation=isolation,
                   market={"status": "STOP", "reason": "Рыночные заявки и проход закрыты"},
                   actual_execution={"status": "UNKNOWN"}, market_performance={"status": "UNKNOWN"})
    output.mkdir(parents=True)
    write_csv(output / "months.csv", months)
    write_csv(output / "snapshots.csv", snapshot_examples(cal, views))
    write_csv(output / "windows.csv", windows)
    write_csv(output / "ledger.csv", ledger)
    write_csv(output / "orders.csv", orders)
    for name, value in (("summary.json", summary), ("checkpoint.json", saved)):
        (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                  encoding="utf-8")
    (output / "section.md").write_text(section(months, windows, terminal, ledger, controls, totals), encoding="utf-8")
    (output / "demo.html").write_text(render_demo(ledger, orders), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование - run.py КОРЕНЬ НОВЫЙ_ВЫХОД")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
