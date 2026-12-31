"""Связка R127. Пропуски до сигнала и оценки после сигнала считаются отдельно"""

import csv
import json
import sys
from collections import Counter, defaultdict, deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r127 import feed
from r127.results.astra.api import examples
from r127.results.sol_1.api import link
from r127.results.sol_2.api import daily, nominal
from r127.results.sol_3.api import units
from r127.results.sol_4.api import changes

SOURCES = (*feed.NAMES, "s02")


def require(ok, where):
    if not ok:
        raise ValueError(where)


def control(name):
    return feed.tape.read(HERE.parent / "results" / name)


def attach(current, extra):
    original = current["history"]
    require(
        len(original) == len(extra) and {r["ticker"] for r in original} == extra.keys(),
        "Ключ сопряжения S02",
    )
    rows = []
    for row in original:
        x = extra[row["ticker"]]
        estimates = {**row["estimates"], "s02": x}
        require(
            all(
                (a["value"] is not None) == (a["reason"] == "OK")
                for a in estimates.values()
            ),
            "Статус значения",
        )
        rows.append({**row, "estimates": estimates})
    return {**current, "history": rows}


def train_pair(prev, cur, sessions, extra):
    items = examples(prev, attach(cur, extra), sessions)
    reasons = Counter()
    counts = Counter()
    for t, x in items.items():
        known = {k for k, v in x["versions"].items() if v is not None}
        counts["exits"] += x["leaving"]
        counts["exit_known"] += bool(known) and x["leaving"]
        counts["prior"] += bool(known - {"s02"})
        counts["added"] += known == {"s02"}
        if not known:
            reasons[extra[t]["reason"]] += 1
        counts["known"] += bool(known)
        counts["any_full"] += bool(known) and x["full"] and x["identified"]
        for k in known:
            counts[k] += 1
            counts[k + "_full"] += x["full"] and x["identified"]
    require(counts["known"] + sum(reasons.values()) == len(items), "Знаменатель")
    total = {
        "start": prev["day"],
        "end": cur["day"],
        "members": len(items),
        "missing": sum(reasons.values()),
    }
    total.update(
        {
            k: counts[k]
            for k in (
                "exits",
                "exit_known",
                "prior",
                "added",
                "known",
                "any_full",
                *SOURCES,
                *(k + "_full" for k in SOURCES),
            )
        }
    )
    return total, reasons


def decision(day, rows):
    require(len(rows) == 60 and rows[-1]["end"] < day, "Время исторического ответа")
    require(all(x["end"] == y["start"] for x, y in zip(rows, list(rows)[1:])), "Разрыв")
    return {
        "day": day,
        "first": rows[0]["start"],
        "last_end": rows[-1]["end"],
        **{
            k: sum(r[k] for r in rows)
            for k in ("members", "missing", "exits", "added", "s02", "s02_full")
        },
        **{k + "_empty": sum(r[k + "_full"] == 0 for r in rows) for k in SOURCES},
        "any_empty": sum(r["any_full"] == 0 for r in rows),
    }


def prices(root):
    past = deque(maxlen=60)
    pairs = []
    windows = []
    failures = Counter()
    sessions = feed.sessions()
    pos = {d: i for i, d in enumerate(sessions)}
    prev = None
    references = {r["end"]: r for r in control("sol_4/output/months.csv")}
    for cur in feed.frames(
        feed.END,
        root,
        first="1991-11-29",
        include=("adjusted", "history", "early", "funds"),
    ):
        d = cur["day"]
        if feed.FIRST <= d <= feed.LAST:
            windows.append(decision(d, past))
        if prev is not None:
            sol4 = changes(prev, cur)
            r = references[d]
            require(
                len(sol4) == int(r["rows"])
                and sum(v["value"] is not None for v in sol4.values())
                == int(r["s02_known"]),
                d,
            )
            if cur["history"]:
                row, why = train_pair(prev, cur, sessions[: pos[prev["day"]] + 1], sol4)
                require(
                    row["added"] == int(r["unique_gain"])
                    and row["missing"] == int(r["remaining_gaps"]),
                    d,
                )
                past.append(row)
                pairs.append(row)
                failures.update(why)
        prev = cur
    check = [
        r for r in control("astra/output/months.csv") if r["version"] in feed.NAMES
    ]
    by_date = {r["end"]: r for r in pairs}
    require(
        len(pairs) == 359 and len(windows) == 300 and len(check) == len(pairs) * 6,
        "Календарь",
    )
    for x in check:
        row = by_date[x["end"]]
        k = x["version"]
        require(
            row["start"] == x["start"]
            and row[k] == int(x["known"])
            and row[k + "_full"] == int(x["full_id"]),
            k + " " + x["end"],
        )
    return pairs, windows, failures


def trace(anchor, issue, days, records, initial):
    marked = daily(anchor, issue, days, records)
    state = units(anchor, issue, days, records)
    entry = next(
        (r for r in records if r["anchor"] == anchor and r["kind"] == "entry"), None
    )
    require(initial == (nominal(entry)[0] if entry else None), "Назначение " + anchor)
    known = valued = blocked = unit_quotes = unit_values = unit_cash = 0
    cash = False
    for d in days:
        m, u = marked[d], state[d]
        require(
            m["trading"] == u["spendable"] == "UNKNOWN"
            and (m["price"] is None or u["price"] is None or m["price"] == u["price"]),
            "Расхождение " + d,
        )
        known += m["price"] is not None
        unit_quotes += u["price"] is not None
        unit_values += u["valuation"] is not None
        unit_cash += u["cash_issue"] is True and u["valuation"] is not None
        shared = m["price"] is not None and u["valuation"] is not None
        valued += shared
        cash = cash or u["cash_issue"] is not False
        blocked += u["cash_issue"] is True and shared
    return {
        "rows": sum(r["anchor"] == anchor and r["kind"] == "path" for r in records),
        "expected": len(days),
        "unit_quotes": unit_quotes,
        "unit_values": unit_values,
        "unit_cash": unit_cash,
        "quotes": known,
        "valued": valued,
        "valued_cash_issue": blocked,
        "complete": int(valued == len(days)),
        "no_cash_flag": int(valued == len(days) and not cash),
    }


