"""Какие различия календаря и исходных статусов требуют решения перед годовым опытом"""
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from handoff import ROOT, R, A, B, C, S, SID, check, rows, index, pins, emit
from month_ledger import text as money_text
from research.hq_reviews.r26.results.terra_b import run as rights

Z = R.parent / "r26/inputs"
SOURCE = R / "results/terra_b/final"
KEY = ("signal", "date", SID)
PFE = "CUSIP.717081103"


def timing():
    sessions = rows(R / "inputs/sessions.csv")
    dates = [r["date"] for r in sessions]
    settlements = index(rows(SOURCE / "settlements.csv"), ("sale_date",))
    windows = rows(R / "inputs/windows.csv")
    forecasts = index(rows(C / "intake.csv"), ("signal", "model"))
    matrices = index(rows(C / "matrices.csv"), ("signal", "model", "interp"))
    check(len(settlements) == len(dates) == len(set(dates)) == 252 and dates == sorted(dates)
          and set(settlements) == {(d,) for d in dates}, "sessions")
    check(len(index(windows, ("signal",))) == 12 and len(forecasts) == 36 and len(matrices) == 72, "grid")
    summary = []
    for i, win in enumerate(windows):
        t, execution, end = (win[k] for k in ("signal", "execution", "end"))
        days = [r["date"] for r in sessions if r["signal"] == t]
        check(t < days[0] == execution and end == days[-1], "execution", t)
        check((i == 0 and t == "2019-12-31") or (i > 0 and t == windows[i-1]["end"]), t)
        settle = settlements[execution,]
        day, on, after = (settle[k] for k in ("settlement_t_plus_2",
                                            "first_open_on_or_after", "first_open_strictly_after"))
        check(execution < day and on == next(d for d in dates if d >= day)
              and after == next(d for d in dates if d > day), "T+2", execution)
        for book in "HBM":
            f = forecasts[t, book]
            check(f["execution"] == execution and f["forecast_status"] == "PASS", t, book)
            for mode in ("separate", "once"):
                m = matrices[t, book, mode]
                check(m["status"] == "PASS" and
                      m["consumer_sha256"] == m["expected_sha256"] == f[mode + "_sha256"], t, book, mode)
                if book == "M":
                    check(f[mode + "_sha256"] == forecasts[t, "H"][mode + "_sha256"], t, mode)
        summary.append(dict(signal=t, execution=execution, t_plus_2=day, first_on_or_after=on,
                            strictly_after=after, boundary=end, boundary_type="SIGNAL" if i < 11 else "END",
                            sessions_available_earlier=dates.index(after)-dates.index(on),
                            both_by_boundary=int(after <= end), account_cash="UNKNOWN"))
    return summary


def gaps():
    grid = index(rows(Z / "gaps.csv"), KEY)
    prices = index(rows(A / "price_gate.csv"), KEY)
    daily = index([r for r in rows(S / "issues.csv") if r["source"] == "inputs/gaps.csv"], KEY)
    stop = index([r for r in rows(B / "issues.csv") if r["status"] == "STOP"], KEY)
    proposals = index(rows(Z / "candidates.csv"), KEY)
    terms = index(rows(B / "terms.csv"), KEY)
    check(grid.keys() == prices.keys() == daily.keys() and len(grid) == 43, "gap keys")
    check(len(stop) == 14 and set(stop) == {k for k, g in grid.items() if g["event_status"] == "STOP"},
          "event keys")
    check(proposals.keys() == terms.keys() and len(terms) == 13 and terms.keys() < stop.keys(), "terms")
    result = []
    for key, g in grid.items():
        p = prices[key]
        check(p["original_admissible"] == p["positive_no_order_valuation"] == "UNKNOWN" and
              p["zero_no_order_valuation"] == "NOT_REQUIRED" and
              p["zero_no_order_old_rights"] == "SEPARATE_RIGHTS_CHECK", key)
        check(daily[key]["status"] == ("STOP" if key in stop else "UNKNOWN"), key)
        term = terms.get(key, {})
        if term:
            src = proposals[key]
            check(term["book_admission"] == "STOP_PENDING_ADMISSION" and
                  term["cash_available"] == "UNKNOWN" and term["unit"] == "USD_PER_SHARE_AT_EX"
                  and Fraction(src["amount_usd"]) == Fraction(term["amount_usd"])
                  and term["scheduled_date"] == src["scheduled_date"], key)
        result.append(dict(signal=g["signal"], date=g["date"], security_id=g[SID], symbol=g["symbol"],
                           price=p["original_admissible"], event=g["event_status"],
                           possible_stock=g["position_at_close_possible"], cause=g["reason"],
                           date_status=term.get("date_status", ""), candidate_usd=term.get("amount_usd", ""),
                           planned=term.get("scheduled_date", ""), alternative=term.get("alternative_date", ""),
                           source_action=daily[key]["status"]))
    check([(r["date"],r["symbol"]) for r in result if r["possible_stock"] == "1"] ==
          [("2020-06-12","MRK"),("2020-10-08","T"),("2020-12-14","MRK")], "possible stock")
    return result


