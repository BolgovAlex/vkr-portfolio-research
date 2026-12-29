"""Публичные проекции по ключам. Признаки и последующие наблюдения хранятся отдельно"""

import csv
import hashlib
import math
import sys
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parents[1]
EARLY = RESEARCH / "stages/s02/extension_1990"
S3 = RESEARCH / "stages/s03/feature_release"
S4 = RESEARCH / "data_foundation/s04"
KEY = "signal_date security_id"
PRICE = "momentum_21 momentum_63 momentum_126 momentum_252 volatility_21_annualized volatility_63_annualized drawdown_252"
CANDLE = "relative_volume_20 atr_14_pct"
CFO = "reported_operating_cashflow_total_to_assets_end"


def need(ok, key):
    if not ok:
        raise ValueError(f"STOP {key}")


def month(i):
    y, m = divmod(i, 12)
    return f"{y:04}-{m + 1:02}"


def axis():
    stop = 2021 * 12 + 11
    for i in range(stop - 600, stop):
        yield (month(i), month(i + 1), *(int(stop - i <= n * 12) for n in (25, 35, 40, 50)))


def save(p, fields, rows):
    with p.open("x", encoding="utf-8", newline="") as file:
        w = csv.writer(file, lineterminator="\n")
        w.writerow(fields.split())
        w.writerows(rows)


def csvrows(p, key):
    with p.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    data = {x[key]: x for x in rows}
    need(len(data) == len(rows), p.name)
    return data


def date(v):
    if v is None:
        return ""
    s = str(v)[:10]
    need("1990-01-01" <= s <= "2021-12-31", "граница разработки")
    return s


def read(p, fields):
    names = fields.split()
    table = pq.read_table(p, columns=names)
    for batch in table.to_batches(max_chunksize=4096):
        yield from batch.to_pylist()


def keyed(rows):
    by_key = {}
    for r in rows:
        k = (date(r["signal_date"]), r["security_id"])
        need(k[0] and k[1] and k not in by_key, k)
        by_key[k] = r
    return by_key


def exists(r, names):
    return int(all(r[x] is not None and math.isfinite(r[x]) for x in names.split()))


def early():
    prices = csvrows(EARLY / "monthly_windows.csv", "date")
    bars = csvrows(EARLY / "monthly_dated_candles.csv", "date")
    need(prices.keys() == bars.keys() and len(prices) == 120, "календарь S02")
    for j, d in enumerate(sorted(prices)):
        p, c = prices[d], bars[d]
        need(d[:7] == month(1990 * 12 + j) and c["members"] == p["community_members"], d)
        count = int(c["members"])
        values = [int(p["johnbrick_close_" + v]) for v in ("21", "63", "253")]
        mapped = [int(c["union_" + v]) for v in ("21", "63", "253")]
        for a, b, h in (values, mapped):
            need(count >= a >= b >= h >= 0, d)
        yield (d, count, *values, *mapped)


def statuses(r):
    observed = r["status"] in {"observed_archive_proxy", "observed_saved_snapshot_proxy"}
    end, stamp = date(r["label_end_date"]), r["available_at_utc"]
    if not observed:
        return r["status"], "", ""
    need(end and stamp and end <= date(stamp), "готовность метки")
    return r["status"], end, stamp.isoformat()


def generate(dest):
    cohorts = csvrows(HERE / "reference/cohorts.csv", "signal_date")
    signals = keyed(read(S3 / "development_features.parquet", " ".join((KEY, PRICE, CANDLE, CFO))))
    labels = keyed(read(S3 / "development_labels.parquet", KEY + " status label_end_date available_at_utc"))
    need(len(signals) == 64386 and signals.keys() == labels.keys(), "панель S03")
    counts = Counter(k[0] for k in signals)
    need(counts.keys() == cohorts.keys() and len(counts) == 264, "покрытие S03")
    for i, d in enumerate(sorted(counts)):
        c = cohorts[d]
        need(
            c["outcome_scope"] == "development"
            and d[:7] == month(2000 * 12 + i)
            and counts[d] == int(c["original_admitted"]) - int(c["quarantined_admissions"]),
            d,
        )
    flags = []
    delayed = []
    for k in sorted(signals):
        row = signals[k]
        flags.append(
            (
                *k,
                exists(row, PRICE),
                exists(row, "momentum_21 volatility_21_annualized"),
                exists(row, CANDLE),
                exists(row, CFO),
            )
        )
        delayed.append((*k, *statuses(labels[k])))
    holders = keyed(
        read(
            S4 / "development_holder_labels.parquet",
            KEY + " entry end outcome_status unpriced_days blocked_events",
        )
    )
    quotes = keyed(read(S4 / "scheduled_close_candidates.parquet", KEY + " date quote_status event_status"))
    need(quotes.keys() <= holders.keys(), "цены S04")
    paths = []
    match = sorted(signals.keys() & holders.keys())
    for k in match:
        p = holders[k]
        q = quotes.get(k, {})
        entry = date(p["entry"])
        need(entry == date(q.get("date")) and bool(entry) == bool(q), k)
        quarantine = int(labels[k]["status"] == "quarantine_issue_boundary")
        paths.append(
            (
                *k,
                entry,
                date(p["end"]),
                q.get("quote_status", ""),
                q.get("event_status", ""),
                p["outcome_status"],
                p["unpriced_days"],
                p["blocked_events"],
                quarantine,
            )
        )
    events = []
    for r in read(
        S4 / "development_path_events.parquet",
        KEY + " date event_type event_status payable_on cash_failure basis_failure",
    ):
        k = (date(r["signal_date"]), r["security_id"])
        need(k in holders, k)
        if k in signals:
            events.append(
                (
                    *k,
                    date(r["date"]),
                    r["event_type"],
                    r["event_status"],
                    date(r["payable_on"]),
                    int(r["cash_failure"]),
                    int(r["basis_failure"]),
                )
            )
    dest.mkdir()
    save(dest / "timeline.csv", "month return_month y25 y35 y40 y50", axis())
    save(dest / "early.csv", "date members close21 close63 close253 bars21 bars63 bars253", early())
    save(dest / "signals.csv", KEY + " price7 price2 bars2 cfo", flags)
    save(dest / "feedback.csv", KEY + " status label_end_date available_at_utc", delayed)
    save(
        dest / "paths.csv",
        KEY
        + " entry end quote_status entry_event_status path_status unpriced_days blocked_events label_quarantine",
        paths,
    )
    save(
        dest / "events.csv",
        KEY + " date event_type event_status payable_on cash_failure basis_failure",
        sorted(events),
    )
    print("R101", len(signals), len(counts), len(match), len(events))


def main(dest):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        need(hashlib.sha256((RESEARCH.parent / name).read_bytes()).hexdigest() == digest, name)
    generate(dest)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
