"""Общий условный пример R88 по сохраненным проекциям"""

import csv
import hashlib
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHARED = HERE / "shared"
KEY = "year signal date security_id".split()


def check(ok):
    if not ok:
        raise ValueError("STOP")


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def read(f):
    with f.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def key(row):
    return tuple(row[c] for c in KEY)


def index(rows):
    out = {key(r): r for r in rows}
    check(len(out) == len(rows))
    return out


def validate():
    log = (SHARED / "attempt.txt").read_text().splitlines()
    sources = read(HERE / "sources.csv")
    check(
        log[0] == "US_DATED_TERMS_88 1/1 START 4b0e343c92f77da5f020e833f36b26d87aa63c9c"
        and log[-1] == "END"
    )
    check(len(log) == 43 and len(sources) == 38)
    for n in ("terms.csv", "headers.csv", "coverage.csv"):
        check(n + " " + sha(SHARED / n) in log[-4:-1])
    headers = read(SHARED / "headers.csv")
    check(len(headers) == len({r["date"][:7] for r in headers}) == 24)
    prefix = {r["oid"]: r["prefix_sha256"] for r in headers}
    docs = read(SHARED / "terms.csv")
    counts = Counter(r["table"] for r in docs)
    for r, line in zip(sources, log[1:39], strict=True):
        oid, digest, hits = line.split()
        check(oid == r["oid"] and len(digest) == 64)
        if r["group"] == "header":
            check(prefix[oid] == digest and hits == "1")
        else:
            check(counts[r["path"]] == int(hits))
    return docs


def case(rows, prior):
    # Исходное разрешение R86 существует независимо от свидетельства R88
    rates = {Decimal(prior["rate_usd"])} if prior["rate_usd"] else set()
    paid = {"OUTSIDE"} if rates else set()
    record = set()
    ids = set()
    source = {"R86"} if rates else set()
    audit = [r for r in rows if r["group"] == "audit"]
    events = [r for r in rows if r["group"] != "audit"]
    for row in events:
        if row["group"] == "acceptance":
            check(not row["amount_usd"])
            continue
        if row["group"] == "issuer":
            check(len(audit) == 1 and audit[0]["usable"] == "True")
            a = audit[0]
            check(all(row[k] == a[k] for k in ("amount_usd", "record", "pay", "source_url")))
            source.add(a["amount_basis"])
        elif row["group"] == "terms":
            check(
                row["evidence_grade"].startswith("issuer_")
                or (prior["rate_usd"] and row["evidence_grade"].startswith("exchange_"))
            )
            source.add(row["evidence_grade"])
        else:
            raise ValueError("STOP")
        ids.update(x for x in (row["source_id"], row["legal_id"]) if x)
        check(row["unit_field"] == "USD" and row["source_url"].startswith(("http://", "https://")))
        amount = Decimal(row["amount_usd"])
        check(amount.is_finite() and amount > 0)
        rates.add(amount)
        record.add(row["record"])
        paid.add(row["pay"])
    if ids - {prior["security_id"]} or len(rates) > 1:
        return ["", "", "", "CONFLICT", "UNKNOWN", ""]
    if not rates:
        return ["", "", "", "NO_USD_ROW" if rows else "ABSENT", "UNKNOWN", ""]
    rate = rates.pop()
    pay = paid.pop() if len(paid) == 1 else ""
    rec = record.pop() if len(record) == 1 else ""
    check(not pay or pay == "OUTSIDE" or pay >= prior["date"])
    return [
        rate,
        rec,
        pay,
        "R86" if prior["rate_usd"] else "SUPPLEMENT",
        "CUSIP_IN_TABLE" if ids else "SIGNAL_SYMBOL",
        "|".join(sorted(source)),
    ]


def main(out):
    docs = validate()
    groups = defaultdict(list)
    for r in docs:
        groups[key(r)].append(r)
    p = index(read(HERE.parent / "r86/acceptance/output/priority.csv"))
    j = index(read(HERE.parent / "r87/acceptance/output/joint.csv"))
    coverage = index(read(SHARED / "coverage.csv"))
    check(p.keys() == j.keys() == coverage.keys() and len(p) == 20 and set(groups) <= set(p))
    result = []
    for k, r in sorted(p.items()):
        entries = groups[k]
        symbol = j[k]["symbol"]
        check(coverage[k]["symbol"] == symbol and all(t["symbol"] == symbol for t in entries))
        check(int(coverage[k]["hits"]) == len(entries))
        check(j[k]["candidate_cents"] == r["candidate_cents"])
        result.append([*k, symbol, *case(entries, r), r["price_status"], j[k]["cta_cents"]])
    with out.open("x", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(
            KEY
            + "symbol model_rate_usd record pay basis identity evidence price_status_r86 cta_cents".split()
        )
        w.writerows(result)
    print("R88", dict(Counter(r[8] for r in result)))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
