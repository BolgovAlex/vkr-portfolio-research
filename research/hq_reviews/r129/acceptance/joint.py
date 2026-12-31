"""R129. Проверка стыков решений, исходов, целых количеств и календаря"""

import csv
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r129 import feed
from r129.results.astra.api import initial, step
from r129.results.sol_1.api import weights
from r129.results.sol_2.api import lots, snapshot
from r129.results.sol_3.api import SessionCalendar, schedule
from r129.results.sol_4.api import evaluate

MODES = ("ALL", "CORE", "FULL", "FILL")
BASE = 100000
CAP = F(4, 5)


def check(test, *context):
    if not test:
        raise ValueError(context)


def index(path, *keys):
    with (HERE.parent / "results" / (path + ".csv")).open(encoding="utf-8") as f:
        rows = {}
        for r in csv.DictReader(f):
            k = tuple(r[x] for x in keys)
            check(k not in rows, path, k)
            rows[k] = r
        return rows


def compare(row, **values):
    for k, v in values.items():
        check(str(v) == row[k], k, str(v), row[k])


def decide(signal, state):
    members = signal["members"]
    view = snapshot(signal)
    day = signal["day"]
    filled, state = step(signal, state)
    check(
        view["day"] == day
        and view["members"].keys() == members.keys() == filled.keys(),
        day,
    )
    sets = {"ALL": set(members), "CORE": set(), "FULL": set(), "FILL": set()}
    for key, m in members.items():
        for mode, n in (("CORE", 8), ("FULL", 11)):
            good = feed.eligible(m, n)
            check(good == view["members"][key][mode.lower()], day, mode)
            if good:
                sets[mode].add(key)
        new = filled[key]
        for field, v in m["values"].items():
            if v is not None:
                check(new["values"][field] == v, day, field)
        if new["ready"]:
            check(all(new["values"][x] is not None for x in feed.FIELDS), day)
            sets["FILL"].add(key)
    check(sets["FULL"] <= sets["FILL"] <= sets["CORE"], day)
    plans = {}
    for mode, selected in sets.items():
        p = weights(signal, mode, fill=filled if mode == "FILL" else None)
        target = min(F(1, 10), CAP / len(selected)) if selected else F(0)
        check(
            p["weights"] == {k: target if k in selected else 0 for k in members},
            day,
            mode,
        )
        check(
            p["day"] == day
            and p["cash"] == 1 - len(selected) * target
            and p["status"] == ("OK" if selected else "EMPTY"),
            day,
            mode,
        )
        plans[mode] = p
    return state, sets, plans


def timing(record, end):
    check(record["spendable"] == "UNKNOWN", end)
    if record["day"] > end:
        return "shared"
    if record["first_session"] is not None:
        return "pending" if record["first_session"] > end else "elapsed"
    if (
        "PAYMENT_OUTSIDE_WINDOW" in record["reason"].split("|")
        or (record["payable_on"] or "") > feed.END
    ):
        return "pending"
    return "unknown"


def claims(frame, nxt, cal, positions):
    s, e = frame["start"], frame["day"]
    days = list(cal.days[positions[s] + 1 : positions[e] + 1])
    check([s] + days == list(frame["span"]), s)
    group = defaultdict(list)
    actions = []
    valid = set(days)
    for r in frame["nominal"]:
        if r["anchor"] == s and r["date"] in valid:
            group[r["security_id"]].append(r)
    actions.extend(r for r in frame["actions"] if r["day"] in valid)
    if nxt:
        edge = cal.days[positions[e] + 1]
        check(list(nxt["span"][:2]) == [e, edge], e)
        days.append(edge)
        actions.extend(r for r in nxt["actions"] if r["day"] == edge)
        more = defaultdict(list)
        for r in nxt["nominal"]:
            if r["anchor"] in (s, e) and r["date"] == edge:
                target = group if r["anchor"] == s else more
                target[r["security_id"]].append(r)
        for sid in group:
            group[sid].extend(more[sid])
    else:
        check(e == feed.END, e)
    return {
        sid: Counter(
            timing(c, e) for c in schedule(s, e, sid, days, rows, actions, cal)
        )
        for sid, rows in group.items()
    }


