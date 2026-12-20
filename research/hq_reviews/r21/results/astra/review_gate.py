"""Independent R21 input, executable interface and time-boundary review."""
import csv
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from fractions import Fraction as Q
from pathlib import Path

ROOT = Path.cwd()
R21 = ROOT/"research/hq_reviews/r21"
R20 = R21.parent/"r20"
ASTRA = R21/"results/astra"
DAYS = ("2019-12-31", "2020-01-31")
BOOKS = {"H": "history", "B": "boosted_market"}
KEYS = [(m, d) for d in DAYS for m in BOOKS]
DATA = {"state.csv", "holdings.csv", "marks.csv", "forecast.json", "witness.json"}
FILES = ("targets.csv", "matrices.json", "proof.json")
STATE = "model signal nav_usd settled_usd unsettled_usd rights_usd".split()
HOLDINGS = "model signal security_id held_shares mark_usd".split()
TARGET = "model signal security_id rule_status target_shares".split()
MARKS = "signal security_id active signal_at_utc next_session mark_usd".split()
MODES = {(i, j) for i in ("once", "separate") for j in ("exact", "binary64")}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows(path, fields=None):
    with path.open(encoding="utf-8", newline="") as stream:
        r = csv.DictReader(stream, strict=True)
        require(not fields or r.fieldnames == fields, path.name+" header")
        return list(r)


def index(items, keys):
    result = {tuple(x[k] for k in keys): x for x in items}
    require(len(items) == len(result), "nonunique "+str(keys))
    return result


def decode(path):
    return json.loads(path.read_bytes())


def trusted(path, hashes):
    require(sha(path) == hashes[path.name], path.name)
    return path


def sources():
    for path, digest in (
        (R20/"prefix_files.csv", "12e4dfccaae109b7b3b3803fecb121ae685697aa3c6ba7a9d502898364e2cebd"),
        (R20/"prefix_inputs.json", "1da2132ec2bc08fc7a9fcfe83ecbbdde5bec20950e0e07c977347c658b3db412"),
        (R21/"market/manifest.csv", "d3a61118326d6349e5ca1240b390e12dab1953bc7e309613fe4b6cb4bc5cbcd3"),
    ):
        require(sha(path) == digest, "manifest "+path.name)
    summary = {r["path"]: r["sha256"] for r in rows(R20/"prefix_files.csv")}
    market = {r["file"]: r["sha256"] for r in rows(R21/"market/manifest.csv")}
    pins = decode(R20/"prefix_inputs.json")["sha256"]

    def subset(name, fields, accepted):
        src = trusted(R20/"prefix"/name, summary)
        return index([r for r in rows(src) if accepted(r)], fields)

    sessions = [r["date"] for r in rows(trusted(R20/"prefix/calendar.csv", summary))]
    require(len(sessions) == 23 and sessions == sorted(set(sessions)) and
            (sessions[0], sessions[-2], sessions[-1]) == (*DAYS, "2020-02-03"), "calendar")
    daily = subset("expected_daily.csv", ["book", "date"], lambda r: (r["book"], r["date"]) in KEYS)
    cash = subset("balances.csv", ["model", "signal"], lambda r: (r["model"], r["signal"]) in KEYS)
    instruments = subset("instruments.csv", HOLDINGS[:3], lambda r: (r["model"], r["signal"]) in KEYS)
    require(set(daily) == set(cash) == set(KEYS) and len(instruments) == 70, "R20 keys")
    return sessions, daily, cash, instruments, summary, market, pins


