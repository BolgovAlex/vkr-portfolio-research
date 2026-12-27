"""Искусственные проверки от возникновения права до закрытия выплаты"""

STARTING = 100_000_000_000
MICRO = 1_000_000
CENT = 10_000


def book(model, date, stock, marks, claims, cash):
    return dict(model=model, date=date, stock=stock.copy(), marks_cents=marks, rights=claims, unsettled=[],
                cash_micro=cash, nav_micro=cash + sum(stock[sid] * marks[sid] * CENT for sid in stock)
                + sum(row["amount_micro"] for row in claims))


def request(example, model, date, signal, actions, stock, claims, model_cash):
    i = example.days.index(date)
    prior = example.days[i-1] if i else signal
    marks = {sid: example.price(sid, prior) for sid in stock}
    return dict(op="rights", model=model, signal=signal, date=date, days=example.days,
                account=book(model, prior, stock, marks, claims, model_cash), **actions)


def amount(queue, sid, origin):
    return sum(row["amount_micro"] for row in queue if (row["security_id"], row["origin"]) == (sid, origin))


def checked(response, rules, key):
    if response["status"] != "OK":
        issue = response["issues"][0]
        raise rules.ContractError(response["status"], f"{key}/{issue['key']}", issue["reason"])
    return response


def verify_fixtures(example, adapter):
    trusted = {(pair["signal"], day, pair["security_id"]) for day, pair in example.cases.items()}
    adapter.need(trusted == adapter.FIXTURES.keys(), "fixture", "SYNTHETIC_KEYS_MISMATCH")
    rows = []
    for signal, day, sid in sorted(trusted):
        actions, prices, pair = example.inputs(signal, day)
        target = next(row for row in prices["closes"] if row["security_id"] == sid)
        adapter.need(target == pair["original"]["close"] and not prices["execution"] and not prices["settlement"],
                     f"{signal}/{day}/{sid}", "SYNTHETIC_PRICE_OR_EXECUTION_CONFLICT")
        sig_pair, sig_actions = adapter.digest(pair), adapter.actions_digest(actions)
        adapter.need((sig_pair, sig_actions) == adapter.FIXTURES[signal, day, sid], f"{signal}/{day}/{sid}",
                     "PINNED_EXAMPLE_SIGNATURES_CONFLICT")
        rows.append(dict(signal=signal, date=day, security_id=sid, pair_sha256=sig_pair, actions_sha256=sig_actions,
                         checksum_match=True))
    return rows


