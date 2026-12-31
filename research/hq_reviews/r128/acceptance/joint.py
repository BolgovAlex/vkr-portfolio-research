"""R128. Исход по метке старта и перенос права через общее закрытие"""

import csv
import json
import sys
from collections import Counter, defaultdict, deque
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r126.results.astra.api import assess
from r127.results.astra.api import examples
from r128 import feed
from r128.results.astra.api import classify
from r128.results.astra.measures import Sample
from r128.results.sol_1.api import bridge
from r128.results.sol_2.api import carry
from r128.results.sol_3.api import rights
from r128.results.sol_4.api import proxy

MODES = ("base", "gaps", "all")


def require(ok, where):
    if not ok:
        raise ValueError(where)


def table(name, field, **filters):
    data = feed.tape.read(HERE.parent / "results" / name)
    rows = [r for r in data if all(r[k] == v for k, v in filters.items())]
    by = {r[field]: r for r in rows}
    require(len(by) == len(rows), name)
    return by


def compare(reference, observed, names):
    for field in names.split():
        require(
            str(observed[field]) == reference[field],
            (field, reference[field], observed[field]),
        )


def stats(ex, extra):
    """Единственное наблюдение на ключ, несколько версий могут только уточнить или оспорить знак"""
    base = classify(ex)
    require(set(base) == set(extra), "Не совпал состав")
    gains = {
        k: r
        for k, r in extra.items()
        if r["value"] is not None and not base[k]["known"]
    }
    labels = {"base": base, "gaps": classify(ex, gains), "all": classify(ex, extra)}
    c = Counter(
        members=len(base),
        gain=len(gains),
        gain_exits=sum(base[k]["leaving"] for k in gains),
        sources=sum(v["value"] is not None for v in extra.values()),
    )
    for key, b in base.items():
        if not (b["full"] and b["identified"]):
            continue
        c["n"] += 1
        for mode, rows in labels.items():
            r = rows[key]
            if not r["known"]:
                category = "missing"
            elif r["sign"] is None:
                category = "conflict"
            else:
                category = {-1: "negative", 0: "zero", 1: "positive"}[r["sign"]]
            c[mode + "_" + category] += 1
    return c


def pair(previous, current):
    ex = examples(previous, current, feed.sessions(previous["day"]))
    extra = proxy(previous, current)
    stamps = [
        datetime.fromisoformat(r["available_at_utc"])
        for r in extra.values()
        if r["value"] is not None
    ]
    last = (
        {"label_end_date": current["day"], "available_at_utc": max(stamps).isoformat()}
        if stamps
        else None
    )
    return ex, extra, last, stats(ex, extra)


def cutoff(p, signal, stamp):
    ex, extra, last, counts = p
    if not last or feed.usable_at(last, signal, stamp):
        return counts
    filtered = {
        k: r
        if r["value"] is not None and feed.usable_at(r, signal, stamp)
        else {"value": None}
        for k, r in extra.items()
    }
    return stats(ex, filtered)


def sample(c, mode):
    return Sample(
        *(
            c[mode + "_" + k]
            for k in ("positive", "zero", "negative", "missing", "conflict")
        )
    )


def window(history, frame, reference, sol):
    t = frame["day"]
    require(
        len(history) == 60
        and history[0][0] == reference["start"]
        and history[-1][1] == reference["end"] < t,
        t,
    )
    c = Counter()
    for _, _, p in history:
        c.update(cutoff(p, t, frame["decision_at"]))
    compare(
        sol,
        {
            "gain": c["gain"],
            "known": c["sources"],
            "members": c["members"],
            "exit_gain": c["gain_exits"],
        },
        "gain known members exit_gain",
    )
    out = {"day": t, "members": c["members"], "gain": c["gain"], "n": c["n"]}
    for m in MODES:
        s = sample(c, m)
        require(s.n == c["n"], t)
        out.update(s.record(m + "_"))
    compare(
        reference,
        sample(c, "base").record(),
        "n usable positive zero negative missing conflict status",
    )
    return out


def segment(frame, later):
    old, new = frame["start"], frame["day"]
    days = list(frame["span"][1:])
    rows = list(frame["nominal"])
    acts = list(frame["actions"])
    if later is not None:
        require(later["start"] == new, new)
        edge = later["span"][1]
        days.append(edge)
        rows.extend(r for r in later["nominal"] if r["date"] == edge)
        acts.extend(r for r in later["actions"] if r["day"] == edge)
    else:
        require(new == feed.END, "Нет следующей сессии")
    grouped = defaultdict(list)
    for r in rows:
        if r["anchor"] in (old, new) and old < r["date"] <= days[-1]:
            grouped[r["security_id"]].append(r)
    return days, grouped, acts


