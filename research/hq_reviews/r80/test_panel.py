"""Только искусственные строки без загрузки исходных таблиц"""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

spec = importlib.util.spec_from_file_location("reader", Path(__file__).with_name("read_panel.py"))
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


def synthetic():
    s = datetime(2019, 3, 29)
    d = datetime(2019, 4, 1)
    ids = {"AAA": 1}
    base = dict(signal_date=s, security_id="AAA", date=d, quote_status="conditional_nominal_vendor_close",
                basis_failure=False, cash_failure=False, nominal_close_candidate_usd=1.02, share_factor_from_anchor=1)
    rows = [base, dict(base, signal_date=d), dict(base, date=s), dict(base, security_id="BBB")]
    out = pa.BufferOutputStream()
    pq.write_table(pa.Table.from_pylist(rows), out)
    found = p.select(out.getvalue(), "paths", "2019-03-29", ids, ["2019-04-01"])
    assert list(found.values()) == [[base]]
    assert p.price([base]) == ("CONDITIONAL", "OK", 102)
    assert p.price([])[0] == "UNKNOWN" and p.price([base, base])[0] == "STOP"
    for patch in ({"cash_failure": None}, {"basis_failure": True}, {"share_factor_from_anchor": 2},
                  {"nominal_close_candidate_usd": 1.001}, {"quote_status": ""}):
        assert p.price([dict(base, **patch)])[2] == ""
    anchor = dict(mark_status="conditional_nominal_close", nominal_mark_admitted=True,
                  signal_at_utc=s.replace(hour=23, tzinfo=timezone.utc), next_scheduled_session=d,
                  latest_anchor_session=s, latest_anchor_published_at_utc=s.replace(tzinfo=timezone.utc),
                  provider_to_nominal_scale=1, max_relative_anchor_error=0.0005, last_provider_basis_event=None,
                  anchor_count=2, anchor_accessions="a|b", close_nominal_candidate_usd="65.04")

    def mark(**patch):
        return p.price([dict(anchor, **patch)], "2019-03-29", "2019-04-01")
    assert mark()[2] == 6504
    for patch in ({"nominal_mark_admitted": False}, {"anchor_accessions": "a|a"}, {"last_provider_basis_event": d},
                  {"latest_anchor_published_at_utc": d.replace(tzinfo=timezone.utc)}, {"next_scheduled_session": s},
                  {"max_relative_anchor_error": 0.000501}):
        assert mark(**patch)[2] == ""
    cash = dict(base, event_type="dividends", cash_usd=0, payable_on=d, event_status="cash_amount_and_payable_supported")
    assert p.event([cash], "2019-04-01", "2019-04-01") == ("CONDITIONAL", "0", "", "2019-04-01")
    assert p.event([cash], "2019-03-30", "2019-03-31")[3] == "OUTSIDE"
    for group in ([cash, cash], [dict(cash, cash_usd=-1)], [dict(cash, payable_on=s)], [dict(cash, payable_on=None)]):
        assert p.event(group, "2019-04-01", "2019-04-02") == ("STOP", "", "", "")
    split = dict(base, event_type="splits", split_ratio=2, event_status="quantity_split_with_document")
    assert p.event([split], "2019-04-01", "2019-04-02") == ("CONDITIONAL", "", "2", "")
    print("PASS synthetic select, daily cents, marks, events")


if __name__ == "__main__":
    synthetic()
