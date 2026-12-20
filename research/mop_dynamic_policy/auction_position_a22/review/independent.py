"""Reconstruct A22 from pinned Git objects before loading candidate code."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import subprocess

import pyarrow.parquet as pq

HQ = "0f0996079f8d9bc5ee94ebf046bf205b9603a185"
CONTROL = "4e4a029741f68c626d9d4da994c388840352b10f"
BASE = "f434111fe22c259a61ba0f2f3e01042a452af96c"
FROZEN = "64b561090943207652e6138ab8dde280ded90d6f"
MODULE = "research/mop_dynamic_policy/auction_position_a22"
MANIFEST_SHA = "90026ceadd753076b78565845c0451179bab854dac3e734cdbc2c964f45b1dde"
BOOKS = ("historical_standard", "boosted_standard", "boosted_risk_10bp", "markowitz_standard")


def must(condition, text):
    if not condition:
        raise ValueError(text)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


def index(rows, columns):
    result = {}
    for row in rows:
        key = tuple(row[k] for k in columns)
        must(key not in result, ("duplicate", key))
        result[key] = row
    return result


def authenticate(repo):
    raw = git(repo, "show", f"{FROZEN}:{MODULE}/inputs.json")
    must(hashlib.sha256(raw).hexdigest() == MANIFEST_SHA, "manifest hash")
    pins = json.loads(raw)
    must({key: value["rev"] for key, value in pins.items()} ==
         {"hq": HQ, "control": CONTROL, "base": BASE}, "input revisions")
    sources = {}
    for group in pins.values():
        for label, item in group["files"].items():
            address = f"{group['rev']}:{item['path']}"
            blob = git(repo, "show", address)
            framed = b"blob " + str(len(blob)).encode() + b"\0" + blob
            must(hashlib.sha1(framed).hexdigest() == item["git_blob"], (label, "blob"))
            must(hashlib.sha256(blob).hexdigest() == item["sha256"], (label, "sha256"))
            sources[label] = blob
    hq_pins = json.loads(sources["support_pins"])
    for label in ("a19", "a19_queue", "a21", "book2019", "book2020", "path", "events"):
        pin = next(group["files"][label] for group in pins.values() if label in group["files"])
        must(hq_pins[pin["path"]] == pin["sha256"], (label, "HQ registry"))
    return sources


def volumes_2019(values, day, lag):
    must((values["lag"], values["execution"]) == (lag, day), "A19 chronology")
    early, late = None, None
    if values["next_session_assumption"] == "assumed_next_session_not_proven":
        must(values["volume_status"] == "Q_positive" and values["reported_listing_market"] == "Q",
             "A19 early scope")
        must(values["earlier_symbol"] == values["signal_symbol"] == values["execution_symbol"] != "",
             "A19 early identity")
        early = int(values["nasdaq_q_closing_shares"])
        must(early > 0, "A19 early sign")
    if values["execution_reported_listing_diagnostic"] == "Q":
        must(values["execution_symbol"] != "", "A19 late identity")
        late = int(values["execution_nasdaq_shares_diagnostic"])
        must(late >= 0, "A19 late sign")
    return early, late


def rebuild_rows(data):
    session_records = csv_rows(data["sessions"])
    sessions = sorted(x["session_date"] for x in session_records
                      if "2018-12-01" <= x["session_date"] <= "2020-12-31")
    must(len(sessions) == len(set(sessions)), "duplicate sessions")
    positions = {day: k for k, day in enumerate(sessions)}
    delivery = index(csv_rows(data["trade_dates"]), ("trade_date",))
    a19 = index(csv_rows(data["a19"]), ("signal", "security_id"))
    a19_queue = index(csv_rows(data["a19_queue"]), ("signal", "security_id"))
    must(set(a19) == set(a19_queue) and len(a19) == 218, "A19 key census")
    a21 = index(csv_rows(data["a21"]), ("book", "signal", "security_id"))
    cross = json.loads(data["cross2020"])["closing_cross_shares"]
    books = {2019: json.loads(data["book2019"])["books"],
             2020: json.loads(data["book2020"])["branches"]}
    books[2020]["boosted_risk_10bp"] = json.loads(data["alternative2020"])["branch"]
    chains = defaultdict(list)
    seen_2019, seen_2020 = set(), set()
    for year in (2019, 2020):
        for name in BOOKS:
            book = books[year][name]
            fills = sorted((day, sid, int(qty)) for day, sid, qty, *_ in book["fills"])
            fdict = {(day, sid): qty for day, sid, qty in fills}
            must(len(fdict) == len(fills), (year, name, "duplicate fill"))
            must(not book["signals"][min(book["signals"])]["positions"], (year, name, "opening"))
            ai = 0
            held = Counter()
            for signal, state in sorted(book["signals"].items()):
                while ai < len(fills) and fills[ai][0] < signal:
                    _, sid, qty = fills[ai]
                    held[sid] += qty
                    must(held[sid] >= 0, (year, name, "archive oversell"))
                    ai += 1
                saved = {k: int(v) for k, v in state["positions"].items() if int(v)}
                must({k: v for k, v in held.items() if v} == saved, (year, name, signal, "archive basis"))
            for signal, _, submitted in book["submitted"]:
                i = positions[signal]
                day, lag = sessions[i + 1], sessions[i - 1]
                must(day.startswith(str(year)), (year, day))
                numbers = delivery[day,]
                settled, released = numbers["candidate_settlement_date"], numbers["candidate_first_open_with_proceeds"]
                must(numbers["standard_lag"] == "2" and day < settled < released and
                     sessions[bisect_right(sessions, settled)] == released, (day, "release"))
                for sid, val, *_ in submitted:
                    q = int(val)
                    accepted = fdict.pop((day, sid), 0)
                    must(q and (accepted == 0 or accepted == q), (year, name, day, sid, "fill"))
                    if year == 2019:
                        seen_2019.add((signal, sid))
                        e, x = volumes_2019(a19[signal, sid], day, lag)
                    else:
                        key = name, signal, sid
                        must(key not in seen_2020, (key, "duplicate"))
                        seen_2020.add(key)
                        rec = a21[key]
                        must((rec["execution"], rec["lag"], int(rec["signed_order"])) == (day, lag, q),
                             (key, "A21 key"))
                        must(int(rec["archive_fill_signed"] or 0) == accepted, (key, "A21 fill"))
                        e = int(rec["lag_volume"]) if rec["lag_volume"] != "" else None
                        x = int(rec["execution_volume"]) if rec["execution_volume"] != "" else None
                        must(x == cross[day].get(sid), (key, "A21 execution cross volume"))
                        must((e is not None) == (rec["lag_status"] == "Q_conditional"), (key, "A21 early status"))
                    chains[year, name, sid].append((signal, day, q, accepted, e, x, settled, released))
            must(not fdict, (year, name, "unlinked fills"))
    must(set(a19) == seen_2019 and set(a21) == seen_2020, "queue completeness")
    return sessions, chains


def day(value):
    return value.date().isoformat()


def verify_quantity_basis(data, sessions, chains):
    sids = sorted({key[-1] for key in chains})
    filters = [("date", ">=", datetime(2019, 1, 1)), ("date", "<=", datetime(2020, 12, 31)),
               ("signal_date", "<=", datetime(2020, 12, 31)), ("security_id", "in", sids)]
    paths = pq.read_table(io.BytesIO(data["path"]), filters=filters,
                          columns=["signal_date", "security_id", "date", "share_factor_from_anchor", "basis_failure"])
    events = pq.read_table(io.BytesIO(data["events"]), filters=filters,
                           columns=["signal_date", "security_id", "date", "event_type", "split_ratio", "basis_failure"])
    latest = {}
    all_paths = {}
    for row in paths.to_pylist():
        key = day(row["date"]), row["security_id"]
        anchor = day(row["signal_date"])
        must((anchor, *key) not in all_paths, ("duplicate path", anchor, key))
        all_paths[anchor, *key] = row
        if key not in latest or latest[key]["signal_date"] < row["signal_date"]:
            latest[key] = row
    all_events = defaultdict(list)
    for row in events.to_pylist():
        all_events[day(row["date"]), row["security_id"]].append(row)
    day_pos = {v: i for i, v in enumerate(sessions)}
    checks = Counter()
    for (year, name, sid), orders in chains.items():
        low, high = orders[0][1], orders[-1][1]
        for date in sessions[day_pos[low]:day_pos[high] + 1]:
            row = latest[date, sid]
            must(not row["basis_failure"] and row["share_factor_from_anchor"] == 1,
                 (year, name, sid, date, "quantity basis"))
            for event in all_events[date, sid]:
                if event["signal_date"] == row["signal_date"]:
                    must(not event["basis_failure"] and event["split_ratio"] == 1 and
                         event["event_type"] == "dividends",
                         (year, name, sid, date, "quantity event"))
            checks[year] += 1
    for year, ticker, sid, n in [(2019, "LNT", "CUSIP.018802108", 23),
                                  (2020, "EXPD", "CUSIP.302130109", 22)]:
        stable = chains[year, "boosted_standard", sid]
        anchor, lo, *tail = stable[0]
        hi = stable[1][1]
        dates = sessions[day_pos[lo]:day_pos[hi] + 1]
        must(len(dates) == n, (ticker, "calendar"))
        for date in dates:
            own = all_paths[anchor, date, sid]
            must(not own["basis_failure"] and own["share_factor_from_anchor"] == 1 and
                 not all_events[date, sid], (ticker, "witness no action", date))
    return dict(checks)


def aggregate(chains):
    coverage = defaultdict(Counter)
    receipts = []
    summaries = defaultdict(Counter)
    for (year, name, sid), orders in sorted(chains.items()):
        for signal, date, q, f, e, x, settled, released in orders:
            coverage[year]["orders"] += 1
            coverage[year]["full_fill" if f else "no_fill"] += 1
            support = {(True, True): "paired", (True, False): "lag_only",
                       (False, True): "execution_only", (False, False): "neither"}
            coverage[year][support[e is not None, x is not None]] += 1
        for timing in ("lag", "execution"):
            col = 4 if timing == "lag" else 5
            for bps in (1, 10):
                # Signed mechanical inventory uses interval linear sums; physical control uses monotonic truncation.
                changes = []
                lo, hi = 0, 0
                cl, cu = 0, 0
                prefix = 0
                open_gap = None
                summary = summaries[year, name, timing, bps]
                summary["chains"] += 1
                row_index = 0
                any_exact = False
                any_possible = False
                any_guaranteed = False
                for item in orders:
                    signal, date, q, filled, e, x, settled, released = item
                    v = item[col]
                    available = [ch for ch in changes if ch[0] <= date]
                    mech = sum(ch[1] for ch in available), sum(ch[2] for ch in available)
                    released_entries = [ch for ch in changes if ch[0] == date and ch[3]]
                    cl += sum(ch[1] for ch in released_entries)
                    cu += sum(ch[2] for ch in released_entries)
                    # Account for purchase releases strictly between successive order days.
                    if row_index:
                        extra = [ch for ch in changes if last < ch[0] < date and ch[3]]
                        cl += sum(ch[1] for ch in extra)
                        cu += sum(ch[2] for ch in extra)
                    cbefore = cl, cu
                    if v is None and filled:
                        a, z = (0, filled) if filled > 0 else (filled, 0)
                        open_gap = open_gap or date
                    else:
                        n = min(abs(filled), (v or 0) * bps // 10000)
                        a = z = n if filled >= 0 else -n
                    q_control = a, z
                    if a < 0:
                        q_control = -min(-a, cu), -min(-z, cl)
                        cl, cu = max(0, cl + a), max(0, cu + z)
                        changes.append((date, a, z, False))
                    elif z > 0:
                        changes.append((released, a, z, True))
                    checked_after = [ch for ch in changes if ch[0] <= date]
                    post = sum(ch[1] for ch in checked_after), sum(ch[2] for ch in checked_after)
                    violation = "guaranteed" if post[1] < 0 and a < 0 else (
                                "possible" if post[0] < 0 and a < 0 else "none")
                    if open_gap is None:
                        prefix = min(prefix, post[0])
                    rec = {"year": year, "book": name, "sid": sid, "signal": signal, "date": date,
                           "timing": timing, "bps": bps, "signed_order": q, "archive_fill": filled,
                           "volume": v, "size": (a, z), "mb": mech, "ma": post, "cb": cbefore,
                           "ca": (cl, cu), "control_fill": q_control, "exact": open_gap is None,
                           "gap": open_gap, "exact_min": prefix, "violation": violation,
                           "settled": settled, "released": released}
                    receipts.append(rec)
                    summary["rows"] += 1
                    if violation == "guaranteed" and open_gap is None:
                        any_exact = True
                    elif violation == "guaranteed":
                        any_guaranteed = True
                    elif violation == "possible":
                        any_possible = True
                    row_index += 1
                    last = date
                summary["exact_chains"] += open_gap is None
                summary["chains_with_exact_violation"] += any_exact
                summary["chains_with_interval_guarantee"] += any_guaranteed
                summary["chains_with_possible_violation"] += any_possible
    must(sum(x["orders"] for x in coverage.values()) == 1181, "archive order census")
    return receipts, [(list(key), val) for key, val in sorted(summaries.items())], coverage


def compare_witnesses(data, receipts):
    extracted = []
    for expected in csv_rows(data["two_sales"]):
        sid = "CUSIP.018802108" if expected["ticker"] == "LNT" else "CUSIP.302130109"
        rows = [r for r in receipts if (r["year"],r["book"],r["sid"],r["timing"],r["bps"]) ==
                (int(expected["year"]),"boosted_standard",sid,expected["timing"],10)]
        buy, sale = rows[:2]
        got = (buy["date"], sale["date"], buy["size"][0], -sale["size"][0], max(0,-sale["ma"][0]))
        ref = (expected["buy_date"], expected["sale_date"], *(int(expected[k]) for k in ("buy","sale","deficit")))
        must(got == ref and sale["exact"], (expected, got))
        extracted.append((expected["ticker"], expected["timing"], *got, sale["control_fill"][0]))
    return extracted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    data = authenticate(args.repo)
    sessions, chains = rebuild_rows(data)
    checks = verify_quantity_basis(data, sessions, chains)
    receipts, summaries, coverage = aggregate(chains)
    witnesses = compare_witnesses(data, receipts)
    if args.out:
        args.out.write_text(json.dumps({"receipts": receipts, "summaries": summaries, "basis": checks,
                                       "coverage": coverage, "witnesses": witnesses},
                                       indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AUTHENTICATED", len(data), "inventory rows", len(receipts), "chain keys", len(chains))
    print("COVERAGE", dict(coverage), "BASIS_SESSIONS", checks)
    for w in witnesses:
        print("WITNESS", *w)
    for item in summaries:
        print(*item)


if __name__ == "__main__":
    main()
