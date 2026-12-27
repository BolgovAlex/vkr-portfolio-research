"""Только искусственные строки без загрузки исходных таблиц"""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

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
    for invalid in (float("nan"), float("inf"), float("-inf")):
        assert mark(provider_to_nominal_scale=invalid) == ("STOP", "INVALID_FIELD", "")
        assert p.price([dict(base, nominal_close_candidate_usd=invalid)])[0] == "STOP"
        assert p.event([dict(cash, cash_usd=invalid)], "2019-04-01", "2019-04-02") == ("STOP", "", "", "")
        assert p.event([dict(split, split_ratio=invalid)], "2019-04-01", "2019-04-02")[0] == "STOP"
    print("PASS synthetic select, daily cents, marks, events")


def full_grid():
    first = "2018-12-31"
    fits = set()
    sessions = ["year,model,date,signal,omit"]
    active = ["year,signal,security_id,ordinal,omit"]
    for y, (a, b) in p.YEARS.items():
        days = list(p.days(a, b))
        checks = [days[j * (len(days) - 1) // 252] for j in range(253)]
        fits.update(checks)
        for j, d in enumerate(checks):
            flag = int(j < 252 and j % 21 == 0)
            for m in "HBM":
                sessions.append(f"{y},{m},{d},{flag},hidden")
            if flag:
                for n in range(1, 17):
                    code = n if n != 1 or j == 0 else 17
                    active.append(f"{y},{d},CUSIP.{code:09d},{n},hidden")
    sessions += [f"2020,{m},2020-12-31,0,hidden" for m in "HBM"]
    cal = ["date,xnys_trading_session,candidate_standard_equity_settlement_day,omit"]
    cal += [f"{d},{int(d in fits)},0,hidden" for d in p.days("2018-12-30", "2022-01-01")]
    files = {k: ("\n".join(rows) + "\n").encode() for k, rows in
             (("calendar", cal), ("active", active), ("sessions", sessions))}
    assert p.project(files["calendar"], "date", {first}) == [{"date": first}]
    days, windows = p.grid(files)
    assert len(windows) == 36 and windows[0][1] == first
    assert len(windows[0][3]) == len(windows[12][3]) == 16 and len(windows[1][3]) == 17
    assert windows[23][2][-1] == "2020-12-30" and windows[24][1] == "2020-12-31"
    try:
        p.grid(dict(files, active=files["active"] + (active[1] + "\n").encode()))
    except ValueError:
        pass
    else:
        raise AssertionError("repeated security")
    s = datetime.fromisoformat(first)
    stamp = datetime.fromisoformat(windows[0][2][0])
    for key, fields in p.FIELDS.items():
        row = dict.fromkeys(fields.split())
        row.update(signal_date=s, security_id="CUSIP.000000001")
        if key != "marks":
            row.update(date=stamp, basis_failure=False, cash_failure=False)
        if key == "events":
            row.update(event_type="dividends", cash_usd=float("nan"), payable_on=stamp,
                       event_status="cash_amount_and_payable_supported")
        if key == "paths":
            row.update(share_factor_from_anchor=1, nominal_close_candidate_usd=2,
                       quote_status="conditional_nominal_vendor_close")
        out = pa.BufferOutputStream()
        pq.write_table(pa.Table.from_pylist([row]), out)
        files[key] = out.getvalue()
    tables = p.panel(files)
    assert tables["events"][0][7] == "STOP"
    assert tables["closes_2019"][0][-2:] == (200, 1)
    assert len(tables["marks"]) == 3 * (16 + 17 * 11)
    assert len(tables["closes_2020"]) == 21 * (16 + 17 * 11)
    with TemporaryDirectory() as work:
        root = Path(work)
        p.publish(root, root, tables)
        assert len((root / "files.sha256").read_text().splitlines()) == 6
        assert all("hidden" not in file.read_text() for file in root.glob("*.csv"))
    print("PASS synthetic grid, resets, duplicated key, projection, isolated STOP, six files")


if __name__ == "__main__":
    synthetic()
    full_grid()
