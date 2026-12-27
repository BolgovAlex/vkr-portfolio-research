"""Изолированные вымышленные счета для проверки права, кассы и цены"""

from copy import deepcopy

from adapter import SCHEMA, SCOPE, process, require, sha256_row

SELL = "SYNTH.DIV.SALE"
CARRY = "SYNTH.DIV.CARRY"
PROBE = "SYNTH.BUY.PROBE"
CENT = 10_000
FEE_BP = 3


def proof_request(sid, signal, day, plan, gross, provider_raw, factor):
    require(sid in (SELL, CARRY), sid, "SYNTHETIC_ISSUE_REQUIRED")
    symbol = sid.split(".")[-1]
    cls = f"SYNTH.IDENTITY.{symbol}.COMMON"
    original = dict(signal=signal, date=day, security_id=sid, source_symbol=symbol, event_type="dividends",
                    v1_security_id=cls, usability="STOP", source_status="unresolved_cash_amount_or_payment",
                    cash_per_share_usd="", source_cash_usd="0.0", source_split_ratio="1.0", split_ratio="",
                    scheduled_date="", basis_failure="False", cash_failure="True", cash_source_grade="",
                    event_evidence="", pay_after_window="UNKNOWN", pay_after_year="UNKNOWN",
                    actual_payment="UNKNOWN", cash_available="UNKNOWN")
    row = dict(security_id=sid, symbol=symbol, ex_date=day, **{"class": "COMMON"},
               identity_status="VERIFIED_SYNTHETIC", identity_source="SYNTHETIC_IDENTITY", class_evidence="SYNTHETIC_CLASS",
               ex_scope="US_NOMINAL_CLASS", ex_source="SYNTHETIC_EX", ex_locator="SYNTHETIC_EX/1",
               currency="USD", gross_per_historical_share=gross, terms_source="SYNTHETIC_TERMS",
               terms_status="VERIFIED_SYNTHETIC", terms_locator="SYNTHETIC_TERMS/1", scheduled_pay_date=plan,
               scheduled_pay_qualifier="PLANNED", provider_raw_usd=provider_raw, provider_legacy_nominal_usd=gross,
               document_publication_date=signal)
    pin = dict(source="SYNTHETIC_D20", version="v1", source_sha256=sha256_row(["SYNTHETIC_D20", sid, "v1"]),
               row_number=1, row_sha256=sha256_row(row))
    evidence = dict(scope=SCOPE, schema=SCHEMA, pin=pin, row=row, r25_class_id=cls, as_of=day,
                    amount_basis="R25_NOMINAL_EX_SHARE",
                    provider_basis=dict(raw_basis="ADJUSTED" if factor != 1 else "HISTORICAL",
                                        raw_to_historical_numerator=factor, raw_to_historical_denominator=1,
                                        basis_evidence="SYNTHETIC_DECLARED_FACTOR"))
    return dict(op="dividend", date=day, security_id=sid, original=original, evidence=evidence)


def account_at(day, sid, shares, cash, cents):
    require(sid in (SELL, CARRY), sid, "SYNTHETIC_ISSUE_REQUIRED")
    return dict(model="H", date=day, cash_micro=cash, unsettled=[], rights=[], stock={sid: shares}, marks_cents={sid: cents},
                nav_micro=cash + shares * CENT * cents)


def synthetic_order(sid, held, change, price, release=None):
    require(sid in (SELL, CARRY, PROBE), sid, "SYNTHETIC_ISSUE_REQUIRED")
    required_exit = change < 0 and -change == held
    order = dict(security_id=sid, held=held, change=change, limit_cents=price, required_exit=required_exit)
    fill = dict(security_id=sid, change=change, filled=change, price_cents=price,
                fee_micro=FEE_BP * abs(change) * price, required_exit=required_exit, release=release)
    return order, fill


def requests_for_step(account, days, signal, day, ids, right_handler, candidate=None, submitted=()):
    require(all(sid.startswith("SYNTH.") for sid in ids), day, "SYNTHETIC_ISSUE_REQUIRED")
    start = dict(model="H", date=day, signal=signal, days=days, account=account)
    events = [candidate] if candidate else []
    universe = [dict(signal=signal, security_id=sid, active="1", ordinal=str(n)) for n, sid in enumerate(ids, 1)]
    coverage = []
    for sid in ids:
        event_here = bool(candidate and candidate["security_id"] == sid)
        coverage.append(dict(signal=signal, date=day, security_id=sid, event_rows=str(int(event_here)),
                             source_observation="REPORTED" if event_here else "NO_SOURCE_ROW"))
    right_request = dict(op="rights", **start, universe=universe, coverage=coverage, events=events)
    income = right_handler(right_request)
    orders = [order for order, _ in submitted]
    fills = [fill for _, fill in submitted]
    prices = dict(account["marks_cents"])
    prices.update({fill["security_id"]: fill["price_cents"] for fill in fills})
    market = dict(status="OK", prices_cents=prices, fills=fills)
    advance_request = dict(op="advance", **start, orders=orders, market=market, income=income)
    return right_request, advance_request


def step(account, days, signal, day, ids, right_handler, advance_handler, candidate=None, submitted=()):
    rights, request = requests_for_step(account, days, signal, day, ids, right_handler, candidate, submitted)
    result = advance_handler(request)
    require(result["status"] == "OK", day, "SYNTHETIC_ADVANCE_FAILED")
    return dict(right_request=rights, advance_request=request, result=result)


