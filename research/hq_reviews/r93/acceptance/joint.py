"""Шесть учебных счетов R93, решения на собственной предыстории"""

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


kelly = load(93, "astra", "decision")
markowitz = load(93, "sol_1", "decision")
driver = load(93, "sol_2", "driver")
rights = load(93, "sol_3", "analysis")
execution = load(93, "sol_4", "analysis")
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
    return case, grid, paths


def common_slice(path, count, through):
    return dict(
        path, status="OK", issues=[], prefix=True, available_through=through, days=path["days"][:count]
    )


def horizon(paths, result, table):
    """Сохраняем индивидуальную границу даже при отсутствии общего результата"""
    n = min(len(p["days"]) for p in paths.values())
    need(
        result.get("transitions") == n and result["status"] == ("OK" if n else "UNKNOWN"),
        "comparison",
        result.get("issues"),
    )
    for m, path in paths.items():
        days = path["days"]
        last = days[-1]["day"]["account"] if days else path["initial"]
        need(last["date"] == result["limits"][m]["last_date"], m, "last date")
        table.append(
            dict(
                year=path["year"],
                model=m,
                status=path["status"],
                transitions=len(days),
                last_date=last["date"],
                stop_date=path.get("stop_date"),
                stop_op=path.get("stop_op"),
                issues=json.dumps(path["issues"], ensure_ascii=False, sort_keys=True),
                account=json.dumps(last, sort_keys=True, separators=(",", ":")),
                common_date=result["last_date"],
                common_transitions=n,
                comparison=result["status"],
                annual="OK" if n == 252 else "UNKNOWN",
            )
        )
    return n


def match(path_h, path_m):
    previous = None
    for h, m in zip(path_h["days"], path_m["days"], strict=True):
        if h["decision"] and previous:
            x, y = previous
            need(x["date"] == y["date"] == h["signal"] == m["signal"], h["date"], "date")
            if dict(x, model="M") == y:
                need(h["decision"]["targets"] == m["decision"]["targets"], h["date"], "targets")
        if h["day"]["decision_account"]:
            previous = h["day"]["decision_account"], m["day"]["decision_account"]


def packet(step):
    return {r["security_id"]: (r["change"], r["limit_cents"], r["required_exit"]) for r in step["orders"]}


def target(step):
    if step["decision"]:
        return {s: t["shares"] for s, t in step["decision"]["targets"].items()}


def history(year, paths, books, result, tables):
    daily = {(r["model"], r["date"]): r for r in tables["daily"] if r["year"] == year}
    for pair, item in result["pairs"].items():
        left, right = pair.split("-")
        x, y = books[left], books[right]
        a, b = paths[left], paths[right]
        hist = item["history"]
        tag = dict(year=year, pair=pair)
        c = rights.compare_pair(a, b)
        e = execution.compare_pair(a, b)
        for rep in c, e:
            need(
                rep["status"] == "OK"
                and rep["pair"] == pair
                and rep["year"] == year
                and rep["through"] == hist["through"] == result["last_date"]
                and rep["transitions"] == hist["transitions"] == result["transitions"],
                tag,
                rep.get("issues"),
            )
        for k in ("earned", "paid", "open", "gross", "fees", "quote_move"):
            key = "quote_move_filled_micro" if k == "quote_move" else k + "_micro"
            rep = c if k in ("earned", "paid", "open") else e
            need(rep["totals"][k + "_diff_micro"] == x[key] - y[key], tag, k)
        money = {k: 0 for k in ("price_move", "earned", "fees")}
        counts = Counter()
        for u, v, line, claim in zip(a["days"], b["days"], hist["rows"], c["rows"], strict=True):
            day = u["date"]
            need(day == v["date"] == line["date"] == claim["date"], tag, day)
            p, q = daily[left, day], daily[right, day]
            for k in money:
                money[k] += p[k + "_micro"] - q[k + "_micro"]
            stock1, stock2 = (s["day"]["account"]["stock"] for s in (u, v))
            gap = p["nav_micro"] - q["nav_micro"]
            free = p["cash_micro"] - q["cash_micro"] - p["paid_micro"] + q["paid_micro"]
            need(
                p["earned_micro"] - q["earned_micro"]
                == claim["earned_diff_micro"]
                == line["earned_diff_micro"]
                and p["paid_micro"] - q["paid_micro"] == claim["paid_diff_micro"]
                and p["rights_micro"] - q["rights_micro"] == claim["open_diff_micro"]
                and free == line["free_cash_diff_micro"]
                and gap == line["nav_diff_micro"] == money["price_move"] + money["earned"] - money["fees"]
                and money["price_move"] == line["cumulative_price_move_diff_micro"]
                and money["earned"] == line["cumulative_earned_diff_micro"]
                and -money["fees"] == line["cumulative_negative_fees_diff_micro"],
                tag,
                day,
                "decomposition",
            )
            stamps = dict(
                targets=(target(u) != target(v) if u["decision"] else None),
                orders=packet(u) != packet(v),
                composition=stock1.keys() != stock2.keys(),
                quantities=stock1 != stock2,
                free_cash=bool(free),
                nav=bool(gap),
            )
            for field, value in stamps.items():
                need(line[field + "_different"] is value, tag, day, field)
                counts[field + "_differences"] += int(bool(value))
            counts["equal_quantities_different_nav"] += int(stock1 == stock2 and gap != 0)
            tables["trace"].append(
                dict(
                    line, open_diff_micro=claim["open_diff_micro"], paid_diff_micro=claim["paid_diff_micro"]
                )
            )
        need(all(hist["counts"][k] == v for k, v in counts.items()), tag, "counts")
        tables["channels"].append(
            {**tag, "through": hist["through"], **hist["counts"], **c["totals"], **e["totals"]}
        )
        for label, point in hist["checkpoints"].items():
            tables["checkpoints"].append({**tag, "point": label, **point})
        for key, rows in [("claim_pairs", c["claim_rows"]), ("order_pairs", e["rows"])]:
            tables[key].extend({**tag, **row} for row in rows)


