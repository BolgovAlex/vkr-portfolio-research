"""Сверка инструкций R133 и публикация обезличенных сводок"""

import csv
import json
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from math import fsum
from pathlib import Path

from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r131.results.sol_2.api import advance
from r133 import feed
from r133.results.sol_1 import api

START = 100_000.0
HORIZONS = {"2019-06-28": ("strict", 270), "2021-12-31": ("flat", 300)}
UNKNOWN = "UNKNOWN"
SIGNAL_COLUMNS = ("day", "book", "ready", "eligible", "positive", "prior")
TOTALS = (
    "buys", "sells", "buy_usd", "sell_usd", "turnover", "turnover_usd", "fee_usd",
    "composition_exits", "composition_exit", "composition_exit_usd", "composition_exit_fee_usd",
    "cash_exits", "cash_exit", "cash_exit_usd", "cash_exit_fee_usd", "cash_months",
    "same_label_sale_and_buy", "stock_cap_signals", "name_cap_positions",
)
ERRORS = ("opening_nav_error", "turnover_error", "fee_error", "closing_cash_error", "limit_excess")


@dataclass
class Book:
    nav: float = START
    positions: dict = field(default_factory=dict)
    prior: str = "STRICT"
    state: str = "OK"
    reason: str = ""
    months: int = 0
    plans: int = 0
    substitutions: int = 0
    totals: dict = field(default_factory=lambda: dict.fromkeys(TOTALS, 0))
    errors: dict = field(default_factory=lambda: dict.fromkeys(ERRORS, 0.0))

    def apply(self, job, planned, closed, missing, opening_error):
        private = planned["private"]
        totals = private["totals"]
        turnover_error = abs(closed["turnover"] - totals["turnover"])
        fee_error = abs(closed["fee"] - totals["fee"])
        cash_error = abs(closed["cash"] - private["cash"]["after_usd"]) / self.nav
        if (
            turnover_error > api.WEIGHT_TOL or fee_error > api.WEIGHT_TOL or cash_error > api.NAV_TOL
            or set(closed["positions"]) != set(job["keys"])
            or (closed["missing_weight"] > 0) != bool(missing)
        ):
            raise api.Invalid("ADVANCE_PLAN_MISMATCH")
        kind = "composition" if job["ready"] else "cash"
        new_purchases = {row["current"] for row in private["moves"] if row["action"] == "BUY"}
        repeated = sum(row["previous"] in new_purchases for row in private["exits"])
        increments = {
            "buys": planned["public"]["buys"], "sells": planned["public"]["sells"],
            "buy_usd": totals["buy_usd"], "sell_usd": totals["sell_usd"], "turnover": totals["turnover"],
            "turnover_usd": totals["turnover_usd"], "fee_usd": totals["fee_usd"],
            f"{kind}_exits": planned["public"]["exits"], f"{kind}_exit": totals["exit"],
            f"{kind}_exit_usd": totals["exit_usd"], f"{kind}_exit_fee_usd": totals["exit_fee_usd"],
            "cash_months": int(not job["ready"]), "same_label_sale_and_buy": repeated,
            "stock_cap_signals": int(private["limits"]["stock_at_cap"]), "name_cap_positions": private["limits"]["name_at_cap"],
        }
        for key, value in increments.items():
            self.totals[key] += value
        for key, value in zip(ERRORS, (opening_error, turnover_error, fee_error, cash_error, private["limits"]["excess"]), strict=True):
            self.errors[key] = max(self.errors[key], value)
        self.nav = closed["nav"]
        self.positions = dict(closed["positions"])
        self.months += 1
        self.substitutions += int(bool(missing))
        if missing:
            self.prior = "FLAT"

    def snapshot(self):
        row = {"status": self.state, "reason": self.reason, "months": self.months, "plans": self.plans}
        if self.state != "OK":
            return row
        return {**row, "nav": self.nav, "substitutions": self.substitutions, **self.totals, **self.errors}


