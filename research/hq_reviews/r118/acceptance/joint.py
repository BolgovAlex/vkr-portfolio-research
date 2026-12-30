"""Сверить потребность в полных изменениях и проверить учет на известных позициях"""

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


training, selection, holding, rights, market = map(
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


OLD = PROJECT.parent / "r117"


def rows(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def window(t):
    return range(t - 61, t - 1) if t >= 61 else range(0)


def price_cap(row, overlap):
    if overlap["high"] is None:
        return None
    blocked = (
        0
        if overlap["p60_no_positive"] is None
        else int(row["prior_break"]) + int(row["last_no_ret"])
    )
    cap = overlap["high"] - blocked
    require(0 <= cap <= overlap["missing"], "неверная граница")
    return cap


def cover(weights, pct):
    total = sum(n * w for w, n in weights.items())
    goal = (total * pct + 99) // 100
    used = hits = 0
    for w, n in sorted(weights.items(), reverse=True):
        if hits >= goal:
            break
        take = min(n, (goal - hits + w - 1) // w)
        used += take
        hits += take * w
        require(hits - w < goal, "избыточное покрытие")
    require(hits >= goal, "недостаточное покрытие")
    return used, hits


def wide():
    data = read("wide")
    months = [r["month"] for r in data]
    require(
        months == [f"{i // 12 + 1972}-{i % 12 + 1:02d}" for i in range(600)],
        "календарь",
    )
    gaps = [training.overlap(r) for r in data]
    caps = [price_cap(r, g) for r, g in zip(data, gaps, strict=True)]
    windows = index(read("windows", "astra"), "month")
    levels = index(read("levels", "astra"), "years", "unit")
    repairs = index(read("repairs", "astra"), "years", "percent")
    scores = index(read("horizons", "sol_1"), "years", "metric", "k")
    eligible = []
    for t, r in enumerate(data):
        w = window(t)
        complete = (
            len(w) == 60 and r["p60"] != "" and all(caps[i] is not None for i in w)
        )
        x = windows[months[t],]
        require(complete == (x["status"] == "FULL"), "отсечение истории")
        if complete:
            require(
                (x["first"], x["last"], int(x["missing"]), int(x["end_price_cap"]))
                == (
                    months[w[0]],
                    months[w[-1]],
                    sum(gaps[i]["missing"] for i in w),
                    sum(caps[i] for i in w),
                ),
                "состав окна",
            )
            eligible.append(t)
    out = []
    for yrs in ("25", "35", "40", "50"):
        first = 600 - int(yrs) * 12
        decisions = [i for i in eligible if i >= first]
        freq = Counter(i for t in decisions for i in window(t))
        require(
            max(freq) == decisions[-1] - 2
            and max(freq.values()) == 60
            and sum(freq.values()) == 60 * len(decisions),
            "границы истории",
        )
        result = {
            "years": yrs,
            "available": len(decisions),
            "first_t": months[min(decisions)],
            "last_t": months[max(decisions)],
            "first_s": months[min(freq)],
            "last_s": months[max(freq)],
        }
        for unit in ["PAIR", "USE"]:
            count = Counter()
            for i, n in freq.items():
                w = n if unit == "USE" else 1
                count.update(
                    {
                        "p_features": w * int(data[i]["p_features"]),
                        "p_label": w * int(data[i]["p_label"]),
                        "missing": w * gaps[i]["missing"],
                        "end_price_cap": w * caps[i],
                    }
                )
            src = levels[yrs, unit]
            require(
                all(
                    str(v) == src[k]
                    for k, v in (result | count).items()
                    if not k.startswith("pair_")
                ),
                "учебные пары",
            )
            result.update({unit.lower() + "_" + k: v for k, v in count.items()})
        hist = Counter()
        for i, n in freq.items():
            hist[n] += gaps[i]["missing"]
        for pct in ("50", "80", "95"):
            if (yrs, pct) not in repairs:
                continue
            used, hits = cover(hist, int(pct))
            witness = repairs[yrs, pct]
            require(
                (used, hits) == (int(witness["minimum"]), int(witness["covered"])),
                "покрытие",
            )
            result["min_pairs_" + pct] = used
        current = [r for r in data[first:] if r["p60"]]
        for k in (8, 16):
            for name, col in [
                ("incomplete", "p60_incomplete"),
                ("no_positive", "p60_no_positive"),
            ]:
                for after in [False, True]:
                    title = ("after_" if after else "") + name
                    ns = [int(r[col]) - after * int(r["last_only"]) for r in current]
                    limits = [
                        selection.bounds(int(r["p60"]), n, k)
                        for r, n in zip(current, ns, strict=True)
                    ]
                    row = scores[yrs, title, str(k)]
                    possible = sum(b > 0 for a, b in limits)
                    forced = sum(a > 0 for a, b in limits)
                    require(
                        (
                            len(limits),
                            sum(ns),
                            possible,
                            forced,
                            sum(b for a, b in limits),
                        )
                        == tuple(
                            int(row[c])
                            for c in (
                                "scored_months",
                                "problem_month_issue_pairs",
                                "possible",
                                "inevitable",
                                "sum_monthly_max",
                            )
                        ),
                        "границы выбора",
                    )
                    if k == 16 and name == "incomplete":
                        result[title + "_possible"] = possible
                        result[title + "_forced"] = forced
                        result[title + "_pairs"] = sum(ns)
        result["current_p60_months"] = len(current)
        result["current_p60_pairs"] = sum(int(r["p60"]) for r in current)
        out.append(result)
    return out


def verify_books(books, positions, marks):
    previous = defaultdict(dict)
    counts = Counter()
    sessions = defaultdict(list)
    for (year, day, issue), pos in positions.items():
        sessions[year, day].append((issue, pos))
    ref = index(read("book_days", "sol_2"), "year", "date", "model")
    require(set(books) == set(ref), "дни оценки")
    for (year, day, b), book in sorted(books.items()):
        total = {"main_usd": F(0), "cta_usd": F(0)}
        before = {}
        after = {}
        for i, r in sessions[year, day]:
            q, n = int(r["pre_" + b]), int(r["post_" + b])
            if q:
                before[i] = q
            if n:
                after[i] = n
            value = holding.valuation(q, n, marks.get((i, day)))
            require(value["status"] == "OK", "нет оценки или единицы")
            for c in total:
                total[c] += value[c]
        require(
            before == previous[year, b] and len(after) == int(book["position_count"]),
            "состав или перенос",
        )
        previous[year, b] = after
        for c, v in total.items():
            require(
                v == F(book["marked_positions_usd"]) == F(ref[year, day, b][c]),
                "оценка",
            )
        counts[year, b] += 1
    return [
        {"year": y, "model": b, "exact_both": n} for (y, b), n in sorted(counts.items())
    ]


def unknown_cases(books, positions):
    pairs = rows(OLD / "results/sol_4/output/r70_unknown.csv")
    cases = index(read("r70_cases", "sol_2"), "year", "date", "model", "issue")
    seen = set()
    for r in pairs:
        i, d = r["issue"], r["need_date"]
        for code in r["possible_books"].split("|"):
            year, b = code.split("/")
            require((year, d, b) in books, "нет даты книги")
            p = positions.get((year, d, i))
            require(
                not p or (int(p["pre_" + b]) == int(p["post_" + b]) == 0),
                "ненулевой остаток",
            )
            key = year, d, b, i
            require(
                key not in seen and cases[key]["r79_status"] == "ZERO_EXPOSURE",
                "учет пропуска",
            )
            seen.add(key)
    require(seen == set(cases), "состав неизвестных")
    return len(index(pairs, "issue", "need_date")), len(seen)


def events(books, positions):
    candidates = index(read("r79_joint_bounds", "sol_3"), "issue", "ex")
    old = index(read("r68_claims", "sol_3"), "issue", "ex", "model")
    windows = index(read("r79_windows", "sol_3"), "issue", "ex", "model")
    result = []
    for term in read("terms"):
        i, d, due = term["issue"], term["ex"], term["scheduled_pay_date"]
        require(
            term["admission"] == "NOT_GRANTED" and term["status"] == "CANDIDATE_ONLY",
            "допуск",
        )
        upper = []
        p = positions["2020", d, i]
        for b in "HBM":
            q = int(p["pre_" + b])
            day = windows[i, d, b]
            claim = rights.claim(q, term)
            require(
                q == int(day["quantity_before_ex_trade"])
                and day["actual_credit"] == "UNKNOWN"
                and all(
                    claim[f] == F(day[f])
                    for f in ["historical_usd", "raw_usd", "difference_usd"]
                ),
                "начисление",
            )
            amounts = [
                F(v["dividend_receivables_usd"])
                for (year, date, model), v in books.items()
                if year == "2020" and d <= date < due and model == b
            ]
            require(len(amounts) == int(day["observations"]), "окно")
            if q:
                upper.append(min(amounts) / q)
            prev = old[i, d, b]["quantity_at_ex"]
            if prev != "UNKNOWN":
                require(
                    rights.claim(int(prev), term)["historical_usd"]
                    == F(old[i, d, b]["recorded_earned_usd"]),
                    "отдельный опыт",
                )
            result.append(
                {
                    "symbol": term["symbol"],
                    "ex": d,
                    "model": b,
                    "pre_r79": q,
                    "pre_r68": prev,
                    "candidate_usd_r79": claim["historical_usd"],
                    "raw_product_r79": claim["raw_usd"],
                    "credit": "UNKNOWN",
                }
            )
        require(
            F(term["gross_per_historical_share"])
            <= min(upper)
            == F(candidates[i, d]["upper_usd_per_share"]),
            "остатки требований",
        )
    return result


def flips(q, p, limit, bp):
    # Равенство допускает исполнение, поэтому отход от лимита проверяем строго
    def ok(close):
        return close <= limit if q > 0 else close >= limit

    return ok(p * (1 - F(bp, 10000))) != ok(p * (1 + F(bp, 10000)))


def prices(marks):
    active = index(read("active"), "year", "signal", "issue")
    orders = index(
        rows(OLD / "shared/r70_orders.csv"), "year", "date", "model", "issue"
    )
    fills = index(rows(OLD / "shared/r70_fills.csv"), "year", "date", "model", "issue")
    absent = index(read("absent"), "year", "signal", "model", "issue")
    comparison = index(
        read("order_checks", "sol_4"), "year", "signal", "model", "issue"
    )
    seen = set()
    moved = defaultdict(list)
    signals = same = 0
    for (_, s, i), a in active.items():
        if a["active"] == "1":
            signals += 1
            r80 = market.r80_price(a, "signal")
            s04 = market.s04_price(marks.get((i, s)))
            require(r80 is not None and s04 in (None, r80), "цена на сигнале")
            same += s04 is not None
        require(
            market.r80_price(a, "close")
            == market.s04_price(marks.get((i, a["execution"])))
            is not None,
            "следующая дата",
        )
    require(set(orders) == set(comparison), "состав подач")
    for k, r in orders.items():
        y, s, b, i = k
        a = active[y, s, i]
        d = a["execution"]
        q, l = int(r["field_2"]), F(r["field_3"])
        check = market.check(q, l, a, marks.get((i, d)))
        p = check["s04_price"]
        x = comparison[k]
        require(
            check["s04_ok"] == check["r80_ok"] == (k not in absent)
            and str(check["s04_ok"]) == x["s04_ok"]
            and p == F(x["next_s04_usd"]),
            "проверка лимита",
        )
        fk = y, d, b, i
        if k not in absent:
            f = fills[fk]
            require(
                fk not in seen and q == int(f["field_3"]) and p == F(f["field_4"]),
                "строка исполнения",
            )
            seen.add(fk)
        else:
            require(fk not in fills and x["fill_row"] == "ABSENT", "отсутствие строки")
        for bp in (1, 10, 100):
            if flips(q, p, l, bp):
                moved[bp].append((y, d, i))
    require(seen == set(fills) and set(absent) <= set(orders), "связь исполнений")
    bands = index(read("bands", "sol_4"), "universe", "move_kind", "budget_bp")
    out = {}
    for bp in (1, 10, 100):
        x = bands["ALL", "ANY", str(bp)]
        n, m = len(moved[bp]), len(set(moved[bp]))
        require(
            (n, m) == (int(x["eligible_orders"]), int(x["eligible_keys"])), "сдвиг цены"
        )
        out[str(bp)] = {"orders": n, "keys": m}
    return {
        "signal_prices": signals,
        "same_signal_in_slice": same,
        "close_keys": len(active),
        "orders": len(orders),
        "fills": len(fills),
        "absent": len(absent),
        "sensitivity_bp": out,
    }


def run(dest):
    books = index(read("books"), "year", "date", "model")
    positions = index(read("positions"), "year", "date", "issue")
    marks = index(read("marks"), "issue", "date")
    horizons = wide()
    daily = verify_books(books, positions, marks)
    pairs, checks = unknown_cases(books, positions)
    rights_rows = events(books, positions)
    result = {
        "conditional_book_days": len(books),
        "pairs_zero_conditional": pairs,
        "book_checks": checks,
        "market_projection": prices(marks),
        "actual_credit": "UNKNOWN",
        "actual_execution": "UNKNOWN",
        "program_years": 0,
        "wind_requests": 0,
    }
    dest.mkdir(parents=True, exist_ok=False)
    for file, items in [
        ("history", horizons),
        ("books", daily),
        ("events", rights_rows),
    ]:
        with (dest / (file + ".csv")).open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=items[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(items)
    (dest / "summary.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
