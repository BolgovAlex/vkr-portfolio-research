"""Одна датированная проекция для сверки закрытий и слагаемых проверки дивиденда."""

import csv
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = "908e0b2ae70ff365adea33568d6360745e4c7537"
PINS = "1bb549a03632df414c5a9e34e47c9f68fccc11fb62168e181aef2474f3569412"
QUEUE = "f548b534533b8646def3215e1ca1f64ea115f3f11e1d8e1397e532bf56adb835"
CODE = ("SOURCE_PLAN.md", "keys.csv", "fix_keys.py", "sources.csv", "extract.py", "test_extract.py")
URL = "https://ftp.nyse.com/cts_summary_files/"
MAX = 64 * 1024 * 1024
KEY = "year signal date security_id".split()
AKEY = KEY + "symbol v1_security_id scale anchor_utc status".split()
EKEY = (
    KEY
    + "symbol event_n terms_n provider_amount independent_amount currency tier has_source_hash provider_pay primary_amount primary_pay".split()
)
CKEY = "date symbol schema kind venue primary suffix network time sequence last volume prior line row_sha256".split()
DKEY = "date filename expected_bytes attempt status observed_bytes sha256 retained".split()
MARK_COLS = "signal_date security_id v1_security_id source_symbol provider_to_nominal_scale nominal_mark_admitted signal_at_utc latest_anchor_published_at_utc".split()


def check(test):
    if not test:
        raise ValueError("STOP")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verified(path, digest):
    data = path.read_bytes()
    check(sha(data) == digest)
    return data


def rows(raw):
    return csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)


def read_sources():
    files = {}
    for info in rows(verified(HERE / "sources.csv", PINS)):
        within_window()
        file = info["path"]
        data = verified(ROOT / file, info["sha256"])
        oid = (
            subprocess.check_output(
                ["git", "-C", str(ROOT), "rev-parse", BASE + ":" + file], stderr=subprocess.DEVNULL
            )
            .decode()
            .strip()
        )
        check(hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == info["oid"] == oid)
        files[info["domain"]] = data
    check(set(files) == {"index", "events", "marks", "terms"})
    return files


def fix_scope(queue):
    check(len(queue) == 307 and len({tuple(r[k] for k in KEY) for r in queue}) == 307)
    check(sum(r["focus"] == "1" for r in queue) == 20 and len({r["date"] for r in queue}) == 19)
    for r in queue:
        check(
            r["year"] in ("2019", "2021")
            and r["date"].startswith(r["year"] + "-")
            and r["signal"] < r["date"]
        )


def mapping(queue, source):
    import pyarrow as pa
    import pyarrow.parquet as pq

    ids = defaultdict(set)
    for r in queue:
        ids[r["signal"]].add(r["security_id"])
    filters = [
        [("signal_date", "=", datetime.fromisoformat(d)), ("security_id", "in", sorted(names))]
        for d, names in sorted(ids.items())
    ]
    subset = pq.read_table(pa.BufferReader(source), filters=filters, columns=MARK_COLS, use_threads=False)
    check(subset.column_names == MARK_COLS)
    bykey = defaultdict(list)
    for a in subset.to_pylist():
        d = a["signal_date"].date().isoformat()
        check(a["security_id"] in ids[d] and a["signal_date"] == datetime.fromisoformat(d))
        bykey[d, a["security_id"]].append(a)
    observations = defaultdict(set)
    for r in queue:
        for mark in bykey[r["signal"], r["security_id"]]:
            symbol = mark["source_symbol"]
            if symbol:
                observations[r["date"], symbol].add(r["security_id"])
    out = []
    for r in queue:
        items = bykey[r["signal"], r["security_id"]]
        z = {k: r[k] for k in KEY}
        z.update(symbol="", v1_security_id="", scale="", anchor_utc="", status="UNKNOWN")
        if len(items) == 1:
            a = items[0]
            cut = datetime.fromisoformat(r["signal"] + "T23:00:00+00:00")
            code = a["source_symbol"]
            v1 = str(a["v1_security_id"] or "")
            when = a["latest_anchor_published_at_utc"]
            scale = Decimal(str(a["provider_to_nominal_scale"] or 0))
            if (
                a["nominal_mark_admitted"] is True
                and a["signal_at_utc"] == cut
                and when
                and when <= cut
                and when.utcoffset() == cut.utcoffset()
                and re.fullmatch("[A-Z][A-Z0-9.-]{0,14}", code or "")
                and re.fullmatch("[A-Za-z0-9._-]{1,100}", v1)
                and scale.is_finite()
                and scale > 0
            ):
                z.update(
                    symbol=code,
                    v1_security_id=v1,
                    scale=format(scale, "f"),
                    anchor_utc=when.isoformat(),
                    status="SIGNAL_ONLY",
                )
        out.append(z)
    for r in out:
        if r["symbol"] and len(observations[r["date"], r["symbol"]]) != 1:
            r.update(status="AMBIGUOUS", symbol="", v1_security_id="", scale="", anchor_utc="")
    return out


