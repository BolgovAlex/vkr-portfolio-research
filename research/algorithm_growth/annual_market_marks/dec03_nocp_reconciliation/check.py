from argparse import ArgumentParser
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]

def parse_probe(name, response):
    data = response.get("data")
    if name.startswith("nocp_"):
        rows = data["nocp"]["nocpTable"] if data else []
    else:
        rows = data["tradesTable"]["rows"] if data else []
    return {
        "rCode": response["status"]["rCode"],
        "message": response.get("message"),
        "rows": len(rows),
        "last_dates": [row["date"] for row in rows[:2]],
        "contains_dec02": any(row["date"] == "12/02/2026" for row in rows),
    }


def check(archive, write_summary):
    receipt = json.loads((HERE / "probe_receipt.json").read_text())
    old = {r["ticker"]: Decimal(r["returned_nocp_usd"]) for r in csv.DictReader((REPO / "research/algorithm_growth/annual_market_marks/dec01_prices.csv").open())}
    quote = {r["symbol"]: r for r in csv.DictReader((REPO / "research/algorithm_growth/annual_market_marks/dec02_observations/quote_snapshot/results.csv").open())}
    marks = {r["symbol"]: r for r in csv.DictReader((REPO / "research/algorithm_growth/annual_market_marks/dec02_observations/corporate_actions_crosscheck/classified_marks.csv").open()) if r["session"] == "2026-12-02"}
    with ZipFile(archive) as z:
        assert sha256(archive.read_bytes()).hexdigest() == receipt["source_archive"]["sha256"]
        names = set(z.namelist())
        assert len(names) == len(receipt["results"]) == 7
        body = {}
        for item in receipt["results"]:
            raw = z.read(item["raw_member"])
            assert len(raw) == item["body_bytes"]
            assert sha256(raw).hexdigest() == item["body_sha256"]
            body[item["name"]] = json.loads(raw)
    for ticker in ("AAPL", "MSFT", "NVDA", "TECH"):
        obj = body[f"nocp_{ticker}"]
        assert obj["status"]["rCode"] == 200
        rows = obj["data"]["nocp"]["nocpTable"]
        assert rows[0]["date"] == "12/01/2026"
        price = Decimal(rows[0]["price"].replace("$", "").replace(",", ""))
        assert price == old[ticker]
    for ticker in ("DASH", "IBM"):
        obj = body[f"nocp_{ticker}"]
        assert obj["status"]["rCode"] == 200 and obj["data"] is None
        assert "only for Nasdaq Symbols" in obj["message"]
    dash = body["dash_historical"]["data"]["tradesTable"]["rows"]
    day = next(r for r in dash if r["date"] == "12/02/2026")
    assert Decimal(day["close"].replace("$", "")) == Decimal(quote["DASH"]["secondary_close_usd"]) == Decimal("175.69")
    assert Decimal(quote["DASH"]["official_previous_close_usd"]) == Decimal("169.16")
    assert marks["TECH"]["observation_type"] == "merger_cash_right"
    assert Decimal(marks["TECH"]["merger_cash_right_usd_per_share"]) == Decimal("73.00")
    assert Decimal(body["nocp_TECH"]["data"]["nocp"]["nocpTable"][0]["price"].replace("$", "")) == Decimal("72.99")
    parsed = {name: parse_probe(name, response) for name, response in body.items()}
    for ticker in ("AAPL", "MSFT", "NVDA", "TECH"):
        assert parsed[f"nocp_{ticker}"]["rows"] == 251
    assert all(not row["contains_dec02"] for name, row in parsed.items() if name.startswith("nocp_"))
    summary = {
        "source_archive_sha256": receipt["source_archive"]["sha256"],
        "source_capture_receipt_sha256": sha256((HERE / "probe_receipt.json").read_bytes()).hexdigest(),
        "results": parsed,
    }
    target = HERE / "probe_summary.json"
    rendered = (json.dumps(summary, indent=2, sort_keys=True) + "\n").encode()
    if write_summary:
        target.write_bytes(rendered)
    else:
        assert target.read_bytes() == rendered
    print("OK: 7 raw responses, SHA-256, nested NOCP counts and dates, prices vs Dec 1, DASH daily close and TECH right")

if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to retain validation")
    parser = ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--write-summary", action="store_true")
    args = parser.parse_args()
    check(args.archive, args.write_summary)
