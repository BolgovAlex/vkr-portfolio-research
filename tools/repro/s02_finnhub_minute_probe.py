"""Check two early daily OHLCV candidates using the frozen local input files."""

import argparse
import hashlib
import json
from pathlib import Path
import tarfile
from zipfile import ZipFile

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq


DAY = "1993-06-30"
KEYS = {"AMR": ("AAMRQ-201312", 21020), "DEC": ("DEC-199806", 43916)}
MINUTE_SHA = "b325b95cf712071908668151292114c6e636873c4943d741a748446fd95ffdfe"
CONTROL_SHA = {
    "community-pre1996-pit.csv": "5824e89f86d36f89d0b84a7ead19ba06f2c3f249233a11855d6e27614ac9eed6",
    "crsp-kaggle-meliodaz.zip": "0aaf4f22aca6525ddf8500314b019dda65f4a21649a0b57b602dc244d2985ecc",
    "cmu_history.tar.gz": "0c57ced65ffc0b2f79e2d0962f09581377d3e442bbafd9fca60b6cd06cf01813",
}


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for data in iter(lambda: source.read(1 << 20), b""):
            digest.update(data)
    return digest.hexdigest()


def crsp_closes(path):
    by_permno = {}
    with ZipFile(path) as archive, archive.open(archive.namelist()[0]) as source:
        reader = pacsv.open_csv(
            source, read_options=pacsv.ReadOptions(block_size=24 << 20),
            convert_options=pacsv.ConvertOptions(include_columns=["date", "PERMNO", "PRC"]),
        )
        for batch in reader:
            dates, permnos = batch.column("date"), batch.column("PERMNO")
            ids = pa.array([permno for _, permno in KEYS.values()], type=permnos.type)
            mask = pc.and_(pc.equal(dates, pa.scalar(DAY).cast(dates.type)), pc.is_in(permnos, ids))
            for row in batch.filter(mask).to_pylist():
                assert row["PERMNO"] not in by_permno
                by_permno[row["PERMNO"]] = row["PRC"]
    assert set(by_permno) == {permno for _, permno in KEYS.values()}
    return by_permno


def cmu_rows(path):
    selected = {}
    members = {f"history/{ticker}.csv" for ticker in KEYS}
    with tarfile.open(path, mode="r|gz") as archive:
        for item in archive:
            if item.name in members:
                ticker = Path(item.name).stem
                for line in archive.extractfile(item):
                    if line.startswith(DAY.encode()):
                        assert ticker not in selected
                        selected[ticker] = line.decode().strip()
    return selected


def run(prices, inputs):
    assert sha(prices) == MINUTE_SHA
    for name, expected in CONTROL_SHA.items():
        assert sha(inputs / name) == expected, name
    minutes = pq.read_table(prices, filters=[("ticker", "in", list(KEYS))]).to_pandas()
    assert str(minutes.timestamp.dt.tz) == "UTC"
    minutes = minutes.loc[minutes.timestamp.dt.strftime("%Y-%m-%d").eq(DAY)]
    links = pd.read_csv(inputs / "community-pre1996-pit.csv")
    crsp = crsp_closes(inputs / "crsp-kaggle-meliodaz.zip")
    cmu = cmu_rows(inputs / "cmu_history.tar.gz")
    results = {}
    for ticker, (label, permno) in KEYS.items():
        matching = links.label.eq(label) & links.permno.eq(permno) & links.start.le(DAY) & links.end.gt(DAY)
        assert matching.sum() == 1
        group = minutes.loc[minutes.ticker.eq(ticker)].sort_values("timestamp")
        assert group.timestamp.is_unique
        clock = group.timestamp.dt.strftime("%H:%M")
        regular = group.loc[clock.ge("13:30") & clock.lt("20:00")]
        after = group.loc[clock.ge("20:00"), ["timestamp", "close", "volume"]].copy()
        assert not regular.empty
        after["timestamp"] = after.timestamp.astype(str)
        results[ticker] = {
            "label": label, "permno": permno, "regular_minute_rows": len(regular),
            "first_minute": str(regular.timestamp.iloc[0]), "last_minute": str(regular.timestamp.iloc[-1]),
            "open": regular.open.iloc[0], "high": regular.high.max(), "low": regular.low.min(),
            "last_minute_close": regular.close.iloc[-1], "volume_sum": regular.volume.sum(),
            "crsp_prc": crsp[permno], "cmu_row": cmu.get(ticker), "after_20_utc": after.to_dict("records"),
        }
    return {
        "finnhub_sha256": MINUTE_SHA, "date": DAY, "regular_session_utc": "[13:30,20:00)",
        "cmu_columns": "date,close,volume,open,low,high", "results": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--finnhub", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.finnhub, args.inputs), ensure_ascii=False, indent=2, default=float))


if __name__ == "__main__":
    main()
