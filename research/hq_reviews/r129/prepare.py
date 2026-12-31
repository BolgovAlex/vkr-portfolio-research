"""Подготовка сигналов и исходов отдельно на общей шкале R129"""

import sys
from datetime import UTC, datetime
from hashlib import sha256
from itertools import pairwise
from math import isfinite
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r124.prepare import save, store
from r124.results.sol_4.api import enrich
from r126.results.sol_1.api import identify
from r128.results.sol_4.api import proxy
from r129 import feed

P = feed.previous
H = HERE.parent
LIMIT = datetime(2022, 1, 1, tzinfo=UTC)


def check(test, reason):
    if not test:
        raise ValueError(reason)


def form(frame):
    ids = identify(frame)
    rows = {}
    for r in enrich(frame["base"], frame["extra"]):
        k = r["ticker"]
        check(k not in rows and r["day"] == frame["day"], "Метка на старте")
        rows[k] = {
            **ids[k],
            "observed": r["observed"],
            "values": r["values"],
            "sources": r["sources"],
        }
    check(ids.keys() == rows.keys(), "Состав")
    return {"day": frame["day"], "members": rows}


def observation(item):
    value = item["value"]
    if value is None:
        return None, item["reason"]
    instant = item["available_at_utc"]
    if not instant or datetime.fromisoformat(instant) >= LIMIT:
        return None, "OUTSIDE"
    return value, item["reason"]


def resolve(old, new):
    s, e = old["day"], new["day"]
    check(new["start"] == s, "Несогласованный интервал")
    source = proxy(old, new, quarantine=True)
    by = {r["ticker"]: r for r in new["history"]}
    end = {r["ticker"] for r in new["base"]}
    check(len(by) == len(new["history"]), "Повтор")
    if e <= "2021-10-29":
        check(by.keys() == source.keys(), s)
    else:
        check(e in ("2021-11-30", "2021-12-31") and not by, e)
    rows = {}
    for k, item in sorted(source.items()):
        values = {}
        reasons = {}
        if k in by:
            h = by[k]
            check(
                h["start"] == s
                and h["end"] == e
                and (h["end_status"] == "OUTSIDE") == (k not in end),
                e,
            )
        for v in P.NAMES:
            if k in by:
                row = by[k]["estimates"][v]
                values[v], reasons[v] = row["value"], row["reason"]
            else:
                values[v], reasons[v] = None, "NOT_PREPARED"
        check(item["label_end_date"] == e, "Дата S02")
        values["s02"], reasons["s02"] = observation(item)
        check(
            all(
                value is None or (type(value) in (float, int) and isfinite(value))
                for value in values.values()
            ),
            "Нет конечного числа",
        )
        rows[k] = {"leaving": k not in end, "values": values, "reasons": reasons}
    return {"day": e, "start": s, "rows": rows}


def prepare(root, dest):
    check(not root.resolve().is_relative_to(H.parent.parent), "Входы только вне Git")
    for line in (HERE / "sources.sha256").read_text().splitlines():
        sig, name = line.split("  ", 1)
        check(sha256((H.parent.parent / name).read_bytes()).hexdigest() == sig, name)
    ref = {r["day"]: r for r in P.tape.read(H / "r126/acceptance/output/dates.csv")}
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    dest.mkdir(parents=True, exist_ok=False)
    origin = root.parent / "r128"
    summary = {}

    def signals():
        for f in P.frames(feed.LAST, origin, first=feed.FIRST, include=("funds",)):
            result = form(f)
            s = result["day"]
            members = result["members"]
            counts = {
                "members": len(members),
                "full_id": sum(feed.eligible(r, 11) for r in members.values()),
            }
            check(all(int(ref[s][key]) == v for key, v in counts.items()), s)
            summary[s] = {
                "day": s,
                **counts,
                "core": sum(feed.eligible(r) for r in members.values()),
            }
            yield result

    store(root, "signals", signals())
    check(tuple(summary) == feed.DAYS, "Даты старта")
    save(dest / "signals.csv", list(summary.values()))
    later = []

    def outcomes():
        for a, b in pairwise(
            P.frames(
                feed.END,
                origin,
                first=feed.FIRST,
                include=("funds", "history", "panel"),
            )
        ):
            result = resolve(a, b)
            rows = result["rows"]
            check(len(rows) == summary[a["day"]]["members"], "Численность")
            states = [x["values"] for x in rows.values()]
            later.append(
                {
                    "start": a["day"],
                    "end": b["day"],
                    "members": len(rows),
                    "exits": sum(x["leaving"] for x in rows.values()),
                    "any": sum(
                        any(v is not None for v in item.values()) for item in states
                    ),
                    **{
                        k: sum(item[k] is not None for item in states)
                        for k in feed.VERSIONS
                    },
                }
            )
            yield result

    store(root, "outcomes", outcomes())
    check(tuple(r["end"] for r in later) == feed.CALENDAR[1:], "Даты окончания")
    save(dest / "outcomes.csv", later)


if __name__ == "__main__":
    prepare(*(Path(x) for x in sys.argv[1:]))
