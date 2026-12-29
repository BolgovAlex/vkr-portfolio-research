"""R103. Стыки пяти модулей по отдельным учебной и архивной осям."""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
P = HERE.parent
sys.path[:0] = [str(HERE), str(P)]
import demo
import prepare as src

need, read, emit = src.need, src.rows, src.emit
A, M, B, D, E = [
    P / "results" / role / "output"
    for role in ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
]


def keyed(path, *cols):
    records = {}
    for row in read(path):
        k = tuple(row[c] for c in cols)
        need(k not in records, (path.name, k))
        records[k] = row
    return records


def same(r, **desired):
    for k, v in desired.items():
        need(str(v) == r[k], (r.get("signal", r.get("month")), k, r[k], v))


def coverage():
    submitted = [keyed(d / "months.csv", "signal") for d in (A, M, B, D, E)]
    axis = keyed(P / "shared/coverage.csv", "signal")
    origins = keyed(A / "origins.csv", "signal")
    overlaps = keyed(E / "archive_comparison.csv", "signal")
    exits = keyed(D / "exits.csv", "signal", "series")
    missing = keyed(E / "p_quote_gaps.csv", "signal", "series")
    strict_pool = src.blocks(M / "pool.csv.gz")
    signals = src.blocks(src.REF / "series.csv.gz")
    after = src.blocks(src.REF / "after.csv.gz")
    old = src.blocks(src.OLD / "reference/series.csv.gz")
    calendar = [r["signal"] for r in read(src.REF / "calendar.csv") if r["intervals"]]
    histories, clean, basic, output = [], [], [], []
    for i, date in enumerate(calendar[:-1]):
        tickers = src.take(signals, date)
        eligible = src.pset(tickers)
        p = {(k, tickers[k]["spell"]) for k in eligible}
        one = {pair for pair in p if tickers[pair[0]]["sources253"] == "1"}
        h = src.common(p, histories)
        stable = src.common(one, clean)
        known = h is not None
        if known:
            matrix = src.take(strict_pool, date)
            need({(k, r["spell"]) for k, r in matrix.items()} == h, (date, "H60"))
            need(
                {(k, r["spell"]) for k, r in matrix.items() if r["one_source"] == "1"}
                == stable,
                (date, "one_source"),
            )
        if date >= "1996-01":
            other = src.take(old, date)
        if date >= "1971-12":
            base = axis.pop((date,))
            a, m, b, d, e = [source.pop((date,)) for source in submitted]
            for r in (a, m, b, d, e):
                same(
                    r,
                    return_month=base["return_month"],
                    rows=len(tickers),
                    p=len(p),
                    h60=len(h) if known else "",
                )
            same(
                m,
                h60_one_source=len(stable) if known else "",
                h60_cut1996=base["cut1996_h60"],
            )
            full = int(base["full_mask"])
            same(
                b,
                full_mask=full,
                ready_p=int(len(p) >= 16),
                ready_h60=int(len(h) >= 16) if known else "",
                ready_mask=int(full and known and len(h) >= 16),
                trading_status="STOP",
            )
            same(
                a,
                train60=int(min(basic[-61:-1]) >= 16 and len(p) >= 16) if known else "",
                train60_strict=int(min(map(len, clean[-61:-1])) >= 16 and len(p) >= 16)
                if known
                else "",
            )
            ranks = ""
            if date >= "1996-12":
                shared = src.pset(other) & eligible
                ranks = sum(
                    any(tickers[k][c] != other[k][c] for c in src.prior.GROUPS)
                    for k in shared
                )
                same(
                    base,
                    p_both=len(shared),
                    labels_both=len(tickers.keys() & other.keys()),
                )
                same(
                    e,
                    p_only_103=len(p) - len(shared),
                    p_only_102=int(base["r102_p"]) - len(shared),
                    shared_p_rank_changed=ranks,
                )
                same(
                    overlaps.pop((date,)),
                    p_both=len(shared),
                    shared_p_rank_changed=ranks,
                    h60_102=base["r102_h60"],
                    h60_103=base["cut1996_h60"],
                )
        # Фиксируем сегодняшнюю историю, затем проверяем будущее для диагностики
        future = src.take(after, date)
        observed = src.mature(tickers, future, calendar[i + 1], eligible)
        strict = {
            pos for pos in observed & one if future[pos[0]]["same_source_end"] == "1"
        }
        histories.append(observed)
        clean.append(strict)
        basic.append(sum(future[k]["adj_end"] == "1" for k in eligible))
        # Текущее и предыдущее наблюдения не входят в обучение на последнем сигнале
        if i <= len(calendar) - 4:
            same(
                origins.pop((date,)),
                p=len(p),
                basic=basic[-1],
                member=len(observed),
                strict=len(strict),
            )
        left = {k for k, r in future.items() if r["member_end"] == "0"}
        for k in left:
            same(
                exits.pop((date, k)),
                spell=tickers[k]["spell"],
                p=int(k in eligible),
                h60=int((k, tickers[k]["spell"]) in h) if known else "",
                next_session=future[k]["next_session"],
                month_end=calendar[i + 1],
                close_end=future[k]["close_end"],
                close_next=future[k]["close_next"],
            )
        if date < "1971-12":
            continue
        no_next = {k for k in eligible if future[k]["close_next"] == "0"}
        no_end = {k for k in eligible if future[k]["close_end"] == "0"}
        for k in no_end | no_next:
            same(
                missing.pop((date, k)),
                spell=tickers[k]["spell"],
                close_end=future[k]["close_end"],
                close_next=future[k]["close_next"],
            )
        same(e, p_missing_next=len(no_next), p_missing_end=len(no_end))
        same(
            d,
            exits=len(left),
            p_exits=len(left & eligible),
            p_no_end=len(no_end),
            p_exit_no_end=len(no_end & left),
        )
        if known:
            candidates = {k for k, _ in h}
            same(
                d,
                h60_exits=len(candidates & left),
                h60_no_end=len(candidates & no_end),
                h60_exit_no_end=len(candidates & no_end & left),
            )
            same(e, h60_one_source=len(stable))
        output.append(
            {
                "signal": date,
                "return_month": base["return_month"],
                "rows": len(tickers),
                "p": len(p),
                "h60": base["h60"],
                "ready_mask": b["ready_mask"],
                "train60": a["train60"],
                "train60_strict": a["train60_strict"],
                "h60_one_source": m["h60_one_source"],
                "shared_p": base["p_both"],
                "rank_changed": ranks,
                "p_no_next": len(no_next),
                "p_no_end": len(no_end),
                "h60_no_end": d["h60_no_end"],
                "h60_exit_no_end": d["h60_exit_no_end"],
                "h60_exits": d["h60_exits"],
            }
        )
    for seq in (signals, old):
        src.take(seq, calendar[-1])
    need(
        len(output) == 600
        and not any([*submitted, origins, overlaps, exits, missing, axis]),
        "область таблиц",
    )
    need(
        all(next(seq, None) is None for seq in (signals, old, after, strict_pool)),
        "лишние даты",
    )
    return output


