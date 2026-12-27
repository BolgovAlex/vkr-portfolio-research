"""Изолированные вымышленные запросы к двум сборкам R73"""

import sys
from copy import deepcopy
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from typing import NamedTuple

import adapter
from adapter import CENT_MICRO, Refusal, require


MODEL = "B"
BUY, SALE, REJECT, RIGHT = (f"SYNTHETIC.{name}" for name in ("BUY", "SALE", "REJECT", "RIGHT"))
SIGNAL, DAY, EARLY, T2, RELEASE, END = (
    "2030-01-02", "2030-01-03", "2030-01-04", "2030-01-07", "2030-01-08", "2030-01-09",
)
DAYS = (SIGNAL, DAY, EARLY, T2, RELEASE, END)
SCHEDULE = {"sale_date": DAY, "settlement_t_plus_2": T2, "first_open_strictly_after": RELEASE}
MARK = 10_000
LIMIT = 10_500
NEXT_MARK = 10_200
FREE = 1_050_500_000
RIGHT_MICRO = 550_000
SCALE_MICRO = 100_000 * 1_000_000
ASSEMBLY_PATHS = {
    "prepare": "r58/results/sol_1/adapter.py",
    "market": "r58/results/sol_4/adapter.py",
    "ledger": "r58/results/sol_2/adapter.py",
    "check": "r59/results/sol_2/adapter.py",
}


class Version(NamedTuple):
    bp: int
    prep: object
    market: object
    ledger: object
    check: object


def load_module(kind, path):
    token = sha256(str(path).encode()).hexdigest()[:16]
    name = f"_r73_sol2_{kind}_{token}"
    spec = spec_from_file_location(name, path)
    instance = module_from_spec(spec)
    sys.modules[name] = instance
    was_disabled = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        spec.loader.exec_module(instance)
    except Exception:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.dont_write_bytecode = was_disabled
    return instance


def load_version(base, bp):
    ports = [load_module(port, base / path) for port, path in ASSEMBLY_PATHS.items()]
    for path, module in zip(ASSEMBLY_PATHS.values(), ports, strict=True):
        require(module.FEE_BP == bp and module.__file__ == str(base / path), path, "Подключен модуль другой сборки")
    return Version(bp, *ports)


def account(cash, holdings=None, prior_prices=None):
    stock, marks = dict(holdings or {}), dict(prior_prices or {})
    return {"model": MODEL, "date": SIGNAL, "cash_micro": cash, "stock": stock, "marks_cents": marks,
            "rights": [], "unsettled": [], "nav_micro": cash + sum(q * marks[sid] * CENT_MICRO for sid, q in stock.items())}


def packet(port, start, targets, marks):
    quotes = {sid: port.Mark(cents, DAY, "SYNTHETIC") for sid, cents in marks.items()}
    universe = port.Signal(tuple(marks), frozenset(marks), quotes)
    previous = port.closed_account(start, MODEL, SIGNAL)
    desired = {sid: {"shares": qty, "rule": "CELL"} for sid, qty in targets.items()}
    result = port.packet(desired, universe, previous, quotes, "synthetic/packet")
    return {**result, "targets": desired, "marks_cents": marks, "evidence": {}}


def quote(sid, cents):
    usd = f"{cents // 100}.{cents % 100:02}"
    return {
        "security_id": sid, "signal": SIGNAL, "date": DAY, "admissible": "OK", "source_rows": "1", "unit": "USD",
        "source_status": "conditional_nominal_vendor_close", "cash_failure": "false", "basis_failure": "false",
        "share_factor_from_anchor": "1", "source_close_usd": usd, "admissible_close_usd": usd,
    }


def close_request(start, orders, prices, settlement=(SCHEDULE,)):
    bound = {order["security_id"] for order in orders}
    return {"op": "close", "model": MODEL, "signal": SIGNAL, "date": DAY, "days": list(DAYS), "account": start,
            "orders": orders, "closes": [quote(sid, cents) for sid, cents in sorted(prices.items())],
            "execution": [quote(sid, prices[sid]) for sid in sorted(bound)], "settlement": list(settlement)}