def date_cell(s, r):
    if not s:
        return ""
    try:
        val = datetime.fromisoformat(s[:10]).date().isoformat()
    except ValueError:
        return "UNKNOWN"
    if val > r["year"] + "-12-31":
        return "OUTSIDE"
    if val < r["date"]:
        return "INVALID"
    return val


def decimal_cell(value):
    if not value:
        return ""
    try:
        x = Decimal(value)
        if x.is_finite() and -16 <= x.adjusted() <= 8:
            return format(x, "f")
    except ArithmeticError:
        pass
    return "UNKNOWN"


def label(value):
    if not value:
        return ""
    return value if re.fullmatch("[a-zA-Z0-9_ .-]{1,90}", value) else "UNKNOWN"


def event_rows(queue, links, source, terms):
    targets = [r for r, l in zip(links, queue, strict=True) if l["focus"] == "1"]
    keys = {(r["date"], r["symbol"], r["v1_security_id"]) for r in targets if r["status"] == "SIGNAL_ONLY"}
    pairs = {(d, s) for d, s, _ in keys}
    primary = defaultdict(list)
    cash = defaultdict(list)
    for r in rows(terms):
        k = r["event_date"], r["symbol"]
        if k in pairs and r["event_type"] == "dividends":
            primary[k].append(r)
    with gzip.open(io.BytesIO(source), "rt", encoding="utf-8-sig", newline="") as inp:
        for r in csv.DictReader(inp, strict=True):
            k = r["event_date"], r["source_symbol"], r["security_id"]
            if k in keys and r["event_type"] == "dividends":
                cash[k].append(r)
    out = []
    for r in targets:
        k = r["date"], r["symbol"], r["v1_security_id"]
        z = {k: r.get(k, "") for k in EKEY}
        if r["status"] == "SIGNAL_ONLY":
            a, b = cash[k], primary[k[:2]]
            z.update(event_n=len(a), terms_n=len(b))
            if len(a) == 1:
                e = a[0]
                z.update(
                    provider_amount=decimal_cell(e["provider_amount"]),
                    independent_amount=decimal_cell(e["cash_amount_independent"]),
                    currency=label(e["cash_currency_independent"]),
                    tier=label(e["cash_source_tier"]),
                    has_source_hash=int(
                        bool(re.fullmatch("[0-9a-fA-F]{64}", e["cash_source_sha256"] or ""))
                    ),
                    provider_pay=date_cell(e["payment_date"], r),
                )
            if len(b) == 1:
                z.update(
                    primary_amount=decimal_cell(b[0]["amount_or_ratio"]),
                    primary_pay=date_cell(b[0]["pay_date"], r),
                )
        out.append(z)
    return out


def archive_index(raw, days):
    found = {}
    for r in rows(raw):
        d = r["session"]
        if d not in days:
            continue
        name = r["published_filename"]
        check(
            d not in found
            and name in {f"CTA.{style}.EODSUM.{d.replace('-', '')}.csv" for style in ("Summ", "Summary")}
        )
        size = int(r["file_size_bytes"])
        check(0 < size <= MAX)
        found[d] = name, size
    return found


