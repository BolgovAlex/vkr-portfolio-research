"""Шесть учебных счетов R84, решения на собственной предыстории"""

import csv
import json
import sys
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


kelly = load(84, "astra", "decision")
markowitz = load(84, "sol_1", "decision")
driver = load(84, "sol_2", "driver")
rights = load(84, "sol_3", "analysis")
execution = load(84, "sol_4", "analysis")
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


def probes(case, grid, paths):
    from copy import deepcopy

    year = case["year"]
    rows = []
    times = [d["date"] for d in paths["H"]["days"]]
    final = times[-1]
    cut = times[21]
    for model in "HBM":
        full = paths[model]
        small = dict(
            case,
            through=cut,
            sessions={d: v for d, v in case["sessions"].items() if d <= cut},
            signals={s: v for s, v in case["signals"].items() if v["next_session"] <= cut},
        )
        short = driver.drive(small, grid, model, dispatch)
        limited = driver.drive(dict(case, through=cut), grid, model, dispatch)
        need(
            short["status"] == limited["status"] == "OK"
            and short["prefix"]
            and limited["prefix"]
            and short["days"] == limited["days"] == full["days"][:22],
            year,
            model,
            "through",
        )
        rows.append(
            {
                "year": year,
                "model": model,
                "probe": "through",
                "status": "OK",
                "transitions": 22,
                "date": cut,
            }
        )

        def altered(request, model=model):
            if request["op"] != "decide":
                raise ValueError("после неверного доказательства вызвана операция счета")
            api = markowitz if model == "M" else kelly
            response = api.process(request)
            response["proof"]["separate/exact"]["capital" if model == "M" else "A"] = "1"
            return api.verify(request, response)

        fail = driver.drive(case, grid, model, altered)
        need(
            fail["status"] == "STOP" and fail["stop_op"] == "decide" and not fail["days"],
            year,
            model,
            "proof",
        )
        rows.append(
            {
                "year": year,
                "model": model,
                "probe": "proof",
                "status": fail["status"],
                "transitions": 0,
                "date": fail["stop_date"],
            }
        )

    broken = deepcopy(case)
    del broken["sessions"][final]
    failed = driver.drive(broken, grid, "H", dispatch)
    need(
        failed["status"] == "UNKNOWN"
        and failed["stop_date"] == final
        and failed["days"] == paths["H"]["days"][:-1],
        year,
        "tail",
    )
    rows.append(
        {
            "year": year,
            "model": "H",
            "probe": "tail",
            "status": "UNKNOWN",
            "transitions": 251,
            "date": final,
        }
    )
    missing = deepcopy(case)
    name = case["signals"][min(case["signals"])]["active"][0]
    del missing["sessions"][times[1]]["prices_cents"][name]
    partial = {m: driver.drive(dict(missing, through=times[2]), grid, m, dispatch) for m in "HBM"}
    for m in "HM":
        need(
            partial[m]["status"] == "UNKNOWN"
            and partial[m]["stop_op"] == "close"
            and partial[m]["days"] == paths[m]["days"][:1],
            year,
            m,
            "missing",
        )
    # В журнале B должно измениться ровно исходное наблюдение, но ни одна проводка
    expected_b = deepcopy(paths["B"]["days"][:3])
    del expected_b[1]["observation"]["prices_cents"][name]
    need(
        partial["B"]["days"] == expected_b and partial["B"]["status"] == "OK",
        year,
        "independent",
    )
    comp = driver.compare(partial)
    need(
        comp["status"] == "OK" and comp["last_date"] == times[0] and comp["transitions"] == 1,
        year,
        "joint end",
    )
    for model, path in partial.items():
        rows.append(
            {
                "year": year,
                "model": model,
                "probe": "missing_price",
                "status": path["status"],
                "transitions": len(path["days"]),
                "date": path.get("stop_date", times[2]),
            }
        )
    return rows


def assemble(out):
    from balance import check_book
    from figure import draw

    out.mkdir()
    tables = {
        name: []
        for name in (
            "books",
            "pairs",
            "daily",
            "lots",
            "certificates",
            "claims",
            "executions",
            "probes",
            "coverage",
        )
    }
    for year in ("2019", "2021"):
        case, grid = inputs(year)
        paths = {m: driver.drive(case, grid, m, dispatch) for m in "HBM"}
        comparison = driver.compare(paths)
        length = min(len(path["days"]) for path in paths.values())
        need(
            comparison["status"] == ("OK" if length else "UNKNOWN")
            and comparison.get("transitions") == length,
            year,
            comparison.get("issues"),
        )
        for model, path in paths.items():
            end = comparison["limits"][model]
            tables["coverage"].append(
                {
                    "year": year,
                    "model": model,
                    "status": path["status"],
                    "transitions": len(path["days"]),
                    "last_date": end["last_date"],
                    "stop_date": end["stop_date"],
                    "stop_op": end["stop_op"],
                    "joint_status": comparison["status"],
                    "joint_date": comparison["last_date"],
                    "joint_transitions": length,
                }
            )
        if length < 252 or any(path["status"] != "OK" for path in paths.values()):
            # Сохраняем полные журналы независимых счетов и доступные префиксы, не требуя годовых итогов
            folder = out / year
            folder.mkdir()
            for name, result in {**paths, "comparison": comparison}.items():
                raw = json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False)
                (folder / f"{name}.json").write_text(raw + "\n", encoding="utf-8")
            continue
        match(paths["H"], paths["M"])
        for m, path in paths.items():
            cash = rights.summarize(path)
            trades = execution.summarize(path)
            for summary in cash, trades:
                need(summary["status"] == "OK", year, m, summary.get("issues"))
            book = check_book(case, grid, path, comparison["books"][m], cash, trades, tables)
            tables["books"].append(book)
            tables["claims"].extend(dict(year=year, model=m, **row) for row in cash["claims"])
            tables["executions"].extend(trades["orders"])
            for d in path["days"]:
                if answer := d["decision"]:
                    tables["certificates"].append(
                        {
                            "year": year,
                            "model": m,
                            "signal": d["signal"],
                            "request_sha256": answer["request_sha256"],
                            "proof_sha256": driver.kit.digest(answer["proof"]),
                            "targets_sha256": driver.kit.digest(answer["targets"]),
                            "modes": len(answer["proof"]),
                            "targets": len(answer["targets"]),
                            "orders": len(d["orders"]),
                            "reserve_micro": d["reserve_micro"],
                        }
                    )
        for pair, diff in comparison["pairs"].items():
            tables["pairs"].append(
                {
                    "year": year,
                    "pair": pair,
                    "end": comparison["last_date"],
                    "transitions": comparison["transitions"],
                    "nav_diff_micro": diff["nav_diff_micro"],
                    "log_diff_bp": diff["log_diff_bp"],
                    "earned_bp": diff["attribution_bp"]["earned"],
                    "fees_bp": diff["attribution_bp"]["fees"],
                    "linear_bp": diff["initial_linear_diff_bp"],
                }
            )
        tables["probes"].extend(probes(case, grid, paths))
    for name, rows in tables.items():
        if rows:
            write_table(out, name, rows)
        print(name, len(rows))

    if any(row["year"] == "2019" for row in tables["books"]):
        draw(out)


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    assemble(Path(sys.argv[1]))