def exercise(example, adapter):
    rules = adapter.rules
    hashed = verify_fixtures(example, adapter)
    signals = {day: w["signal"] for w in example.windows for day in w["days"]}
    trace, results, issue_stream = [], [], []
    for case in hashed:
        signal, origin, sid = (case[k] for k in ("signal", "date", "security_id"))
        actions, _, pair = example.inputs(signal, origin)
        key = f"{origin}/{sid}"
        tentative = pair["changes"]["event"]["scheduled_date"]
        planned_close = rules.plan_close(example.days, tentative)
        trigger_index = example.days.index(origin)
        final_index = len(example.days) - 1 if planned_close is None else min(example.days.index(planned_close) + 1,
                                                                                len(example.days) - 1)
        for model, quantity in (("E", 1), ("C", 0)):
            stock = {sid: quantity} if quantity else {}
            initial = request(example, model, origin, signal, actions, stock, [], STARTING)
            raw = adapter.process(initial)
            adapter.need(raw["status"] == ("STOP" if quantity else "OK"), key, "UNEXPECTED_UNPREPARED_RESULT")
            if quantity:
                raw_issue = raw["issues"][0]
            else:
                raw_issue = next(row for row in raw["diagnostics"] if row["key"] == f"{origin}/{sid}")
            prepared = checked(adapter.prepare(actions, pair, quantity), rules, key)
            adapter.need((prepared["quantity"], prepared["date"], prepared["security_id"], prepared["applied"])
                         == (quantity, origin, sid, bool(quantity)), key, "PREPARE_ACK_MISMATCH")
            rate = rules.event_terms(next(row for row in prepared["data"]["events"] if row["security_id"] == sid))
            claims, model_cash = [], STARTING
            focal_credit = initial_amount = 0
            proved_paid = "OUTSIDE_CALENDAR"
            for day in example.days[trigger_index:final_index + 1]:
                current = signals[day]
                phase_actions = prepared["data"] if day == origin else example.inputs(current, day)[0]
                before = request(example, model, day, current, phase_actions, stock, claims, model_cash)
                response = checked(adapter.process(before), rules, f"{model}/{day}")
                focal_before = amount(claims, sid, origin)
                focal_earned = amount(response["earned"], sid, origin)
                focal_paid = amount(response["paid"], sid, origin)
                focal_after = amount(response["rights"], sid, origin)
                adapter.need(focal_before + focal_earned == focal_paid + focal_after, f"{model}/{day}/{sid}",
                             "RIGHT_AMOUNT_NOT_CONSERVED")
                if day == origin:
                    initial_amount = focal_earned
                    adapter.need(initial_amount == (rate.per_share_micro * quantity if quantity else 0), key,
                                 "ACCRUAL_NOT_AT_PRETRADE_QUANTITY")
                if focal_paid:
                    adapter.need(day == planned_close and focal_credit == 0, f"{model}/{day}/{sid}", "WRONG_OR_DUPLICATED_PAYMENT")
                    proved_paid = day
                focal_credit += focal_paid
                for kind in ("earned", "paid"):
                    issue_stream.extend(dict(case=origin, model=model, date=day, action=kind.upper(), **row)
                                        for row in response[kind] if row["security_id"] == sid)
                traded_out = origin == "2020-06-05" and day == "2020-07-01" and quantity > 0
                end_shares = {} if traded_out else stock
                trace.append(dict(case=origin, model=model, signal=current, date=day, security_id=sid,
                                  shares_before=stock.get(sid, 0), shares_after=end_shares.get(sid, 0), assumed_sale=traded_out,
                                  focal_right_before_micro=focal_before, focal_earned_micro=focal_earned,
                                  focal_paid_after_trade_micro=focal_paid, focal_right_close_micro=focal_after,
                                  focal_paid_total_micro=focal_credit, actual_spendability="UNKNOWN"))
                stock = end_shares
                claims = response["rights"]
                model_cash += response["paid_micro"]
            focal_retained = amount(claims, sid, origin)
            adapter.need(focal_credit + focal_retained == initial_amount, f"{model}/{key}", "FOCAL_LIFETIME_MISMATCH")
            if quantity == 0:
                proved_paid = "NO_ENTITLEMENT"
            paid_index = example.days.index(proved_paid) if focal_credit else None
            spend_open = ("NO_ENTITLEMENT" if not quantity else "OUTSIDE_CALENDAR"
                          if paid_index is None or paid_index + 1 == len(example.days) else example.days[paid_index + 1])
            results.append(dict(signal=signal, origin=origin, security_id=sid, model=model, pretrade_quantity=quantity,
                                unprepared_status=raw["status"], unsupported_evidence=raw_issue["reason"],
                                prepared_status=prepared["status"], applied=prepared["applied"],
                                rate_micro=rate.per_share_micro if quantity else "UNKNOWN",
                                plan=tentative if quantity else "UNKNOWN", model_pay_close=proved_paid,
                                model_first_spend_open=spend_open,
                                model_wait_sessions=paid_index - trigger_index if paid_index is not None else "UNKNOWN",
                                new_right_micro=initial_amount, paid_after_trade_micro=focal_credit,
                                focal_right_at_last_day_micro=focal_retained, last_checked=example.days[final_index],
                                actual_payment="UNKNOWN", actual_spendability="UNKNOWN"))
    return hashed, results, trace, issue_stream


def payment_errors(trace, rules):
    due = next(row for row in trace if row["case"] == "2020-06-05" and row["model"] == "E"
               and row["focal_paid_after_trade_micro"] > 0)
    opening, paid = due["focal_right_before_micro"], due["focal_paid_after_trade_micro"]
    rules.require(opening == paid and due["focal_right_close_micro"] == 0 and due["shares_before"] == 0,
                  due["date"], "SALE_RETAINED_RIGHT_NOT_PROVED")
    examples = (("MODEL", paid, 0), ("SKIPPED_CREDIT_RIGHT_KEPT", 0, opening),
                ("SKIPPED_CREDIT_RIGHT_REMOVED", 0, 0), ("DOUBLE_CREDIT", 2 * paid, 0))
    return [dict(case=name, date=due["date"], security_id=due["security_id"], shares_before=0, right_open_micro=opening,
                 new_right_micro=0, credit_micro=cash, right_close_micro=outstanding, cash_deviation_micro=cash-paid,
                 focal_nav_deviation_micro=cash+outstanding-opening,
                 agrees_with_expected_queue=cash == paid and outstanding == 0)
            for name, cash, outstanding in examples]
