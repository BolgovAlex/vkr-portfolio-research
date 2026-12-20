#!/usr/bin/env python3
"""Independent R19 Sol 2 check using only the pinned Git byte sources."""
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from decimal import Decimal

HQ = "3a10cbb6ce77641b5bd4973550cb4a222263ed6e"
SNAPSHOT = "727361fafa4d591a7cccd5f6d6c50b38ee9994e1"
FROZEN = "c5bbdc1e5b24c153479b254d8e269044ecfacf57"
MODULE = "research/hq_reviews/r19/results/sol_2"
ARCHIVE = "research/mop_dynamic_policy/nominal_backtest/result.json"
BOOKS = {"H": "historical_standard", "B": "boosted_standard", "M": "markowitz_standard"}
FIELDS = ("signals", "submitted", "fills", "daily")
ORIGIN, CUTOFF, TAIL = "2019-12-31", "2020-12-30", "2020-12-31"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return json.JSONEncoder(sort_keys=True, ensure_ascii=False, allow_nan=False).encode(obj).encode("UTF-8")


def dated(field, value):
    if field == "signals":
        return list(value)
    if field == "daily":
        return [r["date"] for r in value]
    if field == "fills":
        return [(r[0], r[1]) for r in value]
    return [r[0] for r in value]


def slice_to(book, date):
    parts = {}
    for field in FIELDS:
        value = book[field]
        if field == "signals":
            parts[field] = {key: value[key] for key in value if key <= date}
        else:
            keys = dated(field, value)
            parts[field] = [row for key, row in zip(keys, value)
                            if (key[0] if field == "fills" else key) <= date]
    return parts


