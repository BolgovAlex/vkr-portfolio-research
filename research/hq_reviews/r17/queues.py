"""Изолированные срезы по фиксированным очередям R16 для двух проверок R17"""
import argparse
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PINS = json.loads((HERE / "inputs.json").read_bytes())
POLICY = "research/mop_dynamic_policy/"
HQ = "research/hq_reviews/r16/"
BOOKS = ("boosted_risk_10bp", "boosted_standard", "historical_standard", "markowitz_standard")


def check(ok, label):
    if not ok:
        raise ValueError(label)


def read(path, day=None):
    raw = (ROOT / path).read_bytes()
    check(hashlib.sha256(raw).hexdigest() == PINS[path], path)
    rows = csv.DictReader(io.StringIO(raw.decode("utf8")))
    return [r for r in rows if day is None or "2019-12-01" <= r[day] <= "2021-03-31"]


def select(row, names):
    return {k: row[k] for k in names.split()}


def keyed(rows, *keys):
    index = {tuple(r[k] for k in keys): r for r in rows}
    check(len(index) == len(rows), "повтор ключа")
    return index


def auction():
    keys = "security_id", "lag", "signal", "execution"
    a = keyed(read(HQ + "terra_a.csv"), *keys)
    x = keyed(read(POLICY + "a23_r16/results.csv"), *keys)
    b = keyed(read(POLICY + "auction_capacity_a21/output/orders_2021.csv"), *keys)
    active = {k for k, r in b.items() if r["scope"] == "unresolved_active"}
    check(len(a) == 108 and a.keys() == x.keys() and len(b) == 155 and
          {k for k, r in a.items() if r["year"] == "2021"} == active and len(active) == 103, "очередь А")
    rows = []
    for k, r in b.items():
        record = select(r, "signal security_id prior_symbol lag execution scope volume_status "
                           "quantity_before_5pct quantity_after_5pct lag_volume")
        if k in active:
            check(a[k]["prior_symbol"] == x[k]["symbol_hint"] == r["prior_symbol"] and
                  x[k]["strict_signal_status"] == "UNKNOWN" and int(r["quantity_after_5pct"]) != 0
                  and not r["lag_volume"], "условия A23")
        record["a23_status"] = x[k]["strict_signal_status"] if k in active else "OUT_OF_QUEUE"
        rows.append(record)
    return rows


def calendar():
    days = keyed(read("research/s04_next/daily_calendar.csv", "date"), "date")
    overlay = keyed(read("research/s04_calendar_addendum/evidence_overlay.csv", "date"), "date")
    trades = keyed(read("research/s04_next/trade_dates.csv", "trade_date"), "trade_date")
    check(overlay.keys() <= days.keys(), "дополнение S04")
    days.update(overlay)
    first, last = date(2019, 12, 1), date(2021, 3, 31)
    check(len(days) == (last-first).days + 1 and
          all(first <= date.fromisoformat(k[0]) <= last for k in days), "полнота календаря")
    rows = []
    for k, row in sorted(days.items()):
        check((k in trades) == (row["xnys_trading_session"] == "1"), "дата сделки")
        item = select(row, "date xnys_trading_session candidate_standard_equity_settlement_day bank_holiday basis")
        for field in ("standard_lag", "candidate_settlement_date", "candidate_first_open_with_proceeds"):
            item[field] = trades[k][field] if k in trades else ""
        rows.append(item)
    return rows


def historical():
    lines = read(POLICY + "auction_position_a22/output/rows.csv")
    raw = [r for r in lines if r["timing"] == "lag" and r["bp"] == "1"]
    keys = ("year", "book", "security_id", "signal")
    keyed(raw, *keys)
    check(Counter(r["year"] for r in raw) == {"2019": 584, "2020": 597}, "подачи A22")
    result, quantities, volumes = [], defaultdict(list), {}
    for r in sorted(raw, key=lambda a: (a["year"], a["book"], a["execution"], a["security_id"])):
        check(r["book"] in BOOKS and not r["basis_changes"], "основа")
        row = select(r, "year security_id lag signal execution signed_order archived_fill lag_volume lag_status")
        row["series"] = "ABCD"[BOOKS.index(r["book"])]
        key = r["security_id"], r["lag"]
        check(volumes.setdefault(key, r["lag_volume"]) == r["lag_volume"], "объем зависит от книги")
        result.append(row)
        if r["year"] == "2020":
            chain = quantities[row["series"], row["security_id"]]
            check(sum(v for _, v in chain) == int(r["archive_units_at_signal"]), "начальные акции")
            chain.append((r["execution"], int(r["archived_fill"])))
            check(sum(v for _, v in chain) >= 0, "короткая позиция")
    return result, quantities


def dividends(days, fills):
    queue = keyed(read(HQ + "terra_b.csv"), "security_id", "ex_date")
    register = keyed(read("research/individual_d21/register.csv"), "security_id", "ex_date_queue")
    check(len(queue) == 30 and queue.keys() == register.keys(), "очередь D21")
    trading = [d["date"] for d in days if d["xnys_trading_session"] == "1"]
    events, windows = [], []
    for k, q in queue.items():
        r = register[k]
        check((r["symbol"], r["scheduled_pay_date"], r["scheduled_pay_qualifier"]) ==
              (q["symbol"], q["model_pay_date"], q["qualifier"]), "условия выплаты")
        events.append(select(r, "security_id ex_date_queue symbol prior_other_venue_ex primary_exchange_ex_status "
                                "declaration_date record_date record_status scheduled_pay_date scheduled_pay_qualifier "
                                "gross_usd_per_historical_share issuer_paid_date issuer_paid_period account_status"))
        i = trading.index(k[1])
        window = trading[i-3:i+4]
        check(len(window) == 7, "край календаря")
        for book in "ABCD":
            chain = fills.get((book, k[0]), [])
            check(all(d in trading for d, _ in chain), "дата исполнения")
            row = dict(security_id=k[0], ex_date=k[1], series=book,
                       opening_units=sum(v for d, v in chain if d < window[0]))
            for tag, day in zip(("m3", "m2", "m1", "ex", "p1", "p2", "p3"), window):
                row[tag] = sum(v for d, v in chain if d == day)
            windows.append(row)
    return events, windows


def save(name, rows, write):
    stream = io.StringIO()
    table = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
    table.writeheader()
    table.writerows(rows)
    data = stream.getvalue().encode()
    file = HERE / (name + ".csv")
    if write:
        file.write_bytes(data)
    check(file.read_bytes() == data, name)
    print(file.name, len(rows), hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    auction_2021 = auction()
    days = calendar()
    previous, fills = historical()
    events, windows = dividends(days, fills)
    for name, result in (("volume_2021", auction_2021), ("volume_2019_2020", previous),
                         ("calendar", days), ("events", events), ("windows", windows)):
        save(name, result, args.write)
