"""Совместный расчет R104 на учебной ленте и отдельная сверка архивных агрегатов"""

import csv
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
P = HERE.parent
spec = importlib.util.spec_from_file_location("demo", HERE / "demo.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)
CENT = 10000
MODELS = "HBM"


def require(condition, where):
    if not condition:
        raise ValueError(f"STOP {where}")


def records(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def emit(path, rows):
    with path.open("x", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def expected_claims(before, ticket, later, mode, sale):
    month = ticket["month"]
    claims = {
        k: v
        for k, v in before["claims"].items()
        if mode == "DELAY" and k == before["as_of"] + "/B"
    }
    require(claims == ticket["pending"], month + " pending")
    for tag, amount in [
        ("S", sale),
        ("A", later["unit_a"] * before["old"][0]),
        ("B", later["unit_b"] * before["old"][1]),
    ]:
        if amount:
            claims[month + "/" + tag] = amount
    return claims


def check(mode, before, t, later, after, info):
    month = t["month"]
    p = t["package"]
    nav = (
        before["cash"]
        + sum(before["claims"].values())
        + CENT * sum(q * m for q, m in zip(before["old"], before["marks"]))
    )
    require(
        t["opening"] + sum(t["pending"].values())
        == before["cash"] + sum(before["claims"].values())
        and t["nav_before"] == nav,
        month + " opening",
    )
    total = buy = sell = reserve = slip = earned = change = 0
    for i, issue in enumerate("ab"):
        old = before["old"][i]
        mark = before["marks"][i]
        desired = t["target"][i] - old
        price = later["price_" + issue]
        close = later["close_" + issue]
        limit = mark + (mark // 1000) * (1 if desired > 0 else -1)
        order = (
            min(desired, (t["opening"] - reserve) // (limit * (CENT + 3)))
            if desired > 0
            else desired
        )
        reserve += max(0, order) * limit * (CENT + 3)
        fill = order if order * (price - limit) <= 0 else 0
        require(
            (order, limit if order else 0, fill, old + fill, close)
            == (
                p["submitted"][i],
                p["limits"][i],
                info["filled"][i],
                after["old"][i],
                after["marks"][i],
            ),
            month + " " + issue,
        )
        total += abs(fill) * price
        buy += max(0, fill) * price * (CENT + 3)
        sell += max(0, -fill) * price * (CENT - 3)
        slip += fill * (price - mark) * CENT
        earned += old * later["unit_" + issue]
        change += (old + fill) * (close - mark) * CENT
    require(
        buy <= reserve == p["reserve"] <= t["opening"]
        and t["opening"] - buy == after["cash"],
        month + " reserve",
    )
    claims = expected_claims(before, t, later, mode, sell)
    require(after["claims"] == claims and after["as_of"] == month, month + " accrual")
    end_nav = (
        after["cash"]
        + sum(claims.values())
        + CENT * sum(q * m for q, m in zip(after["old"], after["marks"]))
    )
    require(
        nav + change + earned - slip - 3 * total == end_nav, month + " conservation"
    )
    require(
        info["status"] == "OK"
        and (end_nav, change, earned, slip, 3 * total, buy, sell)
        == tuple(
            info[k]
            for k in (
                "nav_after",
                "revaluation",
                "earned",
                "slippage",
                "fee",
                "paid",
                "sale",
            )
        ),
        month + " components",
    )
    return total * CENT


def transition(mode, model, signal, before, t, after, detail, gross, early):
    q = t["package"]
    result = {
        "scope": "TEST",
        "mode": mode,
        "month": t["month"],
        "model": model,
        "codes": signal["b" if model == "B" else "h"],
        "opening": t["opening"],
        "nav_before": t["nav_before"],
        "pending": sum(t["pending"].values()),
        "reserve": q["reserve"],
        "paid": detail["paid"],
        "gross": gross,
        "fee": detail["fee"],
        "slippage": detail["slippage"],
        "cash": after["cash"],
        "sale": detail["sale"],
        "right": detail["earned"],
        "revaluation": detail["revaluation"],
        "nav_after": detail["nav_after"],
        "claims": sum(after["claims"].values()),
        "same_cash_delta": t["opening"] - early["opening"],
    }
    for key, pair in (
        ("old", before["old"]),
        ("mark", t["marks"]),
        ("target", t["target"]),
        ("submitted", q["submitted"]),
        ("limit", q["limits"]),
        ("filled", detail["filled"]),
        ("closing", after["old"]),
        ("close", after["marks"]),
        (
            "same_order_delta",
            tuple(a - b for a, b in zip(q["submitted"], early["package"]["submitted"])),
        ),
    ):
        result[key + "_a"], result[key + "_b"] = pair
    return result


def run(mode, model):
    state = None
    ledger = []
    outcomes = d.rows(mode, "later")
    for i, signal in enumerate(d.rows(mode, "signal")):
        month = f"{1997 + i // 12:04}-{1 + i % 12:02}"
        require(signal["month"] == month, month + " input")
        if state is None:
            state = d.initial(signal)
        t = d.plan(state, signal, model, mode)
        early = d.plan(state, signal, model, "MOVING") if mode == "DELAY" else t
        require(
            early["nav_before"] == t["nav_before"] and early["target"] == t["target"],
            month + " same state",
        )
        later = next(outcomes, None)
        require(later is not None and later["month"] == month, month + " outcome")
        after, info = d.post(t, later)
        gross = check(mode, state, t, later, after, info)
        ledger.append(
            transition(mode, model, signal, state, t, after, info, gross, early)
        )
        state = (
            d.account.load_state(d.account.save_state(after)) if i % 12 == 11 else after
        )
    require(len(ledger) == 300 and next(outcomes, None) is None, "calendar")
    return ledger


def compare_flat(rows, reference):
    require(len(reference) == len(rows) == 900, "FLAT length")
    by_key = {(r["model"], r["month"]): r for r in reference}
    require(len(by_key) == 900, "FLAT keys")
    for actual in rows:
        key = actual["model"], actual["month"]
        old = by_key.pop(key)
        for k, v in old.items():
            require(str(actual[k]) == v, f"FLAT {key} {k}")
    require(not by_key, "FLAT missing")


def totals(rows):
    end = rows[-1]
    result = {"mode": end["mode"], "model": end["model"], "months": len(rows)}
    for k in ("gross", "fee", "slippage", "right", "revaluation"):
        result[k] = sum(r[k] for r in rows)
    for k in ("submitted", "filled"):
        result[k + "_lines"] = sum(r[k + "_" + i] != 0 for r in rows for i in "ab")
        result[k + "_qty"] = sum(abs(r[k + "_" + i]) for r in rows for i in "ab")
    result.update(
        final_cash=end["cash"],
        final_claims=end["claims"],
        nav_after=end["nav_after"],
        min_free=min(r["opening"] - r["reserve"] for r in rows),
    )
    require(
        d.BASE
        + result["revaluation"]
        - result["fee"]
        - result["slippage"]
        + result["right"]
        == end["nav_after"],
        "terminal",
    )
    return result


def differences(left, right):
    for x, y in zip(left, right, strict=True):
        require((x["month"], x["model"]) == (y["month"], y["model"]), "paired")
        r = {
            "model": x["model"],
            "month": x["month"],
            "comparison": x["mode"] + "-" + y["mode"],
        }
        for k in (
            "opening",
            "submitted_a",
            "submitted_b",
            "filled_a",
            "filled_b",
            "nav_after",
        ):
            r[k] = x[k] - y[k]
        yield r


def archive():
    # Только итоги по неполным сериям, независимо от учебной ленты
    monthly = records(P / "shared/gaps.csv")
    years = records(P / "results/sol_3/output/archive_years.csv")
    require(len(monthly) == 300 and len(years) == 25, "years")
    for i, m in enumerate(monthly):
        require(m["return_month"] == f"{1997 + i // 12:04}-{1 + i % 12:02}", "month")
    for offset, year in enumerate(years):
        group = monthly[12 * offset : 12 * (offset + 1)]
        require(int(year["management_year"]) == 1997 + offset, "year")
        for k in list(group[0])[2:]:
            require(sum(int(m[k]) for m in group) == int(year[k]), "year " + k)
    lag = records(P / "reference/lags.csv")
    require(
        {(r["exit"], r["lag_sessions"]) for r in lag}
        == {(i, k) for i in "01" for k in ("1", "2-5", "6-10", ">10")}
        and len(lag) == 8,
        "lags",
    )
    for k in list(lag[0])[2:]:
        require(
            sum(int(r[k]) for r in lag) == sum(int(m[k]) for m in monthly), "lags " + k
        )
    require(
        sum(int(m["h60"]) for m in monthly) == 113429
        and sum(int(m["missing"]) for m in monthly) == 284,
        "scope",
    )
    result = []
    summary = records(P / "results/sol_4/output/lag_summary.csv")
    coverage = records(P / "results/sol_4/output/lag_coverage.csv")
    require(len(summary) == 3 and len(coverage) == 9, "groups")
    for label, flag in (
        ("ALL", None),
        ("MEMBERSHIP_ENDED", "1"),
        ("MEMBERSHIP_CONTINUES", "0"),
    ):
        group = [r for r in lag if flag is None or r["exit"] == flag]
        by_lag = {
            k: sum(int(r["missing"]) for r in group if r["lag_sessions"] == k)
            for k in ("1", "2-5", "6-10", ">10")
        }
        (entry,) = [r for r in summary if r["membership"] == label]
        total = sum(by_lag.values())
        require(total == int(entry["end_prices_missing"]), "lag total")
        for k, name in [
            ("no_later", "no_mark_after_signal"),
            ("next_missing", "next_price_missing"),
            ("lag_sum", "lag_sum_sessions"),
        ]:
            require(sum(int(r[k]) for r in group) == int(entry[name]), "lag " + k)
        running = 0
        for limit, k in [(1, "1"), (5, "2-5"), (10, "6-10")]:
            running += by_lag[k]
            (row,) = [
                r
                for r in coverage
                if r["membership"] == label and int(r["max_lag_sessions"]) == limit
            ]
            require(
                (running, total - running)
                == (
                    int(row["with_last_mark_no_older_than_limit"]),
                    int(row["outside_limit"]),
                ),
                "lag threshold",
            )
        result.append(
            {
                "group": label,
                "missing": total,
                "no_later": int(entry["no_mark_after_signal"]),
                "lag1": by_lag["1"],
                "lag2_5": by_lag["2-5"],
                "lag6_10": by_lag["6-10"],
                "lag_gt10": by_lag[">10"],
            }
        )
    return result


def main():
    out = Path(sys.argv[1])
    out.mkdir()
    books = {(mode, model): run(mode, model) for mode in d.MODES for model in MODELS}
    ledger = [r for b in books.values() for r in b]
    emit(out / "ledger.csv", ledger)
    compare_flat(ledger[:900], records(P.parent / "r103/acceptance/output/ledger.csv"))
    emit(out / "summary.csv", [totals(b) for b in books.values()])
    emit(
        out / "pairs.csv",
        [
            r
            for x, y in (("MOVING", "FLAT"), ("DELAY", "MOVING"))
            for model in MODELS
            for r in differences(books[x, model], books[y, model])
        ],
    )
    emit(out / "archive.csv", archive())
    view_spec = importlib.util.spec_from_file_location("view", HERE / "view.py")
    view = importlib.util.module_from_spec(view_spec)
    view_spec.loader.exec_module(view)
    (out / "demo.html").write_text(view.render(d), encoding="utf-8")


if __name__ == "__main__":
    main()