def verify(repo):
    pinspec = f"{FROZEN}:{MODULE}/inputs.json"
    pins = json.loads(git(repo, "show", pinspec))
    assert pins["assignment_commit"] == HQ and pins["authorized_data_commit"] == SNAPSHOT
    for target in pins["rules"].values():
        spec = f"{HQ}:{target['path']}"
        assert target["revision"] == HQ and sha(git(repo, "show", spec)) == target["sha256"]
        assert git(repo, "rev-parse", spec).decode().strip() == target["git_blob"]
    opise = {r["path"]: (r["revision"], r["sha256"]) for r in csv.DictReader(io.StringIO(
        git(repo, "show", f"{HQ}:research/hq_reviews/r19/sources.csv").decode("UTF-8")
    )) if r["chat"] == "Sol 2"}
    raw = {}
    for target in pins["work_inputs"]:
        path = target["path"]
        spec = f"{SNAPSHOT}:{path}"
        assert opise.pop(path) == (target["revision"], target["sha256"])
        data = git(repo, "show", spec)
        assert sha(data) == target["sha256"] and git(repo, "rev-parse", spec).decode().strip() == target["git_blob"]
        raw[path] = data
    assert len(raw) == 7 and not opise

    books = json.loads(raw[ARCHIVE])["branches"]
    config = json.loads(raw["S09_M2/inputs.json"])
    result = json.loads(raw["S09_M2/result.json"])
    boundary = json.loads(raw["S09_M2/boundary.json"])
    cal = config["calendar"]
    assert len(cal) == 253 and cal[0] == ORIGIN and cal[-1] == CUTOFF
    assert sorted(set(cal)) == cal
    monthly = [prev for prev, future in zip(cal, cal[1:]) if prev[:7] != future[:7]]
    assert len(monthly) == 12 and monthly[-1] == "2020-11-30"
    executions = [cal[cal.index(k) + 1] for k in monthly]
    rows = []
    trimmed = {}
    full = {}
    for label, book_name in BOOKS.items():
        book = books[book_name]
        assert dated("daily", book["daily"]) == cal + [TAIL]
        assert dated("signals", book["signals"]) == dated("submitted", book["submitted"]) == monthly
        fill_keys = dated("fills", book["fills"])
        fill_dates = [day for day, _ in fill_keys]
        assert len(set(fill_keys)) == len(fill_keys) and fill_dates == sorted(fill_dates)
        assert set(fill_dates) <= set(executions)
        assert all([o[0] for o in r[2]] and len({o[0] for o in r[2]}) == len(r[2]) for r in book["submitted"])
        cut = slice_to(book, CUTOFF)
        trimmed[book_name] = cut
        full[book_name] = {field: book[field] for field in FIELDS}
        assert dated("daily", cut["daily"]) == cal
        for field in FIELDS:
            seen = sha(encode(cut[field]))
            assert seen == config["controls"][book_name][field], (label, field, seen)
            rows.append((label, field, len(book[field]), len(cut[field]), seen))
    assert len(rows) == 12

    expected = config["controls"][BOOKS["M"]]
    historical = result["identity"]["ledger_sha256"]
    assert result["status"]["inputs_sha256"] == sha(raw["S09_M2/inputs.json"])
    different = [column for column in FIELDS if expected[column] != historical[column]]
    assert different == result["status"]["identity_mismatches"] == list(FIELDS)
    assert result["status"]["attempts"] == ["identity"]
    assert result["status"]["accepted"] == [] and result["status"]["unknown_mass"] == "1"
    assert result["books"]["M"] == [] and result["risk"]["primary_H_minus_M_USD"] is None
    assert result["risk"]["standalone"]["M"] is None
    assert result["risk"]["pairs"]["H-M"] is None and result["risk"]["pairs"]["B-M"] is None
    first = result["identity"]["first_differences"]
    for field in FIELDS:
        item = first[field]
        x = trimmed[BOOKS["M"]][field]
        for part in item["path"]:
            x = x[part]
        if "expected_sha256" in item:
            assert sha(encode(x)) == item["expected_sha256"] != item["observed_sha256"]
            if not item["path"]:
                assert item["observed_sha256"] == historical[field]
        else:
            assert x == item["expected"] != item["observed"]
    assert first["signals"]["path"] == ["2019-12-31", "targets", "CUSIP.018802108"]
    daily = trimmed[BOOKS["M"]]["daily"][first["daily"]["path"][0]]
    assert daily["date"] == "2020-02-03"
    assert boundary["through"] == CUTOFF and boundary["orientation"] == "observed minus archived"
    assert {k: v["first"] for k, v in boundary["changes"].items()} == {
        "signals": ORIGIN, "submitted": "2020-01-31", "fills": daily["date"], "daily": daily["date"]
    }
    prev = trimmed[BOOKS["M"]]["signals"]["2020-01-31"]
    assert Decimal(prev["nav_usd"]) == Decimal(boundary["common_NAV_USD"])
    delta = {k: Decimal(v) for k, v in boundary["first_money_delta"].items()}
    assert delta["nav_usd"] == -Decimal(boundary["fee_delta_first_day_USD"])
    assert delta["nav_usd"] == sum(delta[k] for k in (
        "dividend_receivables_usd", "marked_positions_usd", "settled_cash_usd", "unsettled_sales_usd"
    ))
    archive_orders = {o[0]: o[1] for r in trimmed[BOOKS["M"]]["submitted"]
                      if r[0] == "2020-01-31" for o in r[2]}
    for item in boundary["integer_boundaries"]:
        sid = item["security_id"]
        assert Decimal(prev["positions"][sid]) == Decimal(item["prior_units"])
        assert Decimal(archive_orders.get(sid, "0")) == Decimal(item["archived"]["order_shares"])
        assert Decimal(item["archived"]["distance_USD"]) * Decimal(item["observed"]["distance_USD"]) < 0

    return rows, historical, first, full, trimmed


def main():
    rows, recorded, first, _, _ = verify(Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd())
    for r in rows:
        print(*r, sep=",")
    for field in FIELDS:
        print("historical_STOP", field, recorded[field], first[field]["path"], sep=",")
    print("PASS 7 work inputs and 4 common pins; 12/12 archive hashes; historical M 0/4")
    print("PASS 254 original / 253 sliced valuations per book including opening; 252 transitions")
    print("PASS first archived divergence, three integer cases and first monetary bridge")
    print("UNKNOWN matched implementation of archived M; standalone M and H-M/B-M risk")


if __name__ == "__main__":
    main()