def years(data):
    result = []
    checks = keyed(D / "window_summary.csv", "years", "mask_scope")
    for horizon in (25, 35, 40, 50):
        cut = data[-12 * horizon :]
        known = [r for r in cut if r["h60"] != ""]

        def count(k, part):
            return sum(int(r[k]) for r in part)

        windows = [cut[i : i + 12] for i in range(len(cut) - 11)]
        complete = [w for w in windows if all(r["h60"] != "" for r in w)]
        zero = sum(count("h60_no_end", w) == 0 for w in complete)
        same(
            checks[str(horizon), "ALL"],
            windows=len(windows),
            h60_clean=zero,
            h60_unknown=len(windows) - len(complete),
        )
        result.append(
            {
                "years": horizon,
                "decisions": len(cut),
                "p": count("p", cut),
                "h60": count("h60", known),
                "h60_months": sum(int(r["h60"]) >= 16 for r in known),
                "masked": count("ready_mask", known),
                "train60_strict": count("train60_strict", known),
                "one_source_months": sum(int(r["h60_one_source"]) >= 16 for r in known),
                "p_no_next": count("p_no_next", cut),
                "p_no_end": count("p_no_end", cut),
                "h60_no_end": count("h60_no_end", known),
                "h60_exit_no_end": count("h60_exit_no_end", known),
                "h60_exits": count("h60_exits", known),
                "evaluable_windows": len(complete),
                "clean_windows": zero,
                "market_status": "UNKNOWN",
            }
        )
    return result


