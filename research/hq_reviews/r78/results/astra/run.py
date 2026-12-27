"""R78 Astra. Устойчивость среднего логарифмического преимущества на готовых интервалах"""

import csv
from datetime import date
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as Q
import hashlib
import json
from math import prod
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = "a8f9e38b6b6ebd6d7553b0bf5209d1171d1f83b0"
MANIFEST = "9a026d136599dfab5afb60ffbe60c475c0aec656ef28d79345ebd3db9b483689"
YEARS = ("2019", "2020", "2021")
SCOPES = (*YEARS, "EQUAL")
PAIRS = ("B-M", "B-H", "H-M")
NUMBERS = range(1, 12)
GOAL = Q(201, 200)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def load(root):
    inventory = HERE/"inputs.sha256"
    if digest(inventory) != MANIFEST:
        raise ValueError("STOP изменена опись роли")
    for line in inventory.read_text(encoding="utf-8").splitlines():
        sha, name = line.split("  ", 1)
        if digest(root/name) != sha:
            raise ValueError(f"STOP изменен вход {name}")
    hq = root/"research/hq_reviews"
    return read_csv(hq/"r78/shared/periods.csv"), read_csv(hq/"r70/archive/daily.csv")


def aligned(grid, daily):
    nav = {(year, model): {} for year in YEARS for model in "BHM"}
    for row in daily:
        key = row["year"], row["model"]
        day = row["date"]
        if key not in nav or day in nav[key] or date.fromisoformat(day).isoformat() != day:
            raise ValueError(f"STOP ключ {key} {day}")
        if not row["nav_usd"]:
            raise ValueError(f"UNKNOWN нет оценки {key} {day}")
        value = Q(row["nav_usd"])
        if value <= 0:
            raise ValueError(f"STOP логарифм {key} {day}")
        nav[key][day] = value
    periods = {}
    for row in grid:
        year, i = row["year"], int(row["i"])
        if year not in YEARS or not 0 <= i <= 12 or (year, i) in periods:
            raise ValueError(f"STOP номер {year} {i}")
        expected = {0: "opening", 12: "closing"}.get(i, "complete")
        if row["kind"] != expected:
            raise ValueError(f"STOP тип {year} {i}")
        periods[year, i] = row
    checks = {}
    for year, target in zip(YEARS, (231, 231, 230)):
        days = list(nav[year, "B"])
        for m in "BHM":
            dates = list(nav[year, m])
            if not days or dates != days or dates != sorted(dates):
                diff = sorted(set(days) ^ set(dates))
                raise ValueError(f"UNKNOWN календарь {year} {m} против B {diff[:2]}")
            if (dates[0] != f"{int(year)-1}-12-31" or dates[-1] != year+"-12-31"
                    or nav[year, m][dates[0]] != 100_000):
                raise ValueError(f"STOP границы старта {year} {m}")
        pos = count = 0
        for i in range(13):
            r = periods.get((year, i))
            if r is None:
                raise ValueError(f"UNKNOWN нет интервала {year} {i}")
            sessions = int(r["sessions"])
            if (sessions <= 0 or pos+sessions >= len(days) or days[pos] != r["start"]
                    or days[pos+sessions] != r["end"]):
                raise ValueError(f"STOP даты {year} {i} {r['start']} {r['end']}")
            pos += sessions
            if i in NUMBERS:
                count += sessions
        if pos != len(days)-1 or count != target:
            raise ValueError(f"STOP полнота календаря {year}")
        checks[year] = dict(dates_per_book=len(days), full_sessions=count,
                            from_date=periods[year, 1]["start"], to_date=periods[year, 11]["end"])
    return periods, nav, checks


def sign(x):
    return (x > 0) - (x < 0)


def test_threshold(ratio, n):
    """Знак разности среднего и порога по двум целым без логарифмов"""
    if n < 1 or ratio <= 0:
        raise ValueError("STOP область среднего")
    return sign(ratio.numerator**12 * 200**n - ratio.denominator**12 * 201**n)


def growth(ratio, n=1):
    if ratio == 1:
        return Decimal(0)
    return (Decimal(ratio.numerator)/ratio.denominator).ln()*10_000/n


def fmt(value):
    return format(value, ".9f")