def retain(body, day, symbols):
    src = io.BytesIO(body)
    dt = datetime.fromisoformat(day)
    title = " ".join(src.readline().decode("ascii").split())
    dates = re.findall(
        r"\b([A-Z][a-z]{2}) (\d{1,2}),? (?:\d{2}:\d{2}:\d{2}(?:\.\d+)? (?:[A-Z]{2,4} )?)?(\d{4})\b", title
    )
    check(
        len(dates) == 1
        and (dates[0][0], int(dates[0][1]), int(dates[0][2])) == (dt.strftime("%b"), dt.day, dt.year)
    )
    fields = next(csv.reader([src.readline().decode("ascii")]))
    old = "MsgCat" in fields
    schema = "legacy" if old else "pillar"
    cols = (
        "Symbol MsgCat MsgType PartId Suffix Network OutputTime SeqNum LastPrice TotVolume PrClsDate"
        if old
        else "Symbol instrumentType Msg Cat/Type partiId primaryListingMarketPartiId TransTime SeqNum lastClosePrice totalVolume prevClosePriceDate"
    )
    required = cols.replace("Msg Cat/Type", "kind").split()
    check(all(fields.count(k if k != "kind" else "Msg Cat/Type") == 1 for k in required))
    idx = fields.index("Symbol")
    pick = {s.encode("ascii") for s in symbols}
    out = []
    for n, line in enumerate(src, 3):
        prefix = line.split(b",", idx + 1)
        if len(prefix) <= idx or prefix[idx].strip() not in pick:
            continue
        vals = next(csv.reader([line.decode("ascii")], strict=True))
        check(len(vals) == len(fields))
        r = {k: v.strip() for k, v in zip(fields, vals, strict=True)}
        check(r["Symbol"] in symbols)
        if old:
            if r["MsgCat"] != "Equity" or r["Network"] != "A" or r["Suffix"] not in ("", "XD"):
                continue
            kind = {"Con_EOD": "cons", "Part_EOD": "part"}.get(r["MsgType"])
            venue, primary, suffix, network, t, last, vol, prior = (
                r["PartId"],
                "",
                r["Suffix"],
                r["Network"],
                r["OutputTime"],
                r["LastPrice"],
                r["TotVolume"],
                r["PrClsDate"],
            )
        else:
            if r["instrumentType"] != "Equity":
                continue
            kind = {
                "ConsEOD": "cons",
                "ConsolidatedEODSummary": "cons",
                "PartEOD": "part",
                "ParticipantEODSummary": "part",
            }.get(r["Msg Cat/Type"])
            venue, primary, suffix, network, t, last, vol, prior = (
                r["partiId"],
                r["primaryListingMarketPartiId"],
                "",
                "",
                r["TransTime"],
                r["lastClosePrice"],
                r["totalVolume"],
                r["prevClosePriceDate"],
            )
        if kind is None or (kind == "part" and venue not in ("N", "NYSE")):
            continue
        check(
            all(
                re.fullmatch(r"[A-Za-z0-9:. _/-]*", v)
                for v in (venue, primary, t, r["SeqNum"], last, vol, prior)
            )
        )
        out.append(
            dict(
                zip(
                    CKEY,
                    (
                        day,
                        r["Symbol"],
                        schema,
                        kind,
                        venue,
                        primary,
                        suffix,
                        network,
                        t,
                        r["SeqNum"],
                        last,
                        vol,
                        "SET" if prior.strip(" _") else "",
                        n,
                        sha(line),
                    ),
                    strict=True,
                )
            )
        )
    return out


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class ReleaseClosed(RuntimeError):
    """Наступила граница разрешенного выпуска."""


def within_window(now=None):
    now = now or datetime.now(timezone.utc)
    if not (
        datetime(2026, 12, 29, 6, 32, tzinfo=timezone.utc)
        <= now
        < datetime(2026, 12, 29, 17, 55, tzinfo=timezone.utc)
    ):
        raise ReleaseClosed("STOP_TIME")


def grab(url):
    within_window()
    request = Request(url, headers={"User-Agent": "VKR academic price validation/1.0"})
    deadline = time.monotonic() + 80
    with build_opener(ProxyHandler({}), NoRedirect).open(request, timeout=25) as response:
        check(response.status == 200 and response.url == url)
        buf = bytearray()
        while len(buf) <= MAX:
            within_window()
            if time.monotonic() >= deadline:
                raise TimeoutError()
            chunk = response.read1(min(MAX - len(buf) + 1, 1024 * 1024))
            if time.monotonic() >= deadline:
                raise TimeoutError()
            if not chunk:
                break
            buf.extend(chunk)
        within_window()
        return bytes(buf)


def fetch(day, pair, symbols, reader=grab, record=lambda _: None):
    rec = dict(
        date=day,
        filename="",
        expected_bytes="",
        attempt=0,
        status="NO_INDEX",
        observed_bytes="",
        sha256="",
        retained=0,
    )
    if not pair or not symbols:
        if not symbols:
            rec["status"] = "NO_SYMBOL"
        return [rec], []
    name, size = pair
    attempts = []
    for n in (1, 2):
        report = dict(rec, filename=name, expected_bytes=size, attempt=n, status="STOP")
        attempts.append(report)
        url = URL + name + ("" if n == 1 else "?session=" + day.replace("-", ""))
        record(dict(report, status="START"))
        try:
            body = reader(url)
            report.update(observed_bytes=len(body), sha256=sha(body))
            if len(body) != size:
                report["status"] = "SIZE"
                continue
            data = retain(body, day, symbols)
            report.update(status="PASS", retained=len(data))
            return attempts, data
        except ReleaseClosed:
            report["status"] = "STOP_TIME"
            break
        except HTTPError as err:
            report["status"] = f"HTTP_{err.code}"
            if err.code in (401, 403, 404, 429):
                break
        except (URLError, OSError):
            report["status"] = "NETWORK"
        except Exception:
            report["status"] = "HEADER_OR_SCHEMA"
            break
        finally:
            record(dict(report))
        if n == 1:
            time.sleep(1)
    return attempts, []


