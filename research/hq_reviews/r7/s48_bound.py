"""Audit only the R1 source gaps, never reads any portfolio outcome.

A 'new ID' in the last calculation means supplying complete dated identity
for an issue on every relevant signal at once, keeping the R1 price paths.
The 24-signal set is the chronological prefix. No portfolio is constructed.
"""
import csv
import gzip
import hashlib
import io
import itertools
import json
import sys
from collections import Counter
from pathlib import Path


def checked(path, expected):
    buf = path.read_bytes()
    if hashlib.sha256(buf).hexdigest() != expected:
        raise ValueError(path.name)
    return buf


def bound(directory):
    raw = checked(directory/"issues.csv.gz", "703ec4ea8b81735f81ce6260f6a2423a7cd4fcad4ff7cad5dac53f079a11c49e")
    win = checked(directory/"by_window.csv", "159325e2212925f43825adf6724b551ce8ed9a8ea5eef84d5bfd33b386974f1a")
    windows = list(csv.DictReader(io.StringIO(win.decode("utf-8-sig"))))
    dates = [w["signal"] for w in windows]
    assert len(dates) == 48 and dates == sorted(set(dates))
    assert all(int(w["minimum_width"]) == 200 for w in windows)
    assert [w["diagnostic_terminal"] for w in windows] == ["False"]*47+["True"]
    price = {d:set() for d in dates}
    identity = {d:set() for d in dates}
    keys = set()
    for row in csv.DictReader(io.StringIO(gzip.decompress(raw).decode("utf-8-sig"))):
        d, u = row["signal"], row["issue"]
        assert d in price and (d,u) not in keys
        keys.add((d,u))
        gaps = set(row["reasons"].split("|"))
        if "primary_daily_price_unverified" not in gaps:
            price[d].add(u)
        if "dated_issue_identity_unverified" not in gaps:
            identity[d].add(u)
    assert len(keys) == 14609
    assert all(len(price[w["signal"]]) == int(w["keyed_primary_price_paths"]) for w in windows)
    both = [len(price[d] & identity[d]) for d in dates]
    width = [len(identity[d]) for d in dates]
    assert sum(map(len, price.values())) == 5480 and sum(both) == 31
    assert Counter(width) == {0:13, 1:10, 2:25}
    # Necessary new pairs, even if all other evidence becomes available.
    deficit = [max(0,200-x) for x in width]
    min24 = sum(sorted(deficit[:47])[:24])
    assert min24 == 4752 and sum(deficit) == 9540
    # Conditional covering calculation, not an admission test.
    first = dates[:24]
    fixed = [price[d] & identity[d] for d in first]
    gaps = [price[d] - identity[d] for d in first]
    core = set.intersection(*gaps)
    fringe = sorted(set.union(*gaps)-core)
    assert (len(core),len(fringe),sum(map(len,fixed))) == (197,38,31)
    # Any fringe ID can be replaced by an unused core ID without loss.
    # A smallest solution containing the whole core exists (a date needs 199).
    assert max(200-len(s) for s in fixed) == 199
    counts, witness = {}, None
    for extra in (2,3):
        counts[extra] = 0
        for subset in itertools.combinations(fringe, extra):
            covered = [len(f)+len(core)+sum(k in g for k in subset) for f,g in zip(fixed,gaps)]
            if min(covered) >= 200:
                counts[extra] += 1
                if witness is None:
                    witness = (subset, covered)
    assert counts == {2:0,3:1073}
    return dict(coverage_only=True, keys=len(keys), identity_histogram=dict(sorted(Counter(width).items())),
                dated=sum(width), jointly_covered=sum(both), min_extra_dated_pairs_for_24=min24,
                extra_dated_pairs_for_48=sum(deficit), first_24_extra_pairs_with_R1_prices=24*200-sum(both[:24]),
                core=len(core), fringe=len(fringe), core_extension_counts=counts,
                first_24_min_new_issue_histories_with_R1_prices=len(core)+len(witness[0]),
                first_witness_extensions=witness[0], witness_widths=witness[1])


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("python -B s48_bound.py <R1/research/completion/s48_admission/result>")
    print(json.dumps(bound(Path(sys.argv[1])), sort_keys=True))
