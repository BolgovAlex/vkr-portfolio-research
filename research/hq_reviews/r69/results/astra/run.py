"""Годовое разложение логарифмического роста на сохраненных переходах"""

import csv
import hashlib
import json
import sys
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

from growth import SCALE, SOURCES, ZERO, bp, check_log, concentration, minimal_sets, total
from ledger import BOOKS, PAIRS, accounts_by_date, group, paired, periods, split_sources
from chapter import figure, section

BASE = "126d30812db1de4948be44498aca8fe1b5fd90ee"
MANIFEST = "8f05000d5c9e1e87b2500fc832370828da1affefc9f8ac027b1900d57172828a"
SHARED = Path("research/hq_reviews/r68/shared")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_inputs(root):
    manifest = HERE / "inputs.sha256"
    if sha(manifest) != MANIFEST:
        raise ValueError("STOP MANIFEST")
    for record in manifest.read_text(encoding="utf-8").splitlines():
        digest, name = record.split("  ", 1)
        if sha(root / name) != digest:
            raise ValueError("STOP " + name)
    inputs = {}
    for stem in ("accounts", "batches", "lots", "orders", "dividends"):
        with (root / SHARED / (stem + ".csv")).open(encoding="utf-8", newline="") as stream:
            inputs[stem] = list(csv.DictReader(stream))
    return inputs


def book_period(books, nav, model, sessions, start, end):
    grouped = group({(issue, src): flow
                     for issue, triple in books[model, d].items()
                     for src, flow in zip(SOURCES, triple)} for d in sessions)
    acc = total(grouped.values())
    if acc.micro != nav[model][end] - nav[model][start]:
        raise ArithmeticError("STOP PORTFOLIO_MONEY " + model + end)
    check_log(acc, nav[model][start], nav[model][end])
    return grouped


def contributions(tables, pair, issues, by_book, by_pair):
    x, y = pair.split("-")
    result = {}
    for issue in issues:
        for src in SOURCES:
            key = issue, src
            a, b = by_book[x].get(key, ZERO), by_book[y].get(key, ZERO)
            value = by_pair.get(key, ZERO)
            if value != a.minus(b):
                raise ArithmeticError("STOP SOURCE_PAIR")
            tables["attribution"].append(dict(
                pair=pair, security_id=issue, source=src, x_micro=a.micro, y_micro=b.micro,
                x_log_bp=bp(a.log), y_log_bp=bp(b.log), **value.fields()))
        result[issue] = total(by_pair.get((issue, s), ZERO) for s in SOURCES)
    return result


def leaders(tables, pair, axis, groups):
    head = dict(pair=pair, axis=axis)
    info = concentration(groups)
    sets = [head | row for row in minimal_sets(groups, info)]
    tables["minimal_sets"].extend(sets)
    if info["status"] != "OK":
        raise ArithmeticError(f"UNKNOWN {head} {info}")
    for end in ("positive", "negative"):
        key = info["largest_" + end]
        info[end + "_bp"] = bp(groups[key].log) if key else ""
    info["keys"] = " ".join(info["keys"])
    info["certified_sets"] = sum(row["status"] == "OK" for row in sets)
    info["unresolved_sets"] = len(sets) - info["certified_sets"]
    if not sets or info["keys"] != sets[0]["keys"] or info["remainder_bp"] != sets[0]["remainder_bp"]:
        raise ArithmeticError("STOP MINIMUM_WITNESS")
    tables["concentration"].append(head | info)


