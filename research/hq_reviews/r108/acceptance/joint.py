"""Совместная проверка месячных агрегатов и бюджетов подтверждений TEST"""

import csv
import json
import sys
from collections import Counter, defaultdict
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
S = spec_from_file_location("r108", HERE / "decision.py")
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
    x = read(ROOT / "shared/months.csv")
    ref = ROOT / "reference"
    counts = read(ref / "groups.csv")
    flow = read(ref / "changes.csv")
    last = read(ref / "terminal.csv")
    need(
        len(x) == len(last) == 600 and len(counts) == 7200 and len(flow) == 599, "охват"
    )
    hist = table("sol_2", "history", "years", "field")
    filtered = table("sol_2", "terminal", "years", "field")
    span = table("sol_2", "thresholds", "years", "field", "threshold")
    summary = table("sol_3", "transitions", "years")
    lines = table("sol_3", "flows", "signal")
    bound = table("sol_3", "baskets", "years", "held")
    groups = table("sol_4", "groups", "years", "exchange", "size")
    gap = table("sol_4", "monthly", "signal", "scope")
    switches = table("sol_4", "thresholds", "years", "scope", "threshold")
    cross = []
    keys = ("n", "positive", "full", "signed", "gap1", "gap2_5", "gap6plus")
    for i, r in enumerate(x):
        match(r, return_month=f"{1972 + i // 12}-{i % 12 + 1:02}", status="OK")
        match(last[i], signal=r["signal"])
        month = counts[12 * i : 12 * i + 12]
        for c in month:
            match(c, signal=r["signal"])
        totals = {k: sum(int(c[k]) for c in month) for k in keys}
        match(r, **totals)
        match(
            gap[r["signal"], "ALL"],
            **totals,
            quote_gain=totals["signed"] - totals["full"],
        )
        if i < 599:
            f = flow[i]
            match(f, signal=r["signal"], next_signal=x[i + 1]["signal"])
            match(
                lines.pop(
                    (r["signal"],),
                ),
                initial_full=r["full"],
                next_full=x[i + 1]["full"],
                **{k: v for k, v in f.items() if k.startswith("full_")},
            )
            need(
                sum(
                    int(f["full_" + k])
                    for k in ("kept", "absent", "broken", "unknown", "excluded")
                )
                == totals["full"],
                "разбиение",
            )
    match(
        lines.pop((x[-1]["signal"],)),
        status="OUTSIDE_DECISION_WINDOW",
        next_signal="",
        full_kept="",
        initial_full=x[-1]["full"],
    )
    need(not lines, "лишняя пара")
    for w in read(ref / "windows.csv"):
        y = w["years"]
        months = int(y) * 12
        frame = x[-months:]
        transitions = flow[1 - months :]
        for field in ("n", "positive", "tail21", "tail63", "tail126", "full", "signed"):
            data = [int(r[field]) for r in frame]
            match(
                hist[y, field],
                months=months,
                pairs=sum(data),
                minimum=min(data),
                first_min_signal=frame[data.index(min(data))]["signal"],
            )
            for cut in (500, 1000, 2000, 2500, 3000):
                width = run_length(data, cut)
                match(
                    span[y, field, str(cut)],
                    ending_months=width,
                    ending_full_years=width // 12,
                    after_reserve_ending_months=min(months - 60, width),
                    ending_after_training_months=max(width - 60, 0),
                )
            if field in ("n", "positive", "full"):
                tag = "kept" if field == "n" else field + "_kept"
                kept = sum(int(r[tag]) for r in last[-months:])
                match(
                    filtered[y, field],
                    pairs=sum(data),
                    kept=kept,
                    lost=sum(data) - kept,
                )
        for t in (1000, 2000, 3000):
            changed = sum(int(r["full"]) < t <= int(r["signed"]) for r in frame)
            match(
                switches[y, "ALL", str(t)],
                switch_months_lower=changed,
                switch_months_upper=changed,
            )
        group_totals = defaultdict(Counter)
        for g in counts[-12 * months :]:
            group_totals[g["exchange"], g["size"]].update({k: int(g[k]) for k in keys})
        need(len(group_totals) == 12, "корзины")
        for category, vals in group_totals.items():
            match(groups.pop((y, *category)), months=months, **vals)
        initial = sum(int(r["full"]) for r in frame[:-1])
        sums = {
            k: sum(int(f[k]) for f in transitions)
            for k in transitions[0]
            if k.startswith("full_")
        }
        match(summary[y,], transitions=months - 1, initial_full=initial, **sums)
        for held in (8, 16, 50, 100):
            lower = upper = 0
            for r, f in zip(frame[:-1], transitions, strict=True):
                n, bad = int(r["full"]), int(f["full_no_positive"])
                need(n >= held and bad <= n, "вместимость")
                lower += max(held + bad - n, 0)
                upper += min(held, bad)
            match(
                bound[y, str(held)],
                no_positive_sum_lower=lower,
                no_positive_sum_upper=upper,
            )
        warmup = x[-months - 60 : -months]
        cross.append(
            dict(
                years=y,
                first_month=frame[0]["return_month"],
                months=months,
                raw_candidates=w["unique_ids"],
                minimum_n=hist[y, "n"]["minimum"],
                minimum_full=hist[y, "full"]["minimum"],
                ever_full=w["ever_full"],
                always_full=w["always_full"],
                full_pairs=hist[y, "full"]["pairs"],
                full_lost_last=filtered[y, "full"]["lost"],
                warmup_prior_months=len(warmup),
                warmup_min_full=min((int(r["full"]) for r in warmup), default=""),
                after_internal_60=months // 12 - 5,
                initial_full=initial,
                **sums,
            )
        )
    need(not groups and len(cross) == 4, "окна")
    save(out / "history.csv", cross)


