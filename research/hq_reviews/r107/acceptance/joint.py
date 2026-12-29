"""Совместная проверка месячных агрегатов и двух статических решений TEST"""

import csv
import json
import sys
from collections import Counter, defaultdict
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
S = spec_from_file_location("r107", HERE / "decision.py")
app = module_from_spec(S)
S.loader.exec_module(app)
d = app.d
read, need = d.read, d.check
ROOT = HERE.parent
R = ROOT / "results"


def save(path, rows):
    with path.open("x", encoding="utf-8", newline="") as f:
        out = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def table(role, filename, *keys):
    rows = read(R / role / "output" / (filename + ".csv"))
    idx = {tuple(r[k] for k in keys): r for r in rows}
    need(len(idx) == len(rows), "повтор " + filename)
    return idx


def match(r, **values):
    for k, v in values.items():
        need(r[k] == ("" if v is None else str(v)), "поле " + k)


def run_length(series, cut):
    return next((i for i, n in enumerate(reversed(series)) if n < cut), len(series))


def panel(out):
    x = read(ROOT / "shared/breadth.csv")
    refs = ROOT / "reference"
    end = read(refs / "terminal.csv")
    lost = read(refs / "changes.csv")
    flow = table("sol_3", "flows", "ym")
    need(len(end) == len(x) == len(flow) == 600 and len(lost) == 599, "охват")
    for i, r in enumerate(x):
        match(r, return_month=f"{1972 + i // 12}-{i % 12 + 1:02}")
        match(end[i], ym=r["ym"])
        if i == 599:
            need(not flow[r["ym"],]["next_ym"], "цензурирование")
            continue
        row = lost[i]
        n = x[i + 1]
        match(
            row,
            ym=r["ym"],
            retained=int(r["n1"]) - int(row["lost1"]),
            arrivals=int(n["new_seen"]) + int(n["back"]),
        )
        need(int(n["n1"]) == int(row["retained"]) + int(row["arrivals"]), "баланс")
        match(flow[r["ym"],], **row, next_ym=n["ym"])
    archive = table("sol_2", "survival", "years", "depth")
    entries = table("sol_3", "entries", "years")
    turnover = table("sol_3", "turnover", "years", "depth")
    breadth = table("sol_4", "breadth", "years", "depth")
    duration = table("sol_4", "duration", "years", "depth", "threshold", "scope")
    stats = []
    windows = read(refs / "windows.csv")
    need([w["years"] for w in windows] == ["25", "35", "40", "50"], "окна")
    for w in windows:
        y = w["years"]
        months = 12 * int(y)
        frame = x[-months:]
        pairs = lost[1 - months :]
        first = int(frame[0]["n1"])
        last = int(frame[-1]["n1"])
        inflow = sum(int(r["arrivals"]) for r in pairs)
        repeat = first + inflow - int(w["unique_ids"])
        reentry = sum(int(r["back"]) for r in frame[1:])
        match(w, first=first, last=last, both_ends=end[-months]["last1"])
        match(
            entries[y,],
            arrivals=inflow,
            departures=first + inflow - last,
            unique_keys=w["unique_ids"],
            present_every_month=w["always"],
            both_endpoints=w["both_ends"],
            returns_inside_window=repeat,
            returns_after_prehistory=reentry - repeat,
        )
        for k in ("1", "12", "61", "62"):
            levels = [int(r["n" + k]) for r in frame]
            size = sum(levels)
            terminal = sum(int(r["last" + k]) for r in end[-months:])
            exits = sum(int(r["lost" + k]) for r in pairs)
            lower = sum(
                max(0, v - int(r["members"]))
                for v, r in zip(levels, frame, strict=True)
            )
            match(archive[y, k], pairs=size, kept=terminal, lost=size - terminal)
            match(
                turnover[y, k], pairs=months - 1, at_start=size - levels[-1], lost=exits
            )
            match(
                breadth[y, k],
                months=months,
                pairs=size,
                minimum=min(levels),
                outside_lower=lower,
            )
            for cut in ("500", "1000", "2000"):
                span = run_length(levels, int(cut))
                match(
                    duration[y, k, cut, "WHOLE_WINDOW"],
                    qualifying_months_to_end=span,
                    full_calendar_years_to_end=span // 12,
                )
            stats.append(
                dict(
                    years=y,
                    depth=k,
                    months=months,
                    pairs=size,
                    minimum=min(levels),
                    lost_to_last_filter=size - terminal,
                    outside_lower=lower,
                    lost_at_next=exits,
                    next_base=size - levels[-1],
                    months_2000=span,
                )
            )
    save(out / "panel.csv", stats)


