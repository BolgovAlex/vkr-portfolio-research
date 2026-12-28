"""Авторские учебные пути и воспроизводимый отчет Sol 3."""

import csv
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from analysis import MICRO, OUTSIDE, UNKNOWN, YEARS, summarize


BASE = "81b694dcf6d45e695d8aee833869f148d0c20b93"
R84 = Path("research/hq_reviews/r84")
CALENDAR_FILE = Path("research/hq_reviews/r82/shared/calendar.csv")
RIGHTS_FILE = Path("research/hq_reviews/r83/results/sol_3/adapter.py")
START_NAV = 100_000 * MICRO
PRICE_CENTS = 1_000

# Заданные изменения остатка для авторского счета, номера окон начинаются с 1
SHARE_CHANGES = {
    1: {1: 32, 2: 8, 16: 20},
    2: {1: -32, 3: 8, 17: 12},
    3: {2: -8, 4: 16, 5: 6},
    4: {3: -8},
    5: {4: -16},
    6: {5: -6},
    12: {10: 16},
}


def code(number):
    return f"CUSIP.ZZ{number:07d}"


def input_versions(root):
    versions = {}
    manifest = R84 / "sol_3.sha256"
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        digest, relative = line.split(maxsplit=1)
        actual = sha256((root / relative).read_bytes()).hexdigest()
        if actual != digest:
            raise ValueError(f"{relative}: SHA-256 не совпал с описью")
        versions[relative] = actual
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": versions}


def load_inputs(root):
    with (root / CALENDAR_FILE).open(newline="", encoding="utf-8") as file:
        dates = list(csv.DictReader(file))
    calendars = {year: [row for row in dates if row["year"] == year] for year in YEARS}
    cases = {
        year: json.loads((root / R84 / "shared" / f"control_{year}.json").read_text(encoding="utf-8"))
        for year in YEARS
    }
    spec = importlib.util.spec_from_file_location("r84_fixture_rights", root / RIGHTS_FILE)
    adapter = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = adapter
    spec.loader.exec_module(adapter)
    return cases, calendars, adapter.process


def _sale_release(calendar, day):
    settlements = [row["date"] for row in calendar if row["settlement"] == "1" and row["date"] > day]
    if len(settlements) < 2:
        return OUTSIDE
    second_settlement = settlements[1]
    return next((row["date"] for row in calendar
                 if row["trading"] == "1" and row["date"] > second_settlement), OUTSIDE)


def _paper_close(account, current, calendar, day, changes, active, actions):
    """Аналитически заданные проводки для входа в тест анализа."""
    stock = dict(account["stock"])
    unsettled = []
    cash = account["cash_micro"]
    released = 0
    for row in account["unsettled"]:
        if row["release"] == day:
            released += row["amount_micro"]
        else:
            unsettled.append(row)
    cash += released
    orders, fills = [], []
    fees = 0
    for sid, change in sorted(changes.items()):
        required = change < 0 and sid not in active
        assert change < 0 or sid in active
        assert sid in current["ids"] and current["prices_cents"][sid] == PRICE_CENTS
        orders.append({"security_id": sid, "change": change, "limit_cents": PRICE_CENTS,
                       "required_exit": required})
        fee = 3 * abs(change) * PRICE_CENTS
        amount = abs(change) * PRICE_CENTS * 10_000
        fees += fee
        quantity = stock.get(sid, 0) + change
        assert quantity >= 0
        if quantity:
            stock[sid] = quantity
        else:
            del stock[sid]
        if change > 0:
            cash -= amount + fee
            release = None
        else:
            release = _sale_release(calendar, day)
            unsettled.append({"security_id": sid, "origin": day, "release": release,
                              "amount_micro": amount - fee})
        fills.append({"security_id": sid, "change": change, "filled": change,
                      "price_cents": PRICE_CENTS, "fee_micro": fee,
                      "required_exit": required, "release": release})
    assert cash >= 0
    paid = actions["paid_micro"]
    done = {
        "model": account["model"], "date": day, "stock": stock,
        "marks_cents": dict.fromkeys(stock, PRICE_CENTS),
        "rights": actions["rights"], "unsettled": unsettled, "cash_micro": cash + paid,
        "nav_micro": cash + paid + PRICE_CENTS * 10_000 * sum(stock.values())
        + sum(row["amount_micro"] for row in unsettled)
        + sum(row["amount_micro"] for row in actions["rights"]),
    }
    if actions["paid"]:
        done["paid_at_close"] = actions["paid"]
    decision_account = {key: value for key, value in done.items() if key != "paid_at_close"}
    decision_account["cash_micro"] = cash
    decision_account["rights"] = actions["rights"] + actions["paid"]
    result = {
        "status": "OK", "account": done, "decision_account": decision_account,
        "released_micro": released, "fees_micro": fees, "failed_exits": [],
    }
    close = {"status": "OK", "fills": fills, "prices_cents": current["prices_cents"]}
    reserve = sum(order["change"] * PRICE_CENTS * 10_003 for order in orders if order["change"] > 0)
    return orders, reserve, close, result


