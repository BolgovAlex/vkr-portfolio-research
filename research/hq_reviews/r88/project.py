"""Один выпуск по закрепленным производным таблицам и техническим заголовкам"""

import csv
import hashlib
import io
import json
import os
import re
import subprocess as sp
import zlib
from datetime import date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "889a2c0cfb3f4729e00399f8ad95e387673aa53a"
IDENT = "US_DATED_TERMS_88"
KEY = ["year", "signal", "date", "security_id", "symbol"]
COLS = KEY + (
    "group table line source_id legal_id raw_value unit_field amount_usd record pay announced source_url evidence_grade amount_basis source_amount_usd source_amount_basis ex_evidence usable row_sha256".split()
)
OUT = HERE / "shared"
SOURCE = "research/hq_reviews/r87/acceptance/output/joint.csv"


def demand(ok):
    if not ok:
        raise ValueError("STOP")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git(*args):
    return sp.check_output(
        ["git", "--no-lazy-fetch", *args],
        cwd=HERE,
        env={**os.environ, "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1"},
        stderr=sp.DEVNULL,
    )


def allowed(now=None):
    now = now or datetime.now(timezone.utc)
    demand(
        datetime(2026, 12, 29, 6, 32, tzinfo=timezone.utc)
        <= now
        < datetime(2026, 12, 29, 17, 55, tzinfo=timezone.utc)
    )


def parse(raw):
    return csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))


def keys(raw):
    dest = {}
    for r in parse(raw):
        day = r["date"]
        demand(r["year"] in {"2019", "2021"} and date.fromisoformat(day).year == int(r["year"]))
        k = day, r["symbol"]
        demand(k not in dest and re.fullmatch("[A-Z]+", k[1]))
        dest[k] = [r[f] for f in KEY]
    demand(len(dest) == 20 and len({d for d, s in dest}) == 19)
    return dest


def safe(day, year):
    if not day:
        return ""
    t = date.fromisoformat(day)
    return t.isoformat() if t.year <= int(year) else "OUTSIDE"


def select(entry, raw, targets):
    group = entry["group"]
    day, sym, amt, grade = ("date", "symbol", "amount_usd", "evidence_grade")
    if group in {"issuer", "audit"}:
        day = "event_date"
    elif group == "acceptance":
        day, sym, amt, grade = ("event_date", "source_symbol", "amount_or_ratio", "evidence_scope")
    else:
        demand(group == "terms")
    tab = parse(raw)
    fields = tab.fieldnames
    required = {day, sym, amt, grade, "source_url", "pay_date", "record_date"}
    if group == "acceptance":
        required.add("event_type")
    if group == "terms":
        required.add("security_id")
    demand(required <= set(fields) and len(fields) == len(set(fields)))
    for rec in tab:
        k = rec[day], rec[sym]
        if k not in targets:
            continue
        if group == "acceptance" and rec["event_type"] != "dividends":
            continue
        demand(None not in rec and None not in rec.values())
        key = targets[k]
        year = key[0]

        def val(s):
            return rec.get(s, "")

        def when(s):
            return safe(val(s), year)

        row = key + [
            group,
            entry["path"],
            tab.line_num,
            val("security_id"),
            val("legal_security_id"),
            rec[amt],
            rec.get("currency", "USD" if amt == "amount_usd" else "UNKNOWN"),
            rec[amt] if amt == "amount_usd" and rec.get("currency", "USD") == "USD" else "",
            when("record_date"),
            when("pay_date"),
            when("announced_date") or when("publication_date"),
            rec["source_url"],
            rec[grade],
            val("amount_basis"),
            val("source_amount_usd"),
            val("source_amount_basis"),
            val("ex_date_evidence"),
            val("usable"),
            digest(json.dumps(rec, sort_keys=True).encode()),
        ]
        demand(len(row) == len(COLS))
        yield row


def prefix(stream):
    # Ровно две строки, предел распаковки одного шага - один байт
    decomp = zlib.decompressobj(31)
    pair = []
    line = bytearray()
    for _ in range(32768):
        chunk = decomp.unconsumed_tail or stream.read(1)
        demand(chunk)
        piece = decomp.decompress(chunk, 1)
        line.extend(piece)
        demand(len(line) <= 8192)
        if piece == b"\n":
            pair.append(bytes(line))
            line.clear()
            if len(pair) == 2:
                return pair
    raise ValueError("STOP")


