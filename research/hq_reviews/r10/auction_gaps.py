"""Inventory of missing NYSE chart results on three previously audited dates."""
import argparse
import csv
import io
from collections import Counter
from hashlib import sha256
from pathlib import Path


def inventory(root):
    data = {}
    for folder, digest in [
        ("followup", "5d3605f730ff2093b808c248e48685f3174cbd92089c5c4786589b88036ab286"),
        ("december", "929ee4aea43111465b1d897cf2aed0c16efb98eef388daa0730f61677999e258"),
    ]:
        path = root / "research/algorithm_growth" / ("auction_schedule_" + folder) / "by_issue.csv"
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(path)
        data[folder] = raw
    missing, covered = {}, set()
    for folder, raw in data.items():
        for row in csv.DictReader(io.StringIO(raw.decode("utf-8"))):
            if folder == "december" and not row["nyse_query_ticker"]:
                continue
            key = row["day"], row["cusip"]
            if key in missing or key in covered:
                raise ValueError(key)
            if row["nyse_auction_shares"] and row["nyse_auction_close_usd"]:
                covered.add(key)
            elif not row["nyse_auction_shares"] and not row["nyse_auction_close_usd"]:
                missing[key] = row["ticker"]
            else:
                raise ValueError(key)
    counts = Counter(k for day, k in missing)
    if (len(covered), len(missing), Counter(counts.values())) != (796, 82, {3: 19, 2: 6, 1: 13}):
        raise ValueError("coverage")
    print("market charts only:", len(covered), "positive,", len(missing), "unknown on", len(counts), "CUSIPs")
    print(sorted(Counter(t for t, k in missing).items()))
    print("appearances per CUSIP", sorted(Counter(counts.values()).items()))
    return [(t, k, missing[t, k], counts[k]) for t, k in sorted(missing)]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", nargs="?", type=Path, default=Path("."))
    cli.add_argument("--csv", type=Path)
    opt = cli.parse_args()
    rows = inventory(opt.repo)
    if opt.csv:
        with opt.csv.open("x", encoding="utf-8", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(("day", "cusip", "ticker", "dates_missing"))
            writer.writerows(rows)