def review_input(folder, key, src):
    model, day = key
    sessions, daily, cash, instruments, _, market, pins = src
    assert_label = folder.name
    require({p.name for p in folder.iterdir()} == DATA, assert_label+" files")
    require(all(p.is_file() and not p.is_symlink() for p in folder.iterdir()), "foreign path")
    path = R21/"market"/day
    for name in ("marks.csv", "forecast.json"):
        require(sha(path/name) == market[day+"/"+name], "market hash "+day)
    fc = decode(path/"forecast.json")
    method = BOOKS[model]
    fc["forecasts"] = {method: fc["forecasts"][method]}
    require(decode(folder/"forecast.json") == fc, assert_label+" forecast")
    require(fc["signal"] == day and len(fc["ids"]) == len(set(fc["ids"])) == 16 and
            Q(fc["weight"]) == Q(1, 60), "forecast support")
    require(fc["training_dates"][0] <= fc["training_dates"][1] < fc["last_train_exit"] < day,
            "causal training")
    spans = fc["intervals"]
    require(len(spans) == len(fc["ranks"]) == 60 and
            all(date.fromisoformat(d) < date.fromisoformat(a) < date.fromisoformat(b) <
                date.fromisoformat(day) for d, a, b in spans) and
            [x[0] for x in spans] == sorted(set(x[0] for x in spans)), "causal intervals")
    marks = index(rows(folder/"marks.csv", MARKS), ["security_id"])
    require(marks == index(rows(path/"marks.csv", MARKS), ["security_id"]), "marks")
    active = {s for (s,), r in marks.items() if r["active"] == "1"}
    require(set(fc["ids"]) == active and all(r["signal"] == day and r["active"] in ("0", "1")
            and r["next_session"] == sessions[sessions.index(day)+1]
            and r["signal_at_utc"] == day+"T23:00:00+00:00" for r in marks.values()), "cutoff")
    (state,) = rows(folder/"state.csv", STATE)
    require((state["model"], state["signal"]) == key, "book")
    for f in STATE[2:]:
        require(Q(state[f]) == Q(daily[key]["archive_"+f]), assert_label+" daily "+f)
    for f in STATE[2:4]:
        require(Q(state[f]) == Q(cash[key][f]), assert_label+" cash "+f)
    held = index(rows(folder/"holdings.csv", HOLDINGS), HOLDINGS[:3])
    require(set(held) == {k for k in instruments if k[:2] == key}, "completeness")
    equity = Q(0)
    exits = set()
    for k, h in held.items():
        security = k[-1]
        n, p = Q(h["held_shares"]), Q(h["mark_usd"])
        require(n.denominator == 1 and n >= 0 and n == Q(instruments[k]["held_shares"]), "shares")
        require(p > 0 and p == Q(marks[security,]["mark_usd"]) == Q(instruments[k]["mark_usd"]), "price")
        if security not in active:
            require(n > 0, "spurious exit")
            exits.add(security)
        equity += n*p
    require(equity == Q(daily[key]["archive_equity_usd"]) and Q(state["nav_usd"]) ==
            equity+sum(Q(state[f]) for f in STATE[3:]), "NAV")
    require({k[-1] for k in held} == active | exits and
            (day != DAYS[0] or (equity, Q(state["settled_usd"])) == (0, 100000)), "universe")
    certificate = ROOT/"S09_M4/certificates"/(folder.name+".json")
    require(sha(certificate) == pins[certificate.relative_to(ROOT).as_posix()], "M4 pin")
    base, proof = decode(certificate), decode(folder/"witness.json")
    require(set(proof) == {"state", "cases", "forecast_sha256"} and
            proof["forecast_sha256"] == sha(folder/"forecast.json"), "witness schema")
    require(not any(f in json.dumps(proof) for f in
                    ('"matrices"', '"submitted"', '"raw_delta"', '"archived_weight"', '"target_shares"')),
            "archive field")
    source = base["state"]
    snapshot = proof["state"]
    require(set(snapshot) == set(("available_usd branch claims_usd day forecast ids last_rank_exit "
                                  "last_train_exit model nav_usd outside positions training_dates "
                                  "unsettled_usd").split()), "M4 state fields")
    for field in snapshot:
        if field != "positions":
            require(snapshot[field] == source[field], "M4 state "+field)
    require(snapshot["ids"] == fc["ids"] and set(snapshot["outside"]) == exits, "M4 support")
    require(set(snapshot["positions"]) == active | exits, "M4 positions")
    for sec, item in snapshot["positions"].items():
        require(set(item) == {"price", "held"} and
                all(value == source["positions"][sec][f] for f, value in item.items()), "M4 position")
        require((Q(item["held"]), Q(item["price"])) == tuple(Q(held[key+(sec,)][f])
                for f in HOLDINGS[-2:]), "M4 valuation")
    old = index(base["cases"], ["rounding", "current"])
    new = index(proof["cases"], ["rounding", "current"])
    require(set(new) == set(old) == MODES, "four representations")
    for mode, c in new.items():
        allowed = ("active_total beta_bounds current current_weights day dependent_total face "
                   "free_indices h_bounds ids inverse lambda_bounds margin model pivot_indices "
                   "rounding sha256 status x_bounds zero_slack").split()
        require(set(c) == set(allowed) and all(c[x] == old[mode][x] for x in c if x != "inverse")
                and c["inverse"] == old[mode]["inclusion"].get("approx_inverse", []), "M4 evidence")
    return held, dict(active=len(active), exits=len(exits), equity=str(equity),
                      nav=str(Q(state["nav_usd"])), ranks=len(fc["ranks"]), modes=len(new))