def write(directory, name, fields, table):
    path = directory / (name + ".csv")
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(table)
    return sha(path.read_bytes())


def release_data(queue, files, dest, log):
    days = sorted({r["date"] for r in queue})
    links = mapping(queue, files["marks"])
    dates = archive_index(files["index"], set(days))
    terms = event_rows(queue, links, files["events"], files["terms"])
    print("links", write(dest, "links", AKEY, links), len(links), file=log, flush=True)
    print("events", write(dest, "events", EKEY, terms), len(terms), file=log, flush=True)

    lock = Lock()

    def record(report):
        with lock:
            print("HTTP", json.dumps(report, sort_keys=True), file=log, flush=True)
            os.fsync(log.fileno())

    def one(day):
        names = {r["symbol"] for r in links if r["date"] == day and r["status"] == "SIGNAL_ONLY"}
        return fetch(day, dates.get(day), names, record=record)

    with ThreadPoolExecutor(max_workers=3) as pool:
        attempts, messages = zip(*pool.map(one, days), strict=True)
    for name, fields, records in [("receipts", DKEY, attempts), ("cta", CKEY, messages)]:
        table = [r for parts in records for r in parts]
        print(name, write(dest, name, fields, table), len(table), file=log, flush=True)
    within_window()
    if any(t[-1]["status"] == "STOP_TIME" for t in attempts):
        raise ReleaseClosed("STOP_TIME")
    print("RELEASED", Counter(t[-1]["status"] for t in attempts), sum(len(msg) for msg in messages))


def main():
    within_window()
    import pyarrow as pa

    check(sys.version_info[:3] == (3, 13, 2) and pa.__version__ == "21.0.0")
    check(sys.argv[1:] == ["--release-once"])

    def git(*args):
        return subprocess.check_output(["git", "-C", str(ROOT), *args], stderr=subprocess.DEVNULL)

    prefix = HERE.relative_to(ROOT).as_posix() + "/"
    raw = (HERE / "GRANT.json").read_bytes()
    check(git("show", "HEAD:" + prefix + "GRANT.json") == raw)
    grant = json.loads(raw)
    check(grant["id"] == "US_CLOSE_PAIR_87" and grant["limit"] == 1 and grant["status"] == "GRANTED")
    check(git("rev-parse", "HEAD^").decode().strip() == grant["reviewed"])
    check(grant["sha256"] == {name: sha((HERE / name).read_bytes()) for name in CODE})
    for name in CODE:
        check(
            git("show", "HEAD^:" + prefix + name)
            == git("show", "HEAD:" + prefix + name)
            == (HERE / name).read_bytes()
        )
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip())
    check(
        Path(git("rev-parse", "--absolute-git-dir").decode().strip()).resolve()
        == common.resolve()
        == (ROOT / ".git").resolve()
    )
    verified(common / "hq-release-87", grant["ticket_sha256"])
    release = git("rev-parse", "HEAD").decode().strip()
    queue = list(rows(verified(HERE / "keys.csv", QUEUE)))
    fix_scope(queue)
    basis = list(
        rows(
            verified(
                HERE.parent / "r86/shared/recovery.csv",
                "c5c2acae75a71039cc2991277b403d76bc2f9756943a3b5a2e2cc7fb74d8e5aa",
            )
        )
    )
    confirmed = {
        tuple(r[k] for k in KEY)
        for r in basis
        if r["kind"] == "CLOSE"
        and r["focus"] == "1"
        and r["factor"]
        and Decimal(r["factor"]) == 1
        and r["basis_failure"] == "0"
    }
    check(confirmed == {tuple(r[k] for k in KEY) for r in queue if r["focus"] == "1"})
    target = HERE / "shared"
    within_window()
    with (common / "hq-used-87").open("x") as f:
        f.write(release + "\n")
    target.mkdir()
    with (target / "attempt.txt").open("x") as log:
        print("US_CLOSE_PAIR_87 1/1 START", release, file=log, flush=True)
        try:
            release_data(queue, read_sources(), target, log)
            print("END", file=log)
        except ReleaseClosed:
            print("STOP_TIME", file=log)
            raise SystemExit("STOP_TIME") from None
        except Exception as error:
            print("STOP", type(error).__name__, file=log)
            raise SystemExit("STOP") from None


if __name__ == "__main__":
    main()
