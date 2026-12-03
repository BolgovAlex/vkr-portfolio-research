"""Независимый офлайн-пересчет S08, без импортов исследовательского кода"""
import argparse
import collections
import csv
import gzip
import hashlib
import html
import io
import json
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from decimal import Decimal as D
from pathlib import Path

a = argparse.ArgumentParser()
a.add_argument("repo", type=Path)
a.add_argument("archives", type=Path)
args = a.parse_args()
root = args.repo / "research/algorithm_growth/annual_market_marks"
prior = "3c378db02e0e713f584b832e86ef8ba72784310c"
cohort = root / "dec03_annual_cohort"
aes = root / "dec03_aes_status"
report = json.loads((cohort / "result.json").read_bytes())
aes_report = json.loads((aes / "result.json").read_bytes())
out = {}

def sha(data):
    return hashlib.sha256(data).hexdigest()

def reader(body):
    return csv.DictReader(io.StringIO(body.decode(), newline=""))

def to_text(body):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", body.decode())).split())

def num(s):
    return D(s) if s else None

def required(body, fragments):
    for frag in fragments:
        assert frag in body, frag

def pfield(row, name):
    return None if row is None else row[name]

baseline_bytes = subprocess.check_output(["git", "-C", str(args.repo), "show", prior + ":research/algorithm_growth/annual_market_marks/cta_result.json"])
assert baseline_bytes == (root / "cta_result.json").read_bytes()
assert sha(baseline_bytes) == report["source_sha256"]["baseline_cta_result"]
baseline = json.loads(baseline_bytes)
targets = set(baseline["target_symbols"])
posted = list(reader((cohort / "cohort.csv").read_bytes()))
by_symbol = {r["symbol"]: r for r in posted}
assert len(posted) == len(by_symbol) == len(targets) == 478 and set(by_symbol) == targets
assert sha((cohort / "cohort.csv").read_bytes()) == report["cohort_csv_sha256"]
days = [d["date"] for d in baseline["daily_source_observations"]]
assert len(days) == len(set(days)) == 231 and days == sorted(days)
assert (days[0], days[-1]) == ("2025-12-31", "2026-12-01")
archive = args.archives / "VKR_S08_ANNUAL_CTA_2026-12-02.zip"
with zipfile.ZipFile(archive) as z:
    cal = json.loads(z.read("calendar/frozen_protocol.json"))
    assert [cal[k] for k in ("origin", "terminal", "sessions")] == ["2025-12-31", "2027-01-04", 252]
    annual_raw = gzip.decompress(z.read("result/cta_marks.csv.gz"))
    assert sha(annual_raw) == baseline["uncompressed_csv_sha256"]
    assert z.read("result/cta_result.json") == baseline_bytes
base_count = collections.Counter()
base_pairs = set()
day_sets = set()
for r in reader(annual_raw):
    assert r["symbol"] in targets and (r["date"], r["symbol"]) not in base_pairs
    base_pairs.add((r["date"], r["symbol"]))
    assert num(r["primary_close_usd"]) > 0
    base_count[r["cta_primary_market"]] += 1
    day_sets.add(r["date"])
assert day_sets == set(days) and sum(base_count.values()) == 73504 and dict(base_count) == baseline["primary_rows_by_market"]
extension = report["cta_extension"]
assert extension["baseline_sessions"] == len(days)
assert extension["sessions_including_opening_mark"] == len(days) + 1 and extension["completed_calendar_transitions"] == len(days)
assert extension["target_transitions"] == cal["sessions"] and extension["baseline_primary_rows"] == sum(base_count.values())
assert extension["baseline_as_of_session"] == days[-1] and extension["added_session"] == "2026-12-02"
raw_file = args.archives / "VKR_S08_DEC03_CTA_IBM_2026-12-03.zip"
assert sha(raw_file.read_bytes()) == aes_report["source_zip_sha256"] == report["source_sha256"]["cta_sources_zip"]
C, P = "FractionalConsolidatedEODSummary", "FractionalParticipantEODSummary"
primary_sets, consolidated_sets = [], []
nashist = args.archives / "VKR_S08_DAILY_HIST_DEC03.zip"
nash = json.loads((root / "dec03_nocp_reconciliation/daily_historical_result.json").read_bytes())
assert sha(nashist.read_bytes()) == nash["source_archive_sha256"]
capture = json.loads((root / "dec03_nocp_reconciliation/daily_historical_full/capture_receipt.json").read_bytes())
raw_nasdaq = {}
with zipfile.ZipFile(nashist) as z:
    assert len(z.namelist()) == 150
    for row in capture["pilot"] + capture["records"] + [capture["tech_diagnostic"]]:
        member = row["raw_member"]
        raw = z.read(member)
        assert sha(raw) == row["body_sha256"] and row["http_status"] == 200
        obj = json.loads(raw)
        sym = obj["data"]["symbol"]
        assert sym == row["ticker"] and sym in targets and sym not in raw_nasdaq and obj["status"]["rCode"] == 200
        bars = obj["data"]["tradesTable"]["rows"]
        assert len(bars) == obj["data"]["totalRecords"] == 2
        raw_nasdaq[sym] = {r["date"]: r for r in bars}
        assert set(raw_nasdaq[sym]) == {"12/01/2026", "12/02/2026"}
