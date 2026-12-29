"""R99 Astra. Расчет по четырем производным таблицам штаба"""

import csv
import hashlib
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from astra_gap import BOOKS, PAIRS, REGIONS, Grid, gap

BASE = "92cff144d859dc3259d86781be9c00801bf24332"
MANIFEST = "e03c8f5e94244974c763d1f1645c34115eea3e0d96705be7c7871b6fce070f3e"
P = "research/hq_reviews/r99"
YEARS = ("2019", "2020", "2021")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(value):
    return int(value) if value != "" else None


def load(root):
    def checked(path, expected):
        content = (root/path).read_bytes()
        require(hashlib.sha256(content).hexdigest() == expected, "SHA-256 "+path)
        return content.decode("utf-8")

    hashes = {}
    for line in checked(P+"/astra.sha256", MANIFEST).splitlines():
        digest, name = line.split()
        hashes[name] = digest
    tables = {}
    for name in ("years", "frontier", "costs", "points"):
        path = f"{P}/shared/{name}.csv"
        tables[name] = list(csv.DictReader(io.StringIO(checked(path, hashes[path]))))
        years = {r["year"] for r in tables[name]}
        require(years <= set(YEARS) if name == "costs" else years == set(YEARS), "Годы "+name)
    return tables


def expand_frontier(rows):
    floor = []
    u = int(rows[0]["u"])
    previous = u+1
    for row in rows:
        a, b = int(row["x_lo"]), int(row["x_hi"])
        require(u == int(row["u"]) and len(floor) == a <= b <= u, "Покрытие оси x")
        state = row["status"]
        if state == "PASS":
            y = number(row["y_min"])
            if y is None:
                state = "UNKNOWN"
            else:
                require(0 <= y <= u and y <= previous, "Граница y")
                previous = state = y
        else:
            require(state in ("FAIL", "UNKNOWN") and not row["y_min"], "Статус границы")
            require(state != "FAIL" or previous > u, "FAIL после PASS")
        floor.extend([state]*(b-a+1))
    require(len(floor) == u+1, "Правая граница x")
    return floor


def expand_costs(rows, u):
    # Строка действует с depth включительно до следующего изменения
    axis = {m: [None]*(u+1) for m in BOOKS}
    last = -1
    for i, row in enumerate(rows):
        d = int(row["depth"])
        end = int(rows[i+1]["depth"]) if i+1 < len(rows) else u+1
        require(last < d < end <= u+1, "Порядок глубин")
        for m in BOOKS:
            value = number(row[m.lower()+"_micro"])
            if value is not None:
                prior = axis[m][last] if last >= 0 else None
                require(value >= 0 and (prior is None or value <= prior), "Порядок расходов")
                require(end != u+1 or value == 0, "Расход при полной глубине")
            axis[m][d:end] = [value]*(end-d)
        last = d
    return axis


def build(tables, year):
    def part(key):
        return [r for r in tables[key] if r["year"] == year]

    records = part("years")
    base = {r["model"]: number(r["nav_micro"]) for r in records}
    require(len(records) == 3 and set(base) == set(BOOKS), "Состав книг")
    floor = expand_frontier(part("frontier"))
    costs = part("costs")
    require(all(r["side"] in ("BUY", "SELL") for r in costs), "Сторона")

    def side(key):
        return expand_costs([r for r in costs if r["side"] == key], len(floor)-1)

    return Grid(year, base, floor, side("BUY"), side("SELL"))


def panel(grid):
    return [gap(grid, pair, region) for pair in PAIRS for region in REGIONS]


def analyze(tables):
    from astra_compare import demos, independent, lead, restricted
    results = {name: [] for name in ("gaps", "leaders", "restricted", "independent", "points")}
    for year in YEARS:
        grid = build(tables, year)
        gaps = panel(grid)
        results["gaps"].extend(gaps)
        by_key = {(r["pair"], r["region"]): r for r in gaps}
        for region in REGIONS:
            rows = [by_key[p, region] for p in PAIRS]
            results["leaders"].append(lead(grid, rows, region))
        for pair in PAIRS:
            full = by_key[pair, "ALL"]
            results["independent"].append(independent(grid, full))
            results["restricted"].append(restricted(grid, full, by_key[pair, "DIAGONAL"]))
        results["points"].extend(demos(grid, tables["points"]))
    return results


def summary(tables, results):
    gaps = results["gaps"]
    submitted = sum(int(r["submitted"]) for r in tables["years"])
    recorded = sum(int(r["recorded"]) for r in tables["years"])
    status = {r["status"] for r in gaps}
    return dict(role="astra", base=BASE, manifest_sha256=MANIFEST,
                status="UNKNOWN" if "UNKNOWN" in status else "FAIL" if "FAIL" in status else "PASS",
                submitted=submitted, recorded=recorded, missing=submitted-recorded,
                projections=len(gaps), confirmed=sum(r["status"] == "PASS" for r in gaps),
                unresolved=[{k: r[k] for k in ("year", "pair", "region", "status", "reason")}
                            for r in gaps if r["status"] != "PASS"],
                leaders=results["leaders"], market_depth="UNKNOWN", actual_execution="UNKNOWN",
                adaptive_result="UNKNOWN", unrecorded_outcomes="UNKNOWN", trading_run="STOP",
                limits=["Условная модель США, независимые старты, фиксированные количества",
                        "Глубина в целых USD на уровень каждого выпуска по исходной цене",
                        "Только подтвержденная общая область цены и резерва"])


def run(root, out):
    from astra_text import section
    tables = load(root)
    results = analyze(tables)
    info = summary(tables, results)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in results.items():
        with (out/(name+".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out/"summary.json").write_text(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True)
                                    +"\n", encoding="utf-8")
    (out/"section.md").write_text(section(results, info), encoding="utf-8")
    return info


if __name__ == "__main__":
    print(run(Path(sys.argv[1]), Path(sys.argv[2]))["status"])