def interval_data(periods, nav):
    values, rows = {}, []
    for year in YEARS:
        for i in NUMBERS:
            r = periods[year, i]
            a, b = r["start"], r["end"]
            factors = {m: nav[year, m][b]/nav[year, m][a] for m in "BHM"}
            for key in PAIRS:
                x, y = key.split("-")
                ratio = factors[x]/factors[y]
                values[year, i, key] = ratio
                delta = growth(ratio)
                threshold_sign = test_threshold(ratio, 1)
                rows.append(dict(year=year, i=i, start=a, end=b, sessions=int(r["sessions"]),
                                 pair=key, ratio=str(ratio), d_bp=fmt(delta), sign=sign(ratio-1),
                                 threshold_sign=threshold_sign, at_least=int(threshold_sign >= 0),
                                 year_contribution_bp=fmt(delta/11), equal_contribution_bp=fmt(delta/33)))
            if values[year, i, "B-M"] != values[year, i, "B-H"]*values[year, i, "H-M"]:
                raise AssertionError((year, i, "разложение"))
    return values, rows


def summary_row(scope, key, data, periods) -> dict:
    n = len(data)
    aggregate = prod(data.values())
    positive = sum(v > 1 for v in data.values())
    negative = sum(v < 1 for v in data.values())
    above = sum(test_threshold(v, 1) >= 0 for v in data.values())
    majority = 1 if positive*2 > n else -1 if negative*2 > n else 0
    mean = growth(aggregate, n)
    result: dict = dict(scope=scope, pair=key, n=n, product_ratio=str(aggregate),
                  mean_bp=fmt(mean), mean_sign=sign(aggregate-1),
                  threshold_sign=test_threshold(aggregate, n), positives=positive,
                  negatives=negative, zeros=n-positive-negative, pos_share=str(Q(positive, n)),
                  at_least=above, at_least_share=str(Q(above, n)), majority_sign=majority)
    for label, fn in (("strongest", max), ("weakest", min)):
        v = fn(data.values())
        positions = [(y, i) for (y, i), value in data.items() if value == v]
        result[label] = [dict(year=y, i=i, start=periods[y, i]["start"], end=periods[y, i]["end"],
                              d_bp=fmt(growth(v)), contribution_bp=fmt(growth(v)/n))
                         for y, i in positions]
    return result


def events(old, new):
    """Различать точное равенство, строгую смену и изменение критерия с включением границы"""
    if new == old:
        return "SAME"
    if not new:
        return "EQUALITY"
    if not old:
        return "LEAVE_EQUALITY"
    return "STRICT_FLIP"


def block_label(start, end):
    return str(start) if start == end else f"{start}-{end}"


def sensitivity(scope, key, data, original):
    base = prod(data.values())
    initial_mean = growth(base, len(data))
    initial_sign, initial_goal = original["mean_sign"], original["threshold_sign"]
    first: dict = {k: None for k in ("strict_flip", "zero", "goal_change", "goal_tie", "strict_goal_flip")}
    blocks, bounds = [], []
    for length in range(1, 11):
        cases = []
        for left in range(1, 13-length):
            right = left+length-1
            keep = [r for (_, i), r in data.items() if not left <= i <= right]
            n = len(keep)
            value = prod(keep)
            mean = growth(value, n)
            new_sign = sign(value-1)
            new_goal = test_threshold(value, n)
            row = dict(scope=scope, pair=key, length=length, first=left, last=right,
                       block=block_label(left, right), n=n, retained_ratio=str(value),
                       mean_bp=fmt(mean), change_bp=fmt(mean-initial_mean),
                       mean_sign=new_sign, threshold_sign=new_goal,
                       zero_event=events(initial_sign, new_sign), goal_event=events(initial_goal, new_goal),
                       goal_change=int((new_goal >= 0) != (initial_goal >= 0)))
            cases.append((value, row))
            blocks.append(row)
        values = [v for v, _ in cases]
        lo, hi = min(values), max(values)
        bound = dict(scope=scope, pair=key, length=length, blocks=len(cases), n=cases[0][1]["n"],
                     min_bp=fmt(growth(lo, cases[0][1]["n"])), max_bp=fmt(growth(hi, cases[0][1]["n"])),
                     min_blocks=" ".join(r["block"] for v, r in cases if v == lo),
                     max_blocks=" ".join(r["block"] for v, r in cases if v == hi))
        for field, predicate in [
            ("strict_flip", lambda r: r["zero_event"] == "STRICT_FLIP"),
            ("zero", lambda r: r["mean_sign"] == 0),
            ("goal_change", lambda r: r["goal_change"] == 1),
            ("goal_tie", lambda r: r["threshold_sign"] == 0),
            ("strict_goal_flip", lambda r: r["goal_event"] == "STRICT_FLIP"),
        ]:
            hits = [r["block"] for _, r in cases if predicate(r)]
            bound[field] = len(hits)
            if hits and first[field] is None:
                first[field] = dict(length=length, blocks=hits)
        bounds.append(bound)
    return blocks, bounds, first