def calendar_reference(repo):
    base = repo / "research" / "hq_reviews" / "r131" / "acceptance" / "output"
    with (base / "calendar.csv").open(newline="", encoding="utf-8") as tab:
        rows = list(csv.DictReader(tab))
    witness = {(r["book"], r["day"], r["end"]): r for r in rows}
    keys = {(b, d, e) for b in feed.BOOKS for d, e in zip(feed.DAYS, feed.CALENDAR[1:], strict=True)}
    if len(witness) != len(rows) or witness.keys() != keys:
        raise ValueError("REFERENCE_CALENDAR")
    return witness, json.loads((base / "summary.json").read_text(encoding="utf-8"))


def study(root, *, source=feed, horizons=HORIZONS, witness=None):
    """Фиксировать все инструкции сигнала до открытия его оценки"""
    accounts = {book: Book() for book in source.BOOKS}
    records = iter(source.records(root))
    outcomes = None
    signals, ends, events = [], {}, []

    def fail(book, day, end, status, reason):
        account = accounts[book]
        if account.state == "OK":
            account.state, account.reason = status, reason
            events.append({"day": day, "end": end, "book": book, "status": status, "reason": reason})

    def halt(day, end, status, reason):
        for book in accounts:
            fail(book, day, end, status, reason)

    gate_closed = False
    for day, end in zip(source.DAYS, source.CALENDAR[1:], strict=True):
        job = orders = None
        if not gate_closed:
            try:
                job, orders, _ = next(records)
                if (job["day"], job["end"]) != (day, end) or set(orders) != set(source.BOOKS):
                    raise ValueError("RECORD_DATES_OR_BOOKS")
            except OSError:
                halt(day, end, UNKNOWN, "RECORDS_UNAVAILABLE")
                job = orders = None
                gate_closed = True
            except (ValueError, KeyError, TypeError, EOFError, StopIteration):
                halt(day, end, "STOP", "RECORDS_INVALID")
                job = orders = None
                gate_closed = True

        ready = int(job["ready"]) if job is not None else UNKNOWN
        eligible = len(job["keys"]) if job is not None else UNKNOWN
        queue = {}
        for book, account in accounts.items():
            order = orders[book] if orders is not None else None
            signals.append({
                "day": day, "book": book, "ready": ready, "eligible": eligible,
                "positive": sum(value > 0 for value in order["x"]) if order is not None else UNKNOWN,
                "prior": account.prior if account.state == "OK" and order is not None else UNKNOWN,
            })
            if account.state != "OK" or order is None:
                continue
            opening_error = abs(account.nav - order["nav"]) / order["nav"]
            accepted = witness.get((book, day, end)) if witness is not None else None
            if (
                opening_error > api.NAV_TOL or account.prior != order["prior"] or
                (witness is not None and (accepted is None or accepted["prior"] != account.prior
                                          or accepted["ready"] != str(job["ready"])))
            ):
                fail(book, day, end, "STOP", "OPENING_CONTROL")
                continue
            planned = api.plan(job, {**order, "nav": account.nav}, account.positions)
            if planned["public"]["status"] != "OK":
                fail(book, day, end, planned["public"]["status"], planned["private"]["reason"])
                continue
            account.plans += 1
            queue[book] = planned, opening_error, accepted

        if queue:
            try:
                if outcomes is None:
                    outcomes = iter(source.outcomes(root, through=source.CALENDAR[-1]))
                outcome = next(outcomes)
                if (outcome["start"], outcome["day"]) != (day, end):
                    raise ValueError("OUTCOME_DATES")
                returns = source.actual(job, outcome)
                if len(returns) != len(job["keys"]):
                    raise ValueError("OUTCOME_SHAPE")
            except (OSError, StopIteration):
                halt(day, end, UNKNOWN, "OUTCOME_UNAVAILABLE")
                queue = {}
                gate_closed = True
            except (ValueError, KeyError, TypeError, EOFError):
                halt(day, end, "STOP", "OUTCOME_INVALID")
                queue = {}
                gate_closed = True

        for book, (planned, opening_error, accepted) in queue.items():
            account = accounts[book]
            x = orders[book]["x"]
            missing = sum(value > 0 and result is None for value, result in zip(x, returns, strict=True))
            closing_prior = "FLAT" if missing or account.prior == "FLAT" else "STRICT"
            if accepted is not None and (accepted["status"] != closing_prior or accepted["missing"] != str(missing)):
                fail(book, day, end, "STOP", "CLOSING_STATUS_CONTROL")
                continue
            try:
                closed = advance(job, account.nav, account.positions, x, returns)
            except (ValueError, KeyError, TypeError, ArithmeticError):
                fail(book, day, end, "STOP", "ADVANCE_INVALID")
                continue
            try:
                account.apply(job, planned, closed, missing, opening_error)
            except api.Invalid as exc:
                fail(book, day, end, "STOP", str(exc))

        if end in horizons:
            ends[end] = {book: account.snapshot() for book, account in accounts.items()}
        if not any(account.state == "OK" for account in accounts.values()):
            gate_closed = True
    return signals, ends, events


