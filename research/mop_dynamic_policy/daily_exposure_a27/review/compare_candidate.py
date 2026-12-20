"""Сопоставление рационального повтора и опубликованных таблиц A27 по ключам."""
import csv
from fractions import Fraction as F
import hashlib
import json
from pathlib import Path
import sys

MODELS = ("H", "B", "M")
ORIGIN = "2019-12-31"
END = "2020-12-31"
STOCKS, NAME = F(4, 5), F(1, 10)
KINDS = {"stocks_80pct": "80", "any_issue_10pct": "10", "either": "either"}
DAY_FIELD = {"stocks_80pct": "stock_slack", "any_issue_10pct": "issue_slack"}


def need(ok, *detail):
    if not ok:
        raise AssertionError(detail)


def truth(value):
    need(value in ("true", "false", "True", "False", "1", "0"), "boolean", value)
    return value in ("true", "True", "1")


def fraction(value):
    return F(value) if value != "" and value is not None else None


def status(value):
    return "UNKNOWN" if value is None else "EXCESS" if value < 0 else "OK"


def eq(actual, expected, *context):
    need(actual == expected, *context, actual, expected)


def numeric(row, expected, key):
    for field, value in expected.items():
        eq(fraction(row[field]), fraction(value), key, field)


def table(directory, name):
    with (directory / (name + ".csv")).open(newline="") as p:
        return list(csv.DictReader(p))


def lookup(sequence, key):
    all_rows = {}
    for row in sequence:
        k = key(row)
        need(k not in all_rows, "duplicate", k)
        all_rows[k] = row
    return all_rows