def advance_request(start, orders, market):
    income = {"status": "OK", "earned": [], "paid": [], "rights": [], "earned_micro": 0, "paid_micro": 0}
    return {"op": "advance", "model": MODEL, "signal": SIGNAL, "date": DAY, "days": list(DAYS), "account": start,
            "orders": orders, "market": market, "income": income}


def check_call(module, operation, *args):
    try:
        operation(*args)
        return {"status": "OK"}
    except module.Failure as error:
        return {"status": error.status, **error.issues[0]}
    except KeyError as error:
        return {"status": "STOP", "key": str(error.args[0]), "reason": "Отсутствует поле вызываемого проверяющего модуля"}


def check_packet(module, request, start):
    return check_call(module, module.checked_packet, request, start, "synthetic/packet")


def check_session(module, request, response):
    answer = {"market": request["market"], "income": request["income"], "advance": response}
    return check_call(module, module.checked_session, request, answer, {}, set(DAYS), END, "synthetic/day")


def settle_request(bp, order, fill, start):
    return {"op": "settle", "bp": bp, "sent": order["change"], "limit_cents": order["limit_cents"],
            "price_cents": fill.get("price_cents"), "filled": fill.get("filled"), "fee_micro": fill.get("fee_micro"),
            "cash_micro": start["cash_micro"], "held": start["stock"].get(order["security_id"], 0)}


def expected_day(bp, start, sent, prices, sale_release=RELEASE):
    """Рассчитать замкнутый искусственный день, где отсутствуют входящие очереди"""
    require(not start["rights"] and not start["unsettled"], "synthetic/account", "Ожидается изолированный пример без входящих очередей")
    reserve = sum(max(0, order["change"]) * order["limit_cents"] * (CENT_MICRO + bp) for order in sent["orders"])
    require(reserve == sent["reserve_micro"] <= start["cash_micro"], "synthetic/reserve", "Резерв расходится с подачей, ставкой или кассой")
    stock = dict(start["stock"])
    cash, cost, turnover = start["cash_micro"], 0, 0
    pending, fills, settlements = [], [], []
    for order in sent["orders"]:
        sid = order["security_id"]
        q, price, limit = order["change"], prices[sid], order["limit_cents"]
        filled = q if (q > 0 and price <= limit) or (q < 0 and price >= limit) else 0
        fee = abs(filled) * price * bp
        release = sale_release if filled < 0 else None
        require(filled >= 0 or release is not None, sid, "Срок поступления чистой продажи неизвестен", "UNKNOWN")
        fill = {"security_id": sid, "change": q, "required_exit": order["required_exit"], "price_cents": price,
                "fee_micro": fee, "filled": filled, "release": release}
        data = settle_request(bp, order, fill, start)
        receipt = adapter.process(data)
        require(receipt["status"] == "OK", sid, receipt.get("reason", "Ошибка проводки"), receipt["status"])
        fills.append(fill)
        settlements.append((data, receipt))
        cash += receipt["cash_after_micro"] - start["cash_micro"]
        if filled < 0:
            pending.append({"security_id": sid, "origin": DAY, "release": release, "amount_micro": receipt["pending_micro"]})
        if receipt["shares_after"]:
            stock[sid] = receipt["shares_after"]
        else:
            stock.pop(sid, None)
        cost += fee
        turnover += abs(filled) * price * CENT_MICRO
    mark_change = sum(q * (prices[sid] - start["marks_cents"][sid]) * CENT_MICRO for sid, q in start["stock"].items())
    closing_nav = cash + sum(row["amount_micro"] for row in pending) + sum(q * prices[sid] * CENT_MICRO for sid, q in stock.items())
    require(closing_nav == start["nav_micro"] + mark_change - cost and cash >= 0, "synthetic/nav", "Ненулевая невязка независимого счета")
    outgoing = {"model": MODEL, "date": DAY, "cash_micro": cash, "nav_micro": closing_nav,
                "stock": stock, "marks_cents": {sid: prices[sid] for sid in stock}, "unsettled": pending, "rights": []}
    return {"account": outgoing, "price_micro": mark_change, "cost_micro": cost, "turnover_micro": turnover,
            "fills": sorted(fills, key=lambda row: row["security_id"]), "settlements": settlements}


