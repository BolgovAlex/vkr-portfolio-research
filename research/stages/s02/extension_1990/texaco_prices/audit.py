"""Сверь цены старого выпуска Texaco по дневному архиву Chevron."""

from argparse import ArgumentParser
import json
from pathlib import Path

import pandas as pd
import xlrd

from tools.repro import s02_kibot_daily_expansion as early


HERE = Path(__file__).resolve().parent
PERMNO = 14736
DATES = pd.DatetimeIndex(["1992-06-30", "1992-09-30"])
HEADER = ["DATE", "HIGH", "LOW", "CLOSE", "CHANGE", "VOLUME", "", "Split Adjusted Close"]
SOURCE_SHA256 = "538b9383d3c2d507a6d0886dcad9ee1a62333789f9ae9cefd0acb45539163b33"
MERGER_NOTE = "Each Texaco share is converted to 0.77 ChevronTexaco shares"


def read_texaco(path):
    early.checked(path, SOURCE_SHA256)
    book = xlrd.open_workbook(path)
    sheet = book.sheet_by_name("TEXACO_COMMON")
    assert sheet.row_values(0) == HEADER
    merger = sheet.row_values(sheet.nrows - 1)
    assert merger[1] == MERGER_NOTE and merger[2:] == [""] * 6
    merger_day = xlrd.xldate_as_datetime(merger[0], book.datemode).date().isoformat()
    records = []
    for i in range(1, sheet.nrows - 1):
        fields = sheet.row_values(i)
        assert sheet.cell_type(i, 0) in (xlrd.XL_CELL_DATE, xlrd.XL_CELL_NUMBER)
        day = xlrd.xldate_as_datetime(fields[0], book.datemode)
        records.append([day, *fields[1:4], fields[5], fields[7]])
    columns = ["date", "high", "low", "close", "volume", "split_adjusted_close"]
    bars = pd.DataFrame(records, columns=columns).set_index("date", verify_integrity=True).sort_index()
    return bars, merger_day


def audit(inputs, replay, source):
    bars, merger_day = read_texaco(source)
    _, days, candidates = early.source_plan(inputs, replay)
    dated = candidates.loc[candidates.permno.eq(PERMNO) & candidates.date.isin(DATES)]
    assert dated["date"].tolist() == list(DATES)
    assert dated["ticker"].unique().tolist() == ["TX-200110"]
    nominal_anchor = early.independent_closes(inputs, dated, days)
    windows = {}
    for signal in DATES:
        end = days.get_loc(signal)
        sessions = days[end - early.WINDOW + 1:end + 1]
        rows = bars.reindex(sessions)
        anchor = nominal_anchor.loc[sessions, PERMNO]
        valid = rows.low.gt(0) & rows.close.ge(rows.low) & rows.high.ge(rows.close) & rows.volume.gt(0)
        error = (rows.close - anchor).abs().div(anchor.where(anchor.gt(0)))
        windows[signal.date().isoformat()] = {
            "sessions": len(sessions), "hlcv_rows": int(valid.sum()),
            "positive_crsp_closes": int(anchor.gt(0).sum()),
            "close_matches": int(error.le(early.CLOSE_REL_TOL).sum()),
            "maximum_relative_close_error": round(float(error.max()), 12),
            "has_open": False, "new_strict_admissions": 0,
        }
    return {
        "source_url": "https://chevroncorp.gcs-web.com/static-files/25f8e451-06fb-43ad-b431-3277ffa584ad",
        "source_sha256": SOURCE_SHA256,
        "source_rows": len(bars),
        "first_date": bars.index[0].date().isoformat(),
        "last_date": bars.index[-1].date().isoformat(),
        "merger_note_date": merger_day,
        "chevron_texaco_shares_per_texaco": "0.77",
        "permno": PERMNO,
        "windows": windows,
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--replay", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = audit(args.inputs, args.replay, args.source)
    target = HERE / "result.json"
    if args.check:
        assert json.loads(target.read_bytes()) == result
    else:
        target.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print({day: row["close_matches"] for day, row in result["windows"].items()})