def envelopes(p):
    rows = p["rows"]
    sale = sorted(k for k, r in rows.items() if r["sent"] < 0)
    buy = sorted(k for k, r in rows.items() if r["sent"] > 0)
    sets = [()]
    for k in sale:
        sets.extend([t + (k,) for t in sets])
    # Сначала только продажи. Проверяем каждое подмножество и крайние исполнения
    start = {k: r["old"] * r["mark"] * 10000 for k, r in rows.items()}
    risk = []
    for keys in sets:
        proceeds = sum(-rows[k]["sent"] * rows[k]["limit"] * 9997 for k in keys)
        left = start.copy()
        for k in keys:
            left[k] += rows[k]["sent"] * rows[k]["mark"] * 10000
        nav = p["opening"] + proceeds + sum(left.values())
        risk.append(
            [
                8 * nav - 10 * sum(left.values()),
                *[nav - 10 * left[k] for k in sorted(left)],
            ]
        )
    # Независимые минимумы по всем надмножествам, включая все возможные отказы
    for bit in range(len(sale)):
        for mask, a in enumerate(risk):
            if not mask & (1 << bit):
                risk[mask] = list(map(min, a, risk[mask | (1 << bit)]))
    labels = sorted(start)
    costs = []
    for k in buy:
        row = rows[k]
        asset = row["mark"] * 10000
        loss = row["limit"] * 10003 - asset
        costs.append(
            (
                row["sent"],
                [
                    8 * loss + 10 * asset,
                    *[loss + 10 * asset * (i == k) for i in labels],
                ],
            )
        )
    candidates = {}
    for keys, margins in zip(sets, risk, strict=True):
        if min(margins) < 0:
            continue
        quantities = []
        for n, unit in costs:
            q = min(n, *(v // u for v, u in zip(margins, unit, strict=True)))
            margins = [v - q * u for v, u in zip(margins, unit, strict=True)]
            quantities.append(q)
        tail = min(zip(margins[1:], labels, strict=True))
        candidates[keys] = (tuple(quantities), margins[0], *tail)
    rank = sorted(sale, key=lambda k: (rows[k]["sent"] * rows[k]["mark"], k))
    return candidates, buy, rank


def winner(candidates, k):
    feasible = [keys for keys in candidates if len(keys) <= k]
    if not feasible:
        return None
    return min(
        feasible,
        key=lambda keys: (
            tuple(-q for q in candidates[keys][0]),
            len(keys),
            -candidates[keys][1],
            keys,
        ),
    )


def verify(p, answer, keys, candidates, buy):
    if keys is None or keys not in candidates:
        need(
            answer
            == dict(status="STOP", required=None, keep=None, released=None, buys=None),
            "ожидался STOP",
        )
        return
    q, s80, s10, issue = candidates[keys]
    buys = {i: v for i, v in zip(buy, q, strict=True) if v}
    status = (
        "FULL"
        if all(n == p["rows"][k]["sent"] for k, n in zip(buy, q, strict=True))
        else "CUT"
    )
    freed = d.reserve(p) - sum(
        v * 10003 * p["rows"][k]["limit"] for k, v in buys.items()
    )
    need(
        answer
        == dict(status=status, required=keys, keep=sum(q), released=freed, buys=buys),
        "граница очереди",
    )
    return dict(
        status="CONDITIONAL" if keys else "FREE",
        required=keys,
        s80=s80,
        s10=s10,
        issue=issue,
    )


def compare(row, result):
    for k, v in result.items():
        if isinstance(v, (dict, tuple)):
            need(
                json.loads(row[k]) == (list(v) if isinstance(v, tuple) else v),
                "поле " + k,
            )
        else:
            match(row, **{k: v})


def packages(out):
    cols = ("model", "step", "budget")
    proof = table("astra", "confirmations", *cols)
    allocation = table("sol_1", "allocation", *cols)
    base = table("sol_1", "baseline", *cols)
    core = table("astra", "groups", "model", "budget")
    change = table("sol_1", "groups", "model", "budget")
    prev = ROOT.parent / "r107/results/sol_1/output"
    old = {(r["model"], r["step"], r["mode"]): r for r in read(prev / "allocation.csv")}
    prior = defaultdict(dict)
    for r in read(prev / "buys.csv"):
        prior[r["model"], r["step"], r["mode"]][r["key"]] = int(r["keep"])
    detail = defaultdict(list)
    for r in read(d.INBOX / "signals.csv"):
        detail[r["model"], r["step"]].append(r)
    totals = defaultdict(Counter)
    examples = []
    for meta in read(d.INBOX / "packages.csv"):
        m, t = meta["model"], meta["step"]
        p = d.problem(meta, detail.pop((m, t)))
        candidates, buy, rank = envelopes(p)
        for b in ("0", "1", "2", "ALL"):
            cid = m, t, b
            k = len(rank) if b == "ALL" else int(b)
            best = winner(candidates, k)
            top = tuple(sorted(rank[:k]))
            report = app.decide(p, k)
            a = report["action"]
            other = app.rules.baseline(p, k)
            risk = verify(p, a, best, candidates, buy)
            need(report["guarantee"] == risk, "совместная гарантия")
            verify(p, other, top, candidates, buy)
            expected = (
                risk
                if a["status"] == "FULL"
                else dict(status="STOP", required=None, s80=None, s10=None, issue=None)
            )
            need(expected == report["original"], "исходные покупки")
            compare(proof.pop(cid), expected)
            compare(allocation.pop(cid), a)
            compare(base.pop(cid), other)
            if b in ("0", "ALL"):
                point = (m, t, "I" if b == "0" else "II")
                match(
                    old.pop(point),
                    status=a["status"],
                    keep=a["keep"],
                    released=a["released"],
                )
                need((a["buys"] or {}) == prior.pop(point, {}), "R107")
            rescued = a["status"] != "STOP" and other["status"] == "STOP"
            distinct = other["status"] != "STOP" and a["buys"] != other["buys"]
            if rescued:
                examples.append(
                    dict(
                        model=m,
                        step=t,
                        budget=b,
                        keep=a["keep"],
                        required=" ".join(best),
                        baseline=" ".join(top),
                        s80=risk["s80"],
                        s10=risk["s10"],
                        issue=risk["issue"],
                    )
                )
            for model in (m, "TOTAL"):
                totals[model, b].update(
                    {
                        "states": 1,
                        "subsets": 1 << len(rank),
                        a["status"]: 1,
                        "rescued": int(rescued),
                        "different_vectors": int(distinct),
                    }
                )
    need(not any((proof, allocation, base, detail, old, prior)), "лишние строки")
    rows = []
    for (m, b), c in totals.items():
        need(c["states"] == (1800 if m == "TOTAL" else 600), "число пакетов")
        match(core[m, b], admitted=c["FULL"])
        match(
            change["ALL_MODELS" if m == "TOTAL" else m, b],
            rescued=c["rescued"],
            different_vectors=c["different_vectors"],
        )
        rows.append(
            dict(
                model=m,
                budget=b,
                **{
                    k: c[k]
                    for k in (
                        "states",
                        "subsets",
                        "FULL",
                        "CUT",
                        "STOP",
                        "rescued",
                        "different_vectors",
                    )
                },
            )
        )
    save(out / "orders.csv", rows)
    save(out / "rescued.csv", examples)


if __name__ == "__main__":
    dest = Path(sys.argv[1])
    dest.mkdir()
    panel(dest)
    packages(dest)
    print("MATCH R108 600 дат, 7200 условных решений и 7200 сравнений")
