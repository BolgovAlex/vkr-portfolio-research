"""Independent R17 A25 replay of fixed archive lines, no trading calls."""
from collections import defaultdict, Counter
import csv
from datetime import datetime
from fractions import Fraction as F
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import pyarrow as pa
import pyarrow.parquet as pq

FROZEN = "e43813ad6a2fc708bb7d06c337bf9b90a2313653"
MODULE = "research/mop_dynamic_policy/observed_revaluation_a25"
BOOKS = dict(zip(("historical_standard", "boosted_standard", "markowitz_standard"), "HBM"))
FIRST, LAST = "2019-12-31", "2020-12-01"
CORE = (("H", "2020-02-28"), ("B", "2020-02-28"), ("M", "2020-02-28"), ("B", "2020-11-30"))
RATE = F(3, 10000)
CASH = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def rows(data):
    return list(csv.DictReader(io.StringIO(data.decode())))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sources(repo):
    raw = git(repo, "show", f"{FROZEN}:{MODULE}/inputs.json")
    require(sha(raw) == "1fd5a21637b8ba91d03139d092f052891d741a8ea2697430b6d63923c7f46cd2",
            "locked manifest bytes")
    pins, out = json.loads(raw), {}
    for group in pins.values():
        for label, item in group["files"].items():
            data = git(repo, "show", f"{group['rev']}:{item['path']}")
            require(sha(data) == item["sha256"], (label, "SHA"))
            framed = f"blob {len(data)}\0".encode() + data
            require(hashlib.sha1(framed).hexdigest() == item["git_blob"], (label, "blob"))
            out[label] = data
    require(len(out) == 30, "pin count")
    return out


def index(sequence, key):
    found = {}
    for record in sequence:
        k = key(record)
        require(k not in found, ("duplicate", k))
        found[k] = record
    return found


def day(value):
    return str(value)[:10]


