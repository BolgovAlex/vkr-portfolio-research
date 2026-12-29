"""Статическая проверка пакетов и отдельно сверка уже зафиксированных исполнений"""

import csv
import gzip
import hashlib
import json
import sys
from collections import Counter, defaultdict
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
S = spec_from_file_location("decision", HERE / "decision.py")
d = module_from_spec(S)
S.loader.exec_module(d)
need = d.check
read = d.read
R = d.ROOT / "results"
PREVIOUS = d.ROOT.parent / "r105" / "acceptance" / "output"


def save(path, rows):
    with path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def index(rows, *names):
    result = {}
    for r in rows:
        k = (r["model"], int(r["step"]), *(r[n] for n in names))
        need(k not in result, "повтор " + str(k))
        result[k] = r
    return result


def compare(r, answer):
    for k, v in answer.items():
        need(
            r[k] == ("" if v is None else str(v)),
            f"{r.get('model', '')}/{r.get('step', '')}/{k}",
        )


def both(g):
    return min(g["s80"], g["s10"]) >= 0


def submit(dest):
    meta = index(read(d.INBOX / "packages.csv"))
    groups = defaultdict(list)
    for r in read(d.INBOX / "signals.csv"):
        groups[r["model"], int(r["step"])].append(r)
    need(
        set(meta) == set(groups) == {(k, t) for k in "HBM" for t in range(600)},
        "состав",
    )
    g = index(read(R / "astra/output/guarantees.csv"), "mode")
    cuts = index(read(R / "sol_1/output/prefixes.csv"), "mode")
    account = index(read(R / "sol_2/output/account.csv"), "case")
    records = []
    problems = {}
    for key, m in meta.items():
        p = d.problem(m, groups[key])
        problems[key] = p
        check_cash = d.position(p, {}, {})
        compare(
            m,
            {
                "reserve": d.reserve(p),
                "old80": check_cash["s80"],
                "old10": check_cash["s10"],
            },
        )
        for case, sides in (
            ("NONE", ()),
            ("SELL", (-1,)),
            ("BUY", (1,)),
            ("ALL", (1, -1)),
        ):
            fill = {
                k: r["sent"]
                for k, r in p["rows"].items()
                if r["sent"] and (1 if r["sent"] > 0 else -1) in sides
            }
            compare(account.pop((*key, case)), d.position(p, fill, d.prices(p, fill)))
        for mode in ("I", "II"):
            result = d.decide(p, mode)
            full = result["full"]
            cut = result["action"]
            compare(g.pop((*key, mode)), {k: full[k] for k in ("s80", "s10", "issue")})
            compare(
                cuts.pop((*key, mode)),
                {k: cut[k] for k in ("status", "keep", "released")},
            )
            cap = result["limit"] or {}
            fail = result["failure"] or {}
            # Весь ответ, включая разные свидетельства для 80% и 10%, до доступа к исходам
            witness = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
            records.append(
                {
                    "model": key[0],
                    "step": key[1],
                    "mode": mode,
                    "reserve": d.reserve(p),
                    "status": cut["status"],
                    "keep": cut["keep"],
                    "released": cut["released"],
                    "s80": full["s80"],
                    "s10": full["s10"],
                    "issue": full["issue"],
                    "kept80": cap.get("s80"),
                    "kept10": cap.get("s10"),
                    "fail80": fail.get("s80"),
                    "fail10": fail.get("s10"),
                    "fail_issue": fail.get("issue"),
                    "answer_sha256": hashlib.sha256(witness).hexdigest(),
                }
            )
    need(not g and not cuts and not account, "лишние решения")
    dest.mkdir()
    save(dest / "decisions.csv", records)
    return problems, records


FROZEN = "13be79e80e17c47441201cd302565a80a21cd5242c4bed124b37008f5db02411"


