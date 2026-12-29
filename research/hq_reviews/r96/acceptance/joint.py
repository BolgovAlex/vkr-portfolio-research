"""Сверка чисел, использованных при сборке главы и демонстрации США"""

import csv
import re
import sys
from fractions import Fraction as Q
from functools import cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROUND = HERE.parent
ROOT = ROUND.parents[2]
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
FIELDS = "id scope period metric value unit source_path source_key limit".split()
SCOPES = {"ARCHIVE", "BRIDGE", "COMMON", "DATA", "FORECAST", "SYNTHETIC"}


def check(condition, *reason):
    if not condition:
        raise ValueError(reason)


def output(role):
    return ROUND / "results" / role / "output"


@cache
def table(path):
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    check(rows and all(None not in row and None not in row.values() for row in rows), path)
    return rows


def at(role, name, **keys):
    rows = [row for row in table(output(role) / f"{name}.csv") if all(row[k] == v for k, v in keys.items())]
    check(len(rows) == 1, name, keys)
    return rows[0]


def close(a, b, why):
    check(abs(Q(a) - Q(b)) <= Q(1, 10**10), why, a, b)


def lookup(role, item, source):
    key = item["source_key"]
    if role == "sol_3":
        keys, field = key.rsplit("/", 1)
        options = []
    else:
        keys, tail = re.split("[,;|]field=", key)
        field, *options = tail.split(",")
    selectors = dict(
        chunk.split("=", 1) for chunk in re.split("[,;|]" if role == "sol_1" else "[,;]", keys)
    )
    rows = [r for r in table(source) if all(r[k] in x.split("|") for k, x in selectors.items())]
    if options == ["count_positive"]:
        check(len(rows) == 3 and {x["year"] for x in rows} == {"2019", "2020", "2021"}, key)
        return sum(Q(r[field]) > 0 for r in rows)
    check(len(rows) == 1 and options in ([], ["scale=100"]), item["id"], key, options)
    raw = rows[0][field]
    if raw == "UNKNOWN":
        return raw
    return Q(raw) * (100 if options else 1)


def verify_roles():
    seen = set()
    counts = []
    for role in ROLES:
        permitted = {ROOT / p[1:] for p in (ROUND / (role + "-paths.txt")).read_text().splitlines()}
        rows = table(output(role) / "claims.csv")
        check(list(rows[0]) == FIELDS, role)
        numeric = unknown = notes = 0
        for item in rows:
            ref = item["id"]
            check(
                all(item.values()) and ref.startswith(role) and ref not in seen and item["scope"] in SCOPES,
                ref,
            )
            seen.add(ref)
            source = (ROOT / item["source_path"]).resolve()
            check(source.is_file() and (source in permitted or source.parent == output(role)), ref, source)
            if source.suffix == ".md":
                # Ссылки на формулировки в тексте сверяются при редактуре главы
                notes += 1
                continue
            check(source.suffix == ".csv", ref)
            actual = lookup(role, item, source)
            if actual == "UNKNOWN" or item["value"] == "UNKNOWN":
                check(actual == item["value"], ref)
                unknown += 1
            else:
                close(actual, item["value"], ref)
                numeric += 1
        counts.append([role, len(rows), numeric, unknown, notes])
    return counts


def connect():
    # Сопоставление выполнено на тех же книгах и датах, что в исходных разделах
    annual = table(ROUND.parent / "r91/acceptance/output/annual.csv")
    comparison = table(ROUND.parent / "r95/acceptance/output/comparison.csv")
    for row in annual:
        year, pair = row["year"], row["pair"]
        (month,) = [t for t in comparison if t["year"] == year and t["pair"] == pair]
        close(row["annual_bp"], 12 * Q(month["mean_bp"]), (year, pair))
        if pair == "H-M":
            m = at("sol_1", "archive_scale", year=year, pair=pair)
            close(m["mean_bp_per_month"], month["mean_bp"], "H-M")
        else:
            m = at("astra", "calendar", year=year, pair=pair)
            # В R90 каждый из 11 логарифмов округлен до девяти знаков, в R91 сумма до пятнадцати
            check(
                int(m["intervals"]) == 11
                and abs(Q(m["internal_sum_bp"]) - Q(row["core_bp"])) <= Q(11, 2 * 10**9) + Q(1, 2 * 10**15),
                year,
                pair,
                "core",
            )
        if year == "2020":
            bridge = at("sol_2", "bridge", pair=pair)
            for unit, field in [("usd", "annual_gap_usd"), ("bp", "annual_bp")]:
                close(row[field], Q(bridge["archive_30_" + unit]) + Q(bridge["last_day_" + unit]), pair)
                close(
                    bridge["common_30_" + unit],
                    Q(bridge["archive_30_" + unit]) + Q(bridge["version_change_" + unit]),
                    pair,
                )
    for pair in ("B-H", "B-M"):
        r = at("astra", "selection", year="ALL", pair=pair)
        close(Q(r["mean_bp"]) * 33, Q(r["selected_mean_bp"]) * 22 + Q(r["omitted_mean_bp"]) * 11, pair)
    for year in ("2019", "2021"):
        b = at("sol_1", "year_balance", year=year, pair="H-M")
        close(
            b["nav_diff_usd"],
            sum(Q(b[s + "_diff_usd"]) for s in ("price_move", "earned", "negative_fee")),
            year,
        )
    gaps = at("sol_3", "coverage", period="2019/2021")
    info = at("sol_3", "right_price_overlap", period="2019/2021")
    check(
        int(gaps["price_gaps"]) - int(gaps["excluded"])
        == int(gaps["remaining"])
        == int(info["keys"])
        == sum(int(info[k]) for k in ("both", "only_rate", "only_cta", "neither")),
        "coverage",
    )
    for model in "HBM":
        t = at("sol_4", "walk_thin", model=model)
        close(
            Q(t["thin_total_usd_exact"]) - Q(t["walk_total_usd_exact"]),
            Q(t["matched_all_in_delta_usd_exact"]) + Q(t["volume_effect_usd_exact"]),
            model,
        )
    for rate in ("3", "10"):
        r = at("sol_4", "reserve_example", year="2020", model="B", rate_bp=rate)
        margin = (
            Q(r["signal_cash_usd_exact"])
            - Q(int(rate) - 3, 10000) * Q(r["prior_recorded_nominal_usd_exact"])
            - (1 + Q(int(rate), 10000)) * Q(r["purchase_limits_usd_exact"])
        )
        close(margin, r["margin_usd_exact"], rate)
        check(r["spendability"] == "UNKNOWN", rate)


def run(out):
    rows = verify_roles()
    connect()
    out.mkdir()
    with (out / "sources.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["role", "claims", "numeric_csv", "unknown_csv", "text_refs"])
        w.writerows(rows)
    print("R96", len(rows), "разделов,", sum(r[1] for r in rows), "ссылок на значения и условия")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
