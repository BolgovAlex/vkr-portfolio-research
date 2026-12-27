"""Искусственные пробы необходимости отметок, выхода и кассовой отсечки"""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from adapter import process, r58, r82


BOUNDARY_FIELDS = ("case", "year", "model", "signal", "date", "op", "key", "condition", "status", "reason",
                   "last_confirmed", "cash_micro", "buy_a", "buy_b", "sale", "reserve_micro")
INTERVAL_FIELDS = ("low_micro", "high_micro", "buy_a", "buy_b", "sale", "reserve_micro",
                   "next_increment_from_low_micro")


def sample(fixture, model="M"):
    signals = sorted(fixture["signals"])
    signal = signals[1]
    row = fixture["signals"][signal]
    a, b = row["active"][:2]
    sold = sorted(set(fixture["signals"][signals[0]]["active"]) - set(row["active"]))
    if fixture["label"] != "SYNTHETIC" or len(sold) != 1:
        raise ValueError("ожидается вымышленное окно с одним обязательным выходом")
    sid = sold[0]
    marks = dict(row["marks_cents"], **{a: 1001, b: 1234})
    quantities = dict.fromkeys(row["active"] + sold, 0) | {a: 4, b: 6}
    targets = {code: dict(rule="CELL", shares=quantity) for code, quantity in quantities.items()}
    account = dict(model=model, date=signal, stock={sid: 2}, marks_cents={sid: marks[sid]},
                   cash_micro=0, unsettled=[], rights=[dict(security_id=sid, origin=fixture["signals"][signals[0]]["next_session"],
                                                            planned=signal, amount_micro=1)],
                   nav_micro=2 * marks[sid] * r58.CENT_MICRO + 1)
    request: dict[str, Any] = dict(op="packet", year=fixture["year"], model=model, signal=signal, date=signal,
                                  synthetic=True, account=account, active=row["active"], marks_cents=marks,
                                  targets=targets, next_session=row["next_session"], calendar=r82.calendar_for(fixture["year"]))
    return request, (a, b, sid), signals[2]


def prepare_request(request):
    return {key: value for key, value in request.items() if key != "targets"} | {"op": "prepare"}


def with_cash(request, cash):
    account = deepcopy(request["account"])
    account["nav_micro"] += cash - account["cash_micro"]
    account["cash_micro"] = cash
    return dict(request, account=account)


def eliminate_position(request, sid):
    request = deepcopy(request)
    account = request["account"]
    account["nav_micro"] -= account["stock"].pop(sid) * account["marks_cents"].pop(sid) * r58.CENT_MICRO
    if "targets" in request:
        del request["targets"][sid]
    return request


def task_request(request, prepared, template):
    forecast = dict(template, signal=request["signal"], ids=request["active"],
                    forecasts={"history": template["forecasts"]["history"]})
    _, matrices = r82.scenarios.build(forecast, request["signal"], request["active"])
    common = {key: request[key] for key in ("year", "model", "signal", "date", "synthetic", "calendar")}
    return dict(common, op="stage", forecast=forecast,
                matrix_sha256={mode: r82.r59_account.matrix_hash(matrix) for mode, matrix in matrices.items()},
                **{key: prepared[key] for key in ("state", "holdings", "quotes")})


def order_values(result, codes):
    if result["status"] != "OK" or "orders" not in result:
        return {}
    a, b, old = codes
    amounts = {row["security_id"]: row["change"] for row in result["orders"]}
    return dict(buy_a=amounts.get(a, 0), buy_b=amounts.get(b, 0), sale=amounts.get(old, 0),
                reserve_micro=result["reserve_micro"])


def boundary(case, condition, request, evidence_key, result, codes, *, last_confirmed=None):
    account = request.get("account", {})
    ok = result["status"] == "OK"
    issue = result.get("issues", [{}])[0]
    confirmed = last_confirmed if last_confirmed is not None else account.get("date", "")
    return dict(case=case, condition=condition, **{name: request[name] for name in ("year", "model", "signal", "date", "op")},
                key=issue.get("key", evidence_key), status=result["status"], reason=issue.get("reason", ""),
                last_confirmed="" if ok else confirmed, cash_micro=account.get("cash_micro", ""),
                **order_values(result, codes))


def require_status(result, status, label):
    if result["status"] != status:
        raise ValueError(f"{label}: ожидался {status}, получен {result}")


