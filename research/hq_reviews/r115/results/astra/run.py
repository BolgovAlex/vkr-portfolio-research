"""R115 Astra. Статический расчет прав до урегулирования дробной части"""

import csv
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r115")
BASE = "26d2e8be7272e1c9227458281e79719c875ef794"
MANIFEST = "91b1e1d6077ae376ddbf6b9d148d68f58aff8d85d8567e5ce5268cfbc5c10300"


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP {reason}")


def inputs(root, api):
    manifest = root / REVIEW / "astra.sha256"
    require(sha256(manifest.read_bytes()).hexdigest() == MANIFEST, "manifest")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        require(sha256((root / name).read_bytes()).hexdigest() == digest, "input checksum")
    groups = {}
    with (root / REVIEW / "shared/terms.csv").open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            groups.setdefault(row["event_id"], []).append(row)
    require(groups.keys() == api.ORDINARY | {api.SEARS, api.UNOCAL}, "event coverage")
    return groups


def event_record(rows, result):
    row = rows[0]
    known = [p for p in result["pairs"].values() if None not in p]
    if row["kind"] == "VENUE":
        reason = "NO_CONVERSION_TERMS"
    elif row["special"]:
        reason = "CONVERSION_CASH_UNKNOWN"
    elif not result["complete"]:
        reason = "ACCOUNT_ALLOCATION_UNKNOWN"
    elif not result["unique"]:
        reason = "ELECTION_UNKNOWN"
    else:
        reason = "CONDITIONAL_PAIR"
    return dict(series=row["series"], event_id=row["event_id"], branches=len(rows),
                complete_pairs=len(known), distinct_complete_pairs=len(set(known)),
                complete=result["complete"], unique=result["unique"], reason=reason,
                eligibility="UNKNOWN", settlement="UNKNOWN")


def pair_record(row, pair):
    cash, ratio = pair
    whole = None if ratio is None else ratio // 1
    remainder = None if ratio is None else ratio % 1
    if row["kind"] == "VENUE":
        reason = "VENUE_ONLY"
    elif row["special"]:
        reason = "SPECIAL_SEPARATE_CASH_UNKNOWN"
    elif None in pair:
        reason = "ACCOUNT_ALLOCATION_UNKNOWN"
    else:
        reason = "CONDITIONAL_PAIR"
    return dict(series=row["series"], source_line=row["source_line"], event_id=row["event_id"],
                branch=row["branch"], cash_usd=cash,
                successor=row["successor"] or ("NONE" if ratio == 0 else "UNKNOWN"),
                shares=ratio, whole=whole, remainder=remainder, pair_complete=None not in pair, reason=reason)


def series_counts(events, pairs, series):
    group = [r for r in events if r["series"] == series]
    branches = [r for r in pairs if r["series"] == series]
    return dict(events=len(group), complete_events=sum(r["complete"] for r in group),
                unique_events=sum(r["unique"] for r in group), branches=len(branches),
                complete_branches=sum(r["pair_complete"] for r in branches),
                partial_branches=sum((r["cash_usd"] is None) != (r["shares"] is None) for r in branches),
                unknown_pairs=sum(r["cash_usd"] is None and r["shares"] is None for r in branches))


def sears(api, rows, result):
    """Тарифы частей известны, размер каждой части для держателя отсутствует"""
    known = result["pairs"][api.CASH]
    require(known == result["pairs"][api.NO_CHOICE] and known[1] == 0, "Sears cash branches")
    require(result["pairs"][api.STOCK] == (None, None), "Sears allocation")
    stock = next(r for r in rows if r["branch"] == api.STOCK)
    # Берем только условия на одну распределенную единицу, без процентов всей сделки
    ratio = re.search(r"received ([0-9.]+) SHLD each", stock["note"])
    cash = re.search(r"received ([0-9.]+) USD each", stock["note"])
    if not ratio or not cash or stock["successor"] != "SHLD":
        raise ValueError("STOP Sears leg terms")
    r, c = Fraction(ratio[1]), Fraction(cash[1])
    require(c == known[0] and r > 0, "Sears per-unit terms")
    return dict(known_pair=known, matching_branches=[api.NO_CHOICE, api.CASH],
                cash_per_cash_allocated_unit=c, shld_per_stock_allocated_unit=r,
                cash_per_share_equivalence=c/r, stock_election_pair=result["pairs"][api.STOCK],
                individual_allocation="UNKNOWN", election="UNKNOWN", complete=result["complete"],
                unique=result["unique"], source_line=stock["source_line"])