nas_regular = set(raw_nasdaq) - {"TECH"}
assert len(nas_regular) == 149
with zipfile.ZipFile(raw_file) as z:
    for mmdd, expected_total in [("1201",382176), ("1202",376586)]:
        day = "2026-12-" + mmdd[-2:]
        nasdate = "12/" + mmdd[-2:] + "/2026"
        name = "source/CTA.Summary.EODSUM.2026" + mmdd + ".csv"
        body = gzip.decompress(z.read(name + ".gz")) if mmdd == "1201" else z.read(name)
        receipt = json.loads(z.read(name + ".json"))
        if mmdd == "1202":
            assert gzip.decompress((root / "dec03_cta_reconciliation/raw/CTA.Summary.EODSUM.20261202.csv.gz").read_bytes()) == body
            assert sha(body) not in {d["body_sha256"] for d in baseline["daily_source_observations"]}
        assert sha(body) == receipt["body_sha256"] == aes_report["cta"][day]["source_sha256"]
        assert (len(body),receipt["day"]) == (receipt["file_bytes"],day)
        f = io.StringIO(body.decode(), newline="")
        banner = f.readline().strip()
        assert datetime.strptime(banner.split(" EDT")[0] + " 2026","%a %b %d %H:%M:%S %Y").date().isoformat() == day
        assert receipt["date_banner"] == banner == aes_report["cta"][day]["source_banner"]
        r = csv.DictReader(f)
        latest, counts, selected_aes, aes_aliases = {}, collections.Counter(), collections.defaultdict(list), collections.defaultdict(set)
        actual = 0
        for line_num, row in enumerate(r,3):
            typ = row["Msg Cat/Type"]
            if typ.startswith("total "):
                assert int(typ.split()[1]) == actual and line_num == expected_total+3
                continue
            actual += 1
            symbol, venue = row["Symbol"], row["partiId"]
            if symbol.startswith("AES") and typ == C:
                aes_aliases[symbol].add(row["primaryListingMarketPartiId"])
            if symbol not in targets:
                continue
            assert typ in (C,P), (typ,symbol)
            row["line"] = line_num
            key = (symbol,venue if typ == P else None)
            order = (row["TransTime"], int(row["SeqNum"].lstrip("_")), line_num)
            if key not in latest or order > latest[key][0]:
                latest[key] = order,row
            if symbol == "AES":
                assert row["instrumentType"] == "Equity"
                counts[f"{typ}/{venue}"] += 1
                selected_aes[f"{typ}/{venue}"].append(row)
        assert actual == receipt["messages"] == expected_total
        audit_aes = aes_report["cta"][day]
        assert dict(counts) == audit_aes["exact_symbol_counts"]
        assert {k:{v} for k,v in audit_aes["prefix_symbols_and_primary_markets"].items()} == dict(aes_aliases)
        for key,revisions in audit_aes["reported_revisions"].items():
            source_rows = selected_aes[key]
            assert len(source_rows) == len(revisions)
            assert all(all(raw[k] == v for k,v in rep.items()) for raw,rep in zip(source_rows,revisions))
        assert set(audit_aes["reported_revisions"]) == (set(counts) & {C+"/NYSE",P+"/NYSE",P+"/ARCA"})
        if mmdd == "1201":
            assert len(counts) == 20 and sum(counts.values()) == 80 and all(n == 4 for n in counts.values())
        else:
            assert set(counts) == {C+"/NYSE",P+"/ARCA"} and set(counts.values()) == {4}
            for rev in selected_aes.values():
                for raw in rev:
                    assert raw["prevClosePriceDate"] == "_12/01/2026" and num(raw["totalVolume"]) == 1
                    assert num(raw["highPrice"]) == num(raw["lowPrice"]) == 0
        good_primary, good_consol, by_market = set(),set(),collections.Counter()
        for symbol,row in by_symbol.items():
            consol = latest.get((symbol,None),(None,None))[1]
            venue = pfield(consol,"primaryListingMarketPartiId")
            part = latest.get((symbol,venue),(None,None))[1] if venue else None
            def admissible(r):
                return r and not r["prevClosePriceDate"].strip("_ ") and num(r["lastClosePrice"]) > 0 and num(r["totalVolume"]) > 0
            cp = part if admissible(part) else None
            cc = consol if admissible(consol) else None
            if cp:
                good_primary.add(symbol)
                by_market[venue] += 1
            if cc:
                good_consol.add(symbol)
            prefix = mmdd + "_"
            assert num(row[prefix+"cta_primary_close_usd"]) == num(pfield(cp,"lastClosePrice")), symbol
            assert num(row[prefix+"cta_consolidated_close_usd"]) == num(pfield(cc,"lastClosePrice")), symbol
            assert row[prefix+"cta_primary_market"] == (venue if cp or cc else "")
            assert num(row[prefix+"cta_primary_volume"]) == num(pfield(cp,"totalVolume"))
            assert row[prefix+"cta_primary_source_line"] == (str(cp["line"]) if cp else "")
            assert row[prefix+"cta_consolidated_source_line"] == (str(cc["line"]) if cc else "")
            if symbol in raw_nasdaq:
                bar = raw_nasdaq[symbol][nasdate]
                price = num(bar["close"].strip("$").replace(",",""))
                if symbol == "TECH":
                    assert num(row[prefix+"tech_daily_historical_diagnostic_usd"]) == price == D("72.99")
                    assert not row[prefix+"nasdaq_regular_usd"] and not cc and not cp
                    assert bar["volume"] == ("N/A" if mmdd=="1202" else "6,611,235")
                else:
                    assert num(row[prefix+"nasdaq_regular_usd"]) == price > 0 and num(bar["volume"].replace(",","")) > 0
            else:
                assert not row[prefix+"nasdaq_regular_usd"]
            if symbol != "TECH":
                assert not row[prefix+"tech_daily_historical_diagnostic_usd"]
            assert num(row["1202_tech_cash_right_usd_per_share"]) == (D(73) if symbol=="TECH" else None)
        v = report["daily_coverage"][day]
        both = good_primary | good_consol
        assert (len(good_primary),len(good_consol-good_primary),len(targets-both)) == (v["cta"]["primary"],v["cta"]["consolidated_without_primary"],v["cta"]["neither_positive"])
        assert dict(by_market) == v["cta_primary_by_market"] and v["cta"]["source_messages"] == actual
        assert sorted(both & nas_regular) == v["cta_any_and_nasdaq_regular_symbols"] == []
        assert sorted(good_primary & nas_regular) == v["cta_primary_and_nasdaq_regular_symbols"] == []
        assert len(both-nas_regular) == v["cta_any_only"] and len(nas_regular-both) == v["nasdaq_regular_only"]
        assert len(both|nas_regular) == v["either_regular_coverage"] and len(both|set(raw_nasdaq)) == v["coverage_including_separate_tech_row"]
        assert sorted(targets - both - nas_regular) == v["missing_regular_symbols"] and len(targets-both-set(raw_nasdaq)) == v["missing_including_separate_tech_row"]
        assert len(nas_regular) == v["nasdaq_daily_historical_regular"]
        if mmdd == "1202":
            assert (extension["added_primary_rows"],extension["primary_rows"]) == (len(good_primary),sum(base_count.values())+len(good_primary))
            assert dict(base_count+by_market) == extension["primary_rows_by_market"]
        primary_sets.append(good_primary)
        consolidated_sets.append(good_consol)
        out[day] = {"messages":actual, "body_sha256":sha(body),"primary_venues":dict(by_market),"ordinary_nasdaq":len(nas_regular),"both":len(both & nas_regular),"union_ordinary":len(both|nas_regular),"with_tech":len(both|set(raw_nasdaq)),"AES_revisions": dict(counts)}