def accounting():
    flows, totals = [], []
    for policy in "HBM":
        previous = demo.BASE
        qty = misses = gross = fees = impact = earned = 0
        for state, s, late, detail, new in demo.simulate(policy):
            nav = detail["nav_before"]
            month = s["month"]
            need(
                nav == previous
                and detail["opening"] == state["cash"] + state["sale"] + state["right"],
                month,
            )
            model = s["b" if policy == "B" else "h"]
            traded = slip = commission = income = 0
            for i, mark in enumerate(demo.MARK):
                old = state["old"][i]
                cap = nav // (10 * mark * 10000)
                hold = min(
                    old, cap if policy != "M" else 3 * nav // (40 * mark * 10000)
                )
                expected = {"U": cap, "N": hold, "D": 0}[model[i]]
                need(detail["target"][i] == expected, (month, policy, "цель"))
                q = detail["submitted"][i]
                need(q == expected - old, (month, policy, "касса"))
                suffix = "ab"[i]
                price = late["price_" + suffix]
                done = q if (price - mark) * (1 if q > 0 else -1) <= mark // 1000 else 0
                need(
                    detail["filled"][i] == done and new["old"][i] == old + done,
                    (policy, month, "исполнение"),
                )
                qty += int(q != 0)
                misses += int(q != 0 and not done)
                traded += abs(done) * price * 10000
                commission += 3 * price * abs(done)
                slip += (price - mark) * done * 10000
                income += old * late["unit_" + suffix]
            previous = nav + income - slip - commission
            need(
                new["right"] == income
                and detail["fee"] == commission
                and detail["nav_after"] == previous,
                (month, "NAV"),
            )
            fees += commission
            gross += traded
            impact += slip
            earned += income
            row = {
                "scope": "TEST",
                "month": month,
                "model": policy,
                "codes": model,
                "opening": detail["opening"],
                "nav_before": nav,
            }
            for name, pair in (
                ("old", state["old"]),
                ("target", detail["target"]),
                ("submitted", detail["submitted"]),
                ("filled", detail["filled"]),
                ("closing", new["old"]),
            ):
                row[name + "_a"], row[name + "_b"] = pair
            row.update(
                reserve=detail["reserve"],
                paid=detail["paid"],
                gross=traded,
                fee=commission,
                slippage=slip,
                cash=new["cash"],
                sale=new["sale"],
                right=income,
                nav_after=previous,
            )
            flows.append(row)
        totals.append(
            {
                "scope": "TEST",
                "model": policy,
                "submitted": qty,
                "unfilled": misses,
                "turnover": gross,
                "commission": fees,
                "slippage": impact,
                "rights": earned,
                "final": previous,
            }
        )
    need(len(flows) == 900, "учебная ось")
    return flows, totals


def main(dest):
    months = coverage()
    limits = years(months)
    trades, summary = accounting()
    dest.mkdir()
    for name, tab in (
        ("months", months),
        ("windows", limits),
        ("ledger", trades),
        ("demo", summary),
    ):
        emit(dest / f"{name}.csv", tab)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