def base_table():
    with (HQ / "r92/acceptance/output/books.csv").open(newline="") as src:
        items = list(csv.DictReader(src))
    baseline = {(r["year"], r["model"]): r for r in items}
    need(len(baseline) == len(items) == 6, "R92")
    return baseline


def digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("ascii")
    ).hexdigest()


def contrast(current, old):
    result = {k: current[k] for k in ("year", "model")}
    for k in ("orders", "price_move_micro", "gross_micro", "fees_micro", "earned_micro", "nav_micro"):
        result["base_" + k] = int(old[k])
        result["delta_" + k] = current[k] - int(old[k])
    need(
        result["delta_nav_micro"]
        == result["delta_price_move_micro"] + result["delta_earned_micro"] - result["delta_fees_micro"],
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

    case, grid, paths = data
    year = case["year"]
    result = driver.compare(paths)
    n = horizon(paths, result, tables["coverage"])
    if n == 0:
        return
    if n < 252:
        paths = {m: common_slice(path, n, result["last_date"]) for m, path in paths.items()}
    claims = {m: rights.summarize(path) for m, path in paths.items()}
    trades = {m: execution.summarize(path) for m, path in paths.items()}
    for m in "HBM":
        for report in claims[m], trades[m]:
            need(report["status"] == "OK", year, m, report.get("issues"))
        need(
            len(paths[m]["days"]) == trades[m]["transitions"] == claims[m]["confirmed_transitions"] == n,
            year,
            m,
            "length",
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
                            capital=proof[
                                "capital" if m == "M" or step["signal"] == min(case["signals"]) else "A"
                            ],
                        )
                    )
        record = check_book(case, grid, path, result["books"][m], claims[m], trades[m], tables)
        books[m] = record
        tables["books"].append(record)
        if n == 252:
            tables["base"].append(contrast(record, baseline[year, m]))
        for row in claims[m]["claims"]:
            tables["claims"].append(dict(year=year, model=m, **row))
    compare_pairs(year, books, result, tables["pairs"])
    history(year, paths, books, result, tables)


def validate(tables):
    need(len(tables["daily"]) == sum(r["common_transitions"] for r in tables["coverage"]), "calendar")
    if all(r["annual"] == "OK" for r in tables["coverage"]):
        need(len(tables["certificates"]) == 288, "certificates")
    by_day = Counter()
    for r in tables["orders"]:
        by_day[r["year"], r["model"], r["date"]] += (
            r["filled"] * (r["close_cents"] - r["signal_mark_cents"]) * 10000
        )
    for r in tables["daily"]:
        key = r["year"], r["model"], r["date"]
        need(r["post_trade_error_micro"] == by_day[key], key, "error vs signal move")
    for book in tables["books"]:
        need(book["post_trade_move_error_micro"] == book["quote_move_filled_micro"], "shift")


def empty_tables():
    return {
        key: []
        for key in (
            "first",
            "trace",
            "channels",
            "checkpoints",
            "claim_pairs",
            "order_pairs",
            "daily",
            "books",
            "orders",
            "lots",
            "certificates",
            "base",
            "pairs",
            "claims",
            "positions",
            "coverage",
        )
    }


