"""Сборка календаря США по закрытиям. Решение не читает таблицу исходов"""

import csv
from decimal import Decimal
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r183 import feed
from r183.results.astra.api import selection
from r183.results.sol_1.api import funnel
from r183.results.sol_2.api import year
from r183.results.sol_3.api import exposure
from r183.results.sol_4.api import breadth


def fields(obj, keys):
    return {k: obj[k] for k in keys.split()}


def signal(s):
    f = funnel(s)
    return {**s, **fields(f, "capacity hm_slots active_slots")}


def month(r):
    a = r["after"]
    money = exposure(r)
    wide = breadth(r)
    feed.require(
        money["members"] == r["signal"]["members"]
        and money["unknown"] == a["missing"]
        and money["exit_unknown"] == a["missing_exit"],
        "Состав по деньгам",
    )
    feed.require(
        abs(Decimal(money["unknown_usd"]) + Decimal(money["known_usd"]) - 80000)
        <= Decimal("0.000001"),
        "Бюджет",
    )
    return {
        **signal(r["signal"]),
        **a,
        **wide,
        **fields(money, "known_usd unknown_usd exit_unknown_usd stay_unknown_usd"),
        **fields(selection([r]), "exit_missing_pct stay_missing_pct gap_pp"),
    }


def totals(records, keys):
    return {k: sum(int(r[k]) for r in records) for k in keys.split()}


def period(rows, months):
    g = selection(rows)
    feed.require(
        g["members"] == sum(m["members"] for m in months)
        and g["missing_exit"] == sum(m["missing_exit"] for m in months),
        "Общий состав",
    )

    def mean(k):
        return str(
            (sum(Decimal(m[k]) for m in months) / len(months)).quantize(Decimal("0.01"))
        )

    return dict(
        index=g,
        wide=totals(
            months,
            "broad p60 strict strict60 quoted quoted60 added added60 unresolved unresolved60",
        ),
        decision=totals(
            months,
            "entered exited incomplete_entries core full candidates capacity size hm ready active_slots",
        ),
        money_mean_usd={
            k: mean(k) for k in ("unknown_usd", "exit_unknown_usd", "stay_unknown_usd")
        },
        only_exit_gaps=sum(m["missing"] == m["missing_exit"] > 0 for m in months),
    )


def annual(rows, months):
    y = year(rows)
    p = period(rows, months)
    feed.require(
        y["ready"] == p["decision"]["ready"]
        and y["index_outcomes"]["exits"] == p["index"]["exits"]
        and y["broad_history"]["full"] == p["wide"]["broad"],
        "Год закрытия",
    )
    return {
        **fields(
            y,
            "year months ready cash_decisions strict_in strict_out strict_active covered priced_transfer clear_entries whole_account",
        ),
        **p["wide"],
        **fields(
            p["index"],
            "members exits missing missing_exit exit_missing_pct stay_missing_pct comparable higher mean_gap_pp",
        ),
        **p["money_mean_usd"],
    }


def report(rows):
    months = [month(r) for r in rows]
    years = [
        annual(rows[k : k + 12], months[k : k + 12]) for k in range(0, len(rows), 12)
    ]
    summary = dict(
        version=feed.VERSION,
        first_signal=months[0]["day"],
        last_close=months[-1]["end"],
        **totals(
            years,
            "months ready cash_decisions strict_in strict_out strict_active covered priced_transfer clear_entries",
        ),
        full_strict_years=sum(y["strict_out"] == 12 for y in years),
        first_dependent=next((m["end"] for m in months if not m["strict_out"]), None),
        continuous_whole_shares="STOP",
        independent_confirmation="UNKNOWN",
        all=period(rows, months),
    )
    for label, flag, include in [
        ("strict", "strict_out", True),
        ("dependent", "strict_out", False),
        ("admitted", "ready", True),
        ("cash", "ready", False),
    ]:
        pair = [(r, m) for r, m in zip(rows, months, strict=True) if m[flag] is include]
        summary[label] = period(*zip(*pair, strict=True))
    return summary, years, months


def table(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=rows[0].keys(), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def main():
    feed.require(sys.argv[1:] in ([], ["--write"]), "Режим")
    summary, years, months = report(feed.cases())
    out = HERE / "output"
    if sys.argv[1:]:
        out.mkdir(exist_ok=True)
    for name, body in {
        "scope.json": json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        "calendar.csv": table(months),
        "years.csv": table(years),
    }.items():
        target = out / name
        if sys.argv[1:]:
            with target.open("xb") as f:
                f.write(body.encode("utf-8"))
        else:
            feed.require(target.read_bytes() == body.encode("utf-8"), "Версия " + name)
    print(
        "MATCH",
        feed.VERSION,
        len(months),
        len(years),
        summary["all"]["index"]["missing_exit"],
    )


if __name__ == "__main__":
    main()