def exhaustive(p):
    rows = p["rows"]
    buys = {k: r["sent"] for k, r in rows.items() if r["sent"] > 0}
    sales = sorted(k for k, r in rows.items() if r["sent"] < 0)
    sets = [()]
    for k in sales:
        sets.extend([t + (k,) for t in sets])
    budgets = []
    for keys in sets:
        fill = buys | {k: rows[k]["sent"] for k in keys}
        g = d.position(p, fill, d.prices(p, fill))
        budgets.append((g["s80"], (g["s10"], g["issue"])))
    # Независимые минимумы по всем надмножествам обязательных строк
    for bit in range(len(sales)):
        for mask in range(len(sets)):
            if not (mask & 1 << bit):
                here = budgets[mask]
                other = budgets[mask | 1 << bit]
                budgets[mask] = (min(here[0], other[0]), min(here[1], other[1]))
    feasible = [
        (len(k), -a, k)
        for k, (a, (b, _)) in zip(sets, budgets, strict=True)
        if min(a, b) >= 0
    ]
    required = min(feasible)[2] if feasible else None
    a, (b, issue) = budgets[sets.index(required) if feasible else -1]
    status = "STOP" if required is None else "CONDITIONAL" if required else "FREE"
    return dict(status=status, required=required, s80=a, s10=b, issue=issue), len(sales)


def check_queue(p, mode, answer):
    prev = d.prefix(p, mode)
    need(answer["status"] == prev["status"], "статус очереди")
    if answer["status"] == "STOP":
        need(
            all(answer[c] is None for c in ("keep", "buys", "released")), "пустой STOP"
        )
        return 0
    chosen = answer["buys"]
    rows = p["rows"]
    need(
        all(0 < q <= rows[k]["sent"] for k, q in chosen.items())
        and sum(chosen.values()) == answer["keep"],
        "покупки",
    )
    early = {}
    for key in sorted(rows):
        limit = rows[key]["sent"]
        q = chosen.get(key, 0)
        if q < limit:
            larger = app.proposed(p, early | {key: q + 1})
            need(not d.ok(d.certified(larger, mode)), "лишняя доступная акция")
        if q:
            early[key] = q
    need(all(chosen.get(k, 0) >= q for k, q in prev["buys"].items()), "очередность")
    return answer["keep"] - prev["keep"]


def packages(out):
    conditions = table("astra", "confirmations", "model", "step")
    details = table("astra", "certificates", "model", "step")
    actions = table("sol_1", "allocation", "model", "step", "mode")
    lines = table("sol_1", "buys", "model", "step", "mode", "key")
    meta = read(d.INBOX / "packages.csv")
    raw = defaultdict(list)
    for r in read(d.INBOX / "signals.csv"):
        raw[r["model"], r["step"]].append(r)
    need(
        len(meta) == len(conditions) == len(details) == len(raw) == 1800
        and len(actions) == 3600,
        "счетчики пакетов",
    )
    totals = defaultdict(Counter)
    changes = []
    for row in meta:
        m, s = key = row["model"], row["step"]
        p = d.problem(row, raw.pop(key))
        response = app.decide(p)
        original, n = exhaustive(p)
        need(response["original"] == original, "перебор продаж")
        selected = original["required"]
        count = None if selected is None else len(selected)
        fixed = {name: original[name] for name in ("status", "s80", "s10", "issue")}
        match(conditions.pop(key), **fixed, required_count=count)
        cert = details.pop(key)
        match(cert, **fixed, sales=n)
        need(
            (json.loads(cert["required"]) if cert["required"] else None)
            == (list(selected) if selected is not None else None),
            "набор продаж",
        )
        for mode in ("I", "II"):
            a = response[mode]["action"]
            match(
                actions.pop((*key, mode)),
                **{k: a[k] for k in ("status", "keep", "released")},
            )
            delta = check_queue(p, mode, a)
            if a["buys"] is not None:
                for k, r in p["rows"].items():
                    if k in a["buys"]:
                        q = a["buys"][k]
                        match(
                            lines.pop((*key, mode, k)),
                            sent=r["sent"],
                            keep=q,
                            reserve_micro=q * r["limit"] * 10003,
                        )
            c = totals[m, mode]
            c.update(
                {
                    "masks": 1 << n,
                    original["status"]: 1,
                    "proper": int(count is not None and 0 < count < n),
                    "one": int(count == 1),
                    "rule_" + a["status"]: 1,
                    "more": int(delta > 0),
                    "added": delta,
                }
            )
            if delta:
                changes.append(
                    dict(
                        model=m,
                        step=s,
                        mode=mode,
                        retained=a["keep"],
                        prefix=a["keep"] - delta,
                        added=delta,
                    )
                )
    need(not any((conditions, details, actions, lines, raw)), "лишние ключи")
    save(out / "extra.csv", changes)
    cols = "masks FREE CONDITIONAL STOP proper one rule_FULL rule_CUT rule_STOP more added".split()
    save(
        out / "decisions.csv",
        [
            dict(model=m, mode=t, **{k: c[k] for k in cols})
            for (m, t), c in totals.items()
        ],
    )


if __name__ == "__main__":
    dest = Path(sys.argv[1])
    dest.mkdir()
    panel(dest)
    packages(dest)
    print("MATCH R107 panel 600, TEST 1800")
