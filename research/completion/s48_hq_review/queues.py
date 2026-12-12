"""S48. Три адресных списка из опубликованных производных, без исходов стратегий."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
import io
from itertools import groupby
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = HERE.parent
RESULT = BASE / "s48_admission/result"
CTA = BASE / "s01_48_source_admission"
OCT = BASE / "s01_oct23_integration/result/issues.csv"
SIGNAL = "2023-09-29"
PRICES = {"cta_primary_raw", "cta_primary_path_receipt", "cta_primary_cell_receipt", "nocp_primary_dated"}
FOCUS = {"E04160": "BLK", "E04161": "LRCX", "E04109": "BLK", "E04110": "LRCX",
         "E04134": "LEN-MRP", "E04128": "CMCSA-VSNT", "E00004": "ABMD-CVR", "E00005": "WBA-DAP"}


def check(condition, label):
    if not condition:
        raise ValueError(label)


def verify(path, digest):
    check(sha256(path.read_bytes()).hexdigest() == digest, path)


def rows(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def render(records):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(records[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return buf.getvalue().encode()


def make():
    verify(RESULT / "receipt.json", "c732ea6f97bec0bb6063a1f4462f172e1ff130f2fcc3d5538f49f98e36eeff2d")
    verify(CTA / "price_calendar.json", "4e123d9c0b2a3d47db26f231098b9ed49429c559f7c55a5aed3aec852fed82f7")
    verify(CTA / "evidence.json", "7d52aa9db0216bba20350dc51b03afd017c4197bc99e79c0cc5ff2680cfa9874")
    verify(OCT, "5a2c0e5566c221bb3fc24b5d750c88cdfdaf00bb34e0042e59a576177425ffc7")
    receipt = json.loads((RESULT / "receipt.json").read_bytes())
    for name, digest in receipt["output_sha256"].items():
        verify(RESULT / name, digest)
    windows = {r["signal"]: r for r in rows(RESULT / "by_window.csv")}
    calendar = json.loads((CTA / "price_calendar.json").read_bytes())["sessions_by_signal"]
    files = json.loads((CTA / "evidence.json").read_bytes())["receipts"]
    direct = set(receipt["market_inputs"]["cta_direct_by_date"])
    check(len(windows) == 48 and calendar.keys() == windows.keys(), "calendar")
    check(set(files) == {day for days in calendar.values() for day in days}, "CTA dates")
    marks, phys, edge = Counter(), Counter(), Counter()
    seen, october = set(), {}
    cells = 0

    def observed(r):
        return r["market_print"] == "observed" and r["trade_status"] == "not_halted"

    for key, group in groupby(rows(RESULT / "sessions.csv.gz"), lambda r: (r["signal"], r["issue"])):
        signal, issue = key
        day = list(group)
        check(key not in seen and [r["session"] for r in day] == calendar[signal], key)
        seen.add(key)
        cells += len(day)
        marks[signal] += all(r["daily_price"] in PRICES for r in day)
        for r in (day[0], day[-1]):
            if observed(r):
                phys[r["session"], issue] += 1
                edge[signal, r["phase"]] += 1
        if signal == SIGNAL:
            october[issue] = (sum(r["daily_price"] == "cta_primary_raw" for r in day),
                              observed(day[0]), observed(day[-1]))
    check((len(seen), cells, len(phys), sum(phys.values())) == (14609, 319880, 375, 750), "market")
    check(set(phys.values()) == {2}, "boundary deduplication")
    check(all(marks[s] == int(w["keyed_primary_price_paths"]) and
              edge[s, "entry"] == int(w["entry_print_status"]) and
              edge[s, "exit"] == int(w["exit_print_status"]) and w["interval_admitted"] == "False"
              for s, w in windows.items()), "window reconciliation")
    regular = {w["entry"] for w in windows.values()}
    observed_dates = {session for session, _ in phys}
    check(len(regular) == 48 and len(regular - observed_dates) == 41, "regular boundaries")
    check(Counter(bool(edge[s, "entry"]) + bool(edge[s, "exit"]) for s in windows) == {0: 34, 1: 14},
          "observed boundaries per window")

    # Два кода получены упорядочиванием одного исходного ключа в разных составах.
    old = {r["issue"]: r for r in rows(OCT)}
    check(len(old) == len(october) == 313, "October roster")
    targets = []
    for idx, code in enumerate(sorted(october), 1):
        oid = f"I{idx:03d}"
        r = old[oid]
        check(october[code] == (int(r["primary_sessions"]), r["entry_print_and_status"] == "True",
                                r["exit_print_and_status"] == "True"), oid)
        if october[code] == (23, True, False):
            targets.append(dict(signal=SIGNAL, entry="2023-10-02", missing_exit="2023-11-01",
                                s48_issue=code, oct_issue=oid))
    check(len(targets) == 222, "October targets")

    delta = {s: int(w["historical_primary_cta_paths"]) - marks[s] for s, w in windows.items()}
    partial = {s for s, n in delta.items() if n > 0}
    check((len(partial), sum(delta.values()), sum(marks.values())) == (23, 4847, 5480), "CTA paths")
    need = {d for s in partial for d in calendar[s]}
    cta = []
    for day in sorted(set(files) - direct):
        tier = (1 if day in need else 3) + int(day not in regular)
        cta.append(dict(batch=tier, session=day, **files[day]))
    cta.sort(key=lambda r: (r["batch"], r["session"]))
    check(Counter(r["batch"] for r in cta) == {1: 22, 2: 450, 3: 16, 4: 444}, "CTA batches")
    check(sum(r["bytes"] for r in cta if r["batch"] <= 2) == 16806474011, "CTA bytes")

    events = {r["event"]: r for r in rows(RESULT / "events.csv.gz")}
    incoming, after = defaultdict(list), defaultdict(list)
    focus = []
    for link in rows(RESULT / "event_links.csv.gz"):
        event, signal = link["event"], link["signal"]
        row = events[event]
        if row["kind"] == "dividend":
            if link["phase"] == "incoming":
                incoming[event].append(signal)
            if link["scheduled_after_exit"] == "True":
                after[event].append(signal)
        if event in FOCUS:
            end = windows[signal]["end"]
            focus.append(dict(event=event, control=FOCUS[event], signal=signal, end=end,
                              scope=link["issue"] or "account", kind=row["kind"], issue=row["issue"],
                              successor=row["successor_issue"], effective=row["effective"],
                              distribution=row["distribution_date"],
                              distribution_after_exit=row["distribution_date"] > end))
    check({r["event"] for r in focus} == set(FOCUS), "corporate targets")
    check([r["event"] for r in focus if r["distribution_after_exit"]] == ["E04134"], "LEN")
    check((sum(map(len, incoming.values())), sum(map(len, after.values())),
           len(incoming), len(after), len(incoming.keys() & after.keys())) ==
          (2669, 2464, 2554, 2403, 2139), "dividend links")
    div = [dict(event=e, issue=events[e]["issue"], effective=events[e]["effective"],
                scheduled_pay=events[e]["scheduled_pay"], incoming_for="|".join(sorted(incoming.get(e, []))),
                after_exit_for="|".join(sorted(after.get(e, []))))
           for e in sorted(incoming.keys() | after.keys())]
    check(len(div) == 2818, "dividend events")
    return {"october_exit.csv": targets, "cta_batches.csv": cta,
            "transitions.csv": focus, "dividend_links.csv": div}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Новый каталог. Без этого аргумента только проверка.")
    args = parser.parse_args()
    outputs = make()
    if args.out:
        args.out.mkdir(exist_ok=False)
    for name, records in outputs.items():
        data = render(records)
        if args.out:
            (args.out / name).write_bytes(data)
        else:
            check((HERE / name).read_bytes().replace(b"\r\n", b"\n") == data, name)
        print(name, len(records), sha256(data).hexdigest())


if __name__ == "__main__":
    main()
