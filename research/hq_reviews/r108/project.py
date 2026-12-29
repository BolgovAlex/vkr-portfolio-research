"""Закрытая подготовка. Только признаки наблюдаемости, без доходностей"""

import csv
import hashlib
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import exchange_calendars as xc
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as ac
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
DIGEST = "0aaf4f22aca6525ddf8500314b019dda65f4a21649a0b57b602dc244d2985ecc"
HEADER = b"PERMNO,date,SHRCD,EXCHCD,PRC,RET,SHROUT,vwretd"
FIELDS = "date PERMNO SHRCD EXCHCD PRC SHROUT".split()


def need(value, message):
    if not value:
        raise ValueError(message)


def calendar():
    from pandas.tseries.holiday import AbstractHolidayCalendar

    need(xc.__version__ == "4.13.3", "версия")
    with patch.object(
        AbstractHolidayCalendar, "start_date", pd.Timestamp("1959-01-01")
    ):
        x = xc.get_calendar("XNYS", start="1965-01-01", end="2021-12-31")
    days = x.sessions.strftime("%Y-%m-%d").tolist()
    days = [v for v in days if "1971-01-04" <= v <= "2021-11-30"]
    ends = [
        i
        for i, v in enumerate(days)
        if i >= 252 and (i + 1 == len(days) or days[i + 1][:7] != v[:7])
    ]
    with (HERE.parent / "r103/reference/calendar.csv").open() as f:
        control = [
            (r["signal"], r["first253"])
            for r in csv.DictReader(f)
            if "1971-12-31" <= r["signal"] <= "2021-11-30"
        ]
    need(
        days == sorted(set(days))
        and len(ends) == 600
        and ends[0] == 252
        and control == [(days[i], days[i - 252]) for i in ends],
        "календарь",
    )
    return days, ends


def isolate(batch, dates):
    # До фильтра все значения остаются текстом, два столбца доходности исключены
    raw = batch["date"]
    iso = pc.match_substring_regex(raw, r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    compact = pc.match_substring_regex(raw, r"^[0-9]{8}$")
    need(raw.null_count == 0 and pc.all(pc.or_(iso, compact)).as_py(), "формат даты")
    key = pc.replace_substring(raw, "-", "") if pc.any(iso).as_py() else raw
    when = pc.index_in(key, value_set=dates)
    within = pc.and_(pc.greater_equal(key, dates[0]), pc.less_equal(key, dates[-1]))
    need(not pc.any(pc.and_(within, pc.is_null(when))).as_py(), "неизвестная сессия")
    mask = pc.is_valid(when)
    return batch.filter(mask), pc.cast(pc.filter(when, mask), pa.int16())


def parts(z, dates, ends):
    member = "crsp_data_dump_daily.csv"
    need(z.namelist() == [member], "структура")
    with z.open(member) as f:
        need(f.readline(256).rstrip() == HEADER, "схема")
        reader = ac.open_csv(
            f,
            read_options=ac.ReadOptions(
                column_names=HEADER.decode().split(","), block_size=1 << 24
            ),
            convert_options=ac.ConvertOptions(
                include_columns=FIELDS,
                column_types={k: pa.string() for k in FIELDS},
                strings_can_be_null=True,
                null_values=["", "NA", "NaN", "."],
            ),
        )
        for raw in reader:
            b, t = isolate(raw, dates)
            if not len(t):
                continue
            key = pc.cast(b["PERMNO"], pa.int32())
            need(key.null_count == 0 and pc.min(key).as_py() > 0, "идентификатор")
            prc = pc.cast(b["PRC"], pa.decimal128(24, 10))
            status = pc.if_else(
                pc.is_null(prc),
                4,
                pc.if_else(pc.greater(prc, 0), 1, pc.if_else(pc.less(prc, 0), 2, 3)),
            )
            yield (
                pa.table(dict(day=t, key=key, price=pc.cast(status, pa.uint8()))),
                pa.table(
                    dict(
                        day=t,
                        key=key,
                        price=prc,
                        kind=b["SHRCD"],
                        exchange=b["EXCHCD"],
                        shares=b["SHROUT"],
                    )
                ).filter(pc.is_in(t, value_set=ends)),
            )


def project(source, folder):
    with source.open("rb") as f:
        need(hashlib.file_digest(f, "sha256").hexdigest() == DIGEST, "версия")
    days, ends = calendar()
    dates = pa.array([x.replace("-", "") for x in days])
    folder.mkdir(mode=0o700)
    writers = []
    try:
        with zipfile.ZipFile(source) as z:
            for pair in parts(z, dates, pa.array(ends, type=pa.int16())):
                if not writers:
                    for part, name in zip(pair, ["daily", "ends"]):
                        writers.append(
                            pq.ParquetWriter(folder / (name + ".parquet"), part.schema)
                        )
                for w, b in zip(writers, pair):
                    if len(b):
                        w.write_table(b)
        need(writers, "нет данных")
    finally:
        for w in writers:
            w.close()
    (folder / "complete").write_text(DIGEST + "\n")
    print("OK", len(days), len(ends))


if __name__ == "__main__":
    try:
        project(*map(Path, sys.argv[1:]))
    except Exception as exc:
        # Никаких значений полей или исходных строк в диагностике
        import traceback

        raise SystemExit(
            f"STOP {type(exc).__name__} "
            + ",".join(
                str(r.lineno)
                for r in traceback.extract_tb(exc.__traceback__)
                if r.filename == __file__
            )
        ) from None
