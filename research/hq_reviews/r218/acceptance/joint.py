"""Один охват годовых окон. Сравнение частоты и величины потерь"""

from pathlib import Path
import sys, argparse, csv, io, json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r218 import feed
from r218.feed import require
from r218.acceptance import app, report

ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")


def load(role):
    return json.loads(
        (HERE.parent / "results" / role / "output/summary.json").read_bytes()
    )["result"]["cases"]


def check_local(role):
    from importlib import import_module

    mod = import_module(f"r218.results.{role}.api")
    current = mod.study()["cases"]
    require(json.loads(json.dumps(current)) == load(role), "локальный расчет " + role)


def combine(parts):
    require(
        len(parts) == 5 and all(set(x) == set(feed.SCHEMES) for x in parts), "схемы"
    )
    rows = []
    for scheme, (n, copies) in feed.SCHEMES.items():
        a, s, t, u, w = (x[scheme] for x in parts)
        for obj in (a, s, t, u, w):
            require(
                obj["n"] == n
                and obj["status"] == "OK"
                and set(obj["pairs"]) == set(feed.PAIRS),
                "неполный расчет",
            )
        require(
            w["calendar"]
            == dict(
                window_total=n * 21,
                month_total=n * 252,
                window_min=copies,
                window_max=copies,
                month_min=copies,
                month_max=12 * copies,
            ),
            "кратность",
        )
        ready = w["full_ready_counts"]
        require(
            ready == u["full_ready_counts"] and sum(ready.values()) == n,
            "месяцы допуска",
        )
        require(a["hmb_strict"] == t["hmb_strict"], "порядок ES")
        for book in feed.BOOKS:
            require(a["books"][book]["gap_sign"] in (0, 1), "средний ES")
        for pair in feed.PAIRS:
            tail, inc, risk, cost, calendar = (
                v["pairs"][pair] for v in (a, s, t, u, w)
            )
            require(inc["status"] == "OK" and inc["net"] == cost["net"], "рост")
            require(
                inc["mean_sign"] == calendar["mean_sign"] == calendar["pooled_sign"],
                "вес окна",
            )
            require(tail["own"] == risk["own"], "потери")
            for z in (
                inc["net"],
                inc["growth"],
                cost["gross"],
                tail["own"],
                risk["dd"],
            ):
                require(
                    set(z) == {"negative", "zero", "positive"}
                    and all(type(v) is int and v >= 0 for v in z.values())
                    and sum(z.values()) == n,
                    "знаки",
                )
            rows.append(
                dict(
                    pair=pair,
                    scheme=scheme,
                    n=n,
                    higher_log=inc["net"]["positive"],
                    lower_log=inc["net"]["negative"],
                    above_threshold=inc["growth"]["positive"],
                    growth_and_turn=inc["joint"],
                    fee_flips=cost["strict_flips"],
                    lower_es=tail["own"]["negative"],
                    higher_es=tail["own"]["positive"],
                    mean_log_sign=inc["mean_sign"],
                    mean_es_sign=tail["mean_sign"],
                    pooled_es_sign=tail["pooled_sign"],
                    lower_dd=risk["dd"]["negative"],
                    es_dd_opposite=risk["opposite"],
                )
            )
    result = dict(
        scope="US_DEVELOPMENT_STRICT",
        windows=259,
        years_in_set=21,
        annual_forecast="UNKNOWN",
        rows=rows,
    )
    for p in app.PAIRS:
        app.select(result, p)
    return result


def build():
    data = combine([load(k) for k in ROLES])
    rows = data["rows"]
    return {
        "summary.csv": csv_bytes(rows),
        "data.json": (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode(),
        "example.txt": (app.describe(app.select(data, "B-M")) + "\n").encode(),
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
        "--full", action="store_true", help="Локальный расчет по R217_DATA"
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
            "MATCH R218",
            len(files),
            "files, 6 pairs, 259 windows and 2 designs",
        )
