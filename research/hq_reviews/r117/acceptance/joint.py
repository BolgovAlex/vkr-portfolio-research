"""Сопоставить наблюдаемые потребности книг с документами, не меняя сделки"""

import csv
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
SHARED = PROJECT / "shared"
RESULTS = PROJECT / "results"


def api(role):
    spec = importlib.util.spec_from_file_location(
        role + "_api", RESULTS / role / "api.py"
    )
    lib = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = lib
    spec.loader.exec_module(lib)
    return lib


sensitivity, order, holding, rights, market = map(
    api, ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
)


def read(name, role=None):
    folder = SHARED if not role else RESULTS / role / "output"
    with (folder / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def require(test, reason):
    if not test:
        raise ValueError(reason)


def index(records, *cols):
    out = {}
    for row in records:
        k = tuple(row[c] for c in cols)
        require(k not in out, "повтор " + str(k))
        out[k] = row
    return out


def key(r, day="date"):
    return r["issue"], r[day]


def csv_out(folder, name, rows):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def valued(lot, quote):
    v = sensitivity.exposure(lot, quote)
    fresh = lot["prior"] == "0" and v["qty"] is not None and v["qty"] > 0
    use = (holding.need_fresh_entry if fresh else holding.need)(v["qty"], quote)
    for flag, change in (("main_ready", "main_delta"), ("cta_ready", "cta_delta")):
        if v["baseline"] is not None:
            require(
                (use[flag] is True) == (v[change] is not None), "различная готовность"
            )
    return v


def limit_test(sent, limit, session):
    evidence = market.evidence(session)
    if evidence["outside"] or evidence["unit_needed"] is not False:
        return None
    mark = F(session["main"]) if session["main"] else None
    return order.within(sent, limit, mark)


def compare_status(filled, decision):
    """Отсутствие архивной строки не определяет условие цены"""
    if filled is None:
        return "NO_ROW_" + {None: "UNKNOWN", True: "WITHIN", False: "OUTSIDE"}[decision]
    if decision is None:
        return "UNKNOWN"
    return "AGREE" if decision == (filled != 0) else "DIFFER"


def signal_limit(sent, mark):
    require(sent and mark > 0 and mark.denominator == 1, "цена в центах")
    return (105 * mark) // 100 if sent > 0 else (95 * mark + 99) // 100


def required_right(row, session, prior):
    if prior is not None:
        require(prior == int(row["prior"]), "позиция до начисления")
    claim = rights.accrual(row, session)
    require(claim["delta"] in (None, 0), "расхождение прав")
    return claim


def run(dest):
    d = Counter()
    sessions = index(read("session"), "issue", "date")
    problems = {
        k: market.evidence(r)
        for k, r in index(read("obstacles"), "issue", "date").items()
    }
    failed = {k for k, p in problems.items() if p["price_needed"] or p["unit_needed"]}
    used = defaultdict(set)
    lots = index(read("r68_lots"), "model", "date", "issue")
    accounts = index(read("r68_accounts"), "model", "date")
    stock = Counter()
    for (model, day, i), lot in lots.items():
        v = valued(lot, sessions[i, day])
        require(v["main_delta"] == v["cta_delta"] == 0, "стоимость на закрытии")
        stock[model, day] += v["baseline"] * 1000000
        if v["qty"]:
            used["R68"].add((i, day))
            d["position_rows_68"] += 1
        else:
            d["exits_68"] += 1
    require(
        all(stock[k] == int(r["stock_micro"]) for k, r in accounts.items())
        and set(stock) <= set(accounts),
        "сумма по счету",
    )
    d["accounts_68"] = len(accounts)
    daily = index(read("r70_daily"), "year", "model", "date")
    signals = index(read("r70_signals"), "year", "model", "signal")
    days = defaultdict(list)
    for y, b, dt in daily:
        days[y, b].append(dt)
    next_day = {}
    for book, series in days.items():
        series.sort()
        next_day.update({(*book, dt): other for dt, other in zip(series, series[1:])})
    positions = index(read("r70_positions"), "year", "model", "signal", "issue")
    composition = Counter()
    for (year, b, dt, i), p in positions.items():
        require(
            (year, b, dt) in signals and int(p["position"]) > 0, "позиция вне сигнала"
        )
        status = holding.need(int(p["position"]), sessions[i, dt])
        require(
            status["main_ready"] and status["cta_ready"],
            "неизвестная отметка на сигнале",
        )
        composition[year, b, dt] += 1
        used["R70"].add((i, dt))
    require(
        all(composition[k] == int(daily[k]["position_count"]) for k in signals),
        "неполный состав на сигнале",
    )
    d.update(position_rows_70=len(positions), signals_70=len(signals))
    unknown = set()
    candidates = defaultdict(set)
    for k, row in daily.items():
        if k not in signals and int(row["position_count"]) > 0:
            candidates[k[2]].add((k[0], k[1]))
    for k in failed:
        if candidates[k[1]]:
            unknown.add(k)
    expected = {(x["issue"], x["need_date"]) for x in read("r70_unknown", "sol_4")}
    require(unknown == expected, "неизвестное владение")
    d["unknown_composition_70"] = len(unknown)
    d["two_documents_if_held_70"] = sum(
        bool(problems[k]["price_needed"] and problems[k]["unit_needed"])
        for k in unknown
    )
    batches = index(read("r68_batches"), "model", "signal")
    counts = Counter()
    fills = index(read("r70_fills"), "year", "model", "date", "issue")
    support = index(
        read("signal_support"), "version", "year", "model", "signal", "issue"
    )
    checks = index(
        read("limits", "sol_1"), "version", "year", "model", "signal", "issue"
    )
    missing = set()
    outside = set()
    for v in ["R68", "R70"]:
        for row in read(v.lower() + "_orders"):
            i, b = row["issue"], row["model"]
            if v == "R68":
                s, y, t = row["signal"], "2020", row["execution"]
                require(batches[b, s]["execution"] == t, "дата пакета")
                counts[b, s] += 1
                qty = int(row["sent"])
                limit = F(row["limit_cents"]) / 100
                filled = int(row["filled"])
                actual = F(row["close_cents"]) / 100
            else:
                y, s = row["year"], row["date"]
                require((y, b, s) in signals, "сигнал")
                t = next_day[y, b, s]
                qty = int(row["field_2"])
                limit = F(row["field_3"])
                record = fills.pop((y, b, t, i), None)
                filled = int(record["field_3"]) if record else None
                actual = F(record["field_4"]) if record else None
                if record is not None:
                    require(filled == qty, "изменение количества R70")
                if record is None:
                    missing.add((i, t))
            require(qty and filled in (None, 0, qty), "количество")
            require(
                filled is None or order.within(qty, limit, actual) == bool(filled),
                "сторона лимита",
            )
            check_key = v, y, b, s, i
            signal = sessions[i, s]
            if market.evidence(signal)["outside"]:
                mark = support.pop(check_key)
                require(
                    mark["status"] == "CONDITIONAL"
                    and mark["rows"] == "1"
                    and 1 <= int(mark["ordinal"]) <= 16,
                    "нет опоры",
                )
                require(
                    qty > 0
                    and (
                        int(row["held"]) == 0
                        if v == "R68"
                        else (y, b, s, i) not in positions
                    ),
                    "вне панели положительный остаток",
                )
                cents = F(mark["mark_cents"])
                d[v + "_signal_only"] += 1
                outside.add((i, s))
            else:
                cents = F(signal["main"]) * 100
            require(signal_limit(qty, cents) == limit * 100, "лимит на сигнале")
            execution = sessions[i, t]
            decision = limit_test(qty, limit, execution)
            witness = checks.pop(check_key)
            require(
                witness["execution"] == t
                and ("UNKNOWN" if decision is None else str(decision))
                == witness["main_within"]
                and witness["signal_match"] == "True",
                "сверка подач",
            )
            require(
                actual is None or decision is None or F(execution["main"]) == actual,
                "отметка исполнения",
            )
            status = compare_status(filled, decision)
            d[v + "_price_check_" + status] += 1
            require(status != "DIFFER", "цена и записанное количество")
            d[v + "_orders"] += 1
            d[v + "_fills"] += int(filled is not None and filled != 0)
            d[v + "_no_row"] += int(filled is None)
            used[v].update(((i, s), (i, t)))
    require(
        not (fills or support or checks)
        and all(counts[k] == int(r["lines"]) for k, r in batches.items()),
        "неполный пакет",
    )
    d.update(outside_issues_dates=len(outside), no_fill_keys_70=len(missing))
    events = read("r68_dividends")
    payments = index(
        (r for r in events if r["kind"] == "paid"), "model", "origin", "issue"
    )
    earnings = index(
        (r for r in events if r["kind"] == "earned"), "model", "origin", "issue"
    )
    require(len(earnings) + len(payments) == len(events), "тип события")
    focus = []
    flows = Counter()
    for (b, dt, i), e in earnings.items():
        r = sessions[i, dt]
        qty = int(e["prior"])
        amt = int(e["amount_micro"])
        before = lots.get((b, dt, i))
        claim = required_right(e, r, int(before["prior"]) if before else 0)
        flows[b, dt, "earned_micro"] += amt
        payment = payments.pop((b, dt, i), None)
        if payment:
            require(
                payment["date"] >= dt and int(payment["amount_micro"]) == amt,
                "связь выплаты",
            )
            flows[b, payment["date"], "paid_micro"] += amt
        d[claim["status"]] += 1
        if qty:
            used["R68"].add((i, dt))
            if r["corrected"] == "1":
                d["correction_links"] += 1
        if (i, dt) in [
            ("157", "2020-02-06"),
            ("249", "2020-06-12"),
            ("3", "2020-10-08"),
            ("249", "2020-12-14"),
        ]:
            focus.append(
                {
                    "issue": i,
                    "origin": dt,
                    "model": b,
                    "prior": qty,
                    "observed_micro": amt,
                    "source_rate": r["rate"],
                    "source_due": r["due"],
                    "comparison": claim["status"],
                    "planned": e["planned"],
                    "paid_model": payment["date"] if payment else "UNKNOWN",
                    "broker": "UNKNOWN",
                }
            )
    require(not payments, "нет связи платежа")
    require(all((b, dt) in accounts for b, dt, _ in flows), "поток вне книги")
    balances = Counter()
    for (b, dt), a in sorted(accounts.items()):
        for f, sign in [("earned_micro", 1), ("paid_micro", -1)]:
            if not a[f]:
                require(dt == "2019-12-31" and not flows[b, dt, f], "пропуск потока")
                continue
            require(flows[b, dt, f] == int(a[f]), "сумма потока")
            balances[b] += sign * flows[b, dt, f]
        require(balances[b] == int(a["rights_micro"]), "сумма прав")
    touched = used["R68"] | used["R70"]
    remainder = set(sessions) - touched
    zeros = {key(r, "origin") for r in earnings.values() if r["prior"] == "0"}
    require(remainder <= zeros, "фаза поиска вне потребностей")
    d.update(
        lookup_keys=len(sessions),
        direct_keys=len(touched),
        only_zero=len(remainder),
        obstacles=len(failed),
        direct_intersection=len(touched & failed),
        price_unit_requests=len(read("queue", "sol_4")),
    )
    for v, keys in used.items():
        d[v + "_keys"] = len(keys)
    i, dt = "323", "2020-01-02"
    gap = F(
        int(accounts["B", dt]["nav_micro"]) - int(accounts["M", dt]["nav_micro"]),
        1000000,
    )
    dq = int(lots["B", dt, i]["current"]) - int(lots["M", dt, i]["current"])
    price = F(sessions[i, dt]["main"])
    bound = sensitivity.boundary(gap, dq, price, [price])
    require(
        gap < 0 and bound["admissible"] and gap + dq * bound["move"] == 0,
        "граница сравнения",
    )
    example = {
        "issue": i,
        "date": dt,
        "B_minus_M_usd": str(gap),
        "quantity_difference": dq,
        "price_usd": str(price),
        "tie_move_usd": str(bound["move"]),
        "tie_bp": str(bound["bp"]),
        "gap_at_plus_cent": str(gap + F(dq, 100)),
    }
    dest.mkdir(parents=True, exist_ok=True)
    csv_out(dest, "events", sorted(focus, key=lambda r: (r["origin"], r["model"])))
    (dest / "summary.json").write_text(
        json.dumps(dict(d, example=example), sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