def observed(key, p, lines, ledger):
    fills = {}
    prices = {}
    sales_ok = True
    for k, row in p["rows"].items():
        x = lines.pop(k)
        compare(x, row)
        q = int(x["filled"])
        if q:
            fills[k] = q
            prices[k] = int(x["price"])
        if row["sent"] < 0 and q != row["sent"]:
            sales_ok = False
    need(not lines, "состав исполнения")
    x = d.position(p, fills, prices)
    earned = int(ledger["earned"])
    compare(ledger, {c: x[c] for c in ("cash", "fee", "slippage", "sales")})
    compare(
        ledger,
        {
            "trade80": x["s80"] + 8 * earned,
            "trade10": x["s10"] + earned,
            "nav_after": x["nav"] + earned + int(ledger["revaluation"]),
        },
    )
    return {
        "model": key[0],
        "step": key[1],
        "confirmed": int(sales_ok),
        "nav": x["nav"],
        "s80": x["s80"],
        "s10": x["s10"],
        "issue": x["issue"],
        "earned": earned,
        "trade80": int(ledger["trade80"]),
        "trade10": int(ledger["trade10"]),
        "close80": int(ledger["close80"]),
        "close10": int(ledger["close10"]),
    }


def outcomes(problems, records):
    ledger = index([r for r in read(PREVIOUS / "ledger.csv") if r["mode"] == "NEXT"])
    lines = defaultdict(dict)
    with gzip.open(PREVIOUS / "orders.csv.gz", "rt", encoding="utf-8", newline="") as f:
        for x in csv.DictReader(f):
            if x["mode"] == "NEXT":
                bucket = lines[x["model"], int(x["step"])]
                need(x["key"] not in bucket, "duplicate")
                bucket[x["key"]] = x
    result = []
    actual = {}
    for key, p in problems.items():
        obs = observed(key, p, lines.pop(key), ledger.pop(key))
        actual[key] = obs
        result.append(obs)
    need(not lines and not ledger, "лишние исполнения")
    stat = []
    for mode in ("I", "II"):
        for model in "HBM":
            group = [r for r in records if r["model"] == model and r["mode"] == mode]
            n = Counter(r["status"] for r in group)
            need(len(group) == 600, "группа")
            for g in group:
                obs = actual[model, g["step"]]
                if mode == "II" and not obs["confirmed"]:
                    continue
                need(
                    all(g[k] <= obs[k] for k in ("s80", "s10")), "за пределами гарантии"
                )
                n["in_scope"] += 1
                n["protected"] += int(both(g))
                n["unsafe_but_pass"] += int(not both(g) and both(obs))
                n["bad80"] += int(obs["s80"] < 0)
                n["bad10"] += int(obs["s10"] < 0)
                n["bad"] += int(not both(obs))
                n["bad_after_rights"] += int(min(obs["trade80"], obs["trade10"]) < 0)
                n["bad_at_close"] += int(min(obs["close80"], obs["close10"]) < 0)
            need(
                n["in_scope"] == n["protected"] + n["unsafe_but_pass"] + n["bad"],
                "разложение",
            )
            stat.append(
                dict(
                    model=model,
                    mode=mode,
                    **{
                        k: n[k]
                        for k in (
                            "FULL",
                            "CUT",
                            "STOP",
                            "in_scope",
                            "protected",
                            "unsafe_but_pass",
                            "bad",
                            "bad80",
                            "bad10",
                            "bad_after_rights",
                            "bad_at_close",
                        )
                    },
                )
            )
    return result, stat


