"""Проверка 36 пар A25 и три требуемых денежных свидетеля."""
from audit_a27 import NAME, RISKY, zero_issue
from inputs_a27 import MODELS, ZERO, csv_rows, money, need, unique, units


STAGE_FIELDS = {
    "nav_usd": "rebuilt_nav_usd", "stocks_usd": "rebuilt_equity_usd",
    "settled_usd": "rebuilt_settled_usd", "pending_sales_usd": "rebuilt_unsettled_usd",
    "rights_usd": "rebuilt_rights_usd", "risk_slack_usd": "stock_slack_usd",
    "name_slack_usd": "minimum_known_name_slack_usd",
}


def compare_fields(pairs):
    bad, gaps = [], []
    for label, seen, wanted in pairs:
        if seen is None:
            gaps.append(label)
        elif seen != wanted:
            bad.append(f"{label}:{seen}!={wanted}")
    state = "STOP" if bad else "UNKNOWN" if gaps else "exact"
    return state, "|".join((*bad, *gaps))


def check_references(raw, books_by_model, days, issues, evidence, executions, movements):
    frozen = unique(csv_rows(raw["a25_stages"]), lambda r: (r["model"], r["signal"], r["stage"]), "A25 стадии")
    close = unique(csv_rows(raw["close"]), lambda r: (r["model"], r["signal"]), "R18 контроль")
    positions = {}
    for line in csv_rows(raw["a25_issues"]):
        positions.setdefault((line["model"], line["signal"]), []).append(line)
    count = sum(map(len, positions.values()))
    need(len(positions) == len(close) == 36 and count == 666, "36 пакетов и 666 позиций A25")
    a25_moves = unique(
        csv_rows(raw["a25_cash"]), lambda r: (r["model"], r["effective_date"], r["security_id"],
                                             r["type"], r["original_date"]), "A25 денежные движения",
    )
    target_days = set(executions.values())
    rebuilt_moves = unique(
        (r for r in movements if r["date"] in target_days),
        lambda r: (r["model"], r["date"], r["security_id"], r["type"], r["origin"]),
        "Денежные движения на 36 Close",
    )
    rows = []
    for key, controls in close.items():
        model, signal = key
        execution = executions[signal]
        need(controls["execution"] == execution, "Дата отчета R18")
        checks = []
        for phase, date in (("start", signal), ("close", execution)):
            values = days[model, date]
            expected = frozen[(*key, phase)]
            for field, internal in STAGE_FIELDS.items():
                seen = values[internal]
                if (field == "name_slack_usd" and values["unknown_position_marks"]):
                    seen = None
                checks.append((f"{phase}.{field}", seen, money(expected[field])))
            reported_worst = values["worst_known_issue"] if not values["unknown_position_marks"] else None
            checks.append((f"{phase}.worst_issue", reported_worst, expected["worst_issue"]))
            checks.append((f"{phase}.ok", None if values["either_status"] == "UNKNOWN"
                           else int(values["either_status"] == "OK"), int(controls[f"{phase}_ok"])))
        archive_start = books_by_model[model].signals[signal]["positions"]
        checked_start = evidence[model][signal]
        checks.append(("archived_signal_units", None if checked_start.unknown_positions else checked_start.holdings,
                       {sid: units(qty) for sid, qty in archive_start.items() if units(qty)}))
        expected_ids = set()
        for item in positions[key]:
            sid = item["security_id"]
            need(sid not in expected_ids, "Повтор позиции A25")
            expected_ids.add(sid)
            for phase, date, qty_field in (
                ("start", signal, "held_at_signal"), ("close", execution, "verified_close_units"),
            ):
                nav = days[model, date]["archive_nav_usd"]
                p = issues[model, date].get(sid) or zero_issue(model, date, sid, nav)
                checks.extend((
                    (f"{sid}/{phase}/units", p["quantity"], money(item[qty_field])),
                    (f"{sid}/{phase}/value", p["equity_usd"], money(item[f"{phase}_equity_usd"])),
                    (f"{sid}/{phase}/slack", p["name_slack_usd"], money(item[f"{phase}_10pct_slack_usd"])),
                ))
                if p["quantity"]:
                    field = "signal_mark_usd" if phase == "start" else "close_mark_usd"
                    checks.append((f"{sid}/{phase}/mark", p["mark_usd"], money(item[field])))
        for date in (signal, execution):
            snap = evidence[model][date]
            unexpected = (set(snap.holdings) | snap.unknown_positions) - expected_ids
            checks.extend((f"{date}/{sid}/extra_position", 1, 0) for sid in sorted(unexpected))
        expected_events = {k for k in a25_moves if k[:2] == (model, execution)}
        computed_events = {k for k in rebuilt_moves if k[:2] == (model, execution)}
        checks.append(("dated_cash_event_keys", sorted(computed_events), sorted(expected_events)))
        for k in sorted(expected_events & computed_events):
            left, right = rebuilt_moves[k], a25_moves[k]
            checks.append((f"{k}/amount", left["amount_usd"], money(right["amount_usd"])))
            checks.append((f"{k}/date", left["scheduled_date"], right["payable_or_release"]))
        status, reasons = compare_fields(checks)
        rows.append({"book": model, "signal": signal, "execution": execution, "positions_a25": len(positions[key]),
                     "field_checks": len(checks), "status": status, "reasons": reasons})
    return rows, frozen, positions