def decompose(w, by_key):
    out = Counter()
    check(w.keys() == by_key.keys(), "keys")
    for k, a in w.items():
        line = by_key[k]
        p, q, r = line["price"], line["quantity"], line["residual"]
        if not a:
            check(q == 0 and r == 0, "zero")
        elif p is None:
            check(q is None and r is None, "unknown")
            out["missing"] += 1
            out["unknown"] += a
        else:
            check(
                p > 0
                and type(q) is int
                and q >= 0
                and 0 <= r < p
                and q * p + r == a * BASE,
                "lots",
            )
            out["zero"] += q == 0
            out["priced"] += 1
            out["whole"] += F(p) * q / BASE
            out["rounding"] += F(r) / BASE
    check(out["whole"] + out["rounding"] + out["unknown"] == sum(w.values()), "budget")
    return out


def write(path, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def add_intersection(extra, records, sid):
    check(sid and sid in records, "unmatched old path")
    claims = records[sid]
    extra["paths"] += 1
    extra["with_record"] += bool(claims.total())
    for name in ("pending", "unknown", "elapsed", "shared"):
        extra["claim_" + name] += claims[name]


def validate_total(t):
    check(
        t["late_dates"] > 0
        and t["unknown"] + t["rounding"] + t["whole"]
        == t["late_equity"]
        <= CAP * t["late_dates"],
        "allocation",
    )
    check(0 <= t["no_version"] <= 300 * CAP, "coverage")


def run(dest, root):
    ast = index("astra/output/dates", "day")
    sol1 = index("sol_1/output/months", "day", "mode")
    sol2 = index("sol_2/output/dates", "day")
    sol3 = index("sol_3/output/cohorts", "signal", "delay_sessions")
    coverage = index("sol_4/output/coverage", "start", "mode")
    series = index("sol_4/output/months", "start", "mode", "version")
    cal = SessionCalendar(feed.sessions(feed.END))
    positions = {d: i for i, d in enumerate(cal.days)}
    state = initial()
    outcomes = iter(feed.outcomes(root))
    accounts = iter(feed.accounts(root))
    before, after = [], []
    totals = {mode: Counter() for mode in MODES}
    extra = Counter()
    rights = Counter()
    nxt = None
    for i, signal in enumerate(feed.signals(root)):
        day, end = feed.CALENDAR[i : i + 2]
        check(day == signal["day"], day)
        state, sets, plans = decide(signal, state)
        added = sets["FILL"] - sets["FULL"]
        compare(
            ast[day,],
            members=len(sets["ALL"]),
            core=len(sets["CORE"]),
            full=len(sets["FULL"]),
            fill=len(sets["FILL"]),
            restored=len(added),
        )
        for mode, p in plans.items():
            row = {
                "day": day,
                "mode": mode,
                "status": p["status"],
                "members": len(sets["ALL"]),
                "eligible": len(sets[mode]),
                "stock": 1 - p["cash"],
                "cash": p["cash"],
            }
            if mode != "FILL":
                compare(sol1[day, mode], **row)
            before.append(row)
        outcome = next(outcomes)
        frame = nxt if nxt is not None else next(accounts)
        nxt = next(accounts, None)
        for pair in (outcome, frame):
            check((pair["start"], pair["day"]) == (day, end), day)
        records = claims(frame, nxt, cal, positions)
        dates = sol2[day,]
        late = dates["s04_on_signal"] == "True"
        check(late == bool(records), day, "s04")
        compare(dates, core=len(sets["CORE"]), full=len(sets["FULL"]), end=end)
        events = sum(records.values(), Counter())
        ctl = sol3[day, "0"]
        compare(ctl, paths=len(records), next_decision=end)
        if records:
            compare(
                ctl,
                claims=events.total(),
                accrued_by_decision=events.total() - events["shared"],
                pending_at_decision=events["pending"],
                unknown_schedule_at_decision=events["unknown"],
                plan_elapsed_at_decision=events["elapsed"],
            )
            rights.update(events)
        else:
            compare(ctl, claims="UNKNOWN")
        for mode, p in plans.items():
            w = p["weights"]
            equity = 1 - p["cash"]
            t = totals[mode]
            estimate = evaluate(signal, w, outcome)
            capacity = lots(signal, w, frame)
            parts = decompose(w, capacity)
            known = estimate["coverage"]["any_weight"]
            check(0 <= known <= equity, day)
            if mode in ("CORE", "ALL"):
                compare(coverage[day, mode], **estimate["coverage"])
            if mode == "CORE":
                compare(
                    dates,
                    priced=parts["priced"],
                    missing_price=parts["missing"],
                    zero_by_rounding=parts["zero"],
                )
                for key, field in (
                    ("unknown", "missing_price_weight"),
                    ("whole", "whole_quantity_weight"),
                    ("rounding", "rounding_weight"),
                ):
                    check(
                        abs(parts[key] - F(dates[field])) <= F(1, 2 * 10**9), day, key
                    )
            row = {
                "day": day,
                "end": end,
                "mode": mode,
                "any_weight": known,
                "no_version": equity - known,
                "priced": parts["priced"],
                "missing_price": parts["missing"],
                "zero_quantity": parts["zero"],
                "unpriced_weight": parts["unknown"],
            }
            t.update(
                {
                    "selected": len(sets[mode]),
                    "at_cap": equity == CAP,
                    "all_covered": known == equity and equity > 0,
                    "no_version": equity - known,
                    "late_dates": late,
                }
            )
            for version in ("snapshot", "s02"):
                v = estimate[version]
                check(
                    v["known_weight"] + v["unknown_weight"] == equity
                    and v["known_weight"] <= known
                    and (v["exact"] is None) == bool(v["unknown_weight"]),
                    day,
                    version,
                )
                if mode in ("CORE", "ALL"):
                    compare(
                        series[day, mode, version],
                        **{
                            k: v[k]
                            for k in (
                                "known_weight",
                                "unknown_weight",
                                "exit_unknown_weight",
                            )
                        },
                    )
                row[version + "_unknown"] = v["unknown_weight"]
                row[version + "_exits"] = v["exit_unknown_weight"]
                t[version + "_complete"] += v["unknown_weight"] == 0 and equity > 0
                t[version + "_partial"] += (
                    v["known_weight"] > 0 and v["unknown_weight"] > 0
                )
                t[version + "_strict_flip"] += (
                    v["flat"] is not None and v["flat"] * v["exit_loss"] < 0
                )
            if late:
                positive = [
                    signal["members"][k]["cusip"]
                    for k, b in capacity.items()
                    if (b["quantity"] or 0) > 0
                ]
                check(
                    len(set(positive)) == len(positive)
                    and set(positive) <= records.keys(),
                    day,
                    "sid",
                )
                for sid in positive:
                    t.update({"claim_" + k: v for k, v in records[sid].items()})
                for name in ("unknown", "rounding", "whole"):
                    t[name] += parts[name]
                t["late_equity"] += equity
                t["late_positive"] += len(positive)
                t["rounding_gt_unpriced"] += parts["rounding"] > parts["unknown"]
            if mode == "FILL":
                extra["dates"] += bool(added)
                for k in added:
                    any_known = any(
                        x is not None for x in outcome["rows"][k]["values"].values()
                    )
                    priced = capacity[k]["price"] is not None
                    whole = (capacity[k]["quantity"] or 0) > 0
                    if whole and any_known:
                        add_intersection(extra, records, signal["members"][k]["cusip"])
                    extra.update(
                        {
                            "added": 1,
                            "late": late,
                            "any_known": any_known,
                            "priced": priced,
                            "whole": whole,
                            "both": whole and any_known,
                        }
                    )
            after.append(row)
    check(
        len(before) == len(after) == 4 * 300
        and nxt is None
        and next(outcomes, None) is None,
        "length",
    )
    check(extra["paths"] == extra["both"], "claims on additions")
    for t in totals.values():
        validate_total(t)
        t["unpriced"] = t.pop("unknown", 0)
        for k in ("unpriced", "rounding", "whole", "late_equity", "no_version"):
            t[k] = round(
                float(t[k] / (F(300) if k == "no_version" else F(t["late_dates"]))), 10
            )
    dest.mkdir(parents=True, exist_ok=False)
    write(dest / "before.csv", before)
    write(dest / "after.csv", after)
    (dest / "summary.json").write_text(
        json.dumps(
            {"modes": totals, "extra": extra, "rights": rights},
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
