"""Публичная сборка сравнения США. Новые сделки не рассчитываются"""

from decimal import Decimal as D
from pathlib import Path
from importlib import import_module
import csv, io, json, sys, argparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r220 import feed
from r220.feed import require
from r220.acceptance import report

ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")


def load(role, full=False):
    saved = json.loads(
        (HERE.parent / "results" / role / "output" / "summary.json").read_bytes()
    )["result"]
    if full:
        fresh = import_module(f"r220.results.{role}.api").study()
        require(
            json.loads(json.dumps(fresh, ensure_ascii=False, allow_nan=False)) == saved,
            role,
        )
    return saved


def near(x, y):
    return abs(D(x) - D(y)) < D("0.0000001")


def compact(d):
    return {k: v for k, v in d.items() if k != "points"}


def combine(parts):
    a, d, t, u, w = parts
    cases = {}
    valid = set(feed.PAIRS) | {p[::-1] for p in feed.PAIRS}
    for ref in feed.cases():
        key = ref["id"]
        forecast, dec, accounts, cost, exe = [v["cases"][key] for v in parts]
        for x in (forecast, dec, accounts, cost, exe):
            require(x["status"] == "OK" and x["months"] == ref["months"], "период")
        require(
            set(dec["directions"]) == valid
            and set(accounts["books"]) == set(feed.BOOKS),
            "состав",
        )
        for book, item in accounts["books"].items():
            require(
                near(item["nav_usd"], ref["books"][book]["nav_usd"])
                and near(item["dd_pct"], ref["books"][book]["dd_pct"]),
                "счет",
            )
            require(
                (item["months_below"] == "UNKNOWN") == (key == "FLAT")
                and (item["max_recovery"] == "UNKNOWN") == (key == "FLAT"),
                "восстановление",
            )
        pairs = {}
        for p in feed.PAIRS:
            left, right = p.split("-")
            g = accounts["pairs"][p]
            fwd, rev = (dec["directions"][k] for k in (p, p[::-1]))
            cash = cost["pairs"][p]
            require(cash["status"] == g["status"] == "OK", "пара")
            require(
                near(g["year_pct"], fwd["year_pct"])
                and near(
                    (100 + D(fwd["year_pct"])) * (100 + D(rev["year_pct"])), 10000
                ),
                "обратный рост",
            )
            for z in (fwd, rev):
                flags = [
                    D(z["year_pct"]) >= D("0.5"),
                    D(z["turn_pp"]) <= 25,
                    D(z["dd_pp"]) <= 5,
                ]
                require(
                    z["joint"] == all(flags)
                    and [z[name] for name in ("growth_ok", "turn_ok", "dd_ok")]
                    == flags,
                    "условия",
                )
                require(
                    z["direct"]["status"]
                    == ref["pairs"][p]["direct_interval"]["status"],
                    "прямой интервал",
                )
            fields = (
                "delta_usd",
                "selection_usd",
                "equity_usd",
                "fee_usd",
                "paid_delta_usd",
                "shortfall_usd",
                "fee10_year_pct",
                "fee10_reverse_year_pct",
            )
            money = {k: cash[k] for k in fields}
            total = sum(D(cash[k]) for k in fields[1:4])
            require(
                all(
                    near(total, v)
                    for v in (
                        g["delta_usd"],
                        money["delta_usd"],
                        exe["pairs"][p]["base_delta_usd"],
                    )
                )
                and near(fwd["shortfall_usd"], cash["shortfall_usd"]),
                "разложение",
            )
            pairs[p] = money
        require(
            near(
                forecast["pairs"]["B-H"]["year_pct"],
                dec["directions"]["B-H"]["year_pct"],
            ),
            "ошибка и рост",
        )
        cases[key] = dict(
            start=ref["start"],
            end=ref["end"],
            months=ref["months"],
            ready=ref["ready"],
            cash=ref["cash"],
            open_usd=ref["open_usd"],
            fee_bp=3,
            books=accounts["books"],
            directions=dec["directions"],
            pairs=pairs,
            forecast=forecast,
            slip=exe["pairs"],
        )
    joint = sorted(
        p for p in valid if all(c["directions"][p]["joint"] for c in cases.values())
    )
    require(joint == sorted(d["bridge"]["practical_both"]), "оба срока")
    whole = w["bridge"]
    require(
        whole["status"] == t["bridge"]["status"] == "OK"
        and set(whole["books"]) == set("HBM"),
        "счет за год",
    )
    for p in feed.WHOLE:
        row = whole["pairs"][p]
        require(
            near(
                row["fraction_2020_pct"], t["bridge"]["pairs"][p]["fraction_2020_pct"]
            ),
            "рост за 2020",
        )
        require(
            near(
                sum(map(D, row["whole_components_usd"].values())),
                row["whole_change_usd"],
            ),
            "учет целых акций",
        )
    for item in whole["books"].values():
        require(item["filled"] + item["rejected"] == item["submitted"], "заявки")
    return dict(
        cases=cases,
        decision=d["bridge"],
        calendar=t["bridge"],
        forecast=a["bridge"]["periods"],
        whole=whole,
        risk_admission="UNKNOWN",
        independent_effect="UNKNOWN",
    )


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


def build(full=False):
    parts = [load(r, full) for r in ROLES]
    data = combine(parts)
    books, rows = [], []
    for name, c in data["cases"].items():
        meta = dict(
            window=name,
            start=c["start"],
            end=c["end"],
            months=c["months"],
            version="R131",
            units="weights",
            fee_bp=c["fee_bp"],
        )
        for k in feed.BOOKS:
            books.append(dict(**meta, book=k, **compact(c["books"][k])))
        for p in feed.PAIRS:
            for pair, sign in ((p, 1), (p[::-1], -1)):
                x = c["directions"][pair]
                r = c["pairs"][p]
                row = dict(
                    **meta,
                    pair=pair,
                    **{
                        k: x[k]
                        for k in (
                            "year_pct",
                            "turn_pp",
                            "dd_pp",
                            "joint",
                            "shortfall_usd",
                        )
                    },
                )
                row.update(
                    {
                        k: format(sign * D(r[k]), "f")
                        for k in (
                            "delta_usd",
                            "selection_usd",
                            "equity_usd",
                            "fee_usd",
                            "paid_delta_usd",
                        )
                    }
                )
                row.update(
                    direct_interval=x["direct"]["status"],
                    growth_rule=x["direct"]["growth_rule"],
                    risk_admission="UNKNOWN",
                    independent_effect="UNKNOWN",
                )
                rows.append(row)
    data["panels"] = [v["panel"] for v in parts]
    return {
        "summary.csv": csv_bytes(rows),
        "accounts.csv": csv_bytes(books),
        "data.json": (
            json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        ).encode(),
        "report.html": report.render(data).encode(),
        "figure.svg": report.chart(data["cases"]["STRICT"]).encode(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    files = build(args.full)
    if args.out:
        args.out.mkdir()
    for name, content in files.items():
        if args.out:
            (args.out / name).write_bytes(content)
        else:
            require((HERE / "output" / name).read_bytes() == content, name)
    print(
        "MATCH R220",
        len(files),
        "files, 2 nested histories, 12 directions, 1 whole-share account per strategy",
    )