def dt(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def arrow(data, cols, scope, field):
    grouped = defaultdict(set)
    for date, sid in scope:
        grouped[date].add(sid)
    filters = [[(field, "=", dt(date)), ("security_id", "in", list(sorted(names))), *(
        [("signal_date", "<", dt(date))] if field == "date" else [])]
        for date, names in sorted(grouped.items())]
    require(bool(filters), "empty extraction scope")
    return pq.read_table(pa.BufferReader(data), columns=cols, filters=filters, use_threads=False).to_pylist()


def prior_marks(data, scope, cols):
    packed = arrow(data["daily_marks"], cols, scope, "date")
    uns = index(packed, lambda x: (day(x["date"]), x["security_id"], day(x["signal_date"])))
    found = {}
    for (date, sid, _), row in sorted(uns.items()):
        found[date, sid] = row
    return found


def booked_quantity(history, sid, bound, include=False):
    return sum(int(x[2]) for x in history if x[1] == sid and (x[0] <= bound if include else x[0] < bound))


def collect(data):
    calendar = index([x for x in rows(data["sessions"]) if FIRST <= x["session_date"] <= LAST],
                     lambda x: x["session_date"])
    ordered = sorted(calendar)
    dates = {date: following for date, following in zip(ordered, ordered[1:]) if calendar[date]["monthly_signal_at_utc"]}
    require(len(dates) == 12, "12 signal sessions")
    orig = json.loads(data["book"], parse_float=str)["branches"]
    books = {model: orig[name] for name, model in BOOKS.items()}
    packet = defaultdict(dict)
    for row in rows(data["packets"]):
        if row["rule"] == "archive":
            k = row["model"], row["signal"]
            sid = row["security_id"]
            require(sid not in packet[k], ("repeat packet issue", k, sid))
            packet[k][sid] = row
    a22 = index((r for r in rows(data["a22_rows"]) if r["year"] == "2020" and
                 r["timing"] == "lag" and r["bp"] == "1" and r["book"] in BOOKS),
                lambda r: (BOOKS[r["book"]], r["signal"], r["security_id"]))
    check = index(rows(data["observed"]), lambda r: (r["model"], r["signal"]))
    counts, ties = Counter(), []
    used_q, used_a, used_f = set(), set(), set()
    for model, b in books.items():
        fills = index(b["fills"], lambda r: (r[0], r[1]))
        local = index(b["submitted"], lambda r: r[0])
        require(local.keys() == dates.keys() == b["signals"].keys(), (model, "signals"))
        for signal, session in dates.items():
            snap = b["signals"][signal]
            account = packet[model, signal]
            submitted = index(local[signal][2], lambda r: r[0])
            requested = {k for k, v in account.items() if int(v["sent"])}
            require(requested == submitted.keys(), (model, signal, "submission IDs"))
            prev = {k: int(v) for k, v in snap["positions"].items()}
            cum = defaultdict(int)
            for trade in b["fills"]:
                if trade[0] <= signal:
                    cum[trade[1]] += int(trade[2])
            require({k: q for k, q in cum.items() if q} == prev, (model, signal, "archived position prefix"))
            require({k: int(v["held"]) for k, v in account.items() if int(v["held"])} == prev,
                    (model, signal, "held universe"))
            for k, row in account.items():
                hold, order, mark = int(row["held"]), int(row["sent"]), F(row["mark"])
                x = fills.get((session, k))
                qty, price, fee = (int(x[2]), F(x[3]), F(x[4])) if x else (0, None, F(0))
                limit = F(row["limit"]) if order else None
                if order:
                    a = a22[model, signal, k]
                    require(int(a["archive_units_at_signal"]) == hold and a["execution"] == session and
                            int(a["signed_order"]) == order and int(a["archived_fill"]) == qty and
                            a["archive_fill_status"] == ("full" if x else "no_archived_fill"),
                            (model, signal, k, "A22"))
                    require(int(submitted[k][1]) == order and F(submitted[k][2]) == limit,
                            (model, signal, k, "submitted quantity/limit"))
                    used_a.add((model, signal, k))
                    counts["submitted"] += 1
                    counts["fill" if x else "refused"] += 1
                require(qty in (0, order) and hold + qty >= 0 and mark > 0, (model, signal, k, "lot"))
                if x:
                    require(fee == abs(qty) * price * RATE and ((qty > 0 and price <= limit) or
                            (qty < 0 and price >= limit)), (model, signal, k, "price/fee"))
                    used_f.add((model, session, k))
                used_q.add((model, signal, k))
                ties.append((model, signal, session, k, hold, order, qty, mark, limit, price, fee))
    require(len(packet) == 36 and packet.keys() == check.keys()
            and used_a == a22.keys() and len(used_f) == sum(map(lambda b: len(b["fills"]), books.values())),
            "order/packet support")
    require(counts == {"submitted": 465, "fill": 442, "refused": 23}, counts)
    return books, calendar, dates, packet, check, ties


def sources_marks(raw, lines):
    daily_scope, signal_scope = set(), set()
    for _, s, e, sid, held, _, qty, *_ in lines:
        (daily_scope if held else signal_scope).add((s, sid))
        if held + qty:
            daily_scope.add((e, sid))
    md = prior_marks(raw, daily_scope, ["date", "signal_date", "security_id", "nominal_close_candidate_usd",
                                        "basis_failure", "cash_failure", "share_factor_from_anchor", "quote_status"])
    sg = index(arrow(raw["signal_marks"], ["signal_date", "security_id", "close_nominal_candidate_usd",
                                         "nominal_mark_admitted", "signal_at_utc", "next_scheduled_session"],
                     signal_scope, "signal_date"), lambda x: (day(x["signal_date"]), x["security_id"]))
    for label in ("continuation_marks", "gaps", "xel_marks"):
        for x in rows(raw[label]):
            if (x["date"], x["security_id"]) in daily_scope:
                if label != "gaps" or x["cta_consolidated_close_usd"]:
                    raise ValueError((label, x["date"], x["security_id"], "requires overlay proof"))
    require(md.keys() == daily_scope and sg.keys() == signal_scope, "full mark scope")
    for x in md.values():
        require(x["nominal_close_candidate_usd"] > 0 and not x["basis_failure"] and not x["cash_failure"]
                and x["share_factor_from_anchor"] == 1, (x["date"], x["security_id"], "mark status"))
    for x in sg.values():
        require(x["nominal_mark_admitted"] and x["close_nominal_candidate_usd"] > 0, "signal admission")
    return md, sg


def assign_events(raw, books, calendar):
    used = {sid for b in books.values() for _, sid, *_ in b["fills"]}
    scope = {(d, code) for d in calendar if d != FIRST for code in used
             if any(booked_quantity(b["fills"], code, d) for b in books.values())}
    cols = ["date", "signal_date", "security_id", "source_symbol", "event_type", "cash_usd",
            "split_ratio", "payable_on", "event_status", "basis_failure", "cash_failure"]
    event_key = lambda x: (day(x["date"]), x["security_id"], day(x["signal_date"]))
    event = index(arrow(raw["events"], cols, scope, "date"), event_key)
    corrected = index(arrow(raw["corrections"], cols, scope, "date"), event_key)
    for k, row in corrected.items():
        require(k in event and event[k]["cash_failure"] and not row["cash_failure"], (k, "cash corrections"))
        event[k] = row
    keys = {(d, sid) for d, sid, _ in event}
    anchors = prior_marks(raw, keys, ["date", "signal_date", "security_id"])
    filtered = {k[:2]: row for k, row in event.items()
                if k[:2] in anchors and k[2] == day(anchors[k[:2]]["signal_date"])}
    for row in rows(raw["continuation_events"]):
        if (row["date"], row["security_id"]) in scope:
            raise ValueError("affected continuation events need separate proof")
    for layer in ("cash_r2", "cash_r3"):
        for row in rows(raw[layer]):
            k = row["date"], row["security_id"]
            old = filtered.get(k)
            if (old and old["cash_failure"] and not old["basis_failure"] and old["event_type"] == "dividends"
                and old["event_status"] == "unresolved_cash_amount_or_payment" and row["symbol"] == old["source_symbol"]):
                filtered[k] = {**old, "cash_failure": False, "cash_usd": row["amount_usd"],
                               "payable_on": row["pay_date"]}
    require(len(filtered) == 43, "effective event scope")
    events = []
    for (date, sid), x in sorted(filtered.items()):
        require(not x["cash_failure"] and not x["basis_failure"] and x["event_type"] == "dividends" and
                x["split_ratio"] == 1 and date <= day(x["payable_on"]), (date, sid, "event type or claim timing"))
        events.append((date, sid, F(str(x["cash_usd"])), day(x["payable_on"])))
    return events


def liability_bridge(book, initial, events, clearing, signal, execution):
    claims = [(ex, sid, rate * booked_quantity(book["fills"], sid, ex), pay)
              for ex, sid, rate, pay in events if ex <= execution and booked_quantity(book["fills"], sid, ex)]
    sales = [(d, sid, -int(q) * F(p) - F(c), clearing[d]["candidate_first_open_with_proceeds"])
             for d, sid, q, p, c in book["fills"] if d <= execution and int(q) < 0]
    require(sum(v for d, _, v, due in claims if d <= signal < due) == initial[2], (signal, "opening receivables"))
    require(sum(v for d, _, v, due in sales if d <= signal < due) == initial[1], (signal, "opening unsettled"))
    credited = [(d, k, v, p) for d, k, v, p in claims if signal < p <= execution]
    earned = [(d, k, v, p) for d, k, v, p in claims if signal < d <= execution]
    released = [(d, k, v, p) for d, k, v, p in sales if signal < p <= execution]
    return earned, credited, released


def margins(nav, positions):
    require(nav > 0, "positive NAV")
    individual = {sid: nav / 10 - value for sid, value in positions.items()}
    tight = min(individual, key=lambda x: (individual[x], x))
    return dict(nav=nav, equity=sum(positions.values()), total=nav * F(4, 5) - sum(positions.values()),
                individual=individual, worst=tight, name=individual[tight])


def compute(raw):
    books, calendar, dates, packet, check, lines = collect(raw)
    marks, signal = sources_marks(raw, lines)
    events = assign_events(raw, books, calendar)
    clear = index(rows(raw["trade_dates"]), lambda x: x["trade_date"])
    detail = defaultdict(list)
    for item in lines:
        detail[item[:2]].append(item)
    result = {}
    for model, date in (*CORE, *sorted(set(detail) - set(CORE))):
        b, execution, records = books[model], dates[date], detail[model, date]
        require(dt(calendar[date]["monthly_signal_at_utc"]) < dt(calendar[execution]["close_at_utc"]) <=
                dt(calendar[execution]["daily_bar_available_at_utc"]), (date, execution, "chronology"))
        snap = b["signals"][date]
        initial = [F(snap[k]) for k in CASH]
        nav = F(snap["nav_usd"])
        ref_daily = index((x for x in b["daily"] if x["date"] in (date, execution)), lambda x: x["date"])
        require(all(F(ref_daily[date][k]) == value for k, value in zip(CASH, initial)), (model, date, "opening cash"))
        pre, post, end = {}, {}, {}
        buy = sell = fees = turnover = price_effect = F(0)
        for _, _, _, sid, held, _, qty, mark, limit, price, fee in records:
            benchmark = marks[date, sid] if held else signal[date, sid]
            require(F(str(benchmark["nominal_close_candidate_usd" if held else "close_nominal_candidate_usd"])) == mark, (model, date, sid, "signal quote"))
            if not held:
                require(day(benchmark["next_scheduled_session"]) == execution and
                        benchmark["signal_at_utc"] == dt(calendar[date]["monthly_signal_at_utc"]),
                        (date, sid, "signal source time/next"))
            pre[sid] = held * mark
            post[sid] = (held + qty) * mark
            end[sid] = (held + qty) * F(str(marks[execution, sid]["nominal_close_candidate_usd"])) if held + qty else F(0)
            if qty:
                price_effect += qty * (mark - price)
                fees += fee
                turnover += abs(qty) * mark
                if qty > 0:
                    buy += qty * price + fee
                else:
                    sell += -qty * price - fee
        require(sum(pre.values()) + sum(initial) == nav and len([n for n in pre.values() if n]) ==
                ref_daily[date]["position_count"], (date, model, "opening NAV"))
        earned, credited, released = liability_bridge(b, initial, events, clear, date, execution)
        accrual, payments, settlements = (sum((v for _, _, v, _ in x), F(0)) for x in (earned, credited, released))
        require(buy <= initial[0] + settlements, (model, date, "available cash before trade"))
        cash = initial[0] + settlements + payments - buy, initial[1] + sell - settlements, initial[2] + accrual - payments
        observed_end = ref_daily[execution]
        require(tuple(F(observed_end[k]) for k in CASH) == cash and
                sum(end.values()) == F(observed_end["marked_positions_usd"]) and
                len([n for n in end.values() if n]) == observed_end["position_count"], (model, execution, "close accounts"))
        stage = {"start": margins(nav, pre), "qty": margins(nav, post),
                 "hq": margins(nav - turnover * RATE, post), "price": margins(nav + price_effect, post),
                 "fee": margins(nav + price_effect - fees, post), "close": margins(sum(end.values()) + sum(cash), end)}
        require(stage["close"]["nav"] == F(observed_end["nav_usd"]) and stage["close"]["nav"] ==
                stage["fee"]["nav"] + sum(end.values()) - sum(post.values()) + accrual, (model, execution, "NAV closure"))
        hq = check[model, date]
        hq_calc = {"submitted": sum(r[5] != 0 for r in records), "unfilled": sum(r[5] != 0 and r[6] == 0 for r in records),
                   "start_total_ok": int(stage["start"]["total"] >= 0), "start_name_ok": int(stage["start"]["name"] >= 0),
                   "total_slack_usd_exact": stage["hq"]["total"], "name_slack_usd_exact": stage["hq"]["name"],
                   "total_ok": int(stage["hq"]["total"] >= 0), "name_ok": int(stage["hq"]["name"] >= 0)}
        require(all(F(hq[k]) == v for k, v in hq_calc.items()), (model, date, "HQ comparator"))
        identity = f"{model} {date}"
        result[identity] = dict(execution=execution, stages=stage, buys=buy, sale_net=sell, fee=fees,
                                trade_price_effect=price_effect, accrual=accrual, payments=payments,
                                settlements=settlements, close_accounts=cash, marked_change=sum(end.values()) - sum(post.values()),
                                ex_rows=earned, payment_rows=credited, settlement_rows=released)
    require(len(marks) == 311 and len(signal) == 142 and len(result) == 36, "data coverage receipt")
    return result, lines


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: independent.py REPO NEW_RESULT.json")
    repo, output = sys.argv[1:]
    result, lines = compute(sources(repo))
    with open(output, "x", encoding="utf-8") as handle:
        json.dump({"states": result, "orders": lines}, handle, default=str, sort_keys=True, indent=2)
        handle.write("\n")
    for st in ("start", "qty", "hq", "price", "fee", "close"):
        print(st, *(sum(x["stages"][st][key] < 0 for x in result.values()) for key in ("total", "name")))
    for name in CORE:
        r = result[" ".join(name)]
        print(*name, r["execution"], *(str(r["stages"]["close"][k]) for k in ("nav", "total", "name", "worst")))
    print("Totals", *(str(sum(x[k] for x in result.values())) for k in ("payments", "accrual", "settlements")))
    print("PASS independent 36 states, 465 submissions, 442 fills, 23 refusals, 30 pinned inputs")


if __name__ == "__main__":
    main()
