"""Закрытая подготовка R114. Отбор сессий до преобразования полей"""

import csv
import hashlib
import os
from pathlib import Path
import sys
import zipfile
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
FIELDS = HEADER.decode().split(",")[:6]


def need(ok, what):
    if not ok:
        raise ValueError(what)


def sessions():
    from pandas.tseries.holiday import AbstractHolidayCalendar

    need(xc.__version__ == "4.13.3", "версия")
    with patch.object(
        AbstractHolidayCalendar, "start_date", pd.Timestamp("1959-01-01")
    ):
        x = xc.get_calendar("XNYS", start="1965-01-01", end="2021-12-31")
    days = x.sessions.strftime("%Y-%m-%d").tolist()
    days = [d for d in days if "1971-01-04" <= d <= "2021-12-31"]
    ends = [
        i
        for i in range(252, len(days))
        if i + 1 == len(days) or days[i][:7] != days[i + 1][:7]
    ]
    with (HERE.parent / "r103/reference/calendar.csv").open() as f:
        control = [
            (r["signal"], r["first253"])
            for r in csv.DictReader(f)
            if "1971-12-31" <= r["signal"] <= "2021-12-31"
        ]
    need(
        len(ends) == 601
        and ends[0] == 252
        and days == sorted(set(days))
        and [(days[d], days[d - 252]) for d in ends] == control,
        "календарь",
    )
    return days, ends


def project(batch, dates):
    raw = batch["date"]
    iso = pc.match_substring_regex(raw, r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    compact = pc.match_substring_regex(raw, r"^[0-9]{8}$")
    need(raw.null_count == 0 and pc.all(pc.or_(iso, compact)).as_py(), "дата")
    d = pc.replace_substring(raw, "-", "") if pc.any(iso).as_py() else raw
    when = pc.index_in(d, value_set=dates)
    within = pc.and_(pc.greater_equal(d, dates[0]), pc.less_equal(d, dates[-1]))
    need(not pc.any(pc.and_(within, pc.is_null(when))).as_py(), "неизвестная сессия")
    inside = pc.is_valid(when)
    b = batch.filter(inside)
    if not len(b):
        return None
    key = pc.cast(b["PERMNO"], pa.int32())
    need(key.null_count == 0 and pc.min(key).as_py() > 0, "ключ")
    return pa.table(
        dict(
            day=pc.cast(when.filter(inside), pa.int16()),
            key=key,
            kind=b["SHRCD"],
            venue=b["EXCHCD"],
            prc=b["PRC"],
            ret=b["RET"],
        )
    )


def prepare(archive, dest):
    need(
        dest.is_absolute() and not dest.is_relative_to(HERE.parents[2]),
        "закрытый каталог",
    )
    days, _ = sessions()
    dates = pa.array([d.replace("-", "") for d in days])
    with archive.open("rb") as f:
        need(hashlib.file_digest(f, "sha256").hexdigest() == DIGEST, "версия")
        f.seek(0)
        dest.mkdir(mode=0o700, parents=False, exist_ok=False)
        with zipfile.ZipFile(f) as z:
            name = "crsp_data_dump_daily.csv"
            need(z.namelist() == [name], "имя")
            with z.open(name) as stream:
                need(stream.readline().rstrip(b"\r\n") == HEADER, "схема")
                it = ac.open_csv(
                    stream,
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
                writer = None
                count = 0
                try:
                    for raw in it:
                        part = project(raw, dates)
                        if part is None:
                            continue
                        if writer is None:
                            writer = pq.ParquetWriter(
                                dest / "pending", part.schema, compression="zstd"
                            )
                        writer.write_table(part)
                        count += len(part)
                finally:
                    if writer is not None:
                        writer.close()
                need(count > 0, "пусто")
        (dest / "pending").rename(dest / "daily.parquet")
        print("Сессий в календаре", len(days), "строк в проекции", count)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        prepare(*(Path(v).resolve() for v in sys.argv[1:]))
    except Exception as exc:
        sys.exit(
            f"STOP {type(exc).__name__} строка {exc.__traceback__.tb_next.tb_lineno if exc.__traceback__.tb_next else 0}"
        )
