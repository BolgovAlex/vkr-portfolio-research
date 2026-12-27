"""Проверка применения предложений только на вымышленных ключах"""

from copy import deepcopy

from adapter import AUTHORIZATION, SCENARIO, SCOPE, canonical_sha256, propose_synthetic, require

SELL = "SYNTH.R61.SALE"
CARRY = "SYNTH.R61.CARRY"
PROBE = "SYNTH.R61.PROBE"
FAKE_SECURITIES = {SELL, CARRY, PROBE}
CENT = 10_000
FEE_BP = 3


def synthetic_proposal(sid, signal, day, plan, amount, window_end):
    require(sid in (SELL, CARRY), sid, "EXPECTED_SYNTHETIC_ISSUE")
    symbol = sid.split(".")[-1]
    class_id = f"SYNTH.R61.{symbol}.COMMON"
    original = dict(signal=signal, date=day, security_id=sid, event_type="dividends",
                    source_status="unresolved_cash_amount_or_payment", cash_per_share_usd="", source_cash_usd="0.0",
                    split_ratio="", source_split_ratio="1.0", scheduled_date="", basis_failure="False", cash_failure="True",
                    cash_source_grade="SYNTHETIC_INPUT", v1_security_id=class_id, source_symbol=symbol,
                    event_evidence="", usability="STOP", pay_after_window="UNKNOWN", pay_after_year="UNKNOWN",
                    actual_payment="UNKNOWN", cash_available="UNKNOWN")
    assumption = dict(signal=signal, date=day, security_id=sid, v1_security_id=class_id, symbol=symbol,
                      currency="USD", security_class="COMMON", historical_share_usd=amount, scheduled=plan,
                      nominal_close_usd="3", terms_row_sha256=canonical_sha256([sid, "synthetic_terms"]),
                      event_sha256=canonical_sha256(original), close_sha256=canonical_sha256([sid, "synthetic_close"]),
                      scenario=SCENARIO, scope=SCOPE, authorization=AUTHORIZATION)
    request = dict(scenario=SCENARIO, path="nominal", signal=signal, date=day, security_id=sid,
                   original=original, assumption=assumption)
    response = propose_synthetic(request, canonical_sha256(assumption), window_end)
    require(response["status"] == "OK", sid, "SYNTHETIC_PROPOSAL_FAILED")
    # Это единственное место с объединением исходной строки и предложения
    synthetic_event = dict(original, **response["changes"])
    return dict(request=request, response=response, window_end=window_end), synthetic_event


def account_at(day, cash, sid=None, shares=0, cents=0):
    require(sid is None or sid in FAKE_SECURITIES, "account", "EXPECTED_SYNTHETIC_ISSUE")
    stock = {sid: shares} if shares else {}
    return dict(model="H", date=day, cash_micro=cash, unsettled=[], rights=[], stock=stock,
                marks_cents={sid: cents} if shares else {}, nav_micro=cash + shares * CENT * cents)


def market_order(sid, held, change, price, release=None):
    require(sid in FAKE_SECURITIES, sid, "EXPECTED_SYNTHETIC_ISSUE")
    exit_required = change < 0 and held + change == 0
    order = dict(security_id=sid, held=held, change=change, limit_cents=price, required_exit=exit_required)
    fill = dict(security_id=sid, change=change, filled=change, price_cents=price,
                fee_micro=FEE_BP * abs(change) * price, required_exit=exit_required, release=release)
    return order, fill


def actions_request(signal, day, ids, event=None):
    require(set(ids) <= FAKE_SECURITIES and (event is None or event["security_id"] in FAKE_SECURITIES),
            day, "EXPECTED_SYNTHETIC_ISSUE")
    universe = [dict(signal=signal, security_id=sid, active="1", ordinal=str(n)) for n, sid in enumerate(ids, 1)]
    coverage = []
    for sid in ids:
        found = event is not None and event["security_id"] == sid
        coverage.append(dict(signal=signal, date=day, security_id=sid, event_rows=str(int(found)),
                             source_observation="REPORTED" if found else "NO_SOURCE_ROW"))
    return dict(op="actions", path="nominal", signal=signal, date=day, universe=universe,
                coverage=coverage, events=[event] if event else [])


def prepare_step(account, days, signal, day, ids, actions, rights, event=None, orders=()):
    source = actions_request(signal, day, ids, event)
    checked = actions(source)
    require(checked["status"] == "OK", day, "SYNTHETIC_ACTIONS_REJECTED")
    start = dict(model="H", date=day, signal=signal, days=days, account=account)
    right_request = dict(op="rights", **start, **checked["actions"])
    income = rights(right_request)
    submitted = [order for order, _ in orders]
    fills = [fill for _, fill in orders]
    prices = dict(account["marks_cents"])
    prices.update({fill["security_id"]: fill["price_cents"] for fill in fills})
    market = dict(status="OK", prices_cents=prices, fills=fills)
    return dict(op="advance", **start, orders=submitted, market=market, income=income)