def ledger_row(name, stage):
    state = stage["result"]["account"]
    return dict(case=name, date=state["date"], cash_micro=state["cash_micro"], nav_micro=state["nav_micro"],
                shares=sum(state["stock"].values()), rights_micro=sum(row["amount_micro"] for row in state["rights"]),
                unsettled_micro=sum(row["amount_micro"] for row in state["unsettled"]),
                earned_micro=stage["result"]["earned_micro"], paid_micro=stage["result"]["paid_micro"],
                fee_micro=stage["result"]["cost_micro"])


def exercise(rights, advance):
    sale_days = ["2020-06-11", "2020-06-12", "2020-06-15", "2020-06-16", "2020-06-17"]
    later_days = ["2020-12-28", "2020-12-29", "2020-12-30"]
    sale_proof = proof_request(SELL, sale_days[0], sale_days[1], "2020-06-14", "0.25", "0.125", 2)
    later_proof = proof_request(CARRY, later_days[0], later_days[1], "2021-01-08", "0.125", "0.125", 1)
    sale_answer, later_answer = process(sale_proof), process(later_proof)
    require(sale_answer["status"] == later_answer["status"] == "OK", SCOPE, "SYNTHETIC_CANDIDATE_FAILED")
    sell_order = synthetic_order(SELL, 10, -10, 200, sale_days[-1])
    sale = step(account_at(sale_days[0], SELL, 10, 9_500_000, 200), sale_days, *sale_days[:2], [SELL],
                rights, advance, sale_answer["candidate"], [sell_order])
    paid = step(sale["result"]["account"], sale_days, *sale_days[1:3], [SELL, PROBE], rights, advance)
    reserve_probe = synthetic_order(PROBE, 0, 1, 1000)
    _, probe_request = requests_for_step(sale["result"]["account"], sale_days, *sale_days[1:3], [SELL, PROBE],
                                         rights, submitted=[reserve_probe])
    refusal = advance(probe_request)
    require(refusal["status"] == "STOP" and refusal["issues"][0]["key"] == "orders/reserve_micro",
            "payment_day", "RESERVE_MUST_EXCLUDE_CLOSING_PAYMENT")
    wrong_payment = deepcopy(paid["advance_request"])
    wrong_payment["income"]["rights"] = deepcopy(wrong_payment["account"]["rights"])
    double_refusal = advance(wrong_payment)
    require(double_refusal["status"] == "STOP" and double_refusal["issues"][0]["key"] == "income.rights",
            "payment_day", "DOUBLE_COUNT_MUST_BE_REJECTED")

    wrong_grant = deepcopy(sale["advance_request"])
    wrong_grant["income"]["earned"] *= 2
    duplicate_grant = advance(wrong_grant)
    require(duplicate_grant["status"] == "STOP" and duplicate_grant["issues"][0]["key"].startswith("income.earned/"),
            "ex_date", "DUPLICATE_GRANT_MUST_BE_REJECTED")

    before = sale["result"]["account"]
    after = paid["result"]["account"]
    credit = paid["result"]["paid_micro"]
    reserve = reserve_probe[0]["limit_cents"] * (CENT + FEE_BP)
    require(before["nav_micro"] == after["nav_micro"] and credit == after["cash_micro"] - before["cash_micro"],
            "payment_day", "DIVIDEND_TRANSFER_CHANGED_NAV")
    buy_order = synthetic_order(CARRY, 3, 2, 200)
    buy = step(account_at(later_days[0], CARRY, 3, 20_000_000, 200), later_days, *later_days[:2], [CARRY],
               rights, advance, later_answer["candidate"], [buy_order])
    cutoff = step(buy["result"]["account"], later_days, later_days[0], later_days[-1], [CARRY], rights, advance)
    require(cutoff["result"]["paid_micro"] == 0 and cutoff["result"]["account"]["rights"] == buy["result"]["account"]["rights"],
            "year_end", "RIGHT_MUST_CARRY_PAST_YEAR_END")
    ledger = [ledger_row("SALE_ON_EX", sale), ledger_row("SALE_ON_EX", paid),
              ledger_row("BUY_ON_EX_YEAR_EDGE", buy), ledger_row("BUY_ON_EX_YEAR_EDGE", cutoff)]
    examples = dict(
        scope=SCOPE, proofs=[dict(request=sale_proof, response=sale_answer), dict(request=later_proof, response=later_answer)],
        sale_on_ex=dict(
            ex=sale, pay_close=paid, same_day_order_request=probe_request, same_day_order_refusal=refusal,
            cash_before_pay_session_micro=before["cash_micro"], cash_after_pay_close_micro=after["cash_micro"],
            required_reserve_micro=reserve, lawful_lots_before_pay=before["cash_micro"] // reserve,
            premature_lots_if_cash_released_at_open=(before["cash_micro"] + credit) // reserve,
            cash_overstatement_at_open_micro=credit, duplicate_claim_nav_micro=after["nav_micro"] + credit,
            duplicate_claim_nav_overstatement_micro=credit, duplicate_claim_refusal=double_refusal,
            duplicate_grant_refusal=duplicate_grant,
        ),
        buy_on_ex_year_edge=dict(
            ex=buy, cutoff=cutoff, full_horizon_model_payment="UNKNOWN", next_open="UNKNOWN",
            incorrect_right_from_end_shares_micro=5 * later_answer["amount_micro_per_historical_share"],
            end_shares_right_overstatement_micro=2 * later_answer["amount_micro_per_historical_share"],
        ),
    )
    return examples, ledger