def check_target(folder, held):
    observed = index(rows(folder/"targets.csv", TARGET), TARGET[:3])
    require(set(held) == set(observed), "target keys")
    for k, v in observed.items():
        q = Q(v["target_shares"])
        require(v["rule_status"] in ("HOLD", "CELL") and q >= 0 and q.denominator == 1,
                "uncertified quantity")
        if v["rule_status"] == "HOLD":
            require(q == Q(held[k]["held_shares"]) > 0, "HOLD")
    return observed



# Only the audit wrapper imports the stdlib, the supplied Python program runs as __main__.
AUDIT = """
import os, runpy, sys
from pathlib import Path
src = Path(sys.argv[2]).resolve()
reads = set()
bad = []
def audit(event, args):
    if event != "open" or isinstance(args[0], int):
        return
    path = Path(os.fsdecode(args[0]))
    if path.suffix not in (".csv", ".json"):
        return
    mode = args[1] or "r"
    if "r" in mode or "+" in mode:
        if path.resolve().parent != src:
            bad.append(path.name)
            raise RuntimeError("foreign input "+path.name)
        reads.add(path.name)
sys.addaudithook(audit)
sys.argv = sys.argv[1:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    print("GATE_READS", *sorted(reads))
    if bad:
        raise RuntimeError("external read")
"""


def invoke(scratch, source, out, probe=False):
    command = [sys.executable, "-I", "-B"]
    if probe:
        command.extend(["-c", AUDIT])
    command += [str(scratch/"bin/run.py"), str(source), str(out)]
    return subprocess.run(command, cwd=scratch, capture_output=True)


def valid_runs(scratch, source, out, name):
    sample = scratch/"input"
    shutil.copytree(source, sample)
    saved = {k: sha(out/k) for k in FILES}
    direct = invoke(scratch, sample, scratch/"plain")
    require(direct.returncode == 0, name+" plain CLI "+direct.stderr[:600].decode(errors="replace"))
    require(saved == {k: sha(scratch/"plain"/k) for k in FILES}, name+" mismatch plain")
    # Only calendar labels and invented values, never real prices or later states.
    future = scratch/"future"
    future.mkdir()
    for path in (future/"closes.csv", scratch/"events.csv", scratch/"expected_targets.csv"):
        path.write_text("date,value\n2020-02-03,987654321\n", encoding="utf-8")
    rerun = invoke(scratch, sample, scratch/"guarded", True)
    require(rerun.returncode == 0, name+" guarded CLI "+rerun.stderr[:600].decode(errors="replace"))
    line, = [l for l in rerun.stdout.decode().splitlines() if l.startswith("GATE_READS ")]
    require(set(line.split()[1:]) == DATA, "incomplete read audit")
    require(saved == {k: sha(scratch/"guarded"/k) for k in FILES}, name+" changed after decoy")
    return dict(matches=saved, read=sorted(DATA), external_csv_json_reads=0,
                clean_cli="PASS", future_decoy="PASS")


