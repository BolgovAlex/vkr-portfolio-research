"""Форматы и проверка закрепленных входов Sol 2"""

import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path


BASE = Path("research/hq_reviews/r25")
INPUTS = BASE / "inputs"
PILOT = BASE / "pilot/nominal"
MARKET = Path("research/hq_reviews/r21/market")
SIGNAL_SOURCE = Path("research/stage_close/s04_causal/nominal_signal_marks.parquet")
DAILY_SOURCE = Path("research/data_foundation/s04/development_daily_paths.parquet")
CALENDAR = Path("research/s04_next/daily_calendar.csv")
SHORT_CALENDAR = Path("research/hq_reviews/r20/prefix/calendar.csv")
START = "2019-12-31"
JAN = "2020-01-31"
SHORT_END = "2020-02-03"
END = "2020-12-30"
ASSIGNMENT = "9e22a7e13173ae7b35980c4b300721d85ccf4cf2"
ISSUE_COLS = ("status", "source", "signal", "date", "security_id", "model", "reason")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def rows(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, strict=True))


def write(path, fields, records):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def issue(log, status, source, reason, **key):
    log.append({"status": status, "source": str(source), "reason": reason, **key})


def digest(path):
    with path.open("rb") as stream:
        return sha256(stream.read()).hexdigest()


def verified_sources(root, specs, log):
    good = set()
    for item in specs:
        path = Path(item["path"])
        try:
            matches = digest(root / path) == item["sha256"]
        except OSError:
            issue(log, "STOP", path, "unreadable_source")
            continue
        if not matches:
            issue(log, "STOP", path, "sha256_mismatch")
        else:
            good.add(path)
    return good


def lock():
    spec = json.loads(Path(__file__).with_name("input_pins.json").read_bytes())
    require(spec["assignment_commit"] == ASSIGNMENT and spec["role"] == "sol_2", "assignment_pin")
    return spec


def amount(value):
    return Fraction(str(value))


def positive(value):
    try:
        price = amount(value)
        return price if price > 0 else None
    except (ValueError, ZeroDivisionError, TypeError):
        return None


def decimal_text(value):
    if value is None:
        return ""
    with localcontext() as ctx:
        ctx.prec = len(str(abs(value.numerator))) + value.denominator.bit_length() + 2
        return format(Decimal(value.numerator) / Decimal(value.denominator), "f")


def severity(*statuses):
    return "STOP" if "STOP" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "PASS"