def cash_checks():
    """Проверка каждой денежной остановки отдельно, без переноса одной книги"""
    source = index([r for r in rows(SOURCE / "events.csv") if r["cash_failure"] == "True"], KEY)
    proposals = index(rows(Z / "candidates.csv"), KEY)
    check(source.keys() == proposals.keys() and len(source) == 13, "cash keys")
    windows = index(rows(R / "inputs/windows.csv"), ("signal",))
    mod = rights.ledger
    calendar = mod.TradingCalendar(ROOT / "research/s04_next/daily_calendar.csv")
    result = []
    for key in sorted(source):
        row = source[key]
        signal, day, sid = key
        window = windows[signal,]
        check(window["execution"] < day <= window["end"], key, "event timing")
        event = rights.source_event(row, window["end"])
        for qty in (0, 1):
            state = mod.new_state(True, "ISOLATED_EMPTY", calendar)
            pos = {("H", sid): rights.position(qty)}
            try:
                mod.accrue_before_trades(state, day, ["H"], pos, [event], calendar)
            except mod.Stop as exc:
                check("исходный флаг базы или денег не снят" in str(exc), key, exc)
            else:
                raise ValueError(("cash flag ignored", key, qty))
            result.append(dict(signal=signal, date=day, security_id=sid, symbol=row["source_symbol"],
                               possible_stock=proposals[key]["possible"], isolated_quantity=qty,
                               prior_rights=0, gate="STOP", reason="CASH_FAILURE_BEFORE_QUANTITY"))
    return result


def pfe():
    # Изолированная проверка текущего правила Terra B на исходных датах с заданным нулем
    source = index([r for r in rows(SOURCE / "events.csv") if r[SID] == PFE], ("date",))
    origin, split = "2020-11-05", "2020-11-17"
    dividend = source[origin,]
    check(dividend["usability"] == "CONDITIONAL" and dividend["scheduled_date"] == "2020-12-01"
          and source[split,]["basis_failure"] == "True" and source[split,]["usability"] == "STOP", PFE)
    witness = index(rows(Z / "carry.csv"), ("signal", SID))
    point = witness[dividend["signal"], PFE]
    check(point["possible_before"] == point["possible_after"] == "0" and
          point["first_close_date"] < origin < split < dividend["scheduled_date"], point)
    mod = rights.ledger
    calendar = mod.TradingCalendar(ROOT / "research/s04_next/daily_calendar.csv")
    state = mod.new_state(True, "ISOLATED_EMPTY", calendar)
    pos = {("H", PFE): rights.position(0)}
    event = rights.source_event(dividend, "2020-11-30")
    state, _ = mod.accrue_before_trades(state, origin, ["H"], pos, [event], calendar)
    state, _ = mod.pay_after_trades(state, origin, True, calendar)
    for s in rows(R / "inputs/sessions.csv"):
        day = s["date"]
        if origin < day < split:
            state, _ = mod.accrue_before_trades(state, day, ["H"], {}, [], calendar)
            state, _ = mod.pay_after_trades(state, day, True, calendar)
    opened, = mod.open_rights(state, calendar)
    check(opened["origin"] == origin and Fraction(opened["amount_usd"]) == 0, "zero right")
    try:
        mod.gate_ambiguous_basis(state, "H", PFE, pos, [PFE], True, True, "ISOLATED_ONLY", calendar)
    except mod.Stop as exc:
        check("открытое право" in str(exc), exc)
    else:
        raise ValueError("open right ignored")
    return [dict(case="ISOLATED_ZERO", security_id=PFE, origin=origin, basis_event=split,
                 quantity=0, amount_usd=0, scheduled_date=opened["scheduled_date"],
                 open_records=1, gate="STOP", actual_position="UNKNOWN")]


def october(schedule):
    prev, alt = "2020-10-08", "2020-10-09"
    check(not any(prev <= r[k] <= alt for r in schedule for k in ("signal", "execution")), "T dates")
    conflict, = [r for r in rows(B / "terms.csv") if r["date_status"] == "UNKNOWN_CONFLICT"]
    check((conflict["symbol"], conflict["date"], conflict["alternative_date"]) == ("T", prev, alt)
          and conflict["scheduled_date"] == "2020-11-02", "ex")
    observations = index(rows(B / "t_sensitivity.csv"), ("scenario", "assumed_ex", "date"))
    result = []
    for scenario in ("ONE_HELD_BOTH", "ONE_SOLD_AFTER_08"):
        for date in (prev, alt, "2020-11-02"):
            first, second = (observations[scenario, day, date] for day in (prev, alt))
            def delta(field):
                return Fraction(first[field]) - Fraction(second[field])
            expected = Fraction(conflict["amount_usd"]) if date == prev or scenario == "ONE_SOLD_AFTER_08" else 0
            check(delta("conditional_nav_component") == expected ==
                  delta("outstanding_right") + delta("cumulative_conditional_payment"), scenario, date)
            result.append(dict(scenario=scenario, date=date, constant_quantity=int(scenario=="ONE_HELD_BOTH"),
                               delta_right_usd=money_text(delta("outstanding_right")),
                               delta_paid_usd=money_text(delta("cumulative_conditional_payment")),
                               delta_component_usd=money_text(delta("conditional_nav_component"))))
    return result


if __name__ == "__main__":
    pins()
    dest = Path(sys.argv[1])
    schedule = timing()
    outputs = {"settlement": schedule, "conditions": gaps(), "pfe": pfe(), "october": october(schedule)}
    outputs["cash_checks"] = cash_checks()
    for name, items in outputs.items():
        emit(dest / (name+".csv"), items)
        print(name, len(items))
