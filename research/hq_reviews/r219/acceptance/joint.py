"""Сколько времени потребовалось для восстановления капитала"""

from pathlib import Path
import sys, argparse, csv, io, json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r219 import feed
from r219.feed import require
from r219.acceptance import app, report

ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")


def load(role):
    return json.loads(
        (HERE.parent / "results" / role / "output/summary.json").read_bytes()
    )["result"]["cases"]


def check_local(role):
    from importlib import import_module

    mod = import_module(f"r219.results.{role}.api")
    current = mod.study()["cases"]
    require(json.loads(json.dumps(current)) == load(role), "локальный расчет " + role)


def sign(x, y):
    return int(x > y) - int(x < y)


def combine(parts):
    from decimal import Decimal

    n = feed.MONTHS
    require(len(parts) == 5 and all(set(x) == {"STRICT"} for x in parts), "состав")
    a, s, t, u, w = (x["STRICT"] for x in parts)
    for result in (a, s, t, u, w):
        require(
            result["status"] == "OK"
            and result["n"] == n
            and set(result["pairs"]) == set(feed.PAIRS),
            "знаменатель",
        )
    with (HERE.parents[1] / "r215/acceptance/output/accounts.csv").open(
        encoding="utf-8", newline=""
    ) as src:
        ends = {
            z["book"]: Decimal(z["nav_usd"])
            for z in csv.DictReader(src)
            if z["window"] == "STRICT"
            and z["end"] == "2019-06-28"
            and int(z["months"]) == n
        }
    require(set(ends) == set(feed.BOOKS), "капитал")
    books, pairs = {}, {}
    for k in feed.BOOKS:
        wait = a["books"][k]["horizons"]
        e, c, m = (r["books"][k] for r in (t, u, w))
        below = e["below"]
        require(
            m["below"] == below == c["below_ready"] + c["below_cash"]
            and all(e[j] == c["net"][j] for j in ("below", "open", "longest")),
            "вершина",
        )
        require(
            below == e["closed_below"] + e["open_length"]
            and e["open"] == int(e["open_length"] > 0)
            and e["episodes"] == e["closed"] + e["open"],
            "граница эпизода",
        )
        require(
            e["longest"] == max(e["completed_longest"], e["open_length"])
            and e["longest_recovery"]
            == (e["completed_longest"] + 1 if e["closed"] else "UNKNOWN"),
            "возврат к вершине",
        )
        require(
            c["gross"]["below"] == below - c["net_only"] + c["gross_only"], "расходы"
        )
        require(
            m["true_at_marks"] == m["sparse_below"] + m["missed_at_marks"]
            and m["lower"] <= below <= m["upper"],
            "редкие отметки",
        )
        for h in feed.HORIZONS:
            j = wait[str(h)]
            alt = c["horizons"][str(h)]
            require(
                j["eligible"] == alt["eligible"] == n - h + 1
                and j["no_return"] == alt["no_return_net"],
                "вход",
            )
            require(
                j["end_below"] == j["no_return"] + j["fell_again"]
                and 0 <= j["no_return"] <= j["end_below"] <= j["eligible"],
                "повторное снижение",
            )
            require(
                j["no_return"] == j["lower"] <= j["upper"] <= j["lower"] + h - 1,
                "неполные входы",
            )
        books[k] = dict(
            below=below,
            longest=e["longest"],
            open=e["open"],
            open_length=e["open_length"],
            recovery=e["longest_recovery"],
            episodes=e["episodes"],
            gross_below=c["gross"]["below"],
            gross_longest=c["gross"]["longest"],
            true_at_marks=m["true_at_marks"],
            sparse_below=m["sparse_below"],
            horizons=wait,
        )
    for pair in feed.PAIRS:
        l, r = pair.split("-")
        x, y = books[l], books[r]
        rel = s["pairs"][pair]
        together = t["pairs"][pair]
        require(
            rel["status"] == "OK" and rel["finish_sign"] == sign(ends[l], ends[r]),
            "конец пути",
        )
        require(
            a["pairs"][pair]["sign12"]
            == sign(x["horizons"]["12"]["no_return"], y["horizons"]["12"]["no_return"]),
            "порядок входов",
        )
        require(
            all(
                o["pairs"][pair]["below_sign"] == sign(x["below"], y["below"])
                for o in (t, u, w)
            ),
            "порядок длительности",
        )
        require(
            together["left_only"] + together["both"] == x["below"]
            and together["right_only"] + together["both"] == y["below"]
            and together["neither"] == n - x["below"] - together["right_only"],
            "совместные закрытия",
        )
        pairs[pair] = dict(both=together["both"], relative=rel)
    result = dict(
        scope="US_DEVELOPMENT_STRICT",
        months=n,
        forecast="UNKNOWN",
        books=books,
        pairs=pairs,
    )
    for p in app.PAIRS:
        for h in feed.HORIZONS:
            app.select(result, p, h)
    return result


def build():
    data = combine([load(k) for k in ROLES])
    rows = []
    for k, b in data["books"].items():
        for h, wait in b["horizons"].items():
            rows.append(
                dict(
                    book=k,
                    months=270,
                    **{v: x for v, x in b.items() if v != "horizons"},
                    horizon=h,
                    **wait,
                )
            )
    pairs = [
        dict(
            pair=p,
            both=v["both"],
            **{
                k: x
                for k, x in v["relative"].items()
                if k not in ("horizons", "status")
            },
        )
        for p, v in data["pairs"].items()
    ]
    return {
        "summary.csv": csv_bytes(rows),
        "relative.csv": csv_bytes(pairs),
        "data.json": (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode(),
        "example.txt": (app.describe(app.select(data, "H-M", 12)) + "\n").encode(),
        "figure.svg": report.chart(data).encode(),
    }


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--full", action="store_true", help="Локальный расчет по R219_DATA"
    )
    args = parser.parse_args()
    if args.full:
        from concurrent.futures import ProcessPoolExecutor

        with ProcessPoolExecutor(max_workers=5) as pool:
            list(pool.map(check_local, ROLES))
    target = args.out
    files = build()
    if target:
        target.mkdir()
    for name, value in files.items():
        if target:
            (target / name).write_bytes(value)
        else:
            require((HERE / "output" / name).read_bytes() == value, name)
    if not target:
        print(
            "MATCH R219",
            len(files),
            "files, 4 books, 270 months and 6 pairs",
        )
