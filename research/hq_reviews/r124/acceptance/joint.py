"""Сверка происхождения, передачи дополнений и календаря в собранной программе"""

import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history as h
from history import tape

CONTROL = (
    tape.ROOT.parents[1]
    / "stages/s03/market_features/yahoo_historical/monthly_coverage.csv"
)
FIRST_KEY = "AAMRQ-201312"
PARK = "parkinson_21_annualized"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def csv_file(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(
            {k: "UNKNOWN" if v is None else v for k, v in row.items()} for row in rows
        )


def audit(day, base, extra, current):
    before = {r["ticker"]: r for r in base}
    require(
        len(before) == len(base) and [r["ticker"] for r in current] == sorted(before),
        day + " состав",
    )
    inputs = defaultdict(list)
    for r in extra:
        inputs[r["ticker"]].append(r)
    counts = Counter()
    for r in current:
        key = r["ticker"]
        old = before[key]
        require(r["day"] == day and r["observed"] is old["observed"], day + " " + key)
        fields = old["values"]
        expected = {
            f: (v, "base") if v is not None else (None, "UNKNOWN")
            for f, v in fields.items()
        }
        donors = inputs.get(key, [])
        if len({s["id"] for s in donors}) <= 1:
            for src in sorted(
                donors, key=lambda s: tape.PRIORITY.index(s["source"]), reverse=True
            ):
                for i, field in enumerate(tape.FIELDS):
                    value = src["values"][field]
                    if fields[field] is not None or value is None:
                        continue
                    ok = (
                        i >= 8
                        if src["source"] == "early"
                        else src["ok253"]
                        if i < 8
                        else src["ok64"]
                        if i == 10
                        else True
                    )
                    if ok:
                        expected[field] = (value, src["source"])
        for f, (v, s) in expected.items():
            require((r["values"][f], r["sources"][f]) == (v, s), f"{day} {key} {f}")
            counts[s] += 1
            counts[f] += v is not None
        counts["old"] += None not in fields.values()
        counts["new"] += None not in r["values"].values()
    return dict(
        day=day,
        rows=len(base),
        old_complete=counts["old"],
        complete=counts["new"],
        added=sum(counts[name] for name in tape.PRIORITY),
        unknown=counts["UNKNOWN"],
        **{name: counts[name] for name in (*tape.PRIORITY, *tape.FIELDS)},
    )


def collect():
    months = []
    decisions = []
    example = []
    events = []
    raw = {}

    def track(day, b, e, c):
        months.append(audit(day, b, e, c))
        if day >= h.FIRST:
            raw["rows"] = b

    for view in h.snapshots(h.LAST, "AAPL", each=True, audit=track):
        day = view["day"]
        n = months[-1]
        r = view["roster"]
        scores = view["ranks"]
        dataset = view["matrix"]
        old = raw["rows"]
        require(set(dataset) == set(r["members"]) == set(scores), day + " ключи")
        require(n["complete"] == len(dataset) - len(r["incomplete"]), day + " полнота")
        require(
            all(
                (value is None) == (scores[k][field] is None)
                for k, row in dataset.items()
                for field, value in row["values"].items()
            ),
            day + " маски",
        )
        pending = {x["ticker"] for x in old if None in x["values"].values()}
        changed = 0
        if n["added"]:
            initial = h.ranks(old)
            for k, fields in initial.items():
                for field, rank in fields.items():
                    if rank is not None and rank != scores[k][field]:
                        changed += 1
        decisions.append(
            {
                "day": day,
                "start": view["history"][0]["day"],
                "end": view["history"][-1]["day"],
                "members": len(dataset),
                "entered": len(r["entered"]),
                "exited": len(r["exited"]),
                "incomplete_entries_before": len(pending.intersection(r["entered"])),
                "incomplete_entries_after": len(
                    set(r["incomplete"]).intersection(r["entered"])
                ),
                "filled": n["added"],
                "other_rank_changes": changed,
                "known_events": len(view["transitions"]),
            }
        )
        if day == h.FIRST:
            require(
                view["history"][0]["sources"]["relative_volume_20"] == "early",
                day + " AAPL",
            )
            require(
                "TEN-199612" in r["exited"] and "TEN-202211" in r["entered"],
                day + " TEN",
            )
            for k in sorted(dataset):
                v = dataset[k]
                prev = initial[k][PARK]
                now = scores[k][PARK]
                example.append(
                    {
                        "ticker": k,
                        "source": v["sources"][PARK],
                        "value": v["values"][PARK],
                        "before": prev,
                        "after": now,
                        "delta": now - prev if prev is not None else None,
                    }
                )
        if day in ("2012-11-30", "2012-12-31", h.LAST):
            for key, link in view["transitions"].items():
                if day != h.LAST and key != "CBE-201211":
                    continue
                event = link["event"]
                events.append(
                    {
                        "asof": day,
                        "ticker": key,
                        "last_seen": link["last_seen"],
                        "exit_day": link["exit_day"],
                        "effective": event["day"],
                        "state": event["state"],
                        "cash_claim": event.get("cash_claim", "UNKNOWN"),
                        "free_cash_delta": event.get("free_cash_delta", "UNKNOWN"),
                    }
                )
    require([r["state"] for r in events[:2]] == ["PENDING", "REPLACED"], "CBE")
    (after,) = tape.months(["2021-12-31"])
    day, b, e = after
    months.append(audit(day, b, e, h.enrich(b, e)))
    require(len(decisions) == 300 and len(months) == 384, "календарь")
    return months, decisions, example, events


def compare(months, control):
    require(len(control) == 120, "длина контроля S03")
    for item, c in zip(months[:120], control, strict=True):
        require(
            (item["day"], item["rows"]) == (c["signal_date"], int(c["member_rows"])),
            "состав S03",
        )
        for field in tape.FIELDS:
            expect = int(c["combined_" + field])
            require(
                item[field] == expect,
                f"{item['day']} {field} найдено {item[field]} ожидалось {expect}",
            )


def run(dest):
    months, decisions, example, events = collect()
    compare(months, tape.read(CONTROL))
    view = h.query(h.FIRST, "AAPL")
    open_row = view["history"][0]
    require(
        open_row["state"] == "FULL"
        and open_row["values"]["relative_volume_20"] == 0.17511563154382492,
        "начало окна",
    )
    first = next(x for x in example if x["ticker"] == FIRST_KEY)
    require(
        first["before"] is None
        and first["value"] == 0.2595090984582372
        and first["source"] == "early",
        "первый сигнал",
    )
    stats = {
        "panels": len(months),
        "signal_months": len(decisions),
        "source_check_months": 120,
        "decisions": {
            field: sum(row[field] for row in decisions)
            for field in (
                "members",
                "entered",
                "exited",
                "filled",
                "incomplete_entries_before",
                "incomplete_entries_after",
                "other_rank_changes",
            )
        },
        "impacted_signal_months": sum(r["filled"] > 0 for r in decisions),
        "first_signal": decisions[0],
        "first_window": {
            k: sum(r[k] for r in months[22:82])
            for k in ("rows", "old_complete", "complete", "added")
        },
        "all_months": {
            k: sum(r[k] for r in months)
            for k in ("rows", "old_complete", "complete", "added", "unknown")
        },
        "availability": "UNKNOWN",
        "trading": "STOP",
        "trained": False,
        "years_traded": 0,
    }
    dest.mkdir()
    csv_file(dest / "months.csv", months)
    csv_file(dest / "decisions.csv", decisions)
    csv_file(dest / "first_parkinson.csv", example)
    csv_file(dest / "events.csv", events)
    (dest / "aapl.json").write_text(json.dumps(open_row, indent=2) + "\n")
    (dest / "summary.json").write_text(json.dumps(stats, indent=2) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
