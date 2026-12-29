"""R100 Astra, условная однократная продажа на последнем закрытии"""

import csv
from fractions import Fraction as Q
import hashlib
import io
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from astra_geometry import (Book, DISCOUNTS, FEES, PAIRS, TARGETS, Z_MAX, classify,
                            intervals, log_bp, loss, map_root, nearest, orders, root)

BASE = "93a6f6c1580c28f9d4975d51d68599bed40b473f"
PIN = "e0cdf3b007f0a162a18cb8040dd2b288154bfa5a4c9ac4ea7646b08f0629df72"
DIR = "research/hq_reviews/r100"
YEARS = ("2019", "2020", "2021")
MODELS = ("B", "H", "M")
BEFORE = ("nav_micro", "cash_micro", "sales_micro", "rights_micro", "stocks_micro")
AFTER = ("gross_micro", "fee_micro", "net_micro", "value_micro")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def load(repo):
    def checked(path, expected):
        content = (repo/path).read_bytes()
        require(hashlib.sha256(content).hexdigest() == expected, "SHA-256 "+path)
        return content.decode("utf-8")

    path = DIR+"/shared/end.csv"
    manifest = checked(DIR+"/astra.sha256", PIN)
    digest, = [line.split()[0] for line in manifest.splitlines() if line.split()[1] == path]
    return list(csv.DictReader(io.StringIO(checked(path, digest))))


def prepare(records):
    books, points, known = {}, {}, {}
    for r in records:
        year, m, b, f = r["year"], r["model"], int(r["b"]), int(r["f"])
        key = year, m, b, f
        require(key not in points and r["date"] == year+"-12-31", "Ключ или дата "+str(key))
        missing = [k for k in BEFORE+AFTER if r[k] == ""]
        for field in BEFORE:
            if field not in missing:
                v = Q(r[field])
                require(known.setdefault((year, m, field), v) == v, "Разные состояния одного счета")
        book = None
        if not any(k in missing for k in BEFORE):
            nav, cash, sales, rights, stocks = (Q(r[k]) for k in BEFORE)
            require(nav == cash+sales+rights+stocks, "Состав NAV "+str(key))
            book = Book(nav, stocks)
        # Постоянные параметры для непрерывной геометрии берем из исходной строки
        if b == f == 0:
            books[year, m] = book
        value = None
        if not missing and book is not None:
            gross, fee, net, value = (Q(r[k]) for k in AFTER)
            require(gross == book.stocks*(1-Q(b, 10000)) and fee == gross*Q(f, 10000)
                    and net == gross-fee and value == book.value(loss(b, f)),
                    "Проверка условного выхода "+str(key))
        points[key] = (value, "|".join(m+"/"+k for k in missing))
    require(set(points) == set(product(YEARS, MODELS, DISCOUNTS, FEES)), "Сетка оценок")
    return books, points


def compare(year, pair, b, f, points):
    left, right = pair.split("-")
    x, p = points[year, left, b, f]
    y, q = points[year, right, b, f]
    order, band = classify(x, y)
    ok = band != "UNKNOWN"
    return dict(year=year, pair=pair, b=b, f=f, status="OK" if ok else "UNKNOWN",
                difference_micro=x-y if x is not None and y is not None else None,
                log_bp=log_bp(x/y) if ok else None, band=band, order=order,
                left_micro=x, right_micro=y, z=loss(b, f),
                reason="|".join(s for s in (p, q) if s) or ("" if ok else "NONPOSITIVE"))


def sensitivity(left, right):
    if left is None or right is None:
        return dict(status="UNKNOWN", initial_ratio=None, left_stock_share=None, right_stock_share=None,
                    difference_slope_micro=None, log_direction="UNKNOWN")
    diff = right.share-left.share
    return dict(status="OK", initial_ratio=Q(left.nav, right.nav),
                left_stock_share=left.share, right_stock_share=right.share,
                difference_slope_micro=right.stocks-left.stocks,
                log_direction="UP" if diff > 0 else "DOWN" if diff < 0 else "CONSTANT")


