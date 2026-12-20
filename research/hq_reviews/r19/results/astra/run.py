"""Construct R19 tables from the five pinned sources. Read-only unless --write."""
import argparse
import csv
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate as g
import risk

HERE = g.HERE
I, R, A = g.M2+"inputs.json", g.M2+"result.json", g.M04+"result.json"


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2)+"\n").encode()


def table(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


def controls(ev, i, m):
    rows = []
    for c in ev["controls"]:
        p, kind = c["policy"], c["kind"]
        ref = i["controls"][g.NAMES[p]]
        source = R+"#identity" if p == "M" else A+"#"+kind+"/"+g.NAMES[p]
        for field in g.FIELDS:
            seen = c["ledger_sha256"][field]
            ok = ref[field] == seen
            detail = m["identity"]["first_differences"][field] if not ok else {}
            rows.append(dict(policy=p, kind=kind, weight=c["weight"], field=field,
                             expected=ref[field], observed=seen, status="PASS" if ok else "STOP",
                             numerator=int(ok), denominator=1, sessions=c["sessions"],
                             decisions=c["decisions"], nav_usd=c["nav_usd"],
                             reason="saved_digest_equal" if ok else "identity_digest_mismatch",
                             first_difference=json.dumps(detail, sort_keys=True) if detail else "",
                             source=source+"/ledger_sha256/"+field,
                             reference=I+"#controls/"+g.NAMES[p]+"/"+field))
    return rows


def path_rows(ev, i, used):
    paths = []
    for r in ev["paths"]:
        p, s = r["policy"], r["scenario"]
        ok = r["status"] == "PASS"
        src = A+"#books/"+s+"/"+g.NAMES[p] if ok else R+"#status"
        paths.append(dict(policy=p, scenario=s, weight=r["weight"], status=r["status"],
                          numerator=int(ok), denominator=1,
                          reason="M04_M2_summary_match" if ok else "M_identity_STOP_no_weighted_M",
                          source=src, cross_reference=R+"#books/"+p+("/"+s if ok else ""),
                          input_sha256=i["cases"]["full"+s]["sha256"], expected_origin=g.START,
                          expected_terminal=g.END, last_reconciled=r["terminal"],
                          marks=r["sessions"], expected_marks=253,
                          transitions=r["sessions"]-1 if ok else None, expected_transitions=252,
                          decisions=r["decisions"], expected_decisions=12,
                          nav_usd=r["nav_usd"],
                          loss_usd=risk.money(risk.CAPITAL-g.F(r["nav_usd"])) if ok else "",
                          tail_mass=risk.text(used[p][int(s)]),
                          prefix_through=g.SHORT if ok else None, digest_checks=4 if ok else 0,
                          digest_expected=4, daily_rows_observed=0, daily_rows_required=253,
                          daily_status="UNKNOWN", daily_reason="no_primary_rows" if ok else "no_M_path"))
    return paths


def date_rows(ev):
    # Expected key grid only. No e.g. close, decision, position or NAV is imputed.
    rows = []
    for row in ev["paths"]:
        p, s = row["policy"], row["scenario"]
        for n, day in enumerate(ev["calendar"]):
            rows.append(dict(policy=p, scenario=s, date=day, index=n, expected_signal=int(day in g.SIGNALS),
                             numerator=0, denominator=1, status="UNKNOWN",
                             reason="no_primary_daily_rows" if p != "M" else "M_path_absent",
                             source=I+"#calendar/"+str(n)))
    return rows


def signal_rows(ev):
    result = []
    for n, day in enumerate(g.SIGNALS):
        for p in g.NAMES:
            count = sum(x["policy"] == p and x["status"] == "PASS" for x in ev["paths"])
            result.append(dict(policy=p, signal=day, ordinal=n+1, scenario_count=count,
                               expected_scenarios=3, decision_rows=0, numerator=0, denominator=3,
                               status="UNKNOWN", reason="aggregate_count_only" if count else "M_path_absent",
                               source=I+"#calendar/"+str(ev["calendar"].index(day)),
                               scenario_reference="paths.csv/"+p))
    return result


def prefix_rows(ev, i):
    result = []
    for row in ev["paths"]:
        p, s = row["policy"], row["scenario"]
        d = row["prefix_sha256"]
        result.append(dict(policy=p, scenario=s, through=g.SHORT, expected_days=i["cases"]["prefix"+s]["days"],
                           expected_signals=2, input_sha256=i["cases"]["prefix"+s]["sha256"],
                           numerator=4 if d else 0, denominator=4, status="PASS" if d else "UNKNOWN",
                           reason="reported_hashes_only" if d else "M_stopped_before_prefix",
                           source=A+"#books/"+s+"/"+g.NAMES[p]+"/causal_prefix" if d else R+"#prefixes",
                           raw_prefix_check="UNKNOWN", **{k: d[k] if d else "" for k in g.FIELDS}))
    return result


def calculate():
    a, i, m = g.read_inputs()
    ev = g.extract(a, i, m)
    metrics, pairs, use = risk.evaluate(ev, a, m)
    data = {"controls": controls(ev, i, m), "paths": path_rows(ev, i, use),
            "metrics": metrics, "pair_paths": pairs, "prefixes": prefix_rows(ev, i),
            "signals": signal_rows(ev), "calendar": date_rows(ev)}
    for k, count in dict(controls=20, paths=9, metrics=6, pair_paths=9, prefixes=9, signals=36, calendar=2277).items():
        g.equal(k+".rows", count, len(data[k]))
    output = {k+".csv": table(rows) for k, rows in data.items()}
    output["evidence.json"] = encoded(ev)
    log = [dict(check="input_pins", status="PASS", numerator=5, denominator=5,
                source="inputs.json", reason="SHA256_and_Git_blob")]
    for k, rows in data.items():
        for status, reason in sorted({(r["status"], r["reason"]) for r in rows}):
            ids = [idx for idx, row in enumerate(rows, 1)
                   if (row["status"], row["reason"]) == (status, reason)]
            log.append(dict(check=k, status=status, numerator=len(ids), denominator=len(rows),
                            source=k+".csv", first_record=ids[0], reason=reason))
    stop = dict(check="M2.identity", status="STOP", numerator=0, denominator=4, source=R+"#identity",
                reason=m["status"]["reason"], first_difference=m["identity"]["first_differences"]["signals"],
                attempts=m["status"]["attempts"], solves_in_M2=m["status"]["solves"],
                accepted=m["status"]["accepted"], unknown_mass=m["status"]["unknown_mass"])
    log.append(stop)
    log.append(dict(check="R19", status="PASS", scope="summary audit completed",
                    optimizer=0, engine=0, trained=0, source="PROTOCOL.md",
                    reason="fixed_queue_complete", annual_M="UNKNOWN", daily_replay="UNKNOWN"))
    output["journal.jsonl"] = "".join(json.dumps(x)+"\n" for x in log).encode()
    output["outputs.json"] = encoded({k: g.digest(v) for k, v in sorted(output.items())})
    return output


def verify(files, write=False):
    for name, value in files.items():
        p = HERE/name
        if write:
            p.write_bytes(value)
        g.equal(name, g.digest(value), g.digest(p.read_bytes()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="materialize the fixed tables")
    args = parser.parse_args()
    try:
        files = calculate()
        verify(files, args.write)
        print("PASS R19 summaries", g.digest(files["outputs.json"]), "M2 zero STOP. M risk UNKNOWN.")
    except (ValueError, KeyError, TypeError, OSError, IndexError) as e:
        print(json.dumps(dict(status="STOP", first_difference=getattr(e, "data", str(e)))))
        sys.exit(2)
