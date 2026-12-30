"""Подготовить открытый слой оценок на сессию. Никаких торгов"""

import csv
import gzip
import io
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parents[1]
ROOT = RESEARCH.parent
MARKS = RESEARCH / "data_foundation/s04"
TERMINAL = RESEARCH / "stages/s04/close_acceptance/terminal"
BEGIN, END = "2010-07-01", "2021-12-31"
KEY = ["signal_date", "security_id", "date"]
ID = ["v1_security_id", "source_symbol"]
CLOSE = "nominal_close_candidate_usd"
OUTPUT = [
    "signal",
    "issue",
    "date",
    "old",
    "quote",
    "factor",
    "basis_failure",
    "cash_failure",
]


def require(ok):
    if not ok:
        raise ValueError("STOP R116")


def amount(x):
    if pd.isna(x) or not str(x).strip():
        return ""
    n = Decimal(str(x))
    require(n.is_finite() and n > 0)
    return format(n.normalize(), "f")


def save(dest, name, header, rows):
    with (
        (dest / (name + ".csv.gz")).open("wb") as target,
        gzip.GzipFile(
            filename="", fileobj=target, mode="wb", mtime=0, compresslevel=6
        ) as z,
        io.TextIOWrapper(z, encoding="utf-8", newline="") as stream,
    ):
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def panel(path, cols, keys):
    df = pd.read_parquet(path, columns=cols)
    for k in ("signal_date", "date"):
        if k in df:
            require(df[k].between(BEGIN, END).all())
            df[k] = df[k].dt.strftime("%Y-%m-%d")
    require(not df.duplicated(keys).any() and not df[keys].isna().any().any())
    return df


def textrows(file):
    with (
        gzip.open(file, "rt", encoding="utf-8-sig", newline="")
        if file.suffix == ".gz"
        else file.open(encoding="utf-8-sig", newline="")
    ) as stream:
        for record in csv.DictReader(stream, strict=True):
            require(None not in record and None not in record.values())
            yield record


def fresh(row):
    x = amount(row["cta_consolidated_close_usd"])
    if not x:
        return ""
    require(
        row["cta_consolidated_time"].strip()
        and not row["cta_consolidated_prev_close_date"].strip()
    )
    require(
        Decimal(row["cta_consolidated_volume"]) > 0
        and Decimal(row["cta_consolidated_source_line"]) > 0
    )
    require(Decimal(row["cta_consolidated_close_raw"]) == Decimal(x))
    return x


def anchors(table):
    eligible = (
        table.nominal_mark_admitted
        & table.latest_anchor_published_at_utc.notna()
        & table.signal_at_utc.notna()
        & (table.latest_anchor_published_at_utc <= table.signal_at_utc)
    )
    return table.loc[eligible]