def leaders(year, books, year_orders):
    row: dict = dict(year=year, status="UNKNOWN", initial_order="", leader="",
                     initial_gap_micro=None, example_gap_micro=None, stress_gap_micro=None,
                     min_gap_micro=None, min_z=None, min_rival="", loss_z=None,
                     loss_status="UNKNOWN", loss_rival="")
    if None in books.values():
        return row
    ranking = sorted(books, key=lambda m: books[m].nav, reverse=True)
    top = ranking[0]

    def distance(z):
        return min((books[top].value(z)-books[m].value(z), m) for m in ranking[1:])

    if distance(0)[0] == 0:
        row.update(status="INITIAL_TIE", initial_order=year_orders[0]["order"],
                   initial_gap_micro=Q(0), loss_status="INITIAL_TIE")
        return row
    z = min((Q(0), Z_MAX), key=lambda v: distance(v)[0])
    margin, rival = distance(z)
    first = next((r for r in year_orders if r["leaders"] != top), None)
    row.update(status="OK", initial_order=year_orders[0]["order"], leader=top,
               initial_gap_micro=distance(0)[0], example_gap_micro=distance(loss(10, 3))[0],
               stress_gap_micro=distance(Z_MAX)[0], min_gap_micro=margin, min_z=z, min_rival=rival,
               loss_z=first["lo"] if first else None, loss_status=first["area"] if first else "NONE",
               loss_rival=first["leaders"].replace(top, "").strip("=") if first else "")
    return row


def analyze(records):
    base, points = prepare(records)
    out = {k: [] for k in ("gaps", "roots", "thresholds", "intervals", "z_intervals",
                           "sensitivity", "nearest", "orders", "leaders")}
    for year in YEARS:
        books = {m: base[year, m] for m in MODELS}
        year_roots = []
        for pair in PAIRS:
            left, right = (books[k] for k in pair.split("-"))
            key = dict(year=year, pair=pair)
            out["gaps"].extend(compare(year, pair, b, f, points) for b, f in product(DISCOUNTS, FEES))
            out["sensitivity"].append({**key, **sensitivity(left, right)})
            roots = [root(left, right, t) for t in TARGETS]
            for r in roots:
                year_roots.append(r)
                out["roots"].append({**key, **r})
                out["nearest"].append({**key, **nearest(left, right, r)})
                out["thresholds"].extend({**key, **map_root(r, f)} for f in FEES)
            out["z_intervals"].extend({**key, **v} for v in intervals(left, right, roots))
            for f in FEES:
                out["intervals"].extend({**key, "f": f, **v} for v in intervals(left, right, roots, f))
        seq = orders(books, year_roots)
        out["orders"].extend({"year": year, **v} for v in seq)
        out["leaders"].append(leaders(year, books, seq))
    return out


def summary(out):
    gaps = out["gaps"]
    roots = out["roots"]
    status = ("UNKNOWN" if any(r["status"] == "UNKNOWN" for r in gaps+roots) else "OK")
    info: dict = dict(role="astra", base=BASE, manifest_sha256=PIN, status=status,
                z_max=Z_MAX, comparisons=len(gaps),
                missing_comparisons=sum(r["status"] == "UNKNOWN" for r in gaps),
                root_counts={s: sum(r["status"] == s for r in roots)
                             for s in ("ROOT", "ALL", "NONE", "UNKNOWN")},
                roots_in_scope=sum(r["location"] == "IN_SCOPE" for r in roots),
                leaders=out["leaders"], market_execution="UNKNOWN", available_cash="UNKNOWN",
                full_S01="UNKNOWN", annual_scenario_risk="UNKNOWN", trading_run="STOP",
                limits=["Раздельные годовые старты США на данных разработки",
                        "Условная оценка без новых сделок, пропуски исполнения не восстановлены",
                        "За пределами скидки 0-500 б.п. только алгебраическая диагностика"])
    if status == "OK":
        for name, targets in (("order", {"EQUAL"}), ("utility", {"LEFT", "RIGHT"})):
            info["nearest_"+name] = min((r for r in out["nearest"] if r["target"] in targets),
                                        key=lambda r: r["factor"])
            info["nearest_"+name+"_root"] = min(
                (r for r in out["thresholds"] if r["target"] in targets and r["status"] == "ROOT"),
                key=lambda r: r["distance_b"], default=None)
    return info


def run(repo, out):
    from astra_text import section
    records = load(repo)
    tables = analyze(records)
    info = summary(tables)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out/(name+".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out/"summary.json").write_text(json.dumps(info, default=str, sort_keys=True, indent=2,
                                                ensure_ascii=False)+"\n", encoding="utf-8")
    (out/"section.md").write_text(section(tables, info, records), encoding="utf-8")
    return info


if __name__ == "__main__":
    print(run(Path(sys.argv[1]), Path(sys.argv[2]))["status"])