def first_issue(reply):
    return reply if reply.get("reason") else next(iter(reply.get("issues", [])), {})


def audit_day(bp, start, origin, receipt, packet_record, request, output):
    """Привязать закрытие к исходному пакету и срокам, сохраненным до сверки"""
    for key, actual, expected in (("account_before", request["account"], start), ("packet_record", packet_record, origin),
                                  ("submitted_orders", request["orders"], origin["orders"])):
        if actual != expected:
            return {"status": "STOP", "key": key, "reason": "Запись расходится с исходным пакетом или счетом"}
    market = request["market"]
    if market["status"] != "OK":
        return {"status": market["status"], **first_issue(market)}
    by_id = {row["security_id"]: row for row in market["fills"]}
    expected_fills = {row["security_id"]: row for row in receipt["fills"]}
    if len(by_id) != len(market["fills"]) or by_id.keys() != expected_fills.keys():
        return {"status": "STOP", "key": "fills", "reason": "Нет точного сочетания заявок, исполнений и отказов"}
    for original in origin["orders"]:
        sid = original["security_id"]
        saved = by_id[sid]
        check = adapter.process(settle_request(bp, original, saved, start))
        if check["status"] != "OK":
            return check
        if saved != expected_fills[sid]:
            return {"status": "STOP", "key": f"fill/{sid}", "reason": "Цена или срок продажи расходятся с исходным свидетельством"}
    if output["status"] != "OK":
        return {"status": output["status"], **first_issue(output)}
    for field in ("account", "price_micro", "cost_micro", "turnover_micro"):
        if output[field] != receipt[field]:
            return {"status": "STOP", "key": field, "reason": "Закрытие расходится с независимой сверкой проводок"}
    return {"status": "OK"}


def isolated_day(version, start, sent, prices):
    market = version.market.process(close_request(start, sent["orders"], prices))
    request = advance_request(start, sent["orders"], market)
    return request, version.ledger.process(request)


def mixed_day(version):
    start = account(2_000_000_000, {SALE: 4}, {SALE: 9_700})
    close_prices = {BUY: MARK, REJECT: 10_600, SALE: MARK}
    sent = packet(version.prep, start, {BUY: 10, REJECT: 1, SALE: 0}, {BUY: MARK, REJECT: MARK, SALE: 9_700})
    request, closed = isolated_day(version, start, sent, close_prices)
    receipt = expected_day(version.bp, start, sent, close_prices)
    for result in (check_packet(version.check, sent, start), check_session(version.check, request, closed),
                   audit_day(version.bp, start, sent, receipt, sent, request, closed)):
        require(result["status"] == "OK", "synthetic/mixed_day", result.get("reason", "Сверка смешанного дня"))
    return {"start": start, "packet": sent, "prices": close_prices, "request": request, "closed": closed, "receipt": receipt}


def fixed_buy(bp):
    return {
        "orders": [{"security_id": BUY, "held": 0, "change": 10, "limit_cents": LIMIT, "required_exit": False}],
        "reserve_micro": 10 * LIMIT * (CENT_MICRO + bp), "targets": {BUY: {"shares": 10, "rule": "CELL"}},
        "marks_cents": {BUY: MARK}, "evidence": {},
    }