def calculate(root):
    periods, nav, checks = aligned(*load(root))
    values, rows = interval_data(periods, nav)
    metrics, blocks, bounds, shifts = [], [], [], []
    for scope in SCOPES:
        years = YEARS if scope == "EQUAL" else (scope,)
        results = {}
        for key in PAIRS:
            data = {(year, i): values[year, i, key] for year in years for i in NUMBERS}
            original = summary_row(scope, key, data, periods)
            cases, limits, original["first"] = sensitivity(scope, key, data, original)
            metrics.append(original)
            blocks.extend(cases)
            bounds.extend(limits)
            results[key] = cases
        if scope == "EQUAL":
            # Синхронно удаляются три интервала с совпавшими номерами
            for entry in metrics[-3:]:
                key = entry["pair"]
                joint = {j: prod(values[y, j, key] for y in YEARS) for j in NUMBERS}
                entry["ordinal_extremes"] = {
                    label: [dict(i=j, three_start_mean_bp=fmt(growth(v, 3)),
                                 equal_contribution_bp=fmt(growth(v, 33)))
                            for j, v in joint.items() if v == func(joint.values())]
                    for label, func in (("weakest", min), ("strongest", max))}
        for bm, bh, hm in zip(*(results[k] for k in PAIRS), strict=True):
            if (bm["block"] != bh["block"] or bm["block"] != hm["block"] or
                    Q(bm["retained_ratio"]) != Q(bh["retained_ratio"])*Q(hm["retained_ratio"])):
                raise AssertionError((scope, bm["block"]))
            shifts.append(dict(scope=scope, block=bm["block"], length=bm["length"],
                               B_M_bp=bm["mean_bp"], B_H_bp=bh["mean_bp"], H_M_bp=hm["mean_bp"],
                               change_B_M_bp=bm["change_bp"], change_B_H_bp=bh["change_bp"],
                               change_H_M_bp=hm["change_bp"], zero_event=bm["zero_event"],
                               goal_change=bm["goal_change"]))
    return checks, rows, metrics, blocks, bounds, shifts


def outputs(root) -> tuple[dict, list, list, list, list]:
    with localcontext(Context(prec=90, rounding=ROUND_HALF_EVEN)):
        checks, rows, metrics, blocks, bounds, shifts = calculate(root)
        threshold = format(growth(GOAL, 12), ".15f")
    if len(blocks) != 4*3*65 or len(rows) != 99 or len(bounds) != 120:
        raise AssertionError("неполный перебор")
    summary = dict(source_commit=BASE, input_manifest_sha256=MANIFEST,
                   analysis="US_THREE_STARTS_COMPONENTS", version="R70_ARCHIVE",
                   scope="US_DEVELOPMENT", observed_fee_bp=3, primary_fee_bp=10,
                   status="OK", result_at_primary_fee="UNKNOWN", winner="UNKNOWN",
                   market_runs=0, repeated_decisions=0, sessions=checks,
                   units=dict(ratio="(Vx1/Vx0)/(Vy1/Vy0)", d_bp="10000 ln(ratio)",
                              mean_bp="per complete interval", contribution_bp="d_bp/n",
                              shares="exact fraction of intervals", session="one close-to-close change",
                              capital="USD", equal="1/3 per separate start"),
                   threshold_bp=threshold, threshold_formula="10000 ln(201/200)/12",
                   exact_rule="A**12 * 200**n >= B**12 * 201**n, product_ratio=A/B",
                   blocks_per_scope_pair=65, cases=len(blocks), intervals_per_pair=33,
                   zero_means_after_deletion=sum(b["mean_sign"] == 0 for b in blocks),
                   exact_threshold_after_deletion=sum(b["threshold_sign"] == 0 for b in blocks),
                   estimates=metrics)
    return summary, rows, blocks, bounds, shifts


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(root, dest):
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise FileExistsError("нужен пустой или новый каталог")
    sys.path.insert(0, str(HERE))
    from report import figure, figure_data, section

    summary, rows, blocks, bounds, shifts = outputs(root)
    chart = figure_data(summary, bounds)
    svg = figure(chart, summary["threshold_bp"])
    body = section(summary, rows, shifts)
    dest.mkdir(parents=True, exist_ok=True)
    for name, data in [("periods", rows), ("blocks", blocks), ("bounds", bounds),
                       ("decomposition", shifts), ("figure_data", chart)]:
        table(dest/f"{name}.csv", data)
    text = json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    for name, value in [("summary.json", text), ("section.md", body), ("figure.svg", svg)]:
        (dest/name).write_text(value.rstrip()+"\n", encoding="utf-8", newline="\n")
    lines = [f"{digest(p)}  {p.name}\n" for p in sorted(dest.iterdir())]
    (dest/"sha256.txt").write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
