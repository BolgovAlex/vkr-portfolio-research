"""Сверка счетчиков и общий вывод по 376 740 календарям США"""

from pathlib import Path
import sys, argparse, csv, io, json
from math import comb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r217 import feed
from r217.feed import require
from r217.acceptance import app, report

ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")


def load(role):
    return json.loads(
        (HERE.parent / "results" / role / "output/summary.json").read_bytes()
    )["result"]["cases"]["STRICT"]


def check_local(role):
    from importlib import import_module

    mod = import_module(f"r217.results.{role}.api")
    current = mod.study()["cases"]["STRICT"]
    require(json.loads(json.dumps(current)) == load(role), "локальный расчет " + role)


def total(z, n):
    require(
        set(z) == {"positive", "negative", "zero"}
        and all(type(v) is int and v >= 0 for v in z.values())
        and sum(z.values()) == n,
        "знаки",
    )


def calendar(n=feed.SIZE, slack=feed.SLACK, width=feed.WIDTH):
    possible = {i * width + j for i in range(n) for j in range(slack + 1)}
    return dict(
        n=comb(n + slack, slack),
        windows=(n - 1) * width + 1 + slack,
        used=len(possible),
        excluded=(n - 1) * width + 1 + slack - len(possible),
        blocks=n,
        months=n * width + slack,
    )


def combine(parts):
    a, s, t, u, w = parts
    cal = calendar()
    n = cal["n"]
    require(all(v["status"] == "OK" and v["n"] == n for v in parts), "мощность")
    require(
        t["hmb_strict"] == a["hmb_strict"] and 0 <= a["hmb_strict"] <= n, "порядок ES"
    )
    require(
        u["full_ready_counts"] == w["full_ready_counts"]
        and sum(w["full_ready_counts"].values()) == n,
        "годы с выбором",
    )
    require(
        w["calendar"]["month_total"] == n * 264
        and w["calendar"]["window_total"] == n * 22,
        "кратности",
    )
    expected = {str(k): comb(23, k) * comb(5, k - 1) for k in range(1, 7)}
    require(
        w["gap_counts"] == expected and s["one_break_n"] == expected["1"], "разрывы"
    )
    pairs = {}
    for pair in feed.PAIRS:
        z, x, y, b = [r["pairs"][pair] for r in (a, s, u, w)]
        require(
            x["net"] == y["net"] == b["net"]
            and x["one_break"]["net"] == b["by_gaps"]["1"],
            "чистый рост",
        )
        for r in (
            x["net"],
            x["growth"],
            x["turn"],
            y["gross"],
            z["own"],
            z["on_left"],
            z["on_right"],
        ):
            total(r, n)
        for k, m in expected.items():
            total(b["by_gaps"][k], m)
        require(
            all(
                sum(row[k] for row in b["by_gaps"].values()) == v
                for k, v in x["net"].items()
            ),
            "вклады разрывов",
        )
        require(
            x["joint"]["strict"] == x["growth_by_turn"]["positive"]["negative"],
            "рост и оборот",
        )
        require(
            z["on_right"]["positive"]
            <= z["own"]["positive"]
            <= z["on_left"]["positive"]
            and z["on_left"]["negative"]
            <= z["own"]["negative"]
            <= z["on_right"]["negative"],
            "стороны хвоста",
        )
        flips = z["strict_inversions"]
        require(
            flips["either"] == flips["on_left"] + flips["on_right"] <= n, "инверсии"
        )
        # При переходе от левой границы к правой знак меняется только вверх
        for low, high, count in (
            (z["on_right"], z["own"], flips["on_right"]),
            (z["own"], z["on_left"], flips["on_left"]),
        ):
            require(
                type(count) is int
                and max(0, low["negative"] + high["positive"] - n)
                <= count
                <= min(
                    low["negative"] - high["negative"],
                    high["positive"] - low["positive"],
                ),
                "недостижимая инверсия",
            )
        before, after = y["net"], y["gross"]
        least = max(
            0,
            before["negative"] + after["positive"] - n,
            before["positive"] + after["negative"] - n,
        )
        most = min(before["negative"], after["positive"]) + min(
            before["positive"], after["negative"]
        )
        require(
            type(y["strict_flips"]) is int
            and least <= y["strict_flips"] <= most
            and 0 <= y["threshold_flips"] <= n,
            "смена знака комиссии",
        )
        pairs[pair] = dict(
            net=x["net"],
            growth=x["growth"],
            turn=x["turn"],
            joint=x["joint"]["strict"],
            boundary=x["joint"]["boundary"],
            gross=y["gross"],
            flips=y["strict_flips"],
            threshold_flips=y["threshold_flips"],
            own=z["own"],
            on_left=z["on_left"],
            on_right=z["on_right"],
            inversions=flips["either"],
            by_gaps=b["by_gaps"],
        )
    books = {}
    for k in feed.BOOKS:
        v = t["books"][k]
        total(v["var25"], n)
        total(v["es25"], n)
        require(v["any_dd25"] == v["any_loss25"] + v["hidden"], "просадка и потеря")
        books[k] = {
            i: v[i] for i in ("var25", "es25", "hidden", "any_loss25", "any_dd25")
        }
    return dict(
        calendar=cal,
        pairs=pairs,
        books=books,
        hmb_strict=a["hmb_strict"],
        leaders=t["leaders"],
    )


def build():
    data = combine([load(k) for k in ROLES])
    rows = []
    for p, x in data["pairs"].items():
        rows.append(
            dict(
                pair=p,
                n=data["calendar"]["n"],
                higher_log=x["net"]["positive"],
                lower_log=x["net"]["negative"],
                above_threshold=x["growth"]["positive"],
                growth_and_turn=x["joint"],
                joint_boundary=x["boundary"],
                fee_flips=x["flips"],
                lower_es=x["own"]["negative"],
                higher_es=x["own"]["positive"],
                common_tail_inversions=x["inversions"],
            )
        )
    return {
        "summary.csv": csv_bytes(rows),
        "data.json": (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode(),
        "example.txt": (app.describe(app.select(data, "H-M")) + "\n").encode(),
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
            "MATCH R217",
            len(files),
            "files, 6 pairs, 376740 calendars",
        )