def holder(units, claims, complete):
    """Проверка старого количества не требует новой позиции"""
    if not complete:
        return "calendar_gap"
    old = units["old_holder_multiplier"]
    right = claims["old_quantity"] if claims["basis"] == "OK" else None
    if old is None:
        return "rights_only" if right is not None else "unknown"
    if right is None:
        return "carry_only"
    return "same" if old == right else "conflict"


def joint_status(units, claims, complete):
    """Пробел календаря ограничивает перенос, пропуск цены не аннулирует само начисление"""
    count = units["quantity_ok"] is True and holder(units, claims, complete) == "same"
    value = count and units["value_ok"] is True and units["old_full_price_path"] is True
    events = [e for e in claims["events"] if e["ownership"] == "OLD_HOLDER"]
    conditions = claims["cash_terms_unresolved"] == [] and all(
        (
            e["kind"] == "dividend"
            and e["amount_usd"] is not None
            and e["payable_on"] is not None
        )
        or (e["kind"] == "distribution" and e["stock_entitlement"] is not None)
        or (e["kind"] == "split" and e["reason"] == "SPLIT_CONFIRMED")
        for e in events
    )
    return count, value, value and conditions


def account(prev, frame, later):
    old, new = prev["day"], frame["day"]
    days, grouped, actions = segment(frame, later)
    edge = days[-1]
    links = bridge(prev, frame)
    scored = assess(prev, feed.sessions(old))
    linked = {
        r["cusip"]
        for r in links.values()
        if r["price"] is not None and "cusip" in r["matched_on"]
    }
    headers = [
        "members",
        "full_id",
        "confirmed",
        "priced",
        "cusip_priced_continuous",
        "paths",
        "shared",
        "calendar_gaps",
        "quantity_ok",
        "valuation_equal",
        "valuation_different",
        "holder_same",
        "holder_unknown",
        "holder_calendar_gap",
        "holder_conflict",
        "holder_rights_only",
        "holder_carry_only",
        "one_sided",
        "one_sided_same",
        "one_sided_price",
        "r128_basis_paths",
        "r128_cash_terms_paths",
        "shared_cash_rights",
        "joint_quantity",
        "joint_price",
        "joint_terms",
    ]
    out = {k: 0 for k in headers}
    out.update(
        members=len(links),
        full_id=sum(
            scored[k]["complete"]
            and (r["cusip"] is not None or r["permno"] is not None)
            for k, r in links.items()
        ),
        confirmed=sum(r["state"] in ("SAME", "RENAMED") for r in links.values()),
        priced=sum(r["price"] is not None for r in links.values()),
        cusip_priced_continuous=len(linked),
    )
    ok = set()
    for sid, rows in grouped.items():
        left = {r["date"] for r in rows if r["anchor"] == old and r["kind"] == "path"}
        if not any(r["anchor"] == old for r in rows):
            continue
        out["paths"] += 1
        complete = left == set(days)
        out["calendar_gaps"] += not complete
        shared = edge in left and any(r["anchor"] == new for r in rows)
        out["shared"] += shared
        units = carry(old, new, sid, edge, rows, actions)
        claims = rights(old, new, sid, edge, rows, actions, expected_days=days)
        require(
            claims["spendable"]
            == claims["actual_receipt"]
            == units["delivery"]
            == "UNKNOWN",
            old,
        )
        previous_state = holder(units, claims, complete)
        out["holder_" + previous_state] += 1
        if not shared:
            out["one_sided"] += 1
            out["one_sided_same"] += previous_state == "same"
            out["one_sided_price"] += units["old_price"] is not None
        out["quantity_ok"] += complete and units["quantity_ok"] is True
        out["valuation_equal"] += complete and units["value_ok"] is True
        out["valuation_different"] += complete and units["value_ok"] is False
        out["r128_basis_paths"] += not complete or claims["basis"] != "OK"
        out["r128_cash_terms_paths"] += bool(claims["cash_terms_unresolved"])
        out["shared_cash_rights"] += sum(
            shared
            and e["ownership"] == "OLD_HOLDER"
            and e["kind"] == "dividend"
            and e["day"] == edge
            and e["amount_usd"] is not None
            for e in claims["events"]
        )
        if sid not in linked or not shared:
            continue
        count, value, terms = joint_status(units, claims, complete)
        out["joint_quantity"] += count
        out["joint_price"] += value
        out["joint_terms"] += terms
        if terms:
            ok.add(sid)
    return {"signal": old, "end": new, "edge": edge, **out}, ok