assert primary_sets[0]-primary_sets[1] == {"AES"} and not primary_sets[1]-primary_sets[0]
assert consolidated_sets[0]-consolidated_sets[1] == {"AES"} and not consolidated_sets[1]-consolidated_sets[0]
for member,hash_value in aes_report["sec"]["sha256"].items():
    assert sha((aes / "raw" / member).read_bytes()) == hash_value
doc = to_text((aes / "raw/sec_20261202_8k.htm").read_bytes())
required(doc,["on December 2, 2026", "issued and outstanding immediately prior to the Effective Time", "properly exercised and perfected appraisal rights", "held in the treasury", "owned, directly or indirectly, by Parent or Merger Sub", "right to receive $15.00 in cash, without interest", "subject to the consummation of the Merger", "$0.06369 per share", "payable on December 7, 2026 to all holders of record of Company Common Stock as of December 1, 2026", "suspended prior to the opening of trading on the Closing Date", "effective 10 days after the filing of the Form 25"])
notice = ET.fromstring((aes / "raw/nyse_20261202_25_nse.xml").read_bytes())
fields = [notice.findtext(k) for k in ["issuer/cik","issuer/entityName","exchange/entityName","descriptionClassSecurity","signatureData/signatureDate"]]
assert fields == ["0000874761","AES CORP","NEW YORK STOCK EXCHANGE LLC","Common Stock","2026-12-02"]
s = json.loads((aes / "raw/submissions.json").read_bytes())
assert int(s["cik"]) == 874761
recent = s["filings"]["recent"]
for record in aes_report["sec"]["filing_acceptance"]:
    ix = recent["accessionNumber"].index(record["accessionNumber"])
    assert all(recent[k][ix] == v for k,v in record.items())
    assert record["filingDate"] == "2026-12-02" and record["acceptanceDateTime"] == {"8-K":"2026-12-02T15:53:25.000Z","25-NSE":"2026-12-02T14:28:42.000Z"}[record["form"]]
    assert recent["primaryDocument"][ix] == {"8-K":"ef20086798_8k.htm","25-NSE":"xslF25X02/primary_doc.xml"}[record["form"]]
