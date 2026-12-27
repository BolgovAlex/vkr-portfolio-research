"""Проверка подач и подготовки задач на вымышленных состояниях сигналов"""

from bisect import bisect_left, bisect_right
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from adapter import START_CASH, calendar_for, process, r58, r59_account, scenarios, schedule


MODEL_NAMES = ("H", "B", "M")
STAGE_FIELDS = ("year", "signal", "model", "stage_status", "verify_status", "issue_key", "reason",
                "separate_sha256", "once_sha256", "plan_sha256", "files")
PACKET_FIELDS = ("year", "signal", "model", "status", "cash_micro", "nav_micro", "pending_micro", "rights_micro",
                 "buy_shares", "sell_shares", "required_exits", "reserve_full_micro", "reserve_micro", "surplus_micro")
ORDER_FIELDS = ("year", "signal", "model", "security_id", "held", "change", "limit_cents", "required_exit")
FIXTURE_PRICE = 1_000


def calendar_fixture(fixture):
    year = fixture["year"]
    calendar = calendar_for(year)
    trading = [row["date"] for row in calendar if row["trading"] == "1"]
    signals = [row["date"] for row in calendar if row["signal"] == "1"]
    if (fixture["label"] != "SYNTHETIC" or not calendar or set(fixture["signals"]) != set(signals)
            or set(fixture["sessions"]) != set(trading[1:])):
        raise ValueError(f"{year}: вымышленный календарь расходится с сеткой штаба")
    for signal, row in fixture["signals"].items():
        slot = schedule()[year, signal]
        if (row["next_session"], row["end"]) != (slot["next_session"], slot["end"]):
            raise ValueError(f"{year}/{signal}: граница вымышленного окна отличается")
    return calendar


def changes(old, new):
    return {sid: new.get(sid, 0) - old.get(sid, 0) for sid in sorted(old.keys() | new.keys())}


def release_date(origin, trading, settlement):
    second = bisect_right(settlement, origin) + 1
    if second < len(settlement):
        opening = bisect_right(trading, settlement[second])
        if opening < len(trading):
            return trading[opening]
    return "OUTSIDE"


def signal_account(fixture, calendar, signal, model):
    """Аналитическое входящее состояние на одном сигнале при полной цене 10 USD"""
    previous = sorted(s for s in fixture["signals"] if s < signal)
    trading = [row["date"] for row in calendar if row["trading"] == "1"]
    settlement = [row["date"] for row in calendar if row["settlement"] == "1"]
    stock, pretrade, targets = {}, {}, {}
    unsettled, fees = [], 0
    for s in previous:
        row = fixture["signals"][s]
        pretrade[s] = stock
        target = {sid: row["targets"][sid]["shares"] for sid in row["active"]}
        for sid, change in changes(stock, target).items():
            fees += abs(change) * FIXTURE_PRICE * r58.FEE_BP
            if change < 0:
                origin = row["next_session"]
                release = release_date(origin, trading, settlement)
                if release == "OUTSIDE" or release > signal:
                    credit = -change * FIXTURE_PRICE * (r58.CENT_MICRO - r58.FEE_BP)
                    unsettled.append(dict(security_id=sid, origin=origin, release=release, amount_micro=credit))
        stock = targets[s] = target

    received, rights = 0, []
    for day in sorted(d for d in fixture["sessions"] if d <= signal):
        session = fixture["sessions"][day]
        s = session["signal"]
        at_open = pretrade[s] if day == fixture["signals"][s]["next_session"] else targets[s]
        for event in session["events"]:
            sid = event["security_id"]
            qty = at_open.get(sid, 0)
            if not qty:
                continue
            if event["kind"] != "dividends" or event["status"] != "CONDITIONAL":
                raise ValueError(f"{day}/{sid}: пример не задает подтвержденное право")
            value = Fraction(event["cash_usd"]) * qty * 1_000_000
            if value.denominator != 1 or value < 0:
                raise ValueError(f"{day}/{sid}: сумма права вне миллионных USD")
            planned = event["scheduled"]
            payment = bisect_left(trading, planned)
            if planned != "OUTSIDE" and payment < len(trading) and trading[payment] <= signal:
                received += int(value)
            else:
                rights.append(dict(security_id=sid, origin=day, planned=planned, amount_micro=int(value)))

    equity = sum(stock.values()) * FIXTURE_PRICE * r58.CENT_MICRO
    pending = sum(row["amount_micro"] for row in unsettled)
    due = sum(row["amount_micro"] for row in rights)
    cash = START_CASH - equity - fees + received - pending
    return dict(model=model, date=signal, stock=stock, marks_cents=dict.fromkeys(stock, FIXTURE_PRICE),
                nav_micro=START_CASH - fees + received + due, cash_micro=cash, unsettled=unsettled, rights=rights)


