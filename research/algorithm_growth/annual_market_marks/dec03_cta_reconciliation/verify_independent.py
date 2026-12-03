"""Независимая сверка рыночных наблюдений S08 по семи архивам и зафиксированным входам"""

import argparse
from pathlib import Path
from collections import Counter
import csv, gzip, hashlib, html.parser, json, re, zipfile
from decimal import Decimal
from datetime import datetime

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("repo", type=Path, help="Каталог с деревом research")
parser.add_argument("archives", type=Path, help="Каталог семи исходных ZIP")
parser.add_argument(
    "--prior-nocp", type=Path, help="Отдельный путь к NOCP_DEC01_2026_SOURCE.zip"
)
parser.add_argument(
    "--check", type=Path, help="Сверить результат с сохраненной JSON-квитанцией"
)
args = parser.parse_args()
ROOT = args.repo
BASE = args.archives
if not __debug__:
    raise RuntimeError("Для проверок требуется обычный запуск Python без -O")
A = ROOT / "research/algorithm_growth/annual_market_marks"
S = A / "dec03_nocp_reconciliation"
C = A / "dec03_cta_reconciliation"
NAMES = {
    "probe": "VKR_S08_NOCP_DEC03_PROBE.zip",
    "daily": "VKR_S08_DAILY_HIST_DEC03.zip",
    "quote": "VKR_S08_QUOTE_SNAPSHOT_2026-12-03.zip",
    "prior_nocp": "NOCP_DEC01_2026_SOURCE.zip",
    "action": "VKR_S08_DEC02_ACTIONS_2026-12-03.zip",
    "cta": "VKR_S08_DEC03_CTA_IBM_2026-12-03.zip",
    "crossstats": "VKR_S08_CROSSSTATS_2026-12-03.zip",
}
D1 = "12/01/2026"
D2 = "12/02/2026"


def file_hash(d):
    return hashlib.sha256(d).hexdigest()


def close(v):
    return Decimal(v.replace("$", "").replace(",", ""))


def sign(x):
    return "up" if x > 0 else "down" if x < 0 else "tie"


def unique(rows, k):
    result = {r[k]: r for r in rows}
    assert len(result) == len(rows)
    return result


def csv_rows(p):
    with p.open() as f:
        return list(csv.DictReader(f))


