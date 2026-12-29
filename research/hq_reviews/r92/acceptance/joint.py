"""Шесть учебных счетов R92, решения на собственной предыстории"""

import csv
import json
import sys
from collections import Counter
from decimal import Decimal, localcontext
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROUND = HERE.parent
HQ = ROUND.parent
START = 100_000_000_000


def need(ok, *info):
    if not ok:
        raise ValueError(info)


def guard(event, args):
    if event == "import" and str(args[0]).split(".")[-1] in ("search", "solve"):
        raise RuntimeError(args[0])
    if event in ("subprocess.Popen", "os.system", "socket.connect"):
        raise RuntimeError(event)


sys.addaudithook(guard)


def load(number, role, name):
    folder = HQ / f"r{number}/results" / role
    key = f"_joint_{number}_{role}_{name}"
    spec = spec_from_file_location(key, folder / f"{name}.py")
    module = module_from_spec(spec)
    sys.modules[key] = module
    sys.path.insert(0, str(folder))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(folder))
    return module


kelly = load(92, "astra", "decision")
markowitz = load(92, "sol_1", "decision")
driver = load(92, "sol_2", "driver")
rights = load(92, "sol_3", "analysis")
execution = load(92, "sol_4", "analysis")
steps = {
    op: load(83, f"sol_{role}", "adapter")
    for op, role in (("packet", 1), ("rights", 3), ("close", 4), ("day", 2))
}


def inputs(year):
    data = json.loads((ROUND / "shared" / f"control_{year}.json").read_bytes())
    with (HQ / "r82/shared/calendar.csv").open(newline="") as src:
        grid = [row for row in csv.DictReader(src) if row["year"] == year]
    need(data["year"] == year and data["label"] == "SYNTHETIC", year)
    return data, grid


def dispatch(request):
    need(request["synthetic"] is True, "только учебный счет")
    op = request["op"]
    if op != "decide":
        return steps[op].process(request)
    api = markowitz if request["model"] == "M" else kelly
    answer = api.process(request)
    if answer["status"] != "OK":
        return answer
    verified = api.verify(request, answer)
    return answer if verified["status"] == "OK" else verified


def write_table(out, name, rows):
    with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
        w = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def calculate(year):
    case, grid = inputs(year)
    stamp = sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
    paths = {m: driver.drive(case, grid, m, dispatch) for m in "HBM"}
    need(stamp == sha256(json.dumps(case, sort_keys=True).encode()).hexdigest(), year, "case")
    comparison = driver.compare(paths)
    claims = {m: rights.summarize(path) for m, path in paths.items()}
    trades = {m: execution.summarize(path) for m, path in paths.items()}
    return case, grid, paths, comparison, claims, trades


def match(path_h, path_m):
    for h, m in zip(path_h["days"], path_m["days"], strict=True):
        day = h["date"]
        for field in ("orders", "reserve_micro", "actions", "close"):
            need(h[field] == m[field], day, field)
        if h["decision"]:
            need(h["decision"]["targets"] == m["decision"]["targets"], day, "targets")
        for field in ("account", "decision_account"):
            x, y = h["day"][field], m["day"][field]
            need((x is None and y is None) or (x and y and dict(x, model="M") == y), day, field)


def base_table():
    with (HQ / "r84/acceptance/output/books.csv").open(newline="") as src:
        items = list(csv.DictReader(src))
    baseline = {(r["year"], r["model"]): r for r in items}
    need(len(baseline) == len(items) == 6, "R84")
    return baseline


def digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("ascii")
    ).hexdigest()


def contrast(current, old):
    result = {k: current[k] for k in ("year", "model")}
    for k in ("orders", "gross_micro", "fees_micro", "earned_micro", "nav_micro"):
        result["base_" + k] = int(old[k])
        result["delta_" + k] = current[k] - int(old[k])
    need(
        result["delta_nav_micro"]
        == current["price_move_micro"] + result["delta_earned_micro"] - result["delta_fees_micro"],
        current["year"],
        current["model"],
        "base",
    )
    return result