def decision_request(fixture, calendar, signal, model, op="prepare") -> dict[str, Any]:
    row = fixture["signals"][signal]
    request: dict[str, Any] = dict(op=op, model=model, year=fixture["year"], signal=signal, date=signal, synthetic=True,
                                  account=signal_account(fixture, calendar, signal, model), calendar=calendar,
                                  active=row["active"], marks_cents=row["marks_cents"], next_session=row["next_session"])
    if op == "packet":
        request["targets"] = row["targets"]
    return request


def task_request(request, prepared, template):
    forecast = dict(template, signal=request["signal"], ids=request["active"],
                    forecasts={"history": template["forecasts"]["history"]})
    _, matrices = scenarios.build(forecast, request["signal"], forecast["ids"])
    return dict(op="stage", model="M", year=request["year"], signal=request["signal"], date=request["date"],
                synthetic=True, calendar=request["calendar"], forecast=forecast,
                matrix_sha256={mode: r59_account.matrix_hash(matrix) for mode, matrix in matrices.items()},
                **{name: prepared[name] for name in ("state", "holdings", "quotes")})


def full_reserve(request):
    stock = request["account"]["stock"]
    return sum(max(target["shares"] - stock.get(sid, 0), 0) * (105 * request["marks_cents"][sid] // 100)
               * (r58.CENT_MICRO + r58.FEE_BP) for sid, target in request["targets"].items())


def quantities(orders):
    return dict(buy_shares=sum(max(row["change"], 0) for row in orders),
                sell_shares=sum(max(-row["change"], 0) for row in orders),
                required_exits=sum(row["required_exit"] for row in orders))


def exit_confirmation(order, filled, year, next_signal):
    """Пример контроля перед новым сигналом по входящей отметке о прежней подаче"""
    key = f"{year}/{next_signal}/{order['security_id']}"
    if not order["required_exit"] or filled == order["change"]:
        return dict(status="OK")
    if filled is None:
        return dict(status="UNKNOWN", issues=[dict(key=key, reason="нет подтверждения обязательного выхода")])
    return dict(status="STOP", issues=[dict(key=key, reason="обязательный выход не исполнен полностью")])


def missing_mark_probe(request, outgoing):
    prepare = {name: value for name, value in deepcopy(request).items() if name != "targets"} | {"op": "prepare"}
    sid = outgoing["security_id"]
    del prepare["marks_cents"][sid]
    with_position = process(prepare)
    if with_position["status"] != "UNKNOWN":
        raise ValueError(f"{sid}: пропуск значимой отметки должен давать UNKNOWN")

    account = prepare["account"]
    account["nav_micro"] -= account["stock"].pop(sid) * account["marks_cents"].pop(sid) * r58.CENT_MICRO
    no_position = process(prepare)
    if no_position["status"] != "OK":
        raise ValueError(f"{sid}: пропуск отметки бумаги без остатка не должен мешать подготовке")
    return dict(phase="prepare", security_id=sid, with_positive_position=with_position,
                with_zero_position={"status": no_position["status"]})


def counterfactuals(request, result, next_signal):
    gross = full_reserve(request)
    bounds = []
    for cash in (gross, gross - 1):
        changed = deepcopy(request)
        account = changed["account"]
        account["nav_micro"] += cash - account["cash_micro"]
        account["cash_micro"] = cash
        response = process(changed)
        if response["status"] != "OK":
            raise ValueError(response)
        bounds.append(dict(cash_micro=cash, reserve_micro=response["reserve_micro"], **quantities(response["orders"])))
    forced = next(row for row in result["orders"] if row["required_exit"])
    return dict(year=request["year"], signal=request["signal"], model=request["model"],
                source_close=request["next_session"], next_signal=next_signal, last_confirmed=request["signal"],
                reserve_full_micro=gross, bounds=bounds, before_account=request["account"],
                first_exit_dependency=dict(phase="close", date=request["next_session"], security_id=forced["security_id"]),
                blocked_operation=dict(phase="prepare", signal=next_signal),
                outgoing_order=forced, refusal_close_cents=forced["limit_cents"] - 1,
                missing_confirmation=exit_confirmation(forced, None, request["year"], next_signal),
                confirmed_refusal=exit_confirmation(forced, 0, request["year"], next_signal),
                confirmed_sale=exit_confirmation(forced, forced["change"], request["year"], next_signal),
                missing_mark=missing_mark_probe(request, forced),
                retained_if_refused=forced["held"])


def check_result(response, context, expected="OK"):
    if response["status"] != expected:
        raise ValueError(f"{context}: {response}")


def synthetic_runs(fixtures):
    packets, orders, staging, probes = [], [], [], []
    with TemporaryDirectory(prefix="r82-sol1-") as directory:
        for fixture in fixtures:
            year = fixture["year"]
            calendar = calendar_fixture(fixture)
            signals = sorted(fixture["signals"])
            for index, signal in enumerate(signals):
                for model in MODEL_NAMES:
                    request = decision_request(fixture, calendar, signal, model, "packet")
                    base = {name: request[name] for name in ("year", "signal", "model")}
                    context = f"{year}/{signal}/{model}"
                    prepare = {name: value for name, value in request.items() if name != "targets"} | {"op": "prepare"}
                    prepared = process(prepare)
                    check_result(prepared, context + "/prepare")
                    answer = process(request)
                    check_result(answer, context + "/packet")
                    account = request["account"]
                    cash, reserve, before = account["cash_micro"], answer["reserve_micro"], full_reserve(request)
                    if reserve != before or reserve > cash:
                        raise ValueError(f"{context}: в базовом примере все покупки должны умещаться в кассу")
                    packets.append(dict(base, status=answer["status"], cash_micro=cash, nav_micro=account["nav_micro"],
                                        pending_micro=sum(row["amount_micro"] for row in account["unsettled"]),
                                        rights_micro=sum(row["amount_micro"] for row in account["rights"]),
                                        reserve_full_micro=before, reserve_micro=reserve, surplus_micro=cash - reserve,
                                        **quantities(answer["orders"])))
                    orders.extend(dict(base, **row) for row in answer["orders"])
                    if model == "M":
                        staged = task_request(prepare, prepared, fixture["template"])
                        work = Path(directory) / f"{year}-{signal}"
                        result = process(staged, work)
                        check_result(result, context + "/stage")
                        verify = process(dict(staged, op="verify"), work)
                        check_result(verify, context + "/verify", "UNKNOWN")
                        issue = verify["issues"][0]
                        staging.append(dict(base, stage_status=result["status"], verify_status=verify["status"],
                                            issue_key=issue["key"], reason=issue["reason"], files=len(result["files"]),
                                            plan_sha256=sha256((work / "plan.json").read_bytes()).hexdigest(),
                                            separate_sha256=staged["matrix_sha256"]["separate"],
                                            once_sha256=staged["matrix_sha256"]["once"]))
                        if index == 1:
                            probes.append(counterfactuals(request, answer, signals[index + 1]))
    return packets, orders, staging, probes