def make_path(case, calendar, rights, *, variation=None, until=None, model="H"):
    """Локальный двойник журнала для известных вымышленных изменений остатков."""
    year = case["year"]
    signals, sessions = case["signals"], case["sessions"]
    assert case["label"] == "SYNTHETIC" and year in YEARS
    dates = [row["date"] for row in calendar if row["trading"] == "1"]
    start, *trading = dates
    assert start == min(signals) and set(trading) == sessions.keys()
    initial = {
        "model": model, "date": start, "stock": {}, "marks_cents": {}, "rights": [],
        "unsettled": [], "nav_micro": START_NAV, "cash_micro": START_NAV,
    }
    path = {"year": year, "model": model, "calendar": calendar, "status": "OK",
            "initial": initial, "days": [], "issues": []}
    if until is not None:
        path["prefix"] = True
    slots = {signal: i for i, signal in enumerate(sorted(signals), 1)}
    account = initial
    for day in trading:
        if until is not None and day > until:
            break
        current = sessions[day]
        if variation is not None and day == variation[0]:
            _, sid, terms = variation
            modified = [{**event, **terms} if event["security_id"] == sid else event
                        for event in current["events"]]
            assert modified != current["events"]
            current = {**current, "events": modified}
        signal = current["signal"]
        month = signals[signal]
        first = day == month["next_session"]
        changes = {code(n): delta for n, delta in SHARE_CHANGES.get(slots[signal], {}).items()} if first else {}
        counts = Counter()
        for event in current["events"]:
            counts[event["security_id"]] += int(event["rows"])
        request = {
            "op": "rights", "synthetic": True, "year": year, "model": model, "signal": signal,
            "date": day, "account": account, "calendar": calendar, "ids": current["ids"],
            "coverage": {sid: counts[sid] for sid in current["ids"]}, "events": current["events"],
        }
        actions = rights(request)
        if actions["status"] != "OK":
            path.update(status=actions["status"], issues=actions["issues"], stop_date=day, stop_op="rights")
            break
        orders, reserve, close, result = _paper_close(account, current, calendar, day, changes,
                                                     month["active"], actions)
        account = result["account"]
        path["days"].append({
            "signal": signal, "date": day, "observation": current,
            "decision": {"status": "OK", "author_fixture": True} if first else None,
            "orders": orders, "reserve_micro": reserve, "actions": actions,
            "close": close, "day": result,
        })
    return path


def witness(year, analysis, plan):
    start, january_signal, *_ = sorted(plan["signals"])
    sale = plan["signals"][january_signal]["next_session"]
    claim = next(row for row in analysis["claims"] if row["security_id"] == code(1) and row["origin"] == sale)
    january_right = next(row for row in analysis["claims"]
                         if row["security_id"] == code(16) and row["origin"] == january_signal)
    outside = next(row for row in analysis["claims"] if row["planned"] == OUTSIDE)
    daily = next(row for row in analysis["days"] if row["date"] == january_signal)
    cash = daily["decision_cash_micro"]
    wrong_cash = cash + january_right["amount_micro"]
    reserve = cash + MICRO
    assert cash < reserve <= wrong_cash
    assert claim["source"] == "EARNED" and outside["end_state"] == "OPEN"
    return {
        "year": year, "start": start, "sale_and_earning": sale,
        "sale_right_micro": claim["amount_micro"], "sale_right_planned": claim["planned"],
        "sale_right_paid_close": claim["pay_close"], "sale_right_available_open": claim["available_open"],
        "sale_right_first_decision_cash": claim["first_decision_cash_date"],
        "outside_origin": outside["origin"], "outside_micro": outside["amount_micro"],
        "outside_payment": outside["pay_close"], "decision_before_receipt": january_signal,
        "next_payment_close": january_right["pay_close"],
        "decision_cash_micro": cash, "test_reserve_micro": reserve, "premature_cash_micro": wrong_cash,
        "premature_cash_error_micro": january_right["amount_micro"],
        "premature_cash_error_bp": _bp(january_right["amount_micro"]),
        "premature_nav_error_micro": 0, "premature_nav_error_bp": "0",
    }