def witnesses(raw, days, issues, evidence, frozen, positions, accounts_moves):
    decomposition = unique(csv_rows(raw["a25_components"]), lambda r: (r["model"], r["signal"]), "A25 мост")
    dg = "CUSIP.256677105"
    cag = "CUSIP.205887102"
    out = []
    focus = [("DG", m, "2019-12-31", "2020-01-02", dg) for m in MODELS]
    focus.append(("H_80pct", "H", "2020-10-30", "2020-11-02", ""))
    focus.extend(("CAG", m, "2020-07-31", "2020-08-03", cag) for m in MODELS)
    for label, book, signal, day, sid in focus:
        saved = frozen[book, signal, "trade_price_fee"]
        old_nav, next_nav = money(saved["nav_usd"]), days[book, day]["rebuilt_nav_usd"]
        old_equity, next_equity = money(saved["stocks_usd"]), days[book, day]["rebuilt_equity_usd"]
        claims = [r for r in accounts_moves if (r["model"], r["date"], r["security_id"], r["type"])
                  == (book, day, sid, "dividend_entitlement")]
        event = claims[0] if claims else {}
        new_claim = days[book, day]["new_claim_usd"]
        if new_claim is not None:
            need(new_claim == money(decomposition[book, signal]["new_claim_usd"]), "Права приоритетного пакета")
        if sid:
            item = next((r for r in positions[book, signal] if r["security_id"] == sid), None)
            today = issues[book, day].get(sid) or zero_issue(book, day, sid, days[book, day]["archive_nav_usd"])
            value, quantity = today["equity_usd"], today["quantity"]
            final_mark = today["mark_usd"]
            factor = NAME
            if item is None:
                # Для B/CAG в A25 нет применимой строки: подтверждаем отсутствие позиции и движения
                account = evidence[book]
                need(label == "CAG" and book == "B" and not event
                     and all(sid not in account[d].holdings and sid not in account[d].unknown_positions
                             for d in (signal, day))
                     and sid not in issues[book, day], "Нет ожидаемой строки выпуска A25")
                ref = before_units = executed = ZERO
                prior_mark = None
            else:
                ref = money(item["trade_price_fee_equity_usd"])
                prior_mark = money(item["signal_mark_usd"]) if item["signal_mark_usd"] else None
                before_units = money(item["held_at_signal"])
                executed = money(item["archived_fill"])
        else:
            ref, value, factor = old_equity, next_equity, RISKY
            quantity = final_mark = prior_mark = before_units = executed = None
        known = None not in (next_nav, next_equity, value, new_claim)
        before_slack = factor * old_nav - ref
        row = {
            "witness": label, "book": book, "signal": signal, "date": day, "security_id": sid,
            "status": "exact" if known else "UNKNOWN", "units_before_trade": before_units, "signed_fill": executed,
            "close_units": quantity, "signal_mark_usd": prior_mark, "close_mark_usd": final_mark,
            "nav_after_trade_fixed_marks_usd": old_nav, "close_nav_usd": next_nav,
            "own_equity_change_usd": value - ref if known else None,
            "other_equity_change_usd": next_equity - old_equity - (value - ref) if known else None,
            "new_rights_usd": new_claim, "specific_entitlement_usd": event.get("amount_usd", ZERO),
            "units_before_ex": event.get("units_before_ex"), "scheduled_payable": event.get("scheduled_date", ""),
            "slack_after_trade_fixed_marks_usd": before_slack,
            "slack_change_own_price_usd": (factor - 1) * (value - ref) if known else None,
            "slack_change_other_prices_usd": factor * (next_equity - old_equity - (value - ref)) if known else None,
            "slack_change_new_right_usd": factor * new_claim if known else None,
            "close_slack_usd": factor * next_nav - value if known else None,
            "worst_issue_after_trade": saved["worst_issue"], "worst_issue_close": days[book, day]["worst_known_issue"],
        }
        if known:
            need(next_nav - old_nav == next_equity - old_equity + new_claim, "Приоритетный мост NAV A25")
            need(row["close_slack_usd"] == before_slack + row["slack_change_own_price_usd"]
                 + row["slack_change_other_prices_usd"] + row["slack_change_new_right_usd"],
                 "Приоритетный мост запаса")
        out.append(row)
    return out
