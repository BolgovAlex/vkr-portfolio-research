"""Два датированных среза S04, прогноза и рангов без заявок и исполнений"""
import argparse
import csv
from datetime import datetime
import hashlib
import io
import json
from math import isfinite
from pathlib import Path

import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SOURCES = json.loads((HERE / "market_inputs.json").read_bytes())["sha256"]
CUTS = ("2019-12-31", "2020-01-31", "2020-02-03")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def source(suffix):
    path, = [name for name in SOURCES if name.endswith(suffix)]
    file = ROOT/path
    require(digest(file.read_bytes()) == SOURCES[path], path)
    return file


def csv_file(fields, data):
    text = io.StringIO()
    w = csv.writer(text,lineterminator="\n")
    w.writerow(fields.split())
    w.writerows(data)
    return text.getvalue().encode()


def signal_input(signal, f, r):
    names = f["ids"]
    require(names == r["ids"] and len(set(names)) == len(names) == 16, signal)
    require(f["last_train_exit"] < signal and f["training_dates"][-1] < signal, "training")
    require(r["matched"] == len(r["ranks"]) == len(r["complete_intervals"]) == 60, "ranks")
    require(all(a < b < c < signal for a,b,c in r["complete_intervals"]), "rank dates")
    require(all(len(row)==16 and all(0 < x < 1 for x in row) for row in r["ranks"]), "rank values")
    for policy in ("history", "boosted_market"):
        q = f["forecasts"][policy]
        require(len(q)==16 and all(len(row)==3 and row==sorted(row)
                and all(isfinite(x) for x in row) for row in q),policy)
    return dict(signal=signal,ids=names,forecasts=f["forecasts"],training_dates=f["training_dates"],
                last_train_exit=f["last_train_exit"],ranks=r["ranks"],
                intervals=r["complete_intervals"],weight="1/60")


def materialize():
    signal_marks = source("nominal_signal_marks.parquet")
    daily = source("development_daily_paths.parquet")
    events = source("development_path_events.parquet")
    forecasts = json.loads(source("nominal_forecast_tape/result.json").read_bytes())["signals"]
    ranks = json.loads(source("monthly_rank_tape/result.json").read_bytes())["signals"]
    known, output = set(), {}
    for signal, end in zip(CUTS, CUTS[1:]):
        matrix = signal_input(signal,forecasts[signal],ranks[signal])
        active = matrix["ids"]
        known.update(active)
        when = datetime.fromisoformat(signal)
        selection = [("signal_date","=",when),("security_id","in",sorted(known))]
        frame = pq.read_table(signal_marks,filters=selection).to_pylist()
        marks = {r["security_id"]:r for r in frame}
        require(len(frame)==len(known) and set(marks)==known,signal)
        mark_rows = []
        for sid in sorted(known):
            row = marks[sid]
            price = row["close_nominal_candidate_usd"]
            require(row["nominal_mark_admitted"] and row["mark_status"]=="conditional_nominal_close"
                    and isfinite(price) and price>0, sid)
            mark_rows.append((signal,sid,int(sid in active),row["signal_at_utc"].isoformat(),
                              row["next_scheduled_session"].date().isoformat(),str(price)))
        selection += [("date",">",when),("date","<=",datetime.fromisoformat(end))]
        days, seen, prices = set(), set(), []
        for row in pq.read_table(daily,filters=selection).to_pylist():
            sid, day = row["security_id"], row["date"].date().isoformat()
            price = row["nominal_close_candidate_usd"]
            require(row["quote_status"]=="conditional_nominal_vendor_close" and
                    isfinite(price) and price>0 and row["share_factor_from_anchor"]==1 and
                    row["cash_failure"] is False and row["basis_failure"] is False, (sid,day))
            require((day,sid) not in seen,(day,sid))
            days.add(day)
            seen.add((day,sid))
            prices.append((day,sid,str(price),row["quote_status"]))
        require(len(seen)==len(known)*len(days) and max(days)==end and
                all(x[4]==min(days) for x in mark_rows), "path support")
        actions = []
        for row in pq.read_table(events,filters=selection).to_pylist():
            sid, day = row["security_id"], row["date"].date().isoformat()
            amount = row["cash_usd"]
            require(row["event_type"]=="dividends" and row["event_status"]==
                    "cash_amount_and_payable_supported" and row["basis_failure"] is False and
                    row["cash_failure"] is False and day in days and isfinite(amount) and amount>=0
                    and row["payable_on"] is not None, (day,sid))
            pay = row["payable_on"].date().isoformat()
            require(pay >= day,(day,pay))
            actions.append((day,sid,str(amount),pay))
        require(len(actions)==len({r[:2] for r in actions}), "duplicate action")
        require((len(days),len(known),len(actions)) ==
                ((21,16,5) if signal==CUTS[0] else (1,22,0)),signal)
        output[signal+"/forecast.json"] = (json.dumps(matrix,indent=2,allow_nan=False)+"\n").encode()
        output[signal+"/marks.csv"] = csv_file(
            "signal security_id active signal_at_utc next_session mark_usd",mark_rows)
        output[signal+"/closes.csv"] = csv_file("date security_id close_usd status",sorted(prices))
        output[signal+"/events.csv"] = csv_file("date security_id per_share_usd scheduled_date",
                                                 sorted(actions))
    return output


if __name__=="__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write",action="store_true")
    write = cli.parse_args().write
    files = materialize()
    files["manifest.csv"] = csv_file("file sha256",[(k,digest(b)) for k,b in sorted(files.items())])
    for name,data in files.items():
        dest = HERE/"market"/name
        if write:
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(data)
        require(dest.read_bytes()==data,name)
    print("PASS 2 signals, 38 marks, 358 conditional prices, 5 events",digest(files["manifest.csv"]))