def compute(inputs):
    books, issues, nav, dates, executions, months, audit, cells = accounts_by_date(inputs)
    tables = dict(transitions=audit, components=cells, attribution=[], securities=[], date_issue=[],
                  dates=[], periods=[], by_period=[], concentration=[], minimal_sets=[])
    differences = {p: paired(books, p, dates) for p in PAIRS}
    for pair, daily in differences.items():
        by_date = {}
        for d, components in daily.items():
            by_date[d] = total(components.values())
            tables["dates"].append(dict(pair=pair, date=d, **split_sources(components)))
            for issue in sorted({k[0] for k in components}):
                part = {s: components[issue, s] for s in SOURCES}
                tables["date_issue"].append(dict(pair=pair, date=d, security_id=issue,
                    **{s + "_micro": v.micro for s, v in part.items()},
                    **{s + "_bp": bp(v.log) for s, v in part.items()},
                    log_gap_bp=bp(total(part.values()).log)))
        leaders(tables, pair, "date", by_date)

    annual = {}
    pieces = {p: {"month": [], "completed": [], "edge": []} for p in PAIRS}
    for kind, i, start, end in periods(dates, executions, months):
        sessions = [d for d in dates if start < d <= end]
        accounts = {m: book_period(books, nav, m, sessions, start, end) for m in BOOKS}
        for pair in PAIRS:
            x, y = pair.split("-")
            key = dict(pair=pair, period=kind, i=i, start=start, end=end)
            values = group(differences[pair][d] for d in sessions)
            combined = total(values.values())
            if combined != total(accounts[x].values()).minus(total(accounts[y].values())):
                raise ArithmeticError("STOP PERIOD_PAIR")
            if combined.error * 2 * 10**30 > SCALE:
                raise ArithmeticError("UNKNOWN PRECISION")
            tables["periods"].append(dict(key, sessions=len(sessions), **split_sources(values)))
            if kind == "year":
                annual[pair] = values
                groups = contributions(tables, pair, issues, accounts, values)
                leaders(tables, pair, "security_id", groups)
                for issue in issues:
                    item = {(issue, s): values.get((issue, s), ZERO) for s in SOURCES}
                    tables["securities"].append(dict(pair=pair, security_id=issue,
                                                     **split_sources(item)))
                continue
            if kind == "completed_sum":
                continue
            pieces[pair][kind].append(values)
            for issue in sorted({k[0] for k in values}):
                item = {(issue, s): values[issue, s] for s in SOURCES}
                tables["by_period"].append(dict(key, security_id=issue, **split_sources(item)))
    for pair, part in pieces.items():
        if group(part["month"]) != annual[pair] or group(part["completed"] + part["edge"]) != annual[pair]:
            raise ArithmeticError("STOP PERIOD_COVERAGE " + pair)
    for issue in issues:
        for src in SOURCES:
            bm, bh, hm = (annual[p].get((issue, src), ZERO) for p in PAIRS)
            if bm[:3] != total([bh, hm])[:3]:
                raise ArithmeticError("STOP PAIR_IDENTITY")
    return tables


def save_tables(out, tables):
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def main(root, out):
    inputs = read_inputs(root)
    tables = compute(inputs)
    save_tables(out, tables)
    (out / "section.md").write_text(section(tables), encoding="utf-8")
    (out / "figure.svg").write_text(figure(tables), encoding="utf-8")
    summary = dict(version="1.0", base=BASE, input_manifest_sha256=MANIFEST,
                   from_date="2019-12-31", through="2020-12-30", scope="US_DEVELOPMENT_PLAN_CLOSE_3",
                   status="OK", money_residual_micro=0, tick_bp="1e-50", csv_error_bp="1e-15",
                   pooled_abs_micro=sum(r["error_ticks"] for r in tables["transitions"]),
                   rows={k: len(v) for k, v in tables.items()},
                   held_issues=len({r["security_id"] for r in inputs["lots"]}),
                   universe_issues=len({r["security_id"] for r in tables["components"]}),
                   unresolved_sets=sum(r["unresolved_sets"] for r in tables["concentration"]),
                   fee_bp=3, turnover_B_M="LIMIT_EXCEEDED", other_years="UNKNOWN",
                   policy_10bp="UNKNOWN", E_C_permission="NOT_GRANTED", E_C_result="UNKNOWN",
                   strict_FE="STOP", trading_runs=0, causal_ML_effect="UNKNOWN")
    text = json.dumps(summary, indent=2, sort_keys=True, allow_nan=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")
    lines = [sha(f) + "  " + f.name + "\n" for f in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