def _bp(amount):
    return str(Fraction(amount * 10_000, START_NAV))


def _brief(report):
    return {key: value for key, value in report.items() if key not in ("claims", "events", "days")}


def _variant(cases, calendars, rights, year, sight, change):
    return make_path(cases[year], calendars[year], rights, variation=(*sight, change))


def probes(cases, calendars, rights, year):
    plan = cases[year]
    january = sorted(plan["signals"])[1]
    first_feb = plan["signals"][january]["next_session"]
    add = summarize(_variant(cases, calendars, rights, year, (first_feb, code(3)), {"cash_usd": "0.375"}))
    unknown = summarize(_variant(cases, calendars, rights, year, (first_feb, code(3)), {"cash_usd": ""}))
    stop = summarize(_variant(cases, calendars, rights, year, (first_feb, code(1)), {"cash_usd": ""}))
    same_close = _variant(cases, calendars, rights, year, (january, code(16)), {"scheduled": january})
    same_close_report = summarize(same_close)
    corrupted = deepcopy(same_close)
    signal_entry = next(item for item in corrupted["days"] if item["date"] == january)
    signal_account = signal_entry["day"]["decision_account"]
    signal_account["cash_micro"] += signal_entry["actions"]["paid_micro"]
    premature = summarize(corrupted)
    assert (add["status"], unknown["status"], unknown["basis_error"]["status"], stop["status"],
            same_close_report["status"], premature["status"]) == ("OK", "OK", UNKNOWN, "STOP", "OK", "STOP")
    return {
        "positive_wrong_addition": _brief(add),
        "unknown_rate_without_incoming_position": _brief(unknown),
        "unstated_rate_with_incoming_position": _brief(stop),
        "payment_on_signal_close": _brief(same_close_report),
        "payment_in_same_signal_cash_rejected": _brief(premature),
    }


def _usd(amount):
    text = f"{Decimal(amount) / MICRO:.6f}"
    head, tail = text.split(".")
    sign = "-" if head.startswith("-") else ""
    grouped = f"{abs(int(head)):,}".replace(",", " ")
    return sign + grouped + "," + tail.rstrip("0").ljust(2, "0")


def _decimal(value):
    ratio = Fraction(value)
    return str(Decimal(ratio.numerator) / Decimal(ratio.denominator)).replace(".", ",")