def advance(ages, eligible):
    new = {k: ages.get(k, 0) + 1 for k in eligible}
    ranks = sorted(new.values(), reverse=True)
    return new, ranks[7] if len(ranks) >= 8 else 0


def save(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root):
    a = table("astra/output/windows.csv", "asof", series="consensus", screen="full_id")
    b = table("sol_1/output/months.csv", "signal")
    c = table("sol_2/output/boundaries.csv", "old")
    d = table("sol_3/output/monthly.csv", "signal")
    e = table("sol_4/output/windows.csv", "day", variant="QUARANTINE")
    q = deque(maxlen=60)
    past = []
    windows = []
    links = []
    ages = {}
    frames = iter(feed.frames(feed.END, root, first="1991-11-29", include=feed.STREAMS))
    prev, frame = next(frames), next(frames)
    while True:
        t = frame["day"]
        if feed.FIRST <= t <= feed.LAST:
            windows.append(window(q, frame, a[t], e[t]))
        if frame["history"]:
            item = pair(prev, frame)
            counts = item[-1]
            q.append((prev["day"], t, item))
            past.append(
                {
                    "start": prev["day"],
                    "end": t,
                    **{
                        k: counts[k]
                        for k in ("members", "gain", "gain_exits", "sources", "n")
                    },
                    **{
                        m + "_" + k: v
                        for m in MODES
                        for k, v in sample(counts, m).record().items()
                    },
                }
            )
        after = next(frames, None)
        s = prev["day"]
        if s >= feed.FIRST:
            row, keys = account(prev, frame, after)
            compare(b[s], row, "members confirmed priced cusip_priced_continuous")
            compare(c[s], row, "shared quantity_ok valuation_equal valuation_different")
            compare(
                d[s],
                row,
                "paths calendar_gaps r128_basis_paths r128_cash_terms_paths shared_cash_rights",
            )
            require(
                row["end"] == b[s]["end"]
                and row["edge"] == c[s]["day"] == d[s]["bridge"],
                s,
            )
            ages, row["fixed8"] = advance(ages, keys)
            links.append(row)
        if after is None:
            break
        prev, frame = frame, after
    require(len(past) == 359 and len(links) == len(windows) == 300, "Длины")
    return past, windows, links


def summary(past, windows, links):
    best = max(links, key=lambda x: x["fixed8"])
    start = (
        links[links.index(best) + 1 - best["fixed8"]]["signal"]
        if best["fixed8"]
        else None
    )
    cols = [
        "members",
        "paths",
        "shared",
        "quantity_ok",
        "valuation_equal",
        "valuation_different",
        "holder_same",
        "holder_unknown",
        "holder_calendar_gap",
        "holder_conflict",
        "holder_rights_only",
        "holder_carry_only",
        "one_sided",
        "one_sided_same",
        "one_sided_price",
        "r128_basis_paths",
        "r128_cash_terms_paths",
        "shared_cash_rights",
        "cusip_priced_continuous",
        "joint_quantity",
        "joint_price",
        "joint_terms",
    ]
    return {
        "history": {
            k: sum(r[k] for r in past)
            for k in [
                "members",
                "gain",
                "gain_exits",
                "sources",
                "n",
                "base_usable",
                "gaps_usable",
                "all_usable",
                "base_conflict",
                "all_conflict",
            ]
        },
        "windows": {m: dict(Counter(r[m + "_status"] for r in windows)) for m in MODES},
        "changes": {
            m: sum(r["base_status"] != r[m + "_status"] for r in windows)
            for m in ("all", "gaps")
        },
        "carry": {k: sum(r[k] for r in links) for k in cols},
        "thin_signals": sum(r["full_id"] < 8 for r in links),
        "shortfall": sum(max(0, 8 - r["full_id"]) for r in links),
        "fixed8": {
            "length": best["fixed8"],
            "start": start,
            "last_edge": best["edge"] if start else None,
        },
        "delivery": "UNKNOWN",
        "spendable": "UNKNOWN",
        "broad_market_years": 0,
    }


if __name__ == "__main__":
    dest, root = map(Path, sys.argv[1:])
    require(not dest.exists(), "Укажите новый каталог")
    tables = run(root)
    result = summary(*tables)
    dest.mkdir()
    for name, rows in zip(("months", "windows", "transfer"), tables, strict=True):
        save(dest / (name + ".csv"), rows)
    (dest / "summary.json").write_text(
        json.dumps(result, sort_keys=True, indent=2) + "\n"
    )