def position(prev, cur, last):
    s = prev["day"]
    attached = link(prev, cur)
    days = cur["span"][1:]
    rows = cur["nominal"]
    if last:
        boundary = last["span"][1]
        days = days + [boundary]
        rows = rows + [r for r in last["nominal"] if r["date"] == boundary]
    by_key = defaultdict(list)
    for r in rows:
        by_key[r["security_id"]].append(r)
    entries = {
        r["security_id"]
        for r in cur["nominal"]
        if r["kind"] == "entry" and r["anchor"] == s
    }
    scheduled = {x["security_id"]: x for x in attached.values() if x["scheduled"]}
    require(
        len(scheduled) == sum(x["scheduled"] for x in attached.values())
        and scheduled.keys() <= entries,
        "Ключ выпуска " + s,
    )
    counts, matched = Counter(), Counter()
    for key in {r["security_id"] for r in rows if r["anchor"] == s}:
        base = next(
            (x for x in by_key[key] if x["anchor"] == s and x["kind"] == "entry"), None
        )
        initial = (
            scheduled[key]["price"]
            if key in scheduled
            else nominal(base)[0]
            if base
            else None
        )
        path = trace(s, key, days, by_key[key], initial)
        counts.update(path)
        if key in scheduled:
            matched.update(path)
    return {
        "signal": s,
        "first": days[0],
        "last": days[-1],
        "members": len(attached),
        "entries": len(entries),
        **{k: counts[k] for k in ("unit_quotes", "unit_values", "unit_cash")},
        "matched": len(scheduled),
        "priced": sum(x["price"] is not None for x in scheduled.values()),
        **{
            k: counts[k]
            for k in (
                "rows",
                "expected",
                "quotes",
                "valued",
                "valued_cash_issue",
                "complete",
                "no_cash_flag",
            )
        },
        **{
            "matched_" + k: matched[k]
            for k in (
                "rows",
                "expected",
                "quotes",
                "valued",
                "valued_cash_issue",
                "complete",
                "no_cash_flag",
            )
        },
    }


def paths(root):
    stream = feed.frames(feed.END, root, first=feed.FIRST, include=("funds", "nominal"))
    prev, cur = next(stream), next(stream)
    nominees = control("sol_1/output/months.csv")
    rights = {r["anchor"]: r for r in control("sol_3/output/monthly.csv")}
    result = []
    for ref in nominees:
        last = next(stream, None)
        q = position(prev, cur, last)
        s = q["signal"]
        require(
            s == ref["signal"]
            and q["matched"] == int(ref["scheduled"])
            and q["priced"] == int(ref["priced"]),
            s,
        )
        if s in rights:
            for a, b in (
                ("entries", "entry_rows"),
                ("rows", "path_rows"),
                ("expected", "expected_sessions"),
                ("unit_quotes", "valid_quotes"),
                ("unit_values", "valued_sessions"),
                ("unit_cash", "cash_and_valuation_sessions"),
            ):
                require(q[a] == int(rights[s][b]), s + " " + a)
        else:
            require(q["entries"] == 0, s)
        result.append(q)
        prev, cur = cur, last
    require(
        len(result) == 300 and result[-1]["last"] == feed.END and cur is None,
        "Конец расчета",
    )
    require(
        sum(r["quotes"] for r in result)
        == sum(
            int(x["daily_anchor_issue_days"])
            for x in control("sol_2/output/annual.csv")
        ),
        "Сумма Sol 2",
    )
    return result


def priority(pairs):
    ordered = sorted(pairs, key=lambda x: (-x["missing"], x["start"]))
    total = sum(x["missing"] for x in ordered)
    acc = 0
    for i, r in enumerate(ordered, 1):
        acc += r["missing"]
        if acc * 5 >= 4 * total:
            return {
                "months": i if total else 0,
                "gaps": acc,
                "all": total,
                "worst_start": ordered[0]["start"],
                "first_start": min(t["start"] for t in ordered[:i]),
                "last_start": max(t["start"] for t in ordered[:i]),
            }
    raise ValueError("Нет интервалов")


def run(out, root):
    pairs, windows, why = prices(root)
    data = paths(root)
    summary = {
        "training": {
            k: sum(x[k] for x in pairs)
            for k in (
                "members",
                "known",
                "prior",
                "s02",
                "added",
                "missing",
                "exits",
                "exit_known",
                "any_full",
                "s02_full",
            )
        },
        "months80": priority(pairs),
        "reasons": dict(why.most_common()),
        "coverage_60": {
            v: sum(r[v + "_empty"] == 0 for r in windows) for v in (*SOURCES, "any")
        },
        "account": {k: sum(x[k] for x in data) for k in list(data[0])[3:]},
        "anchors_with_eight": {
            k: sum(x[k] >= 8 for x in data)
            for k in ("priced", "matched_complete", "matched_no_cash_flag")
        },
    }
    queue = sorted(pairs, key=lambda x: (-x["missing"], x["start"]))[
        : summary["months80"]["months"]
    ]
    out.mkdir()
    for name, rows in [
        ("pairs", pairs),
        ("decisions", windows),
        ("paths", data),
        ("priority", queue),
    ]:
        with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(
                f, fieldnames=list(rows[0] if rows else pairs[0]), lineterminator="\n"
            )
            w.writeheader()
            w.writerows(rows)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