def horizon_control(ends, baseline, events):
    checks = {}
    stopped = set()
    for end, (name, months) in HORIZONS.items():
        for book, row in ends[end].items():
            if row["status"] != "OK":
                continue
            accepted = baseline[name]["books"][book]
            reference_error = abs(row["nav"] - accepted["nav"]) / accepted["nav"]
            checks[f"{end}/{book}"] = reference_error
            outside = fsum((row["composition_exit"], row["cash_exit"]))
            if (
                book not in stopped and row["months"] == row["plans"] == months == accepted["months"]
                and end == accepted["last"] and row["substitutions"] == accepted["substitutions"]
                and row["cash_months"] == accepted["cash_rule"] and reference_error <= api.NAV_TOL
                and abs(row["turnover"] - accepted["turnover"]) <= api.WEIGHT_TOL
                and abs(outside - accepted["outside"]) <= api.WEIGHT_TOL
                and abs(row["fee_usd"] - accepted["fees"]) <= api.NAV_TOL * max(1.0, accepted["fees"])
                and abs(row["cash_exit_fee_usd"] + accepted["cash_effect"]) <= api.NAV_TOL * max(1.0, -accepted["cash_effect"])
            ):
                continue
            stopped.add(book)
            ends[end][book] = {
                "months": row["months"], "plans": row["plans"], "status": "STOP", "reason": "HORIZON_CONTROL",
            }
            events.append({"end": end, "book": book, "status": "STOP", "reason": "HORIZON_CONTROL"})
    return checks


def usd(value):
    if value == UNKNOWN or value is None:
        return UNKNOWN
    return f"{Decimal(str(value)):,.2f}".replace(",", " ").replace(".", ",")