def section(reports, witnesses, variants):
    lines = [
        "## Начисленные права и доступные деньги",
        "",
        "Два вымышленных счета начинаются на закрытии 31.12.2018 и 31.12.2020 с NAV 100 000 USD и нулевым остатком акций. "
        "В обоих по 252 подтвержденных перехода, цены фиксированы на 10 USD. "
        "Изменения количества заданы одинаково по номерам окон, поэтому различие сроков следует из календарей",
        "",
        "При ставке $a$ на акцию право дня равно $a q_{\\mathrm{до}}$. Пусть $R$ - сумма открытых требований, "
        "$E$ - начисления и $P$ - погашения. Тогда $R_t = R_{t-1} + E_t - P_t$. "
        "Вклад прав в изменение NAV равен $E_t$, поскольку погашение одновременно увеличивает кассу "
        "и уменьшает требование на $P_t$. Вклад выплат в кассу при закрытии равен $P_t$. "
        "Касса для решения на том же закрытии определяется до этой проводки",
        "",
        "| Старт | Прав возникло, включая нулевые | Вклад в NAV, USD / б.п. | Выплачено, USD / б.п. | Открыто на конец, USD |",
        "|---|---:|---:|---:|---:|",
    ]
    for report in reports:
        lines.append(
            f"| {report['year']} | {report['earned_count']} | {_usd(report['earned_micro'])} / "
            f"{_decimal(report['earned_nav_bp'])} | {_usd(report['paid_micro'])} / "
            f"{_decimal(report['paid_cash_bp'])} | {_usd(report['year_end_open_micro'])} |"
        )
    lines += [
        "",
        "На первой февральской сессии из входящих 32 акций CUSIP.ZZ0000001 при ставке 0,125 USD "
        "возникает право на 4 USD. Все 32 акции проданы в эту сессию. Право погашается после выхода "
        "при нулевой позиции. В конце каждого года право на 4 USD по 16 акциям CUSIP.ZZ0000010 остается "
        "в NAV с датой OUTSIDE и нулевой выплатой в пределах старта",
        "",
        "| Старт | Право и продажа | План | Закрытие выплаты | Доступное открытие | Первое решение с деньгами в кассовой базе |",
        "|---|---|---|---|---|---|",
    ]
    for item in witnesses:
        lines.append(
            f"| {item['year']} | {item['sale_and_earning']} | {item['sale_right_planned']} | "
            f"{item['sale_right_paid_close']} | {item['sale_right_available_open']} | "
            f"{item['sale_right_first_decision_cash']} |"
        )
    first = witnesses[0]
    examples = " и ".join(item["decision_before_receipt"] for item in witnesses)
    first_report = reports[0]
    basis = first_report["basis_error"]
    duplicate = first_report["double_income_error"]
    added = variants[0]["positive_wrong_addition"]["basis_error"]["added_value_micro"]
    lines += [
        "",
        f"На сигналах {examples} начислено по 5 USD по 20 акциям CUSIP.ZZ0000016. "
        f"Касса в каждом счете равна {_usd(first['decision_cash_micro'])} USD. "
        f"Проверочный резерв {_usd(first['test_reserve_micro'])} USD превышает ее на 1 USD. "
        f"Досрочный перенос права в кассу дает {_usd(first['premature_cash_micro'])} USD "
        "и ошибочно разрешает резерв. Ошибка в доступных средствах +5 USD, или +0,5 б.п. "
        "от исходных 100 000 USD, изменение NAV равно 0. Отдельная проба с выплатой "
        "на закрытии самого сигнала также исключает эту сумму из кассы решения",
        "",
        "Подмена входящего остатка остатком после сделки меняет начисление на "
        "$a(q_{\\mathrm{после}}-q_{\\mathrm{до}})$ по каждому событию. "
        "Денежный эффект посчитан при прежних сроках и фиксированных количествах",
        "",
        "| Ошибка по итогам каждого старта | NAV, USD / б.п. | Свободная касса, USD / б.п. |",
        "|---|---:|---:|",
        f"| Остаток после сделки | {_usd(basis['net_nav_error_micro'])} / {_decimal(basis['net_nav_error_bp'])} "
        f"| {_usd(basis['closing_cash_error_micro'])} / {_decimal(basis['closing_cash_error_bp'])} |",
        f"| Повторное включение выплаты в доход | +{_usd(duplicate['nav_micro'])} / +{_decimal(duplicate['nav_bp'])} "
        "| 0,00 / 0 |",
        "",
        f"Подмена убирает {basis['lost_right_keys']} ключей и добавляет {basis['added_right_keys']} ключа "
        "с нулевой ставкой в каждом основном примере. При отдельной учебной ставке 0,375 USD "
        f"на 8 купленных акций подмена дополнительно создает ложное начисление на {_usd(added)} USD. "
        "Для пустой ставки у новой позиции сумма ошибки UNKNOWN. При положительном входящем "
        "остатке отсутствие условий останавливает подтвержденный участок",
        "",
        "Даты и суммы относятся к вымышленным операциям PLAN_CLOSE. Эффекты посчитаны отдельно, "
        "без переноса ошибок в количества или следующие решения. Фактическое зачисление, "
        "расходуемость и рыночное сравнение H, B и M остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def _write_json(target, name, value):
    (target / name).write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2,
                                         allow_nan=False) + "\n", encoding="utf-8")


def _write_csv(target, name, rows):
    with (target / name).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, target):
    versions = input_versions(root)
    cases, calendars, rights = load_inputs(root)
    reports, witnesses, variants = [], [], []
    for year in YEARS:
        path = make_path(cases[year], calendars[year], rights)
        report = summarize(path)
        if report["status"] != "OK" or not report["completed_year"]:
            raise ValueError(report)
        reports.append(report)
        witnesses.append(witness(year, report, cases[year]))
        variants.append(probes(cases, calendars, rights, year))

    target.mkdir()
    _write_json(target, "input_versions.json", versions)
    _write_json(target, "summary.json", {
        "status": "OK", "scope": "AUTHOR_SYNTHETIC_R84_RIGHTS", "share_changes_by_window": SHARE_CHANGES,
        "actual_spendability": UNKNOWN,
        "years": {r["year"]: {**_brief(r), "probes": v} for r, v in zip(reports, variants, strict=True)},
    })
    for name in ("claims", "events", "days"):
        rows = [{"year": r["year"], **row} for r in reports for row in r[name]]
        _write_csv(target, name + ".csv", rows)
    _write_csv(target, "witnesses.csv", witnesses)
    (target / "section.md").write_text(section(reports, witnesses, variants), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