def get_sources():
    paths = []
    for line in (HERE / "sources.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        file = ROOT / name
        require(sha256(file.read_bytes()).hexdigest() == digest)
        paths.append(file)
    require(len(set(paths)) == len(paths))
    return paths


def evidence(paths, scheduled, anchors_by_issue, ids, keys):
    marks = defaultdict(lambda: defaultdict(set))
    coverage = Counter()
    for r in anchors_by_issue.itertuples():
        k = r.security_id, r.signal_date
        if k in keys:
            x = amount(r.close_nominal_candidate_usd)
            require(x)
            marks[k]["anchor"].add(x)
    seen = set()
    for row in textrows(
        RESEARCH / "data_foundation/sources/cta_summary_all_rows.csv.gz"
    ):
        date = row["next_scheduled_session"]
        if not BEGIN <= row["signal_date"] < date <= END:
            continue
        i = row["security_id"]
        key = row["signal_date"], i, date
        require(key not in seen and scheduled.get(key) == tuple(row[v] for v in ID))
        seen.add(key)
        price = fresh(row)
        if price:
            marks[i, date]["cta"].add(price)
            coverage["cta_scheduled"] += 1
    terminal = {}
    for row in textrows(TERMINAL / "cta_prices.csv"):
        if BEGIN <= row["session"] <= END:
            key = row["session"], row["source_url"], row["source_symbol"]
            require(key not in terminal)
            terminal[key] = row
    for row in textrows(TERMINAL / "s04_nonterminal_bar_gaps.csv"):
        d, i, s = row["date"], row["security_id"], row["signal_date"]
        if not BEGIN <= s < d <= END:
            continue
        require((i, d) in keys and ids[s, i][1] == row["source_symbol"])
        if row["cta_consolidated_close_usd"]:
            direct = terminal[d, row["cta_source_url"], row["source_symbol"]]
            price = fresh(direct)
            require(price and amount(row["cta_consolidated_close_usd"]) == price)
            marks[i, d]["cta"].add(price)
            coverage["cta_gap"] += 1
    for path in paths:
        if "round6" not in path.parts:
            continue
        name = path.parent.name + "/" + path.stem
        for row in textrows(path):
            date = row["date"]
            if (
                not BEGIN <= date <= END
                or row["scope"] != "valuation_only"
                or row["execution_allowed"] != "False"
            ):
                continue
            if path.parent.name == "ip_o_distributions":
                coverage["diagnostic_basis_" + row["basis"]] += 1
                continue
            k = row["security_id"], date
            if k in keys:
                price = amount(row["nominal_close_usd"])
                require(price)
                marks[k]["extra"].add(price)
                marks[k]["origins"].add(name)
                coverage["extra_matches"] += 1
    return marks, dict(sorted(coverage.items()))


def events(dest, number, entry):
    fields = (
        KEY
        + ID
        + [
            "event_type",
            "event_status",
            "cash_usd",
            "split_ratio",
            "payable_on",
            "cash_failure",
            "basis_failure",
        ]
    )
    original = panel(MARKS / "development_path_events.parquet", fields, KEY)
    fixes = panel(TERMINAL.parent / "dividend_corrections.parquet", fields, KEY)
    both = original.merge(
        fixes,
        on=KEY + ID + ["event_type"],
        how="outer",
        suffixes=("", "_fix"),
        indicator=True,
        validate="one_to_one",
    )
    require(not both._merge.eq("right_only").any())
    both["has_fix"] = both._merge.eq("both")
    rows = []
    for r in both.sort_values(KEY).itertuples():
        key = r.signal_date, r.security_id
        require(entry[key][1:] == (r.v1_security_id, r.source_symbol))
        cash = due = fix = fix_due = ""
        ratio = amount(r.split_ratio)
        if r.event_type == "dividends" and r.event_status in (
            "cash_amount_and_payable_supported",
            "payment_outside_development",
        ):
            cash = amount(r.cash_usd)
            due = (
                "AFTER_WINDOW"
                if r.event_status == "payment_outside_development"
                else r.payable_on.date().isoformat()
            )
            require(cash and (due == "AFTER_WINDOW" or r.date <= due <= END))
        if r.has_fix:
            require(
                r.event_type == "dividends"
                and r.event_status == "unresolved_cash_amount_or_payment"
            )
            require(
                r.cash_failure
                and not (r.basis_failure or r.cash_failure_fix or r.basis_failure_fix)
            )
            require(
                r.split_ratio == r.split_ratio_fix == 1
                and not cash
                and r.cash_usd == 0
                and pd.isna(r.payable_on)
            )
            fix = amount(r.cash_usd_fix)
            fix_due = r.payable_on_fix.date().isoformat()
            require(fix and fix_due >= r.date)
            if fix_due > END:
                fix_due = "AFTER_WINDOW"
        rows.append(
            (
                r.signal_date,
                number[r.security_id],
                r.date,
                int(entry[key][0] == r.date),
                r.event_type,
                r.event_status,
                ratio,
                int(r.basis_failure),
                int(r.cash_failure),
                cash,
                due,
                fix,
                fix_due,
            )
        )
    save(
        dest,
        "events",
        [
            "signal",
            "issue",
            "date",
            "entry",
            "kind",
            "status",
            "factor",
            "basis_failure",
            "cash_failure",
            "cash",
            "due",
            "fix",
            "fix_due",
        ],
        rows,
    )
    return len(rows), len(fixes)


def build(dest):
    paths = get_sources()
    dest.mkdir(exist_ok=True, parents=True)
    daily = panel(
        MARKS / "development_daily_paths.parquet",
        KEY
        + [
            CLOSE,
            "quote_status",
            "share_factor_from_anchor",
            "basis_failure",
            "cash_failure",
        ],
        KEY,
    )
    require((daily.signal_date < daily.date).all())
    start = panel(MARKS / "scheduled_close_candidates.parquet", KEY + ID, KEY[:2])
    entry = {
        (r.signal_date, r.security_id): (r.date, r.v1_security_id, r.source_symbol)
        for r in start.itertuples()
    }
    scheduled = {(s, i, d): (v, t) for (s, i), (d, v, t) in entry.items()}
    require(
        daily.groupby(KEY[:2]).date.min().to_dict()
        == {k: v[0] for k, v in entry.items()}
    )
    table = panel(
        RESEARCH / "stage_close/s04_causal/nominal_signal_marks.parquet",
        KEY[:2]
        + ID
        + [
            "nominal_mark_admitted",
            "latest_anchor_published_at_utc",
            "signal_at_utc",
            "close_nominal_candidate_usd",
        ],
        KEY[:2],
    )
    admissible = anchors(table)
    ids = {
        (r.signal_date, r.security_id): (r.v1_security_id, r.source_symbol)
        for r in admissible.itertuples()
    }
    require(all(ids[k] == v[1:] for k, v in entry.items()))
    number = {key: i for i, key in enumerate(sorted(set(daily.security_id)), 1)}
    by_key = daily.groupby(["security_id", "date"], sort=False)
    sizes = by_key.size()
    require(
        sizes.max() <= 2
        and (
            daily.quote_status.eq("conditional_nominal_vendor_close")
            == daily[CLOSE].notna()
        ).all()
    )
    require(
        set(daily.quote_status)
        <= {
            "conditional_nominal_vendor_close",
            "invalid_or_missing_archive_bar",
            "unresolved_price_basis",
        }
    )
    marks, coverage = evidence(paths, scheduled, admissible, ids, set(sizes.index))
    rows = []
    for (i, d), values in sorted(marks.items()):
        rows.append(
            [number[i], d]
            + [
                "|".join(sorted(values[field]))
                for field in ("cta", "anchor", "extra", "origins")
            ]
        )
    save(dest, "sources", ["issue", "date", "cta", "anchor", "extra", "origins"], rows)

    def grid():
        for r in daily.sort_values(["date", "security_id", "signal_date"]).itertuples():
            x = amount(r.nominal_close_candidate_usd)
            require(not x or Decimal(x).as_tuple().exponent >= -2)
            yield (
                r.signal_date,
                number[r.security_id],
                r.date,
                x,
                {
                    "conditional_nominal_vendor_close": "OK",
                    "unresolved_price_basis": "BASIS",
                    "invalid_or_missing_archive_bar": "BAR",
                }[r.quote_status],
                amount(r.share_factor_from_anchor),
                int(r.basis_failure),
                int(r.cash_failure),
            )

    save(dest, "paths", OUTPUT, grid())
    total, updates = events(dest, number, entry)
    result = {
        "paths": len(entry),
        "issues": len(number),
        "daily": len(daily),
        "keys": len(sizes),
        "shared": int((sizes == 2).sum()),
        "events": total,
        "corrections": updates,
        "original": {k: int(v) for k, v in daily.quote_status.value_counts().items()},
        "observations": coverage,
        "files": len(paths),
    }
    (dest / "scope.json").write_text(
        json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    build(Path(sys.argv[1]))