def mark_probes(request, codes):
    a, _, sold = codes
    zero_target = deepcopy(request)
    zero_target["targets"][a]["shares"] = 0
    unheld = eliminate_position(request, sold)
    tests = (
        ("active_zero_prepare", prepare_request(request), a, "UNKNOWN"),
        ("active_zero_buy", request, a, "UNKNOWN"),
        ("active_zero_no_change", zero_target, a, "OK"),
        ("outside_held_prepare", prepare_request(request), sold, "UNKNOWN"),
        ("outside_held_exit", request, sold, "UNKNOWN"),
        ("outside_unheld_prepare", prepare_request(unheld), sold, "OK"),
        ("outside_unheld_packet", unheld, sold, "OK"),
    )
    rows = []
    for case, original, sid, expected in tests:
        cut = dict(original, marks_cents={key: value for key, value in original["marks_cents"].items() if key != sid})
        present, absent = process(original), process(cut)
        require_status(present, "OK", case)
        require_status(absent, expected, case)
        if expected == "OK" and absent != present:
            raise ValueError(f"{case}: необязательная отметка изменила результат")
        for condition, source, answer in (("mark_present", original, present), ("mark_missing", cut, absent)):
            rows.append(boundary(case, condition, source, sid, answer, codes))
    return rows


def decision_after_required_exit(request, exit_order, confirmed_fill):
    """Проверка входящего подтверждения перед новым prepare в отдельной пробе"""
    sid = exit_order["security_id"]
    key = f"{request['year']}/{request['signal']}/previous_required_exit/{sid}"
    if confirmed_fill is None:
        return dict(status="UNKNOWN", issues=[dict(key=key, reason="нет подтверждения обязательного выхода")])
    if confirmed_fill != exit_order["change"]:
        return dict(status="STOP", issues=[dict(key=key, reason="известный отказ обязательного выхода")])
    return process(request)


def exit_probes(fixture, first, codes, next_signal):
    first_answer = process(first)
    require_status(first_answer, "OK", "подготовка прежнего выхода")
    forced = next(row for row in first_answer["orders"] if row["required_exit"])
    sid = forced["security_id"]
    window = fixture["signals"][next_signal]
    next_account = deepcopy(first["account"])
    next_account.update(date=next_signal, rights=[], nav_micro=next_account["nav_micro"] - 1)
    next_request = dict(prepare_request(first), account=next_account, signal=next_signal, date=next_signal,
                        active=window["active"], next_session=window["next_session"],
                        marks_cents=dict(window["marks_cents"]))
    next_request["marks_cents"][sid] = next_account["marks_cents"][sid]
    cleared = eliminate_position(next_request, sid)
    cases = (
        ("missing_confirmation", next_request, None, "UNKNOWN"),
        ("known_refusal", next_request, 0, "STOP"),
        ("full_sale_confirmed", cleared, forced["change"], "OK"),
    )
    rows = []
    for condition, request, fill, status in cases:
        answer = decision_after_required_exit(request, forced, fill)
        require_status(answer, status, condition)
        rows.append(boundary("previous_exit", condition, request, sid, answer, codes))
    evidence = dict(year=first["year"], original_signal=first["signal"], original_close=first["next_session"],
                    next_signal=next_signal, last_confirmed=next_account["date"],
                    outgoing_order=forced, retained_after_refusal=next_account["stock"][sid],
                    at_refusal_close_cents=forced["limit_cents"] - 1,
                    refused_exit_decision_account=next_account, cleared_decision_account=cleared["account"])
    return rows, evidence