def compare_pairs(year, books, result, table):
    for pair, row in result["pairs"].items():
        left, right = pair.split("-")
        x, y = books[left], books[right]
        delta = {k: x[k] - y[k] for k in ("price_move_micro", "earned_micro", "fees_micro", "nav_micro")}
        with localcontext(prec=50):
            direct = 10000 * (Decimal(x["nav_micro"]) / y["nav_micro"]).ln()
        need(
            delta["nav_micro"]
            == row["nav_diff_micro"]
            == delta["price_move_micro"] + delta["earned_micro"] - delta["fees_micro"]
            and delta["price_move_micro"] == row["price_move_diff_micro"]
            and float(direct) == row["log_diff_bp"],
            year,
            pair,
        )
        table.append(
            dict(
                year=year,
                pair=pair,
                through=result["last_date"],
                **delta,
                log_diff_bp=row["log_diff_bp"],
                **{k + "_bp": v for k, v in row["attribution_bp"].items()},
            )
        )


def join(data, tables, baseline):
    from reconcile import check_book

    case, grid, paths, result, claims, trades = data
    year = case["year"]
    for m in "HBM":
        for report in paths[m], claims[m], trades[m]:
            need(report["status"] == "OK", year, m, report.get("issues"))
        need(
            len(paths[m]["days"]) == trades[m]["transitions"] == claims[m]["confirmed_transitions"] == 252,
            year,
            m,
            "length",
        )
    need(
        result["status"] == "OK"
        and result["transitions"] == 252
        and result["last_date"] == max(case["sessions"]),
        year,
        result.get("issues"),
    )
    match(paths["H"], paths["M"])
    books = {}
    for m in "HBM":
        path = paths[m]
        for step in path["days"]:
            ans = step["decision"]
            if ans is not None:
                for mode, proof in sorted(ans["proof"].items()):
                    tables["certificates"].append(
                        dict(
                            year=year,
                            model=m,
                            signal=step["signal"],
                            mode=mode,
                            request_sha256=ans["request_sha256"],
                            targets_sha256=digest(ans["targets"]),
                            proof_sha256=digest(proof),
                            capital=proof["capital" if m == "M" else "A"],
                        )
                    )
        record = check_book(case, grid, path, result["books"][m], claims[m], trades[m], tables)
        books[m] = record
        tables["books"].append(record)
        tables["base"].append(contrast(record, baseline[year, m]))
        for row in claims[m]["claims"]:
            tables["claims"].append(dict(year=year, model=m, **row))
    compare_pairs(year, books, result, tables["pairs"])


def validate(tables):
    need(len(tables["certificates"]) == 288 and len(tables["daily"]) == 1512, "calendar")
    by_day = Counter()
    for r in tables["orders"]:
        by_day[r["year"], r["model"], r["date"]] += r["quote_move_micro_at_order_size"]
    for r in tables["daily"]:
        key = r["year"], r["model"], r["date"]
        need(r["post_trade_error_micro"] == by_day[key], key, "error vs signal move")
    for book in tables["books"]:
        need(book["post_trade_move_error_micro"] == book["quote_move_at_order_size_micro"], "shift")


def assemble(out):
    from chart import draw

    baseline = base_table()
    tables = {
        key: []
        for key in (
            "daily",
            "books",
            "orders",
            "lots",
            "certificates",
            "base",
            "pairs",
            "claims",
            "positions",
        )
    }
    for year in ("2019", "2021"):
        join(calculate(year), tables, baseline)
    validate(tables)
    out.mkdir()
    for key, rows in tables.items():
        write_table(out, key, rows)
    draw(tables, out / "movement.svg")
    print("R92", {k: len(v) for k, v in tables.items()})


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    assemble(Path(sys.argv[1]))