def technical(entry, targets):
    with sp.Popen(
        ["git", "--no-lazy-fetch", "cat-file", "blob", entry["oid"]],
        cwd=HERE,
        env={**os.environ, "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1"},
        bufsize=0,
        stdout=sp.PIPE,
        stderr=sp.DEVNULL,
    ) as proc:
        try:
            return header(entry, proc.stdout, targets)
        finally:
            proc.stdout.close()


def header(entry, stream, targets):
    day = Path(entry["path"]).name.split(".")[0]
    demand(date.fromisoformat(day).year in {2019, 2021} and day not in {d for d, s in targets})
    banner, fields = prefix(stream)
    demand(banner.endswith(b"\n") and fields.endswith(b"\n") and b"Symbol" in fields)
    demand(str(day[:4]).encode() in banner and b"," in fields)
    return [
        day,
        entry["oid"],
        banner.decode("ascii").rstrip("\r\n"),
        fields.decode("ascii").rstrip("\r\n"),
        digest(banner + fields),
    ]


def coverage(targets, docs):
    for k in sorted(targets.values()):
        rows = [r for r in docs if r[: len(KEY)] == k]
        count = sum(bool(r[COLS.index("amount_usd")]) and r[len(KEY)] != "audit" for r in rows)
        yield k + [len(rows), count, "CANDIDATE" if count else "NO_USD_ROW" if rows else "ABSENT"]


def csv_file(name, fields, rows):
    with (OUT / name).open("x", encoding="utf-8", newline="") as out:
        w = csv.writer(out, lineterminator="\n")
        w.writerow(fields)
        w.writerows(rows)


def run():
    allowed()
    grant = json.loads((HERE / "GRANT.json").read_text())
    demand(grant["id"] == IDENT and grant["limit"] == 1 and grant["status"] == "GRANTED")
    demand(git("rev-parse", "HEAD^").decode().strip() == grant["reviewed"])
    demand(git("show", "HEAD:research/hq_reviews/r88/GRANT.json") == (HERE / "GRANT.json").read_bytes())
    demand(
        grant["sha256"]
        == {
            k: digest((HERE / k).read_bytes())
            for k in ("SOURCE_PLAN.md", "sources.csv", "project.py", "test_project.py")
        }
    )
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip())
    demand(digest((common / "hq-release-88").read_bytes()) == grant["ticket_sha256"])
    demand(not OUT.exists())
    allowed()
    with (common / "hq-release-88-used").open("x") as marker:
        marker.write(IDENT + "\n")
    OUT.mkdir()
    with (OUT / "attempt.txt").open("x", buffering=1) as log:
        print(IDENT, "1/1 START", git("rev-parse", "HEAD").decode().strip(), file=log)
        docs = []
        headers = []
        try:
            targets = keys(git("show", BASE + ":" + SOURCE))
            sources = list(parse((HERE / "sources.csv").read_bytes()))
            demand(len(sources) == len({s["path"] for s in sources}) == 38)
            for src in sources:
                allowed()
                path = src["path"]
                demand(git("rev-parse", BASE + ":" + path).decode().strip() == src["oid"])
                if src["group"] == "header":
                    headers.append(technical(src, targets))
                    checksum = headers[-1][-1]
                    hits = 1
                else:
                    raw = git("cat-file", "blob", src["oid"])
                    checksum = digest(raw)
                    rows = list(select(src, raw, targets))
                    docs.extend(rows)
                    hits = len(rows)
                print(src["oid"], checksum, hits, file=log)
            demand(len(headers) == len({r[0][:7] for r in headers}) == 24)
            allowed()
            csv_file("terms.csv", COLS, sorted(docs))
            csv_file("headers.csv", ["date", "oid", "banner", "fields", "prefix_sha256"], sorted(headers))
            csv_file("coverage.csv", KEY + ["hits", "usd_rows", "lookup"], coverage(targets, docs))
            for n in ("terms.csv", "headers.csv", "coverage.csv"):
                print(n, digest((OUT / n).read_bytes()), file=log)
            print("END", file=log)
        except BaseException as ex:
            print("STOP", type(ex).__name__, file=log)
            raise SystemExit(1) from None


if __name__ == "__main__":
    run()