def example_table(example):
    first, second = example["steps"]
    rows = (
        ("Начало дня 1", first["before"]),
        ("Право прежнего держателя", first["after_entitlement"]),
        ("Конец дня 1, после продажи и покупки", first["after"]),
        ("День 2, новые отметки до поступления", second["before"]),
        ("День 2, после подтвержденной выручки", second["after_credit"]),
        ("Конец дня 2, после покупки", second["after"]),
    )

    def amount(value):
        return f"{Decimal(value):,.4f}".replace(",", " ").replace(".", ",")

    lines = [
        "# Два искусственных шага в целых акциях",
        "",
        "Все события, выпуски, курсы и сроки вымышлены. Комиссия 0,03% на оборот каждой стороны, "
        "расчет без промежуточного округления до цента. Все суммы в USD",
        "",
        "| Состояние | Акции, шт. | Акции по отметкам | Расходуемая касса | Выручка к поступлению | Дивидендное право | NAV |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for title, row in rows:
        positions = ", ".join(f"{key} {count}" for key, count in row["shares"].items())
        fields = ("stock_usd", "cash_usd", "pending_sales_usd", "rights_usd", "nav_usd")
        lines.append(f"| {title} | {positions} | {' | '.join(amount(row[key]) for key in fields)} |")
    denied = first["rejected_extension"]
    right = first["right"]
    lines.extend([
        "",
        f"День 1. Пять прежних акций дают право на {amount(right['amount_usd'])}, плановая дата {right['scheduled']}. "
        f"Продажа дает {amount(first['sale']['pending_usd'])} к поступлению {first['sale']['scheduled']} после комиссии. "
        f"Цель 10% от {amount(first['after_entitlement']['nav_usd'])} при цене 60 дает одну целую акцию. "
        f"Ее стоимость с комиссией {amount(first['purchase']['required_usd'])}. Для дополнительной акции нужно "
        f"{amount(denied['required_usd'])} при доступных {amount(denied['cash_before_usd'])}. "
        f"Дефицит {amount(denied['shortage_usd'])}, статус STOP, остатки прежние",
        "",
        f"День 2. Подтверждение продажи переносит {amount(second['credited'][0]['amount_usd'])} из требований в кассу при том же NAV. "
        f"Покупка одной акции стоит {amount(second['purchase']['required_usd'])}. "
        "Срок дивиденда относится к прежнему держателю. Фактическое поступление в примере остается UNKNOWN",
        "",
    ])
    return "\n".join(lines)


def report(signals, ends, events, control, example):
    horizon_rows = []
    summaries = {}
    for end, (name, months) in HORIZONS.items():
        rows = []
        for book, row in ends[end].items():
            base = {
                "end": end, "horizon": name, "book": book, "expected_months": months,
                "status": row["status"], "reason": row["reason"], "months": row["months"], "plans": row["plans"],
            }
            rows.append({**base, **{key: row.get(key, UNKNOWN) for key in ("nav", "substitutions", *TOTALS, *ERRORS)}})
        horizon_rows.extend(rows)
        summaries[end] = rows
    status = "STOP" if any(r["status"] == "STOP" for r in horizon_rows) else UNKNOWN if any(
        r["status"] != "OK" for r in horizon_rows
    ) else "OK"
    return {
        "signals": signals, "horizons": horizon_rows, "demo": example,
        "summary": {
            "status": status, "signals": len({r["day"] for r in signals}),
            "rows": len(signals), "eligible_dates": sum(r["ready"] == 1 for r in signals if r["book"] == feed.BOOKS[0]),
            "cash_dates": sum(r["ready"] == 0 for r in signals if r["book"] == feed.BOOKS[0]),
            "planned_final": sum(r["plans"] for r in summaries["2021-12-31"]),
            "optimization_calls": 0, "events": events, "horizons": summaries,
            "control_endpoint_relative": control, "whole_share_years_confirmed": 0,
            "execution": UNKNOWN, "real_spendable_cash": UNKNOWN,
        },
    }


def section(data):
    s = data["summary"]
    lines = [
        "# Инструкции на сделку и стоимость полных выходов",
        "",
        f"Проверены {s['rows']} строк по четырем политикам на {s['signals']} сигналах. "
        f"На {s['eligible_dates']} датах разрешены акции, на {s['cash_dates']} целевая корзина денежная. "
        f"Инструкции построены для {s['planned_final']} решений из собственных входящих остатков. "
        "USD в таблицах относятся к условному счету в долях и измерены от капитала перед ребалансировкой",
        "",
        "Датированная связь переносит прежнюю долю и дает покупку или продажу на разницу с текущей целью. "
        "Если связи нет, весь прежний остаток продается. Появление той же метки в новой корзине "
        "может одновременно потребовать отдельной покупки. Комиссия 0,03% применяется к каждой стороне. "
        "Лимиты 10% на выпуск и 80% на акции проверены после комиссии, от оставшегося капитала",
        "",
        "| Горизонт | Книга | Полные выходы при допуске, шт. | Продано при выходах, USD | Комиссия, USD | Выходы при уходе в деньги, шт. | Продано, USD | Комиссия, USD | Все комиссии, USD |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in data["horizons"]:
        lines.append(
            f"| {row['expected_months']} мес. | {row['book']} | {row['composition_exits']} | "
            f"{usd(row['composition_exit_usd'])} | {usd(row['composition_exit_fee_usd'])} | "
            f"{row['cash_exits']} | {usd(row['cash_exit_usd'])} | {usd(row['cash_exit_fee_usd'])} | {usd(row['fee_usd'])} |"
        )
    final = s["horizons"]["2021-12-31"]
    h = next(row for row in final if row["book"] == "H")
    known = [row for row in final if row["status"] == "OK"]
    max_open = max((row["opening_nav_error"] for row in known), default=None)
    max_close = max(s["control_endpoint_relative"].values(), default=None)
    max_limit = max((row["limit_excess"] for row in known), default=None)
    exit_cost_share = (
        100 * (h["composition_exit_fee_usd"] + h["cash_exit_fee_usd"]) / h["fee_usd"]
        if h["status"] == "OK" and h["fee_usd"] > 0 else None
    )
    cost_share_text = f"{exit_cost_share:.2f}%".replace(".", ",") if exit_cost_share is not None else UNKNOWN
    first = data["demo"]["steps"][0]

    def exact(value):
        return f"{Decimal(value):,.4f}".replace(",", " ").replace(".", ",")

    def proof(value):
        return f"{value:.2e}" if value is not None else UNKNOWN

    lines.extend([
        "",
        "Выходы при допуске относятся к прежним положительным долям без подтвержденной связи. "
        "При пустой целевой корзине выходят все положительные остатки. Сокращения до нуля "
        "по связанной позиции входят в обычные продажи. Первый горизонт заканчивается 28.06.2019 "
        "до подстановок, второй включает условное продолжение FLAT по 31.12.2021",
        "",
        f"На 300 месяцах полные выходы без связи и продажи при переходе в деньги дали {cost_share_text} "
        f"всех комиссий H. Полный оборот H по отметкам составил {usd(h['turnover_usd'])} USD. "
        f"Лимит доли акций активен на {h['stock_cap_signals']} сигналах, "
        f"потолок отдельного выпуска активен у {h['name_cap_positions']} целей. "
        f"Максимальная невязка лимитов {proof(max_limit)}. "
        f"Максимальное относительное расхождение входящего NAV с R131 {proof(max_open)}, "
        f"капитала на двух контрольных границах {proof(max_close)}. "
        "Покупки, продажи, оборот, выходы, комиссии и проверки доступны по книгам. [Сводка](horizons.csv)",
        "",
        f"В искусственном примере после продажи числится {exact(first['sale']['pending_usd'])} USD "
        f"к поступлению. В расходуемой кассе {exact(first['after']['cash_usd'])} USD. "
        f"Следующая покупка на {exact(first['rejected_extension']['required_usd'])} USD получает STOP. "
        "Подтверждение выручки на втором шаге переносит ее в кассу при том же NAV. "
        f"Право прежнего держателя на {exact(first['right']['amount_usd'])} USD остается в требованиях "
        "до подтверждения отдельного зачисления. [Два шага с остатками](demo.md)",
        "",
        "## Вопрос комиссии",
        "",
        "**Означают ли 1 200 инструкций, что портфель можно было собрать целыми акциями на всем горизонте?**",
        "",
        "Инструкции измеряют плановые сделки в долях и модельной стоимости. Для количества нужна номинальная "
        "цена после сигнала. На первом сигнале 31.12.1996 номинальный срез в допуске отсутствует. "
        "Для реального расходования средств нужны также подтвержденные деньги. "
        "Подтверждено 0 из 25 лет непрерывного счета с целыми акциями, рыночное исполнение остается UNKNOWN",
        "",
    ])
    return "\n".join(lines)


def write(destination, data):
    destination.mkdir(parents=True, exist_ok=False)
    for name in ("signals", "horizons"):
        rows = data[name]
        with (destination / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            table = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
            table.writeheader()
            table.writerows(rows)
    for name in ("summary", "demo"):
        (destination / f"{name}.json").write_text(json.dumps(data[name], ensure_ascii=False, indent=2, allow_nan=False)
                                                  + "\n", encoding="utf-8")
    (destination / "section.md").write_text(section(data), encoding="utf-8")
    (destination / "demo.md").write_text(example_table(data["demo"]), encoding="utf-8")


def main(repo, destination, root):
    if destination.exists():
        raise FileExistsError("Каталог результатов уже существует")
    accepted, prior = calendar_reference(repo)
    with threadpool_limits(limits=1):
        signals, ends, events = study(root, witness=accepted)
    checks = horizon_control(ends, prior, events)
    write(destination, report(signals, ends, events, checks, api.demo()))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO NEW_OUTPUT R133_DATA")
    main(*(Path(value).resolve() for value in sys.argv[1:]))