class Text(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []

    def handle_data(self, d):
        self.text.append(d)


paths = {k: BASE / n for k, n in NAMES.items()}
if args.prior_nocp:
    paths["prior_nocp"] = args.prior_nocp
archives = {k: zipfile.ZipFile(path) for k, path in paths.items()}
assert all(
    z.testzip() is None and len(z.namelist()) == len(set(z.namelist()))
    for z in archives.values()
)
result = {"archives": {k: file_hash(path.read_bytes()) for k, path in paths.items()}}
cov = unique(
    csv_rows(
        A / "dec02_observations/corporate_actions_crosscheck/classified_marks.csv"
    ),
    "symbol",
)
trad = {
    t for t, m in cov.items() if m["observation_type"] == "provisional_regular_close"
}
assert len(trad) == 149 and set(cov) == trad | {"TECH"}
quote = unique(csv_rows(A / "dec02_observations/quote_snapshot/results.csv"), "symbol")
assert set(quote) == set(cov)
base_pdf = unique(csv_rows(A / "dec01_prices.csv"), "ticker")
assert set(base_pdf) == set(cov) - {"DASH"}
saved = unique(csv_rows(S / "daily_historical_comparison.csv"), "symbol")
assert set(saved) == set(cov)
capture = json.loads((S / "daily_historical_full/capture_receipt.json").read_text())
pilot = json.loads((S / "daily_historical_pilot/pilot_receipt.json").read_text())
assert [{k: v for k, v in x.items() if k != "raw_file"} for x in pilot["requests"]] == [
    {k: v for k, v in x.items() if k != "raw_member"} for x in capture["pilot"]
]
meta = unique(
    capture["records"] + capture["pilot"] + [capture["tech_diagnostic"]], "ticker"
)
assert set(meta) == set(cov)
events = sorted(
    [(r["requested_at_utc"], 1) for r in meta.values()]
    + [(r["completed_at_utc"], -1) for r in meta.values()]
)
in_flight = max_in_flight = 0
for dt, delta in events:
    in_flight += delta
    max_in_flight = max(in_flight, max_in_flight)
assert max_in_flight == 4 and not in_flight
assert set(archives["daily"].namelist()) == {s + ".body" for s in cov}

counters = Counter()
direction = Counter()
pilot_names = {r["ticker"] for r in pilot["requests"]}
sec_primary_diff = []
examples = {}
for s in sorted(cov):
    state1 = meta[s]
    raw = archives["daily"].read(s + ".body")
    assert (
        state1["http_status"] == 200
        and len(raw) == state1["body_bytes"]
        and file_hash(raw) == state1["body_sha256"]
    )
    body = json.loads(raw)
    assert body["status"]["rCode"] == 200 and body["data"]["symbol"] == s
    rows = unique(body["data"]["tradesTable"]["rows"], "date")
    assert set(rows) == {D1, D2}
    h1, h2 = close(rows[D1]["close"]), close(rows[D2]["close"])
    prev_raw = archives["prior_nocp"].read("current/" + s + ".body")
    prev_meta = json.loads(archives["prior_nocp"].read("current/" + s + ".json"))
    assert file_hash(prev_raw) == prev_meta["sha256"]
    before = json.loads(prev_raw)
    if s != "DASH":
        before_vals = {
            close(r["price"])
            for r in before["data"]["nocp"]["nocpTable"]
            if r["date"] == D1
        }
        assert before_vals == {h1} and h1 == close(base_pdf[s]["returned_nocp_usd"])
    else:
        assert before["data"] is None
        assert h1 == close(quote[s]["official_previous_close_usd"]) == Decimal("169.16")
    qraw = archives["quote"].read("raw/" + s + ".json")
    assert file_hash(qraw) == quote[s]["raw_sha256"]
    q = json.loads(qraw)["data"]
    assert q["symbol"] == s and q["exchange"] == quote[s]["exchange"]
    assert (
        q["secondaryData"]["lastTradeTimestamp"] == "Closed at Dec 2, 2026 4:00 PM ET"
    )
    secondary = close(q["secondaryData"]["lastSalePrice"])
    assert (
        h2
        == secondary
        == close(quote[s]["secondary_close_usd"])
        == close(saved[s]["daily_historical_2026_12_02_usd"])
    )
    assert h1 == close(saved[s]["daily_historical_2026_12_01_usd"])
    assert h1 == close(quote[s]["official_previous_close_usd"])
    sig = sign(h2 - h1)
    assert (
        sig
        == quote[s]["secondary_direction_vs_dec01"]
        == saved[s]["direction_vs_2026_12_01"]
    )
    if s not in trad:
        assert s == "TECH" and h1 == h2 == Decimal("72.99")
        assert {close(rows[D2][f]) for f in ("open", "high", "low", "close")} == {
            h2
        } and rows[D2]["volume"] == "N/A"
        assert cov[s]["provisional_regular_close_usd"] == "" and close(
            cov[s]["merger_cash_right_usd_per_share"]
        ) == Decimal(73)
        continue
    counters["pairs"] += 1
    counters["hist_eq_fixed_prior"] += 1
    counters["prior_nocp"] += s != "DASH"
    counters["hist_eq_secondary"] += 1
    counters["daily_pos_volume"] += int(rows[D2]["volume"].replace(",", "")) > 0
    counters["nasdaq_gs"] += q["exchange"] == "NASDAQ-GS"
    assert h2 == close(cov[s]["provisional_regular_close_usd"])
    direction[sig] += 1
    if sign(close(q["primaryData"]["lastSalePrice"]) - h1) != sig:
        sec_primary_diff.append(s)
    if s == "DASH":
        examples[s] = [str(h1), str(h2), q["exchange"], q["isNasdaqListed"]]

result["nasdaq"] = {
    "counts": dict(counters),
    "direction": dict(direction),
    "pilot": sorted(pilot_names),
    "remainder": len(capture["records"]),
    "max_concurrent_by_utc_times": max_in_flight,
    "after_hours_primary_sign_changes": sec_primary_diff,
    "examples": examples,
}
result["tech"] = {}
e = json.loads(
    (A / "dec02_observations/corporate_actions_crosscheck/evidence.json").read_bytes()
)
for doc in e["merger_documents"]:
    raw = archives["action"].read(doc["archive_member"])
    assert file_hash(raw) == doc["body_sha256"]
    txt = Text()
    txt.feed(raw.decode("utf-8", errors="replace"))
    normalized = re.sub(r"\s+", " ", " ".join(txt.text)).lower()
    for sentence in doc["expected_text_fragments"]:
        assert sentence in normalized, sentence
    result["tech"][doc["archive_member"]] = doc["expected_text_fragments"]

pt = {}
probe_receipt = json.loads((S / "probe_receipt.json").read_bytes())
for st in probe_receipt["results"]:
    n = st["raw_member"]
    raw = archives["probe"].read(n)
    assert (
        len(raw) == st["body_bytes"]
        and file_hash(raw) == st["body_sha256"]
        and st["http_status"] == 200
    )
    j = json.loads(raw)
    assert j["status"]["rCode"] == 200
    if n.startswith("nocp_"):
        if j["data"] is None:
            pt[n] = {"count": 0, "rCode": j["status"]["rCode"], "message": j["message"]}
        else:
            rows = j["data"]["nocp"]["nocpTable"]
            ds = [
                datetime.strptime(v["date"], "%m/%d/%Y").date().isoformat()
                for v in rows
            ]
            assert max(ds) == "2026-12-01" and len(rows) == 251
            pt[n] = {
                "count": len(rows),
                "unique_dates": len(set(ds)),
                "latest": max(ds),
                "rCode": j["status"]["rCode"],
            }
result["probe"] = pt

z = archives["cta"]
manifest = {
    n: h
    for h, n in (
        ln.split(maxsplit=1) for ln in z.read("SHA256SUMS").decode().splitlines()
    )
}
assert set(manifest) == set(z.namelist()) - {"SHA256SUMS"} and all(
    file_hash(z.read(n)) == h for n, h in manifest.items()
)
result["cta"] = {"manifest_count": len(manifest)}
for i, suffix in [(1, ".gz"), (2, "")]:
    day = f"2026120{i}"
    name = f"source/CTA.Summary.EODSUM.{day}.csv"
    raw = z.read(name + suffix)
    if suffix:
        raw = gzip.decompress(raw)
    r = json.loads(z.read(name + ".json"))
    assert file_hash(raw) == r["body_sha256"] and len(raw) == r["file_bytes"]
    lines = raw.splitlines()
    assert len(lines) - 3 == int(lines[-1].split()[1]) == r["messages"]
    # Для SPY площадку первичного закрытия берем из сводной строки
    spy = []
    seen = set()
    for line_no, line in enumerate(lines[2:-1], 3):
        cols = line.split(b",")
        if len(cols) < 8:
            continue
        sym = cols[3].decode("ascii")
        if sym in trad:
            seen.add(sym)
        if sym == "SPY":
            spy.append((line_no, cols[0], cols[1], cols[5], cols[7], cols[13]))
    cc = max((r for r in spy if b"ConsolidatedEOD" in r[1]), key=lambda r: (r[2], r[0]))
    listing = cc[5]
    pp = max(
        (r for r in spy if b"ParticipantEOD" in r[1] and r[3] == listing),
        key=lambda r: (r[2], r[0]),
    )
    assert listing == b"ARCA" and pp[4] == cc[4] and not seen
    result["cta"][day] = {
        "raw_len": len(raw),
        "raw_sha256": file_hash(raw),
        "messages": len(lines) - 3,
        "source_rows_primary_consolidated": [pp[0], cc[0]],
        "lastClosePrice_primary_consolidated": [pp[4].decode(), cc[4].decode()],
        "any_records_from_current_149": len(seen),
    }
    ibm = json.loads(z.read(f"source/NYSE_auction_charts_IBM_2026-12-0{i}.json"))
    assert [r["tradeDate"].split()[1] for r in ibm] == [
        f"15:{m}:00" for m in range(55, 60)
    ] + ["16:00:00"]
    assert {(r["tradeDate"].split()[0], r["symbol"], r["mic"]) for r in ibm} == {
        (f"2026-12-0{i}", "IBM", "XNYS")
    }
    assert all("closingMatchedVolume" not in r for r in ibm)
    result["cta"][day]["ibm_1600"] = ibm[-1]
    result["cta"][day]["ibm_rows"] = len(ibm)
    result["cta"][day]["ibm_has_closingMatchedVolume"] = False
result["cta"]["spy_delta_usd"] = str(
    Decimal(result["cta"]["20261202"]["lastClosePrice_primary_consolidated"][0])
    - Decimal(result["cta"]["20261201"]["lastClosePrice_primary_consolidated"][0])
)
result["cta"]["spy_change_bps"] = str(
    Decimal(result["cta"]["spy_delta_usd"]) / Decimal("739.05") * 10000
)
result["nasdaq_closing_cross"] = {}
for day in ("20261201", "20261202"):
    raw = archives["crossstats"].read("crossstats_" + day + ".txt")
    entries = [row.split(",") for row in raw.decode().splitlines()[2:]]
    values = {
        row[1].strip(): int(row[4]) for row in entries if row[1].strip() != "TOTAL"
    }
    assert len(values) == len(entries) - 1 and sum(values.values()) == int(
        entries[-1][4]
    )
    result["nasdaq_closing_cross"][day] = {
        "raw_sha256": file_hash(raw),
        "all_symbol_rows": len(values),
        "positive_in_current_149": sum(values[t] > 0 for t in trad),
        "volume_on_current_149": sum(values[t] for t in trad),
        "TECH": values.get("TECH"),
        "SPY": values.get("SPY"),
    }
result["base"] = "a5f37c418d6efb903035e2562dfb408000bfa173"
baseline_hashes = {
    "dec01_prices.csv": "8e299cda1bae21a997b0d0d0a9f46d5b06a85c8f5170757c28b1cff215791d11",
    "dec02_observations/corporate_actions_crosscheck/classified_marks.csv": "bcfbece602242f03926ac602b41d33bc438da031a559e8649ee717868346b4a1",
    "dec02_observations/corporate_actions_crosscheck/evidence.json": "e8d299c0aba374db6668168088316302daab9cca454f033beb0375e3da8d23f0",
    "dec02_observations/quote_snapshot/results.csv": "ebd985bb3762573e0ea7cfd539c4a02b7c1f2d528fd69a966bcab1e521558a25",
}
for f, digest in baseline_hashes.items():
    assert file_hash((A / f).read_bytes()) == digest, f
result["fixed_baseline_input_digests"] = baseline_hashes
result["docs_errors_corrected"] = {
    "probe_summary_matches_raw": False,
    "probe_differences_in_original_capture": [],
}
if (S / "probe_summary.json").is_file():
    corrected = json.loads((S / "probe_summary.json").read_bytes())["results"]
    for meta in probe_receipt["results"]:
        n = meta["raw_member"]
        if not n.startswith("nocp_"):
            continue
        tika = corrected[meta["name"]]
        assert (
            tika["rows"] == pt[n]["count"]
            and tika["rCode"] == pt[n]["rCode"]
            and tika["contains_dec02"] == False
        )
        if meta["rows"] != tika["rows"]:
            result["docs_errors_corrected"][
                "probe_differences_in_original_capture"
            ].append(meta["name"])
    result["docs_errors_corrected"]["probe_summary_matches_raw"] = True
release_receipt = json.loads((C / "result.json").read_bytes())
assert release_receipt["sources_archive"]["sha256"] == result["archives"]["cta"]
src = release_receipt["source"]
assert all(
    src.get(k) is None
    for k in ("captured_at_utc", "received_at_utc", "archived_at_utc")
)
assert release_receipt["cta_day_marks"]["source_archived_at_utc"] is None
assert src["first_publication_time_established"] is False
assert src["server_response_date_utc"] == "2026-12-03T07:00:51Z"
raw_headers = z.read("source/CTA.Summary.EODSUM.20261202.headers.txt")
assert raw_headers == (C / "raw/cta_response_headers.txt").read_bytes()
assert (
    b"Content-Range: bytes 24107749-50375891/50375892" in raw_headers
    and b"Date: Thu, 03 Dec 2026 07:00:51 GMT" in raw_headers
)
for i in (1, 2):
    date = f"2026-12-0{i}"
    expected = release_receipt["spy"]["date_" + date.replace("-", "_")]
    actual = result["cta"][date.replace("-", "")]
    assert actual["source_rows_primary_consolidated"] == [
        expected["primary_source_line"],
        expected["consolidated_source_line"],
    ]
    assert [Decimal(x) for x in actual["lastClosePrice_primary_consolidated"]] == [
        Decimal(str(expected["primary_close_usd"])),
        Decimal(str(expected["consolidated_close_usd"])),
    ]
    for ext in ("headers", "json"):
        payload = z.read(f"source/NYSE_auction_charts_IBM_{date}.{ext}")
        assert payload == (C / f"raw/ibm_12-0{i}-2026.{ext}").read_bytes()
        if ext == "headers":
            values = [
                line.split(b":", 1)[1].strip()
                for line in payload.splitlines()
                if line.lower().startswith(b"set-cookie:")
            ]
            assert values and set(values) == {b"[REDACTED]"}
    expected_ibm = release_receipt["auction_charts"][f"12-0{i}-2026"]
    assert expected_ibm["last_1600"] == actual["ibm_1600"]
    assert (
        expected_ibm["rows"] == actual["ibm_rows"]
        and not expected_ibm["closingMatchedVolume_field_present"]
    )
assert (
    z.read("source/CTA.Summary.EODSUM.20261202.csv.json")
    == (C / "raw/CTA.Summary.EODSUM.20261202.csv.json").read_bytes()
)
assert z.read("source/CTA.Summary.EODSUM.20261202.csv") == gzip.decompress(
    (C / "raw/CTA.Summary.EODSUM.20261202.csv.gz").read_bytes()
)
result["cta"]["checked_published_raw_and_redacted_headers"] = True
result["cta"]["client_completed_utc"] = None
result["cta"]["server_response_date_utc"] = src["server_response_date_utc"]
rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
if args.check:
    if rendered.encode("utf-8") != args.check.read_bytes():
        raise ValueError("Различие с сохраненной квитанцией")
    print("Квитанция и исходные данные совпали")
else:
    print(rendered, end="")