def main(independent_json, directory):
    reference = json.loads(independent_json.read_bytes())
    dates = sorted(reference["days"]["H"])
    nd = len(dates) - 1
    keys = [(book, d) for book in MODELS for d in dates]

    def day(book, d):
        return reference["days"][book][d]

    def position(book, d, sid):
        if sid in reference["issues"][book][d]:
            return tuple(map(fraction, reference["issues"][book][d][sid]))
        return F(), None, NAME * F(day(book, d)["nav"])

    def daily_margin(book, d, constraint, sid=""):
        if constraint in DAY_FIELD:
            return F(day(book, d)[DAY_FIELD[constraint]])
        if constraint == "one_issue_10pct":
            return position(book, d, sid)[2]
        if constraint == "either":
            return min(F(day(book, d)[name]) for name in DAY_FIELD.values())
        raise AssertionError(constraint)

    daily = lookup(table(directory, "daily") + table(directory, "initial"),
                   lambda r: (r["book"], r["date"]))
    eq(set(daily), set(keys), "762 daily keys")
    aliases = {"nav_usd": "nav", "equity_usd": "stocks", "settled_usd": "settled",
               "unsettled_usd": "pending", "rights_usd": "rights"}
    for (book, d), row in daily.items():
        exp = day(book, d)
        qualified = {prefix + "_" + a: exp[b] for a, b in aliases.items() for prefix in ("archive", "rebuilt")}
        numeric(row, {**qualified, "stock_slack_usd": exp["stock_slack"],
                      "minimum_known_name_slack_usd": exp["issue_slack"], "new_claim_usd": exp["accrued"],
                      "paid_claim_usd": exp["paid"], "sale_settlement_usd": exp["released"],
                      "commission_usd": exp["fee"], "actual_fill_rows": exp["fills"],
                      "archive_right_count": exp["claim_count"], "reconstructed_right_count": exp["claim_count"]}, (book, d))
        eq(row["proof"], "exact", book, d, "proof")
        eq(row["worst_known_issue"], exp["worst"], book, d, "worst")
        for field in ("signal", "execution_session"):
            eq(truth(row[field]), exp[field], book, d, field)
        eq(truth(row["initial"]), d == ORIGIN, book, d)
        for k, s in (("stocks_80pct", "stock_status"), ("any_issue_10pct", "name_status"), ("either", "either_status")):
            eq(row[s], status(daily_margin(book, d, k)), book, d, k)
    print("PASS 759 Close, 3 начала, дневные оценки и статусы")

    issues = lookup(table(directory, "positions"),
                    lambda r: (r["book"], r["date"], r["security_id"]))
    mandatory = {(book, d, sid) for book, d in keys for sid, v in reference["issues"][book][d].items() if F(v[0])}
    eq(len(mandatory), 7767, "positive reconstructed positions")
    need(mandatory <= issues.keys(), "missing positive holdings", mandatory - issues.keys())
    for (book, d, sid), row in issues.items():
        q, price, gap = position(book, d, sid)
        numeric(row, {"quantity": q, "mark_usd": price, "equity_usd": q * price if q else F(),
                      "archive_nav_usd": day(book, d)["nav"], "name_slack_usd": gap}, (book, d, sid))
        eq(row["status"], status(gap), book, d, sid)
        eq(row["mark_gap"], "", book, d, sid)
    print(f"PASS 7767 положительных позиций и {len(issues) - len(mandatory)} нулевых строк около границ и заявок")

    moves = lookup(table(directory, "daily_flow"),
                   lambda r: (r["book"], r["date"]))
    eq(set(moves), {x for x in keys if x[1] > ORIGIN}, "759 change keys")
    for (book, d), row in moves.items():
        a = day(book, d)
        numeric(row, {"new_claims_usd": a["accrued"], "archive_nav_change_usd": a["nav_change"],
                      "decomposed_nav_change_usd": a["nav_change"], "commission_usd": a["fee"],
                      "retained_price_effect_usd": a["retained_mark"], "realized_sale_effect_usd": a["sale_price"],
                      "new_purchase_mark_effect_usd": a["buy_mark"], "equity_quantity_effect_usd": a["quantity_value"],
                      "nav_change_diff_usd": 0, "stock_change_diff_usd": 0}, (book, d))
        eq(row["status"], "exact", book, d)
    print("PASS 759 независимых денежных мостов Close → Close")

    intervals = lookup(table(directory, "episodes"),
                       lambda r: (r["book"], r["security_id"] or KINDS[r["constraint"]], r["start"]))
    expected = lookup(reference["episodes"], lambda r: (r["model"], r["limit"], r["start"]))
    eq(set(intervals), {k for k in expected if k[1] not in {"10", "either"}}, "actual 80% and per-issue episode keys")
    for key, row in intervals.items():
        e = expected[key]
        numeric(row, {"lower_sessions": e["sessions"], "upper_sessions_within_window": e["duration_upper"],
                      "fraction_sessions": e["sessions"], "min_slack_usd": e["minimum_usd"],
                      "min_slack_fraction": e["minimum_ratio"]}, key)
        for r, k in {"last_excess": "last_excess", "preceding_date": "previous", "min_slack_usd_date": "minimum_usd_date",
                     "min_slack_fraction_date": "minimum_ratio_date", "recovery_exact": "recovery",
                     "first_observed_ok": "recovery"}.items():
            eq(row[r] or None, e[k], key, r)
        eq(truth(row["right_censored"]), e["right_censored"], key)
        need(truth(row["start_exact"]) and not truth(row["left_censored"]), key, "known start")
    print(f"PASS {len(intervals)} наблюдаемых эпизодов, обе даты минимумов и цензура")

    growth = lookup(table(directory, "new_excess"),
                    lambda r: (r["book"], r["security_id"] or KINDS[r["constraint"]], r["date"]))
    eq(set(growth), set(expected), "every observed OK → EXCESS transition")
    for key, row in growth.items():
        e = expected[key]
        reference_status = "" if e["previous_close_ok"] is None else "OK" if e["previous_close_ok"] else "EXCESS"
        between = not e["signal"] and not e["execution_session"]
        eq(row["prior_date"], e["previous"], key)
        eq(row["previous_first_close"] or None, e["previous_close"], key)
        eq(row["previous_first_close_status"], reference_status, key)
        eq(truth(row["between_after_ok_package"]), between and reference_status == "OK", key)
        for r, k in (("signal_date", "signal"), ("execution_session", "execution_session")):
            eq(truth(row[r]), e[k], key, r)
        eq(int(row["book_fill_rows"]) > 0, e["with_fills"], key)
    print(f"PASS {len(growth)} переходов после OK с фильтром предыдущего пакета и реального исполнения")

    totals = lookup(table(directory, "issue_days"),
                    lambda r: (r["book"], r["security_id"]))
    for book, sid in totals:
        v = [position(book, d, sid) for d in dates[1:]]
        numeric(totals[book, sid], {"sessions": nd, "held_sessions": sum(q > 0 for q, _, _ in v),
                                   "excess_days": sum(s < 0 for _, _, s in v), "ok_days": sum(s >= 0 for _, _, s in v),
                                   "unknown_days": 0}, (book, sid))
    eq({(m, s) for m, _, s in mandatory}, set(totals), "included securities")
    aggregate = lookup(table(directory, "summary"),
                       lambda r: (r["book"], r["constraint"]))
    for (book, kind), row in aggregate.items():
        if book == "union_of_dates":
            signs = [min(daily_margin(m, d, kind) for m in MODELS) for d in dates[1:]]
        else:
            models = MODELS if book == "all_book_sessions" else (book,)
            signs = [daily_margin(m, d, kind) for m in models for d in dates[1:]]
            actual_events = [e for (m, k, _), e in growth.items() if m in models and k == KINDS[kind]]
            numeric(row, {"new_after_ok_days": len(actual_events),
                          "new_between_packages_after_ok_close": sum(truth(e["between_after_ok_package"]) for e in actual_events)},
                    (book, kind))
        numeric(row, {"sessions": len(signs), "excess_days": sum(q < 0 for q in signs),
                      "ok_days": sum(q >= 0 for q in signs), "unknown_days": 0}, (book, kind))
    eq(len(aggregate), 15, "three constraints times three books and two unions")
    unions = lookup(table(directory, "union_days"), lambda r: r["date"])
    eq(set(unions), set(dates[1:]), "union key boundary")
    for d, row in unions.items():
        for k, s in (("stocks_80pct", "stock_status"), ("any_issue_10pct", "name_status"), ("either", "either_status")):
            eq(row[s], status(min(daily_margin(m, d, k) for m in MODELS)), d, s)
    print(f"PASS {len(totals)} выпусков по книгам, 15 итогов, 253 объединенные даты и знаменатели 253/759/253")

    boundaries = lookup(table(directory, "episode_boundaries"),
                        lambda r: (r["book"], r["security_id"] or KINDS[r["constraint"]], r["episode_start"], r["boundary"]))
    desired = {}
    for key in intervals:
        e = expected[key]
        desired[(*key, "start")] = e["start"]
        if e["recovery"]:
            desired[(*key, "recovery")] = e["recovery"]
        else:
            desired[(*key, "last_confirmed_excess")] = END
    eq(set(boundaries), set(desired), "all episode edges")
    for key, row in boundaries.items():
        book, limit, _, _ = key
        d = desired[key]
        eq(row["date"], d, key)
        prior = dates[dates.index(d) - 1]
        eq(row["previous_date"], prior, key)
        a = day(book, d)
        sid = row["security_id"]
        factor = NAME if sid else STOCKS
        if sid:
            q0, p0, _ = position(book, prior, sid)
            q1, p1, _ = position(book, d, sid)
            files = [x for x in reference["fills"][book].get(d, []) if x[0] == sid]
            dq = F(files[0][1]) if files else F()
            sold, bought = max(-dq, F()), max(dq, F())
            own_qty = bought * (p1 or F()) - sold * (p0 or F())
            own_mark = (q0 - sold) * ((p1 or F()) - (p0 or F()))
            numeric(row, {"prior_units": q0, "current_units": q1, "own_buy_units": bought, "own_sale_units": sold,
                          "own_commission_usd": F(files[0][3]) if files else F(), "prior_close_mark_usd": p0,
                          "close_mark_usd": p1, "prior_equity_usd": q0 * (p0 or F()),
                          "equity_usd": q1 * (p1 or F()), "own_split_ratio": 1}, key)
        else:
            own_qty = F(a["quantity_value"])
            own_mark = F(a["retained_mark"])
            numeric(row, {"prior_equity_usd": day(book, prior)["stocks"], "equity_usd": a["stocks"]}, key)
        previous_gap = daily_margin(book, prior, row["constraint"], sid)
        current_gap = daily_margin(book, d, row["constraint"], sid)
        numeric(row, {"prior_nav_usd": day(book, prior)["nav"], "nav_usd": a["nav"],
                      "prior_slack_usd": previous_gap, "slack_usd": current_gap,
                      "slack_change_usd": current_gap - previous_gap,
                      "retained_price_contribution_usd": factor * F(a["retained_mark"]) - own_mark,
                      "realized_sale_price_contribution_usd": factor * F(a["sale_price"]),
                      "bought_price_contribution_usd": factor * F(a["buy_mark"]), "quantity_contribution_usd": -own_qty,
                      "commission_contribution_usd": -factor * F(a["fee"]), "new_claim_contribution_usd": factor * F(a["accrued"]),
                      "unexplained_slack_change_usd": 0}, key)
        eq(row["proof"], "exact", key)
    print(f"PASS {len(boundaries)} границ с точным вкладом цены, количества, комиссии и прав")

    witnesses = lookup(table(directory, "witnesses"),
                       lambda r: r["witness"] + ":" + r["book"])
    eq(set(witnesses), set(reference["priority"]), "every DG, H and CAG witness")
    for key, row in witnesses.items():
        x = reference["priority"][key]
        fields = {"nav_after_trade_fixed_marks_usd": "prior_fixed_nav", "close_nav_usd": "close_nav",
                  "own_equity_change_usd": "own_price", "other_equity_change_usd": "other_price",
                  "new_rights_usd": "new_rights", "specific_entitlement_usd": "this_right",
                  "units_before_ex": "units_before_ex", "slack_after_trade_fixed_marks_usd": "slack_before",
                  "slack_change_own_price_usd": "slack_own_effect", "slack_change_other_prices_usd": "slack_other_effect",
                  "slack_change_new_right_usd": "slack_rights_effect", "close_slack_usd": "slack_close"}
        if row["security_id"]:
            fields.update(units_before_trade="quantity_before", signed_fill="quantity_fill", close_units="quantity_close")
        numeric(row, {k: x[v] for k, v in fields.items()}, key)
        eq(row["scheduled_payable"] or None, x["payable"], key)
        eq(row["status"], "exact", key)
    cash_rows = [r for r in table(directory, "cash_events")
                 if r["security_id"] == "CUSIP.205887102" and r["origin"] == "2020-08-03"]
    cash = lookup(cash_rows, lambda r: (r["model"], r["type"]))
    moves = ("dividend_entitlement", "dividend_payment", "sale_settlement")
    eq(set(cash), {(m, move) for m in ("H", "M") for move in moves}, "CAG claims and later settlement")
    for (m, move), r in cash.items():
        x = reference["priority"]["CAG:" + m]
        if move == "sale_settlement":
            fill, = (r for r in reference["fills"][m][x["date"]] if r[0] == "CUSIP.205887102")
            numeric(r, {"amount_usd": -F(fill[1]) * F(fill[2]) - F(fill[3])}, (m, move))
            clearing = reference["clearing"][x["date"]]
            eq((r["date"], r["scheduled_date"]), (clearing, clearing), m, move)
            continue
        numeric(r, {"amount_usd": x["this_right"], "units_before_ex": x["units_before_ex"],
                    "per_share_usd": x["specific_rate"]}, (m, move))
        eq(r["date"], x["date"] if move == "dividend_entitlement" else x["payable"], m, move)
        eq(r["scheduled_date"], x["payable"], m, move)
    print("PASS 7 именных мостов DG, H и CAG, включая начисление и выплату CAG")

    a25 = lookup(table(directory, "a25_checks"), lambda r: (r["book"], r["signal"]))
    eq(len(a25), 36, "A25 packages")
    eq(sum(int(r["positions_a25"]) for r in a25.values()), 666, "A25 positions")
    for (book, signal), r in a25.items():
        need(day(book, signal)["signal"] and day(book, r["execution"])["execution_session"] and
             dates[dates.index(signal) + 1] == r["execution"] and r["status"] == "exact" and not r["reasons"], r)
    eq(table(directory, "stops"), [], "no STOP/UNKNOWN in source calculation")
    receipt = json.loads((directory / "receipt.json").read_bytes())
    need(receipt["result"] == "PASS" and receipt["new_engine_or_optimizer_calls"] == 0, "candidate receipt")
    eq(set(p.stem for p in directory.glob("*.csv")), set(receipt["files"]), "complete CSV receipt")
    for name, metadata in receipt["files"].items():
        eq(hashlib.sha256((directory / (name + ".csv")).read_bytes()).hexdigest(), metadata["sha256"], name)
        eq(len(table(directory, name)), metadata["rows"], name)
    print("PASS 36 контрольных пакетов, 666 выпусков и хеши всех таблиц; STOP/UNKNOWN на исходных данных нет")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