def check_limits(data, baseline):
    """Изолированные срезы сохраненного пути без повторной подачи заявок"""
    case, grid, paths = data
    results = []
    for n, status in ((0, "UNKNOWN"), (1, "STOP"), (251, "UNKNOWN")):
        days = paths["H"]["days"]
        cut = dict(
            paths["H"],
            status=status,
            issues=[dict(key="H", reason="SYNTHETIC_PROBE")],
            stop_op="decide" if not n else "close",
            stop_date=days[n]["date"] if n else days[0]["signal"],
            days=days[:n],
        )
        trial = empty_tables()
        join((case, grid, dict(paths, H=cut)), trial, baseline)
        validate(trial)
        row = trial["coverage"][0]
        need(
            not trial["base"]
            and row["annual"] == "UNKNOWN"
            and row["status"] == status
            and len(trial["pairs"]) == (3 if n else 0)
            and len(trial["daily"]) == 3 * n
            and row["common_transitions"] == n
            and row["last_date"] == row["common_date"]
            and all(b["through"] == row["common_date"] for b in trial["books"]),
            n,
            "prefix",
        )
        results.append(row)
    return results


def rejected_close(data, baseline, day, code, price):
    """Только одна операция закрытия и учета на копии уже сохраненных заявок каждой книги"""
    from copy import deepcopy

    case, grid, paths = data
    cut = deepcopy(case["sessions"][day])
    cut["prices_cents"][code] = price
    limited = dict(case, sessions={k: v for k, v in case["sessions"].items() if k < day} | {day: cut})
    copies = {}
    for model, path in paths.items():
        days = [s for s in path["days"] if s["date"] <= day]
        step = deepcopy(days[-1])
        need(step["date"] == day and step["decision"], model, day)
        previous = path["initial"] if len(days) == 1 else days[-2]["day"]["account"]
        common = dict(
            synthetic=True,
            year=case["year"],
            model=model,
            signal=step["signal"],
            date=day,
            calendar=grid,
            account=previous,
            orders=step["orders"],
        )
        prices = {s: cut["prices_cents"][s] for s in step["close"]["prices_cents"]}
        close = dispatch(dict(common, op="close", prices_cents=prices))
        need(close["status"] == "OK", model, close.get("issues"))
        account = dispatch(
            dict(
                common, op="day", reserve_micro=step["reserve_micro"], actions=step["actions"], close=close
            )
        )
        need(account["status"] == "OK", model, account.get("issues"))
        step.update(close=close, day=account, observation=cut)
        days[-1] = step
        copies[model] = common_slice(dict(path, days=days), len(days), day)
    trial = empty_tables()
    join((limited, grid, copies), trial, baseline)
    validate(trial)
    results = []
    for m in "HM":
        step = copies[m]["days"][-1]
        account = step["day"]["account"]
        (order,) = [
            r for r in trial["orders"] if r["model"] == m and r["date"] == day and r["security_id"] == code
        ]
        failed = step["day"]["failed_exits"]
        need(
            order["status"] == "LIMIT_REJECT"
            and order["filled"] == order["fee_micro"] == 0
            and order["held"] == account["stock"].get(code, 0)
            and failed == ([code] if order["required_exit"] else [])
            and not any(r["origin"] == day and r["security_id"] == code for r in account["unsettled"])
            and not trial["base"]
            and all(r["annual"] == "UNKNOWN" for r in trial["coverage"]),
            m,
            day,
            code,
        )
        results.append(
            dict(
                date=day,
                model=m,
                security_id=code,
                held=order["held"],
                ordered=order["order_change"],
                limit_cents=order["limit_cents"],
                close_cents=price,
                filled=order["filled"],
                fee_micro=order["fee_micro"],
                remaining=account["stock"].get(code, 0),
                failed_exit=bool(failed),
                nav_micro=account["nav_micro"],
                common_transitions=len(copies[m]["days"]),
                annual="UNKNOWN",
            )
        )
    return results


def assemble(out):
    from chart import draw

    baseline = base_table()
    tables = empty_tables()
    for year in ("2019", "2021"):
        data = calculate(year)
        join(data, tables, baseline)
        if year == "2019" and all(len(p["days"]) == 252 for p in data[2].values()):
            tables["prefix_probes"] = check_limits(data, baseline)
            tables["refusal_probes"] = rejected_close(
                data, baseline, "2019-03-01", "CUSIP.ZZ0000002", 893
            ) + rejected_close(data, baseline, "2019-01-02", "CUSIP.ZZ0000016", 1139)
    validate(tables)
    out.mkdir()
    for key, rows in tables.items():
        if rows:
            write_table(out, key, rows)
    if len(tables["base"]) == 6:
        draw(tables, out / "movement.svg")
    print("R93", {k: len(v) for k, v in tables.items()})


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    assemble(Path(sys.argv[1]))