def funding(version):
    bp = version.bp
    full = fixed_buy(bp)
    target_reserve = full["reserve_micro"]
    cases = (
        ("NO_RIGHT", FREE, 0, 0), ("OPEN", FREE, RIGHT_MICRO, 0), ("PAID_LOCKED", FREE, 0, RIGHT_MICRO),
        ("AVAILABLE", FREE + RIGHT_MICRO, 0, 0),
        ("BELOW_1_MICRO", target_reserve - 1, 0, 0), ("EXACT", target_reserve, 0, 0),
        ("ABOVE_1_MICRO", target_reserve + 1, 0, 0),
    )
    rows = []
    for case, free, receivable, locked in cases:
        start = account(free)
        capped = packet(version.prep, start, {BUY: 10}, {BUY: MARK})
        max_sent = min(10, free // (LIMIT * (CENT_MICRO + bp)))
        require(sum(order["change"] for order in capped["orders"]) == max_sent,
                f"funding/{bp}/{case}", "Ограничение целой заявки расходится с точной границей")
        for policy, sent in (("FIXED", full), ("CAPPED", capped)):
            req, close = isolated_day(version, start, sent, {BUY: MARK})
            candidate = sum(order["change"] for order in sent["orders"])
            reserve = sent["reserve_micro"]
            expected = "OK" if reserve <= free else "STOP"
            journal_packet = check_packet(version.check, sent, start)
            journal_day = check_session(version.check, req, close)
            require(close["status"] == journal_packet["status"] == journal_day["status"] == expected,
                    f"funding/{bp}/{case}/{policy}", "Смешаны этапы допуска по резерву и закрытия")
            row = {
                "bp": bp, "case": case, "policy": policy, "status": expected, "cash_at_signal_micro": free,
                "receivable_micro": receivable, "locked_micro": locked,
                "initial_scale_micro": SCALE_MICRO, "desired": 10, "sent": candidate, "limit_cents": LIMIT,
                "full_reserve_micro": target_reserve, "margin_full_micro": free - target_reserve,
                "actual_packet_reserve_micro": reserve,
            }
            if expected == "OK":
                receipt = expected_day(bp, start, sent, {BUY: MARK})
                require(audit_day(bp, start, sent, receipt, sent, req, close)["status"] == "OK", "funding/audit", "Ненулевая невязка")
                outgoing = close["account"]
                shares = outgoing["stock"].get(BUY, 0)
                row.update(filled=shares, fee_micro=close["cost_micro"], cash_after_micro=outgoing["cash_micro"],
                           cash_and_stock_at_close_micro=outgoing["nav_micro"],
                           cash_and_stock_at_next_micro=outgoing["cash_micro"] + shares * NEXT_MARK * CENT_MICRO)
            else:
                reject = adapter.process({"op": "settle", "bp": bp, "sent": candidate, "filled": candidate,
                                          "fee_micro": candidate * MARK * bp, "limit_cents": LIMIT,
                                          "price_cents": MARK, "cash_micro": free, "held": 0})
                require(reject["status"] == "STOP" and reject["key"] == "reserve_micro",
                        "funding/settle", "Независимый расчет должен остановиться до оплаты")
                row["reason"] = first_issue(close).get("reason", "")
            rows.append(row)
    return rows


def decomposition(rows):
    by_key = {(row["bp"], row["case"], row["policy"]): row for row in rows}
    out = []
    for example, case, policy in (("SAME_QUANTITY", "AVAILABLE", "FIXED"), ("REDUCED_QUANTITY", "NO_RIGHT", "CAPPED")):
        left, right = (by_key[bp, case, policy] for bp in (3, 10))
        require(left["status"] == right["status"] == "OK" and left["cash_at_signal_micro"] == right["cash_at_signal_micro"],
                example, "Для сравнения нужны два подтвержденных закрытия с одинаковой исходной кассой")
        old, new = left["filled"], right["filled"]
        actual = right["cash_and_stock_at_next_micro"] - left["cash_and_stock_at_next_micro"]
        fee_delta = left["fee_micro"] - right["fee_micro"]
        revalue = (new - old) * (NEXT_MARK - MARK) * CENT_MICRO
        for base in ("COMMON", "OLD"):
            quantity_base = min(old, new) if base == "COMMON" else old
            tariff = -7 * MARK * quantity_base
            lot = MARK * (3 * (old - quantity_base) - 10 * (new - quantity_base))
            residual = actual - (tariff + lot + revalue)
            require(tariff + lot == fee_delta and residual == 0, example, "Ненулевая невязка разложения")
            out.append({"example": example, "basis": base, "base_shares": quantity_base, "shares_bp3": old, "shares_bp10": new,
                        "fill_price_cents": MARK, "next_price_cents": NEXT_MARK, "tariff_micro": tariff,
                        "quantity_fee_micro": lot, "revaluation_micro": revalue, "observed_delta_micro": actual,
                        "residual_micro": residual, "initial_scale_micro": SCALE_MICRO})
    return out


def fault_checks(versions, days):
    results = []

    def record(case, target, stage, response, expected, other=""):
        issue = first_issue(response)
        require(response["status"] == expected, f"{case}/{target}/{stage}", issue.get("reason", "Неверный статус проверки"))
        results.append({"case": case, "bp": target, "introduced_bp": other, "check": stage, "status": response["status"],
                        "key": issue.get("key", ""), "reason": issue.get("reason", "")})

    for bp, version in versions.items():
        other = 10 if bp == 3 else 3
        wrong, fixture = versions[other], days[bp]
        start, saved, clean, known_close, proof = (fixture[key] for key in ("start", "packet", "request", "closed", "receipt"))
        before_rates = days[other]["packet"]

        def audit(request, closed, report=saved):
            return audit_day(bp, start, saved, proof, report, request, closed)

        require(before_rates["orders"] == saved["orders"] and before_rates["reserve_micro"] != saved["reserve_micro"],
                "faults/packet", "Для подмены требуется одинаковое количество при разных резервах")
        record("wrong_preparation_rate", bp, "R59_packet", check_packet(version.check, before_rates, start), "STOP", other)
        record("wrong_preparation_rate", bp, "R58_advance_without_declared_reserve", version.ledger.process(clean), "OK", other)
        record("wrong_preparation_rate", bp, "independent_journal", audit(clean, known_close, before_rates), "STOP", other)

        poisoned = {**clean, "market": days[other]["request"]["market"]}
        record("wrong_market_rate", bp, "R58_advance", version.ledger.process(poisoned), "STOP", other)
        record("wrong_market_rate", bp, "R59_session", check_session(version.check, poisoned, known_close), "STOP", other)
        record("wrong_market_rate", bp, "independent_journal", audit(poisoned, known_close), "STOP", other)
        wrong_close = wrong.ledger.process(clean)
        record("wrong_advance_rate", bp, "R58_advance", wrong_close, "STOP", other)
        record("wrong_advance_rate", bp, "R59_session", check_session(version.check, clean, wrong_close), "STOP", other)
        record("wrong_journal_rate", bp, "R59_packet", check_packet(wrong.check, saved, start), "STOP", other)
        record("wrong_journal_rate", bp, "R59_session", check_session(wrong.check, clean, known_close), "STOP", other)
        record("wrong_journal_rate", bp, "independent_journal", audit(clean, known_close), "OK", other)

        for case, sid in (("omitted_nonzero_fee", BUY), ("zero_fee_field_omitted", REJECT),
                          ("positive_fee_set_to_zero", BUY), ("fee_doubled_in_fill", BUY), ("same_day_sale_release", SALE)):
            edited = deepcopy(clean)
            fill = next(row for row in edited["market"]["fills"] if row["security_id"] == sid)
            if case in ("omitted_nonzero_fee", "zero_fee_field_omitted"):
                del fill["fee_micro"]
            elif case == "positive_fee_set_to_zero":
                fill["fee_micro"] = 0
            elif case == "fee_doubled_in_fill":
                fill["fee_micro"] *= 2
            else:
                fill["release"] = DAY
            record(case, bp, "R58_advance", version.ledger.process(edited), "STOP")
            record(case, bp, "R59_session", check_session(version.check, edited, known_close), "STOP")
            expected = "UNKNOWN" if case in ("omitted_nonzero_fee", "zero_fee_field_omitted") else "STOP"
            record(case, bp, "independent_journal", audit(edited, known_close), expected)

        for case in ("fee_debited_twice", "sale_receipt_moved_to_cash"):
            altered = deepcopy(known_close)
            snapshot = altered["account"]
            if case == "fee_debited_twice":
                snapshot["cash_micro"] -= altered["cost_micro"]
                snapshot["nav_micro"] -= altered["cost_micro"]
            else:
                snapshot["cash_micro"] += snapshot["unsettled"].pop()["amount_micro"]
            record(case, bp, "R59_session", check_session(version.check, clean, altered), "STOP")
            record(case, bp, "independent_journal", audit(clean, altered), "STOP")

        altered = deepcopy(clean)
        next(fill for fill in altered["market"]["fills"] if fill["security_id"] == SALE)["release"] = EARLY
        recalculated = version.ledger.process(altered)
        record("early_future_release", bp, "R58_advance", recalculated, "OK")
        record("early_future_release", bp, "R59_session", check_session(version.check, altered, recalculated), "OK")
        record("early_future_release", bp, "independent_journal", audit(altered, recalculated), "STOP")
        bad_source = {**SCHEDULE, "first_open_strictly_after": EARLY}
        record("early_future_release", bp, "R58_market_source", version.market.process(
            close_request(start, saved["orders"], fixture["prices"], (bad_source,))), "STOP")

        missing_source = version.market.process(close_request(start, saved["orders"], fixture["prices"], ()))
        request = advance_request(start, saved["orders"], missing_source)
        unavailable = version.ledger.process(request)
        record("missing_release_source", bp, "R58_market_source", missing_source, "UNKNOWN")
        record("missing_release_source", bp, "R58_advance", unavailable, "UNKNOWN")
        record("missing_release_source", bp, "independent_journal", audit(request, unavailable), "UNKNOWN")

        lone = deepcopy(clean)
        lone["market"]["fills"] = [row for row in lone["market"]["fills"] if row["security_id"] != REJECT]
        record("refusal_row_missing", bp, "R58_advance", version.ledger.process(lone), "STOP")
        record("refusal_row_missing", bp, "R59_session", check_session(version.check, lone, known_close), "STOP")
        record("refusal_row_missing", bp, "independent_journal", audit(lone, known_close), "STOP")

        shortened = deepcopy(saved)
        abandoned = next(order for order in shortened["orders"] if order["security_id"] == REJECT)
        shortened["orders"].remove(abandoned)
        shortened["reserve_micro"] -= abandoned["change"] * abandoned["limit_cents"] * (CENT_MICRO + bp)
        lone["orders"] = shortened["orders"]
        replay = version.ledger.process(lone)
        require(replay == known_close, "synthetic/refusal", "Согласованное удаление отказа должно оставить проводки теми же")
        record("matching_order_and_refusal_missing", bp, "R58_advance", replay, "OK")
        record("matching_order_and_refusal_missing", bp, "R59_packet", check_packet(version.check, shortened, start), "OK")
        record("matching_order_and_refusal_missing", bp, "R59_session", check_session(version.check, lone, replay), "OK")
        record("matching_order_and_refusal_missing", bp, "independent_journal", audit(lone, replay, shortened), "STOP")
        record("zero_fee_on_refusal", bp, "independent_journal", audit(clean, known_close), "OK")

    version = versions[10]
    stale = fixed_buy(3)
    fenced = fixed_buy(10)
    start = account(FREE)
    request, _ = isolated_day(version, start, stale, {BUY: MARK})
    record("stale_reserve_with_original_cash", 10, "R58_market", request["market"], "STOP", 3)
    record("stale_reserve_with_original_cash", 10, "R59_packet", check_packet(version.check, stale, start), "STOP", 3)
    funded = account(FREE + RIGHT_MICRO)
    validated, valid_close = isolated_day(version, funded, fenced, {BUY: MARK})
    require(valid_close["status"] == "OK", "stale_reserve", "Не достигнута подтвержденная граница")
    unfunded = advance_request(start, fenced["orders"], validated["market"])
    candidate = deepcopy(valid_close)
    for field in ("cash_micro", "nav_micro"):
        candidate["account"][field] -= RIGHT_MICRO
    record("stale_reserve_with_original_cash", 10, "R58_advance", version.ledger.process(unfunded), "STOP", 3)
    record("stale_reserve_with_original_cash", 10, "R59_session_alone", check_session(version.check, unfunded, candidate), "OK", 3)
    return results