def archive():
    base = read(d.INBOX / "coverage.csv")
    flow = read(d.INBOX / "transitions.csv")
    by_signal = {a["signal"]: a for a in base}
    histories = read(R / "sol_2/output/runs.csv")
    rights = read(R / "sol_3/output/windows.csv")
    prices = read(R / "sol_4/output/windows.csv")
    extra = read(R / "sol_3/output/extra_rights_checks.csv")
    rows = []
    for years in (25, 35, 40, 50):
        for masked in (False, True):
            source = base[-12 * years :]
            months = [m for m in source if not masked or m["mask"] == "1"]
            stamps = {m["signal"] for m in months}
            pairs = [
                r for r in flow if r["signal"] in stamps and r["next_signal"] in stamps
            ]
            cost = [r for r in months if r["h60"] != ""]
            totals = {
                k: sum(int(r[k]) for r in months)
                for k in (
                    "members",
                    "p",
                    "x60",
                    "single",
                    "one_gap",
                    "many_gaps",
                    "gap_sessions",
                )
            }
            common = {
                k: sum(int(r[k]) for r in cost)
                for k in ("h60", "extra", "extra_one_source", "extra_both")
            }
            common["p_comparable"] = sum(int(r["p"]) for r in cost)
            common["x60_comparable"] = sum(int(r["x60"]) for r in cost)
            need(
                common["x60_comparable"] == common["h60"] + common["extra"],
                "сравнимые месяцы",
            )
            gained = common["extra_one_source"] - common["extra_both"]
            gaps = min(int(r["x60"]) + int(r["one_gap"]) for r in months)
            numbers = {
                k: sum(int(r[k]) for r in pairs)
                for k in ("retained", "exits", "lost_p", "lost_x", "arrivals")
            }
            nloss = numbers["exits"] + numbers["lost_p"] + numbers["lost_x"]
            denom = sum(int(by_signal[r["signal"]]["x60"]) for r in pairs)
            need(denom == numbers["retained"] + nloss, "переходы")

            def row(table, scope, years=years):
                (x,) = [
                    r for r in table if int(r["years"]) == years and r["scope"] == scope
                ]
                return x

            scope = "FULL_MASK" if masked else "ALL"
            compare(
                row(prices, "FULL_CALENDAR_MASK" if masked else "WHOLE_WINDOW"),
                dict(
                    **totals, **common, months=len(months), min_x60_after_recover_1=gaps
                ),
            )
            compare(
                row(rights, scope),
                dict(
                    **numbers,
                    transitions=len(pairs),
                    departures_total=nloss,
                    start_x60_rows=denom,
                ),
            )
            compare(
                row(extra, scope),
                {
                    "no_known_prior_one_source": gained,
                    "x60_rows": totals["x60"],
                    "months_h60_known": len(cost),
                    "h60_on_comparable_months": common["h60"],
                },
            )
            tails = {}
            for name in ("x60", "single"):
                for floor in (8, 16, 100, 250, 400):
                    end = 0
                    for y in range(2021, 2021 - years, -1):
                        sample = [
                            int(m[name])
                            for m in months
                            if m["return_month"].startswith(str(y))
                        ]
                        if len(sample) < 12 or min(sample) < floor:
                            break
                        end += 1
                    (h,) = [
                        r
                        for r in histories
                        if int(r["from_year"]) == 2022 - years
                        and r["scope"] == ("MASK" if masked else "ALL")
                        and r["series"] == name
                        and int(r["threshold"]) == floor
                    ]
                    compare(h, {"ending_years": end})
                    tails[f"{name}_end_{floor}"] = end
            rows.append(
                dict(
                    years=years,
                    scope=scope,
                    months=len(months),
                    comparable=len(cost),
                    **totals,
                    **common,
                    one_source_no_prior=gained,
                    min_x60=min(int(m["x60"]) for m in months),
                    min_if_one=gaps,
                    transitions=len(pairs),
                    denominator=denom,
                    departures=nloss,
                    **numbers,
                    **tails,
                )
            )
    return rows


def main(dest):
    problems, rows = submit(dest)
    need(
        hashlib.sha256((dest / "decisions.csv").read_bytes()).hexdigest() == FROZEN,
        "план изменен",
    )
    facts, stats = outcomes(problems, rows)
    save(dest / "observed.csv", facts)
    save(dest / "summary.csv", stats)
    save(dest / "archive.csv", archive())


if __name__ == "__main__":
    main(Path(sys.argv[1]))