def two_buy_intervals(purchases, sale):
    """Целочисленные интервалы для двух фиксированных покупок и продажи"""
    total = sum(quantity * unit for quantity, unit in purchases)
    starts = {0}
    for quantity, _ in purchases:
        starts.update((k * total + quantity - 1) // quantity for k in range(1, quantity + 1))
    starts = sorted(starts)
    rows = []
    for i, low in enumerate(starts):
        upper = starts[i + 1] if i + 1 < len(starts) else None
        a, b = (quantity * min(low, total) // total for quantity, _ in purchases)
        rows.append(dict(low_micro=low, high_micro=upper - 1 if upper is not None else None, buy_a=a, buy_b=b,
                         sale=sale, reserve_micro=a * purchases[0][1] + b * purchases[1][1],
                         next_increment_from_low_micro=upper - low if upper is not None else None))
    return total, rows


def cash_probes(request, codes):
    a, b, sold = codes
    buys = [(request["targets"][sid]["shares"], r58.purchase_micro(r58.limit_cents(request["marks_cents"][sid], 1)))
            for sid in (a, b)]
    total, intervals = two_buy_intervals(buys, -request["account"]["stock"][sold])
    rows = []
    for index, interval in enumerate(intervals):
        pivot = interval["low_micro"]
        for offset, condition in ((-1, "minus_1_micro"), (0, "at_boundary"), (1, "plus_1_micro")):
            cash = pivot + offset
            req = with_cash(request, cash)
            answer = process(req)
            rows.append(boundary(f"cash_break_{index}", condition, req, "reserve_micro", answer, codes))
            if cash < 0:
                require_status(answer, "STOP", "касса ниже нуля")
                continue
            require_status(answer, "OK", f"резерв {cash}")
            expected = next(row for row in intervals if row["low_micro"] <= cash
                            and (row["high_micro"] is None or cash <= row["high_micro"]))
            if order_values(answer, codes) != {key: expected[key] for key in ("buy_a", "buy_b", "sale", "reserve_micro")}:
                raise ValueError(f"пакет расходится с интервалом при кассе {cash}")
    simultaneous = next(current["low_micro"] for previous, current in zip(intervals, intervals[1:])
                        if current["buy_a"] > previous["buy_a"] and current["buy_b"] > previous["buy_b"])
    exact = with_cash(request, simultaneous - 1)
    mistaken = deepcopy(exact)
    mistaken["account"]["cash_micro"] += mistaken["account"]["rights"].pop()["amount_micro"]
    manual = deepcopy(exact)
    manual["targets"][a]["shares"] += 1
    comparison = {}
    for condition, case in (("close_payment_excluded", exact), ("close_payment_wrongly_spendable", mistaken),
                            ("target_a_plus_one", manual)):
        answer = process(case)
        require_status(answer, "OK", condition)
        selected = order_values(answer, codes)
        comparison[condition] = dict(cash_micro=case["account"]["cash_micro"],
                                     target_a=case["targets"][a]["shares"], target_b=case["targets"][b]["shares"],
                                     **selected)
        rows.append(boundary("cash_vs_target", condition, case, a, answer, codes))
    current_cash = simultaneous - 11
    next_change = next(interval["low_micro"] for interval in intervals if interval["low_micro"] > current_cash)
    experiment = dict(codes=dict(a=a, b=b, exit=sold), target_a=buys[0][0], target_b=buys[1][0],
                      unit_a_micro=buys[0][1], unit_b_micro=buys[1][1], reserve_full_micro=total,
                      simultaneous_change_micro=simultaneous, illustrative_available_micro=current_cash,
                      min_addition_micro=next_change - current_cash, payment_at_close_micro=1, comparison=comparison,
                      reserve_full_share_of_initial=str(Fraction(total, r82.START_CASH)))
    return rows, intervals, experiment


def experiments(fixtures):
    rows, exits = [], []
    intervals, cash_detail = [], {}
    with TemporaryDirectory(prefix="r83-sol1-") as directory:
        for fixture in fixtures:
            request, codes, next_signal = sample(fixture)
            if fixture["year"] == "2021":
                cash_rows, intervals, cash_detail = cash_probes(request, codes)
                rows.extend(cash_rows)
            request = with_cash(request, 150_000_000)
            rows.extend(mark_probes(request, codes))
            exit_rows, detail = exit_probes(fixture, request, codes, next_signal)
            rows.extend(exit_rows)
            exits.append(detail)
            prepared = process(prepare_request(request))
            require_status(prepared, "OK", "prepare")
            task = task_request(request, prepared, fixture["template"])
            work = Path(directory) / fixture["year"]
            saved = process(task, work)
            require_status(saved, "OK", "stage")
            verify = dict(task, op="verify")
            absent = process(verify, work)
            require_status(absent, "UNKNOWN", "verify")
            rows.append(boundary("markowitz_evidence", "staged", task, "plan.json", saved, codes))
            rows.append(boundary("markowitz_evidence", "missing_certificate", verify, "evidence/certificates.json",
                                 absent, codes, last_confirmed=request["account"]["date"]))
    return rows, intervals, cash_detail, exits
