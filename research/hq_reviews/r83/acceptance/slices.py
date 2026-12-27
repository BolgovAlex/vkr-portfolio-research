"""Сверка датированной выдачи. Нет операций с портфелем"""
from collections import defaultdict
import csv
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROUND = HERE.parent
HQ = ROUND.parent
SHARED = HQ / "r82/shared"
ROLES = dict(H="astra", B="astra", M="sol_1", keys="sol_2", events="sol_3",
             mark="sol_4", close="sol_4")


def need(ok, *info):
    if not ok:
        raise ValueError(info)


def read(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def groups(rows, key):
    result = defaultdict(list)
    for row in rows:
        result[row[key]].append(row)
    return result


def digest(value):
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":"))
    return sha256(text.encode("utf-8")).hexdigest()


def child(role):
    path = ROUND / "results" / role / "feed.py"
    sys.path.insert(0, str(path.parent))

    def guard(event, args):
        if event in {"subprocess.Popen", "socket.connect", "os.system", "os.exec", "os.posix_spawn"}:
            raise RuntimeError(event)
        if event == "import" and args[0].split(".")[-1] in {"adapter", "solve", "search"}:
            raise RuntimeError(args[0])
        if event == "open" and isinstance(args[0], (str, bytes)):
            if str(args[0]).endswith((".json", ".csv", ".parquet")):
                raise RuntimeError("date slice only")

    sys.addaudithook(guard)
    spec = importlib.util.spec_from_file_location("feed", path)
    feed = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = feed
    spec.loader.exec_module(feed)
    for raw in sys.stdin:
        reply = feed.select(json.loads(raw))
        print(json.dumps(reply, allow_nan=False), flush=True)


def check(stream, query, payload):
    handle = processes[ROLES[stream]]
    handle.stdin.write(json.dumps(query, allow_nan=False) + "\n")
    handle.stdin.flush()
    reply = json.loads(handle.stdout.readline())
    key = (query["year"], query["signal"], query["date"], stream)
    expected = {k: query[k] for k in ("year", "signal", "date", "active")}
    expected.update(status="OK", payload=payload)
    need(digest(expected) == digest(reply), key, "content", reply.get("issues"))
    a, p = digest(reply["active"]), digest(reply["payload"])
    need((a, p) == published.pop(key), key, "published")
    passed.append((*key, a, p))


def quotations(kind, base, rows):
    ids = sorted(r["security_id"] for r in rows)
    need(len(ids) == len(set(ids)) and set(base["active"]) <= set(ids), "prices", base["date"])
    cents = {r["security_id"]: int(r["cents"]) for r in rows if r["status"] == "CONDITIONAL"}
    missing = {r["security_id"]: r["reason"] for r in rows if r["status"] != "CONDITIONAL"}
    check(kind, dict(base, phase=kind, rows=rows), dict(ids=ids, cents=cents, missing=missing))
    return ids, missing


def active(rows):
    order = {int(r["ordinal"]): r["security_id"] for r in rows if r["ordinal"]}
    need(set(order) == set(range(1, 17)), "universe")
    return [order[i] for i in range(1, 17)]


def year_data(year):
    def yearly(name):
        return [r for r in read(SHARED / name) if r["year"] == year]

    schedule = yearly("schedule.csv")
    events = groups(yearly("events.csv"), "date")
    closes = groups(read(HQ / f"r80/panel/closes_{year}.csv"), "date")
    keys = groups(read(ROUND / f"shared/keys_{year}.csv"), "date")
    marks = groups(yearly("marks.csv"), "signal")
    forecasts = json.loads((HQ / f"r81/shared/signals_{year}.json").read_bytes())
    signals = [v["signal"] for v in schedule]
    calendar = [v["date"] for v in yearly("calendar.csv") if v["trading"] == "1"]
    need(len(schedule) == len(forecasts) == 12 and calendar[0] == min(signals), year)
    need(sorted(closes) == sorted(keys) == calendar[1:] and len(closes) == 252, year)
    universe = {s: active(marks[s]) for s in signals}
    dates = []
    for window in schedule:
        s = window["signal"]
        ids = universe[s]
        base = dict(year=year, signal=s, date=s, active=ids, schedule=window)
        for model in ("H", "B", "M"):
            name = "boosted_market" if model == "B" else "history"
            payload = forecasts[s][name]
            need(payload["forecast"]["ids"] == ids, year, s, "columns")
            check(model, dict(base, model=model, snapshot=payload), payload)
        mark_ids, gaps = quotations("mark", base, marks[s])
        need(not (set(ids) & set(gaps)), year, s, "active marks")
        for d in (t for t in calendar if s < t <= window["end"]):
            dates.append(d)
            need(active(closes[d]) == ids == active(keys[d]), year, s, d, "previous signal")
            day = dict(base, date=d)
            codes, missing = quotations("close", day, closes[d])
            coverage = {r["security_id"]: int(r["event_rows"]) for r in keys[d]}
            need(sorted(coverage) == codes == mark_ids and len(coverage) == len(keys[d]), d, "codes")
            need(coverage == {r["security_id"]: int(r["event_rows"]) for r in closes[d]}, d, "rows")
            common = dict(ids=codes, coverage=coverage)
            check("keys", dict(day, rows=keys[d]), common)
            ordered = sorted(events[d], key=lambda v: (v["security_id"], v["kind"]))
            check("events", dict(day, rows=keys[d], events=events[d]), dict(common, events=ordered))
            changed = len(set(universe[d]) - set(ids)) if d in universe else ""
            yield (year, s, d, len(codes), len(missing), len(set(ids) & set(missing)),
                   len(ordered), changed, int(window["replaced"]))
    need(dates == calendar[1:], year, "complete partition")


def save(path, names, data):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(names.split())
        writer.writerows(data)


processes, published, passed = {}, {}, []


def main(dest):
    try:
        for role in sorted(set(ROLES.values())):
            for row in read(ROUND / "results" / role / "output/slices.csv"):
                key = tuple(row[name] for name in ("year", "signal", "date", "stream"))
                need(key not in published and ROLES[key[-1]] == role, "slices", role, key)
                published[key] = (row["active_sha256"], row["payload_sha256"])
            cmd = [sys.executable, "-I", "-B", __file__, "--child", role]
            processes[role] = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                text=True)
        dates = [entry for year in ("2019", "2021") for entry in year_data(year)]
    finally:
        for handle in processes.values():
            handle.stdin.close()
            handle.wait(timeout=10)
    need(all(p.returncode == 0 for p in processes.values()), "processes")
    need(not published and len(passed) == 1608 and len(dates) == 504, "scope")
    save(dest / "slices.csv", "year signal date stream active_sha256 payload_sha256", passed)
    save(dest / "sessions.csv", "year signal date codes missing_all missing_active events "
         "entries_at_next_signal replaced_at_window_start", dates)
    print("MATCH 1608 slices, 24 signals, 504 closing dates")


if __name__ == "__main__":
    if sys.argv[1] == "--child":
        child(sys.argv[2])
    else:
        main(Path(sys.argv[1]))