def analyze(root):
    api, geometry = load("api"), load("geometry")
    groups = inputs(root, api)
    events, pairs, results = [], [], {}
    for key, rows in groups.items():
        result = api.alternatives(rows, 1)
        results[key] = result
        events.append(event_record(rows, result))
        for row in rows:
            pairs.append(pair_record(row, result["pairs"][row["branch"]]))

    unocal = results[api.UNOCAL]
    require(unocal["complete"] and all(r["successor"] == "CVX" for r in groups[api.UNOCAL]),
            "Unocal missing units")
    points, intervals = geometry.boundaries(unocal["pairs"])
    cells = geometry.compatibility(unocal["pairs"])
    alpha, beta, gamma = (p["x"] for p in points)
    require([p["tie_at"] for p in points] == ["MAX", "MIN", "MAX"], "envelope")
    require(intervals[2]["upper"] == intervals[4]["upper"] == api.MIXED, "middle branch")
    cmx, = [r for rows in groups.values() for r in rows if r["special"]]
    require(cmx["cash"] == "" and bool(cmx["record"]), "separate dividend")
    summary = dict(role="astra", revision=BASE, manifest_sha256=MANIFEST,
                   input="shared/terms.csv", quantity_at_entitlement=1,
                   series={s: series_counts(events, pairs, s) for s in ("GAP", "TERMS")},
                   unocal=dict(pairs=unocal["pairs"], complete=unocal["complete"], unique=unocal["unique"],
                               x_unit="USD per CVX entitlement", points=points,
                               combinations=len(cells), possible=sum(r["possible"] for r in cells),
                               mixed_upper_width=gamma-alpha, mixed_max_lead=points[1]["spread"],
                               closest_crossings=gamma-beta, min_spread_at=beta,
                               min_spread=points[1]["spread"], holder_election="UNKNOWN",
                               announced_payment={r["branch"]: r["announced_payment"] or "UNKNOWN"
                                                  for r in groups[api.UNOCAL]}),
                   sears=sears(api, groups[api.SEARS], results[api.SEARS]),
                   cmx=dict(conversion=results[cmx["event_id"]]["pairs"]["ordinary"],
                            effective=cmx["effective"], separate_record=cmx["record"],
                            special_per_record_unit=Fraction(cmx["special"])),
                   eligibility="UNKNOWN", version_available_at_signal="UNKNOWN",
                   fractional_settlement="UNKNOWN", payment="UNKNOWN", delivery="UNKNOWN",
                   spendable_cash="UNKNOWN", account_posting="STOP", market_run="STOP")
    return dict(events=events, pairs=pairs, unocal_cells=cells, unocal_crossings=points,
                unocal_intervals=intervals), summary


def external(value):
    """На диске неизвестность явная, дроби обратимо читаются через Fraction"""
    if value is None:
        return "UNKNOWN"
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {key: external(v) for key, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [external(v) for v in value]
    return value


def main(root, out):
    tables, summary = analyze(root)
    chapter = load("chapter").render(tables, summary)
    out.mkdir(exist_ok=True, parents=True)
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(external(rows))
    payload = json.dumps(external(summary), ensure_ascii=False, sort_keys=True, indent=2)
    (out / "summary.json").write_text(payload+"\n", encoding="utf-8", newline="\n")
    (out / "section.md").write_text(chapter.rstrip()+"\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