assert len(aes_report["sec"]["filing_acceptance"]) == 2
rights = aes_report["corporate_action"]
last = num(by_symbol["AES"]["1201_cta_primary_close_usd"])
assert last == D("15.04")
assert num(rights["merger_consideration_usd"]) == D("15") and num(rights["stub_dividend_usd"]) == D("0.06369")
assert num(rights["nominal_usd_if_eligible_for_both"]) == D("15.06369")
for suffix,value in [("merger_only",D("15")),("if_eligible_for_both",D("15.06369"))]:
    assert num(rights["nominal_change_usd_"+suffix+"_from_2026_12_01_close"]) == value-last
    assert num(rights["nominal_change_percent_"+suffix]) == (100*(value/last-1)).quantize(D("0.000000001"))
assert not rights["account_position_eligibility_verified"] and not rights["account_cash_posting_verified"]
assert report["tech"]["credit_time_known"] is False
tech_docs = json.loads((root / "dec02_observations/corporate_actions_crosscheck/evidence.json").read_bytes())
with zipfile.ZipFile(args.archives / "VKR_S08_DEC02_ACTIONS_2026-12-03.zip") as z:
    for row in tech_docs["merger_documents"]:
        assert sha(z.read(row["archive_member"])) == row["body_sha256"]
    tech = to_text(z.read("merger/tech-8k.html"))
    required(tech,["$73.00", "in cash", "without interest"])
out["extension"] = extension
out["aes_terms_and_scope"] = rights
out["result"] = "passed; all 478 rows checked on both dates"
print(json.dumps(out,ensure_ascii=False,indent=2))
