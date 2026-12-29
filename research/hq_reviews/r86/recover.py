"""Разделение цены и условий выплаты на точных ключах US_PRICE_GAPS_86."""

import csv
import hashlib
import io
import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
BASE = "667befc6b4d16ecb31bdf8b2c286aa98ed4b2824"
PINS = "3c1d6b4d4b894bac9b5c490405f958342c680ac6dad1cbf393f4b3c5b96b8b6f"
QUEUE = "5032b17390141055d43172e12224369ad2eaffc96adf22e616cbcca0be2485bf"
FIELDS = {
    "marks": "mark_status nominal_mark_admitted",
    "paths": "nominal_close_candidate_usd quote_status share_factor_from_anchor cash_failure basis_failure",
    "events": "event_type event_status cash_usd payable_on cash_failure basis_failure",
}
KINDS = {"CLOSE": "paths", "MARK": "marks", "dividends": "events", "splits": "events"}
KEY = "year signal date security_id kind".split()
OUT = (
    KEY
    + "focus reason source_status cash_failure basis_failure factor mark_admitted candidate_cents conditional_cents rate_usd scheduled result".split()
)
CODE = ("RECOVERY.md", "queue.csv", "make_queue.py", "recover.py", "test_recover.py")


def check(ok):
    if not ok:
        raise ValueError("STOP")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verified(path, digest):
    data = path.read_bytes()
    check(sha(data) == digest)
    return data


def rows(raw):
    return csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)


def sources():
    files = {}
    for r in rows(verified(HQ / "r80/panel_sources.csv", PINS)):
        domain = r["domain"]
        if domain not in FIELDS:
            continue
        name = r["path"]
        oid = (
            subprocess.check_output(
                ["git", "-C", str(ROOT), "rev-parse", BASE + ":" + name], stderr=subprocess.DEVNULL
            )
            .decode()
            .strip()
        )
        check(domain not in files and r["oid"] == oid)
        data = verified(ROOT / name, r["sha256"])
        check(hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == oid)
        files[domain] = data
    check(set(files) == set(FIELDS))
    return files


def project(data, domain, keys):
    import pyarrow as pa
    import pyarrow.parquet as pq

    filters = []
    for _, signal, d, code, kind in keys:
        cond = [("signal_date", "=", datetime.fromisoformat(signal)), ("security_id", "=", code)]
        if domain != "marks":
            cond.append(("date", "=", datetime.fromisoformat(d)))
        else:
            check(signal == d)
        if domain == "events":
            cond.append(("event_type", "=", kind))
        filters.append(cond)
    check(filters)
    cols = ["signal_date", "security_id"] + ([] if domain == "marks" else ["date"]) + FIELDS[domain].split()
    projected = pq.read_table(pa.BufferReader(data), columns=cols, filters=filters, use_threads=False)
    check(projected.num_rows == len(keys) and projected.column_names == cols)

    def stamp(t):
        check(isinstance(t, datetime) and t == datetime.combine(t.date(), datetime.min.time()))
        return t.date().isoformat()

    index = {(s, d, c, t): key for key in keys for _, s, d, c, t in [key]}
    found = {}
    for r in projected.to_pylist():
        signal = stamp(r["signal_date"])
        d = signal if domain == "marks" else stamp(r["date"])
        kind = r.get("event_type", "MARK" if domain == "marks" else "CLOSE")
        k = index[signal, d, r["security_id"], kind]
        check(k not in found)
        found[k] = r
    check(set(found) == set(keys))
    return found


def number(x):
    v = Decimal(str(x))
    check(v.is_finite())
    return v


def flag(v):
    check(type(v) is bool)
    return int(v)