def advance_step(actions, rights, advance, *args, **kwargs):
    request = prepare_step(*args, actions, rights, **kwargs)
    result = advance(request)
    require(result["status"] == "OK", request["date"], "SYNTHETIC_ADVANCE_REJECTED")
    return dict(request=request, response=result)


def exercise(actions, rights, advance):
    sale_days = ["2020-07-14", "2020-07-15", "2020-07-16", "2020-07-17", "2020-07-20"]
    tail_days = ["2020-12-28", "2020-12-29", "2020-12-30"]
    sale_proof, event = synthetic_proposal(SELL, *sale_days[:3], "0.375", sale_days[1])
    tail_proof, tail_event = synthetic_proposal(CARRY, *tail_days[:2], "2021-01-15", "0.225", tail_days[-1])
    mixed = dict(event, source_cash_usd="0.0")
    raw_conflict = actions(actions_request(*sale_days[:2], [SELL], mixed))
    require(raw_conflict["status"] == "STOP" and raw_conflict["issues"][0]["reason"] == "CONFLICTING_SUPPORTED_AMOUNTS",
            SELL, "RAW_ZERO_CONFLICT_NOT_REJECTED")

    zero = advance_step(actions, rights, advance, account_at(sale_days[0], 19_000_000), sale_days, *sale_days[:2], [SELL], event=event)
    sell_order = market_order(SELL, 8, -8, 300, sale_days[-1])
    sale = advance_step(actions, rights, advance, account_at(sale_days[0], 19_000_000, SELL, 8, 300),
                        sale_days, *sale_days[:2], [SELL], event=event, orders=[sell_order])
    closing_account = sale["response"]["account"]
    paid = advance_step(actions, rights, advance, closing_account, sale_days, *sale_days[1:3], [SELL, PROBE])
    paid_account = paid["response"]["account"]
    funded_order = market_order(PROBE, 0, 1, 100)
    funded = advance_step(actions, rights, advance, closing_account, sale_days, *sale_days[1:3], [SELL, PROBE],
                          orders=[funded_order])
    executed = funded["response"]
    require(executed["earned_micro"] == 0 and executed["paid_micro"] == paid["response"]["paid_micro"]
            and executed["account"]["stock"] == {PROBE: 1}
            and executed["account"]["nav_micro"] == closing_account["nav_micro"] - executed["cost_micro"],
            SELL, "EXECUTION_AND_PAYMENT_ORDER_MISMATCH")
    probe_order = market_order(PROBE, 0, 1, 2000)
    reserve_probe = advance(prepare_step(closing_account, sale_days, *sale_days[1:3], [SELL, PROBE], actions, rights, orders=[probe_order]))
    claim_copy = deepcopy(paid["request"])
    claim_copy["income"]["rights"] = deepcopy(closing_account["rights"])
    duplicate = advance(claim_copy)
    require(reserve_probe["status"] == "STOP" and reserve_probe["issues"][0]["key"] == "orders/reserve_micro"
            and duplicate["status"] == "STOP" and duplicate["issues"][0]["key"] == "income.rights", SELL, "SYNTHETIC_REFUSAL_MISSING")
    credit = paid["response"]["paid_micro"]
    require(paid["response"]["earned_micro"] == 0 and closing_account["nav_micro"] == paid_account["nav_micro"]
            and paid_account["cash_micro"] - closing_account["cash_micro"] == credit, SELL, "PAYMENT_MUST_BE_A_TRANSFER")
    reserve = probe_order[0]["limit_cents"] * (CENT + FEE_BP)

    buy = advance_step(actions, rights, advance, account_at(tail_days[0], 25_000_000, CARRY, 4, 300),
                       tail_days, *tail_days[:2], [CARRY], event=tail_event, orders=[market_order(CARRY, 4, 5, 300)])
    cutoff = advance_step(actions, rights, advance, buy["response"]["account"], tail_days, tail_days[0], tail_days[-1], [CARRY])
    require(cutoff["response"]["paid_micro"] == 0 and cutoff["response"]["account"]["rights"] == buy["response"]["account"]["rights"],
            CARRY, "RIGHT_MUST_CARRY_PAST_YEAR_END")
    return dict(
        scope="SYNTHETIC_ONLY", proposals=[sale_proof, tail_proof], rejected_mixed_raw=raw_conflict,
        no_position=zero, sale_on_ex=sale, next_execution_day_payment=paid, funded_execution_and_payment=funded,
        reserve_gate=dict(refusal=reserve_probe, opening_cash_micro=closing_account["cash_micro"], required_reserve_micro=reserve,
                          closing_cash_micro=paid_account["cash_micro"], credit_micro=credit,
                          affordable_lots_before_trades=closing_account["cash_micro"] // reserve,
                          incorrect_lots_if_credit_used_before_trades=paid_account["cash_micro"] // reserve),
        double_recording=dict(refusal=duplicate, excess_nav_micro=credit, proper_payment_nav_change_micro=0),
        buy_on_ex=buy, year_edge=cutoff, opening_right_past_horizon="UNKNOWN_PAYMENT_SESSION",
    )
