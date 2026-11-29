"""Сверь праздничные даты, архив CNS и документы денежного расчета."""

from argparse import ArgumentParser
from datetime import date, timedelta
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import csv
import json


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def html_text(path):
    reader = TextExtractor()
    reader.feed(path.read_text(encoding="utf-8"))
    return " ".join(" ".join(reader.parts).split())


def check_source(path, entry):
    data = path.read_bytes()
    assert sha256(data).hexdigest() == entry["sha256"], path.name
    if "bytes" in entry:
        assert len(data) == entry["bytes"], path.name


def check_documents(raw, sources):
    from pypdf import PdfReader

    for name, entry in sources.items():
        check_source(raw / name, entry)

    def pdf_text(name, page):
        doc = PdfReader(raw / name)
        return " ".join(doc.pages[page - 1].extract_text().split())

    dallas = pdf_text("dallas-2012-holidays.pdf", 1)
    first = dallas.split("following holidays in 2012:", 1)[1].split("following holidays in 2013:", 1)[0]
    second = dallas.split("following holidays in 2013:", 1)[1]
    assert "Monday October 8 Columbus Day" in first
    assert "Monday November 12 Veterans Day" in first
    assert "Monday October 14 Columbus Day" in second
    opm = html_text(raw / "opm-holidays.html").split("2014 Holiday Schedule", 1)[1]
    assert "Tuesday, November 11 Veterans Day" in opm.split("2013 Holiday Schedule", 1)[0]

    settlement_agent = pdf_text("treasury-2009-ssr.pdf", 146)
    final_cash = pdf_text("treasury-2009-ssr.pdf", 174)
    assert 'National Securities Clearing Corporation (“NSCC”)' in settlement_agent
    assert "over the National Settlement Service" in settlement_agent
    assert "To complete end-of-day cash settlement" in final_cash
    assert "to Settling Banks over NSS" in final_cash
    sec = html_text(raw / "sec-model-2-2012.html")
    assert "DTC operates a Model 2 DVP system" in sec and "end of day net funds settlement" in sec
    fallback = pdf_text("dtc-approved-2016.pdf", 2)
    assert "Guide currently provides that if NSS is unavailable" in fallback
    assert "must remit payments to DTC via Fedwire" in fallback

    fedwire = html_text(raw / "fedwire-2014.html")
    assert "Monday through Friday, excluding designated holidays" in fedwire
    nss = html_text(raw / "fed-nss-2019.html").split("Current operating hours for NSS", 1)[1]
    assert "Monday through Friday, excluding designated holidays" in nss[:110]
    holidays = html_text(raw / "fed-book-holidays.html")
    assert "Columbus Day–Second Monday in October" in holidays
    assert "Veterans' Day–November 11" in holidays
    assert "not be processed on the above holidays" in holidays


def holiday_date(year, holiday):
    if holiday == "columbus_day":
        october = date(year, 10, 1)
        return october + timedelta(days=(7 - october.weekday()) % 7 + 7)
    assert holiday == "veterans_day"
    veterans = date(year, 11, 11)
    return veterans + timedelta(days=veterans.weekday() == 6)


def check_observations(plan):
    path = ROOT / plan["archive"]["path"]
    check_source(path, plan["archive"])
    with path.open(encoding="utf-8", newline="") as stream:
        sessions = [row for row in csv.DictReader(stream) if row["xnys_trading_session"] == "1"]
    calendar = [row["date"] for row in sessions]
    assert calendar == sorted(set(calendar))
    for case in plan["calendar_cases"]:
        day = date.fromisoformat(case["date"])
        assert day == holiday_date(day.year, case["holiday"])
        i = calendar.index(case["date"])
        before, current, after = sessions[i - 1:i + 2]
        assert current["candidate_standard_equity_settlement_day"] == "0"
        assert int(current["observed_cns_rows"]) == plan["cns_holiday_rows"] == 0
        assert (before["date"], after["date"]) == (case["preceding"], case["following"])
        for control in (before, after):
            assert control["candidate_standard_equity_settlement_day"] == "1"
            assert int(control["observed_cns_rows"]) > 0
    assert plan["dated_nscc_or_dtc_notices_obtained"] == 0
    assert plan["strict_admission_changes"] == 0


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path)
    args = parser.parse_args()
    plan = json.loads((HERE / "receipt.json").read_bytes())
    check_observations(plan)
    if args.raw:
        check_documents(args.raw, plan["sources"])
    print("Четыре праздничные даты, ноль строк CNS, восемь соседних сессий с записями")