def row(item, found):
    key = tuple(item[k] for k in KEY)
    year, _, d, _, kind = key
    r = {k: item.get(k, "") for k in OUT}
    r["result"] = "UNKNOWN"
    if item["reason"] == "ABSENT":
        check(key not in found)
        return r
    raw = found[key]
    name = {"MARK": "mark_status", "CLOSE": "quote_status"}.get(kind, "event_status")
    value = raw[name]
    check(isinstance(value, str) and value.isascii() and value.replace("_", "").isalnum())
    r["source_status"] = value
    if kind == "MARK":
        r["mark_admitted"] = flag(raw["nominal_mark_admitted"])
        return r
    for fld in ("cash_failure", "basis_failure"):
        r[fld] = flag(raw[fld])
    if kind != "CLOSE":
        if (
            kind == "dividends"
            and value == "payment_outside_development"
            and not raw["basis_failure"]
            and raw["cash_usd"] is not None
        ):
            rate = number(raw["cash_usd"])
            check(rate > 0)
            r["rate_usd"] = format(rate, "f")
        if raw["payable_on"] is not None:
            t = raw["payable_on"]
            check(isinstance(t, datetime) and t == datetime.combine(t.date(), datetime.min.time()))
            if d <= t.date().isoformat() <= year + "-12-31":
                r["scheduled"] = t.date().isoformat()
        return r
    factor = raw["share_factor_from_anchor"]
    if factor is not None:
        r["factor"] = format(number(factor), "f")
    px = raw["nominal_close_candidate_usd"]
    if px is None:
        return r
    cents = Fraction(number(px)) * 100
    if cents <= 0 or cents.denominator != 1:
        return r
    if (
        value != "conditional_nominal_vendor_close"
        or raw["basis_failure"]
        or factor is None
        or number(factor) != 1
    ):
        return r
    check(raw["cash_failure"])
    r["candidate_cents"] = int(cents)
    event = found.get(key[:-1] + ("dividends",))
    if (
        event
        and key[:-1] + ("splits",) not in found
        and event["cash_failure"] is True
        and event["basis_failure"] is False
        and event["event_status"] == "payment_outside_development"
        and event["cash_usd"] is not None
        and number(event["cash_usd"]) > 0
        and event["payable_on"] is None
    ):
        r.update(conditional_cents=int(cents), result="CASH_ONLY")
    return r


def derive(queue, files):
    groups = defaultdict(list)
    for item in queue:
        if item["reason"] != "ABSENT":
            groups[KINDS[item["kind"]]].append(tuple(item[k] for k in KEY))
    found = {}
    for domain, keys in groups.items():
        found.update(project(files[domain], domain, keys))
    return [row(r, found) for r in queue]


def render(output):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, OUT, lineterminator="\n")
    writer.writeheader()
    writer.writerows(output)
    return buf.getvalue().encode()


def main():
    import pyarrow as pa

    check(sys.version_info[:3] == (3, 13, 2) and pa.__version__ == "21.0.0")
    check(sys.argv[1:] == ["--release-once"])

    def git(*args):
        return subprocess.check_output(["git", "-C", str(ROOT), *args], stderr=subprocess.DEVNULL)

    prefix = HERE.relative_to(ROOT).as_posix() + "/"
    raw = (HERE / "GRANT.json").read_bytes()
    check(git("show", "HEAD:" + prefix + "GRANT.json") == raw)
    grant = json.loads(raw)
    check(grant["id"] == "US_PRICE_GAPS_86" and grant["limit"] == 1 and grant["status"] == "GRANTED")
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
    verified(common / "hq-release-86", grant["ticket_sha256"])
    release = git("rev-parse", "HEAD").decode().strip()
    queue = list(rows(verified(HERE / "queue.csv", QUEUE)))
    check(len(queue) == 464)
    target = HERE / "shared"
    with (common / "hq-used-86").open("x") as f:
        f.write(release + "\n")
    target.mkdir()
    with (target / "attempt.txt").open("x") as log:
        print("US_PRICE_GAPS_86 1/1 START", release, file=log, flush=True)
        try:
            output = derive(queue, sources())
            blob = render(output)
            with (target / "recovery.csv").open("xb") as f:
                f.write(blob)
            print("PASS", sha(blob), len(output), file=log)
            print(sorted(Counter((r["kind"], r["focus"], r["result"]) for r in output).items()))
        except Exception:
            print("STOP", file=log)
            raise SystemExit("STOP") from None


if __name__ == "__main__":
    main()