def dump(d):
    return (json.dumps(d, ensure_ascii=False, sort_keys=True, indent=2)+"\n").encode()


def tab(rows_):
    result = io.StringIO()
    w = csv.DictWriter(result, list(rows_[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows_)
    return result.getvalue().encode()


def mutations(source):
    positions, state = rows(source/"holdings.csv"), rows(source/"state.csv")
    pep, = [p for p in positions if p["security_id"] == "CUSIP.713448108"]
    less = [dict(p, held_shares=str(int(p["held_shares"])-1)) if p is pep else p for p in positions]
    paid = dict(state[0], settled_usd=str(Q(state[0]["settled_usd"])+Q(pep["mark_usd"])))
    yield "compensated_position", {"holdings.csv": tab(less), "state.csv": tab([paid])}
    rights = dict(state[0], rights_usd=str(Q(state[0]["rights_usd"])-1),
                  settled_usd=str(Q(state[0]["settled_usd"])+1))
    yield "rights_as_cash", {"state.csv": tab([rights])}
    yield "bad_nav", {"state.csv": tab([dict(state[0], nav_usd="1")])}
    yield "foreign_model", {"state.csv": tab([dict(state[0], model="B")])}
    yield "duplicate_position", {"holdings.csv": tab(positions+[pep])}
    yield "fractional_holding", {"holdings.csv": tab([dict(p, held_shares="57/2")
                                                     if p is pep else p for p in positions])}
    yield "missing_explicit_zero", {"holdings.csv": tab([p for p in positions
                                                        if p["security_id"] != "CUSIP.018802108"])}
    yield "missing_exit", {"holdings.csv": tab([p for p in positions
                                              if p["security_id"] != "CUSIP.209115104"])}
    quotes = rows(source/"marks.csv")
    yield "wrong_active_set", {"marks.csv": tab([dict(p, active="1")
                                                if p["security_id"] == "CUSIP.209115104" else p
                                                for p in quotes])}
    witness, forecast = source/"witness.json", source/"forecast.json"
    fc = decode(forecast)
    fc["ranks"][0], fc["ranks"][1] = fc["ranks"][1], fc["ranks"][0]
    yield "rank_permutation", {"forecast.json": dump(fc)}
    # Deliberately refresh the outer pin. The recovered scenarios still have to match M4.
    for name in ("rank_permutation", "late_training", "late_exit", "wrong_scale",
                 "identifier_permutation", "wrong_mass"):
        d = decode(forecast)
        if name == "rank_permutation":
            d = fc
        elif name == "late_training":
            d["last_train_exit"] = DAYS[1]
        elif name == "late_exit":
            d["intervals"][0][2] = DAYS[1]
        elif name == "identifier_permutation":
            d["ids"][1], d["ids"][0] = d["ids"][0], d["ids"][1]
        elif name == "wrong_mass":
            d["weight"] = "1/59"
        else:
            d["forecasts"]["history"][0] = [100*t for t in d["forecasts"]["history"][0]]
        raw = dump(d)
        w = decode(witness)
        w["forecast_sha256"] = hashlib.sha256(raw).hexdigest()
        yield name+"_repinned", {"forecast.json": raw, "witness.json": dump(w)}
    for name in ("missing_mode", "duplicate_mode", "negative_total", "negative_cap",
                 "missing_margin", "zero_margin", "wrong_current", "wrong_face", "zero_inverse",
                 "bad_basis_index_type", "negative_fee_derivative"):
        d = decode(witness)
        case = d["cases"][0]
        if name == "missing_mode":
            d["cases"].pop()
        elif name == "duplicate_mode":
            d["cases"][1] = case
        elif name == "negative_total":
            case["lambda_bounds"] = ["-1", "-1"]
        elif name == "negative_cap":
            case["beta_bounds"][case["face"].index("upper_buy")] = ["-1", "-1"]
        elif name == "missing_margin":
            del case["margin"]["CUSIP.713448108"]
        elif name == "zero_margin":
            case["margin"]["CUSIP.713448108"] = "0"
        elif name == "wrong_current":
            case["current_weights"][9] = "0"
        elif name == "wrong_face":
            case["face"][case["face"].index("buy")] = "sell"
        elif name == "bad_basis_index_type":
            case["free_indices"][0] = float(case["free_indices"][0])
        elif name == "negative_fee_derivative":
            case["h_bounds"][0] = "-1"
        else:
            case["inverse"] = [["0"]*len(case["inverse"]) for _ in case["inverse"]]
        yield name, {"witness.json": dump(d)}


def dependent_mutations(source):
    for action in ("lost_dependency", "sale_as_purchase", "foreign_dual", "wrong_next_session"):
        if action == "wrong_next_session":
            entries = rows(source/"marks.csv")
            entries[0]["next_session"] = DAYS[1]
            yield action, {"marks.csv": tab(entries)}
            continue
        data = decode(source/"witness.json")
        proof = data["cases"][0]
        if action == "lost_dependency":
            proof["dependent_total"] = False
        elif action == "sale_as_purchase":
            proof["face"][proof["face"].index("upper_sell")] = "upper_buy"
        else:
            proof["lambda_bounds"] = ["1", "1"]
        yield action, {"witness.json": dump(data)}


def negative(scratch, cases):
    source = scratch/"input"
    rejected = {}
    no_evidence = {"missing_mode", "missing_margin", "zero_margin", "wrong_current",
                   "wrong_face", "zero_inverse", "compensated_position", "rights_as_cash",
                   "sale_as_purchase", "foreign_dual"}
    for name, changes in cases(source):
        saved = {k: (source/k).read_bytes() for k in changes}
        require(any(saved[k] != b for k, b in changes.items()), "ineffective mutation "+name)
        out = scratch/("bad_"+name)
        try:
            for k, b in changes.items():
                (source/k).write_bytes(b)
            proc = invoke(scratch, source, out)
        finally:
            for k, b in saved.items():
                (source/k).write_bytes(b)
        require(proc.returncode in (2, 3) and not (out/"targets.csv").exists(),
                name+" not rejected "+str(proc.returncode)+" "+proc.stderr[:500].decode(errors="replace"))
        msg = json.loads(proc.stderr)
        require(msg["status"] == ("STOP" if proc.returncode == 2 else "UNKNOWN")
                and msg["key"] and msg["reason"], "unkeyed failure "+name)
        require(msg["status"] == ("UNKNOWN" if name in no_evidence else "STOP"),
                "incorrect failure type "+name+" "+str(msg))
        if name == "wrong_face":
            require(msg["key"][-1] == "CUSIP.233331107", "face diagnostics omit the issue")
        rejected[name] = msg
    return rejected


def main(inp, out):
    src = sources()
    groups, results, denied = {}, {}, {}
    for key in KEYS:
        name = "_".join(key)
        held, groups[name] = review_input(inp/name, key, src)
        results.update(check_target(out/name, held))
        with tempfile.TemporaryDirectory() as work:
            temp = Path(work).resolve()
            (temp/"bin").mkdir()
            for script in ("run.py", "common.py", "proof.py", "scenarios.py"):
                shutil.copyfile(ASTRA/script, temp/"bin"/script)
            groups[name].update(valid_runs(temp, inp/name, out/name, name))
            if key[1] == DAYS[1]:
                denied.update(negative(temp, mutations if key[0] == "H" else dependent_mutations))
    # First reference read, after every book has emitted its own unassisted targets.
    ref = trusted(R20/"prefix/expected_targets.csv", src[4])
    archived = index([r for r in rows(ref, TARGET) if r["model"] in BOOKS], TARGET[:3])
    require(len(results) == 70 and results == archived, "complete keyed targets")
    count = sum(r["rule_status"] == "HOLD" for r in results.values())
    require(count == 4, "hold coverage")
    return dict(status="PASS", inputs=groups, targets=len(results), hold=count, cell=len(results)-count,
                rejected=denied, reference_sha256=sha(ref))


if __name__ == "__main__":
    print(json.dumps(main(Path(sys.argv[1]), Path(sys.argv[2])), indent=2, sort_keys=True))
