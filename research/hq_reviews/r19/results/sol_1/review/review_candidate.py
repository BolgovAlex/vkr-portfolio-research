from collections import Counter, defaultdict
from contextlib import redirect_stdout
from fractions import Fraction as F
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch
import csv
import hashlib
import json
import runpy
import sys

INDEPENDENT = runpy.run_path(str(Path(__file__).with_name("review_independent.py")))
BASE = INDEPENDENT["compute"]
VARIANTS = INDEPENDENT["VARIANTS"]
HQ = INDEPENDENT["HQ"]
PACKETS = INDEPENDENT["PACKETS"]
KEY = INDEPENDENT["key"]
FE = ("H", "2019-12-31", "CUSIP.337932107")
N = lambda x: F(x) if x not in ("", None) else None


def records(path):
    return list(csv.DictReader(StringIO(path.read_bytes().decode())))


def same(actual, expected, key, field):
    assert actual == expected, (key, field, actual, expected)


def fraction_cols(row, prefix):
    numerator, denominator = row[prefix+"_numerator"], row[prefix+"_denominator"]
    assert bool(numerator) == bool(denominator), (KEY(row), prefix)
    return F(int(numerator), int(denominator)) if numerator else None


def source_fractions(root, proof):
    rows = INDEPENDENT["records"]
    originals = INDEPENDENT["read_pinned"](root)
    kelly = INDEPENDENT["unique"](rows(originals[INDEPENDENT["M4"]]), KEY)
    n3 = defaultdict(dict)
    nav = {"2020-01-31": F(json.loads(originals[INDEPENDENT["M2"]])["common_NAV_USD"])}
    for row in rows(originals[INDEPENDENT["N3"]]):
        key = ("M",row["signal"],row["security_id"])
        case = (row["interpolation"],row["current_representation"])
        n3[key][case] = row
        if case[1] == "exact" and row["classification"] == "hold_interior":
            p = proof[key]
            guess = F(p["held"])*F(p["mark"])/F(row["exact_target_fraction"])
            same(nav.setdefault(key[1],guess),guess,key,"M NAV from strict hold")
    return kelly, n3, nav


def compare_fractions(row, refs):
    key = KEY(row)
    kelly, n3, navs = refs
    held, mark = int(row["held_shares"]), F(row["mark_usd"])
    nav = navs.get(key[1]) if key[0] == "M" else None
    same(N(row["nav_exact_usd"]), nav, key, "nav_exact_usd")
    exact_shares = {}
    if key[0] != "M":
        cert = kelly[key]
        lower, upper = F(cert["shares_lower"]), F(cert["shares_upper"])
        archived = F(cert["archived_shares"])
        hold = cert["classification"] == "HOLD"
        method_text = held + int(cert["binary_text_delta"]) if hold else None
        for method, repr_ in VARIANTS:
            col = f"{method}_{repr_}"
            same(N(row[col+"_binary64_text_lots"]),method_text,key,col+"_text")
            same(fraction_cols(row,col+"_shares"),F(held) if hold and repr_=="exact" else None,key,col+"_shares")
            same(fraction_cols(row,col+"_weight"),None,key,col+"_weight")
    else:
        group = n3[key]
        for (method, repr_), cert in group.items():
            col = f"{method}_{repr_}"
            weight = F(cert["exact_target_fraction"])
            amount = weight*nav/mark if nav is not None else (F(0) if not weight else None)
            exact_shares[method,repr_] = amount
            same(fraction_cols(row,col+"_weight"),weight,key,col+"_weight")
            same(fraction_cols(row,col+"_shares"),amount,key,col+"_shares")
            same(N(row[col+"_binary64_text_lots"]),int(cert["nearest_target_lots"]),key,col+"_text")
        if all(x is not None for x in exact_shares.values()):
            lower, upper = min(exact_shares.values()), max(exact_shares.values())
        else:
            lower = upper = None
        aw = F(group[VARIANTS[0]]["archive_weight"])
        archived = aw*nav/mark if nav is not None else (F(0) if not aw else None)
    for col, value in (("archived_shares",archived),("archive_gap_to_held",archived-held if archived is not None else None),
                       ("certified_shares_lower",lower),("certified_shares_upper",upper)):
        same(fraction_cols(row,col),value,key,col)


def compare_lot(row, expected):
    key = KEY(row)
    for col, field in (
        ("held_shares", "held"), ("mark_usd", "mark"), ("target_shares", "target"),
        ("archive_raw_signed", "before_raw"), ("archive_sent_signed", "before_sent"),
        ("archive_limit_usd", "before_limit"), ("control_raw_signed", "after_raw"),
        ("published_control_sent_signed", "after_sent"), ("published_control_limit_usd", "after_limit"),
        ("control_sent_min_from_archive_cash", "after_sent"), ("control_sent_max_from_archive_cash", "after_sent"),
    ):
        same(N(row[col]), N(expected[field]), key, col)
    same(row["rule_status"], expected["status"], key, "rule_status")
    same(row["cash_status"], "IMPLIED", key, "cash_status")
    same(tuple(int(row[f"{a}_{b}_lots"]) for a,b in VARIANTS), expected["lots"], key, "four_lots")
    same(int(row["archive_target_shares"]), expected["held"] + expected["before_raw"], key, "archive_target")
    same(int(row["raw_changed"]), int(expected["before_raw"] != expected["after_raw"]), key, "raw_changed")
    same(int(row["sent_changed"]), int(expected["before_sent"] != expected["after_sent"]), key, "sent_changed")
    same(int(row["current_representation_changes_lot"]), int(len(set(expected["lots"])) != 1), key, "representation")
    same(int(row["interpolation_changes_lot"]), 0, key, "interpolation")
    same((int(row["target_denominator"]), int(row["share_cell_left_inclusive"]), int(row["share_cell_right_exclusive"])),
         (1, expected["target"], expected["target"] + 1), key, "closed_open")
    for prefix in ("archived_shares", "archive_gap_to_held", "certified_shares_lower", "certified_shares_upper",
                   *(f"{a}_{b}_{kind}" for a,b in VARIANTS for kind in ("shares", "weight"))):
        a,b = row[prefix+"_numerator"], row[prefix+"_denominator"]
        assert bool(a) == bool(b) and (not b or int(b) > 0), (key, prefix)
        if b and prefix == "archived_shares":
            same(int(F(int(a),int(b))), expected["held"] + expected["before_raw"], key, prefix)


def compare_states(rows, by_state, summary, sensitive_states):
    assert set(by_state) == {"/".join((r["model"], r["signal"])) for r in rows}
    assert len(rows) == 36
    for row in rows:
        key = "/".join((row["model"], row["signal"]))
        lots = by_state[key]
        old = summary["state_checks"][key]
        same(row["status"], "VERIFIED", key, "status")
        same(int(row["representation_convention_rows"]), sensitive_states[key], key, "sensitive_rows")
        same((int(row["keys"]),int(row["hold"]),int(row["cell"]),int(row["unknown_targets"])),
             (len(lots), sum(x["status"]=="HOLD" for x in lots), sum(x["status"]=="CELL" for x in lots), 0), key, "counts")
        for col, field in (("raw_changes","raw_changes"), ("sent_changes","submission_changes"),
                           ("control_submission_implied_by_archive_cash","archive_cash_implies_control")):
            same(int(row[col]), int(old[field]), key, col)
        for label, check in (("archive", "cash_archive"), ("intersection", "cash_support")):
            fields = (f"{label}_cash_lower_usd", f"{label}_cash_upper_exclusive_usd")
            same([N(row[c]) for c in fields], [N(x) for x in old[check]], key, label)
        same(int(row["archive_orders"]),sum(l["before_sent"] != 0 for l in lots),key,"archive_orders")
        same(int(row["control_orders"]),sum(l["after_sent"] != 0 for l in lots),key,"control_orders")
        for label,raw in (("archive","before_raw"),("control","after_raw")):
            reserve = sum((l[raw]*INDEPENDENT["quote"](F(l["mark"]), l[raw])*INDEPENDENT["FEE"]
                           for l in lots if l[raw] > 0), F(0))
            same(F(row[f"{label}_raw_reserve_usd"]), reserve, key, label + "_raw_reserve_usd")
            sent = "before_sent" if label == "archive" else "after_sent"
            interval = INDEPENDENT["cash_interval"]([(l[raw], l[sent], INDEPENDENT["quote"](F(l["mark"]), l[raw]))
                                                        for l in lots if l[raw] > 0])
            same((N(row[f"{label}_cash_lower_usd"]),N(row[f"{label}_cash_upper_exclusive_usd"])), interval, key, label)


def tests(root, script, out, frozen, fe_row, fe_expected):
    mod = runpy.run_path(str(script))
    with patch.object(sys, "argv", [str(script),"--root",str(root),"--out",str(out),"--check"]):
        with redirect_stdout(StringIO()):
            mod["run"]()
        original_open = Path.open

        def taint_source(p, *args, **kwargs):
            if p == root/PACKETS and args == ("rb",):
                with original_open(p, *args, **kwargs) as inp:
                    return BytesIO(inp.read()+b"\n")
            return original_open(p, *args, **kwargs)

        with patch.object(Path, "open", taint_source):
            try:
                mod["run"]()
            except ValueError as err:
                assert "SHA-256 mismatch before parsing: " + PACKETS in str(err), err
            else:
                raise AssertionError("candidate accepted changed R17 input")
        original_read = Path.read_bytes

        def taint_manifest(p):
            byte_data = original_read(p)
            return byte_data + b"\n" if p == script.with_name("manifest.json") else byte_data

        with patch.object(Path, "read_bytes", taint_manifest):
            try:
                mod["run"]()
            except ValueError as err:
                assert str(err) == "The registered R19 manifest has changed", err
            else:
                raise AssertionError("candidate accepted changed frozen manifest")

        def taint_result(p):
            raw = original_read(p)
            if p != out/"lots.csv":
                return raw
            reader = csv.DictReader(StringIO(raw.decode()))
            stream = StringIO(newline="")
            writer = csv.DictWriter(stream, fieldnames=reader.fieldnames,lineterminator="\n")
            writer.writeheader()
            for row in reader:
                if KEY(row) == FE:
                    row["published_control_sent_signed"] = "149"
                writer.writerow(row)
            return stream.getvalue().encode()

        with patch.object(Path,"read_bytes",taint_result):
            try:
                mod["run"]()
            except ValueError as err:
                assert "Changed artifact: lots.csv" in str(err), err
            else:
                raise AssertionError("candidate accepted changed FE submission in lot artifact")
            changed, = [r for r in records(out/"lots.csv") if KEY(r)==FE]
            assert changed != fe_row
            try:
                compare_lot(changed, fe_expected)
            except AssertionError as err:
                assert err.args[0][:2] == (FE,"published_control_sent_signed"), err
            else:
                raise AssertionError("independent comparison accepted changed FE submission")

    archive, hold = mod["read_packets"](root)
    evidence = mod["kelly"].load(root)
    evidence.update(mod["markowitz"].load(root))
    e = evidence[FE]
    original_fe_lots = e["lots"]
    e["lots"] = {case:q for case,q in original_fe_lots.items() if case != VARIANTS[1]}
    groups, first = mod["normalize_packets"](archive,hold,evidence)
    positions, states, unresolved, _, stops, _ = mod["states_and_positions"](groups,first,frozen)
    assert len(stops) == 1 and KEY(stops[0]) == FE
    assert sum(r["status"]=="VERIFIED" for r in states) == 35
    siblings = [r for r in positions if KEY(r)[:2]==FE[:2]]
    assert len(siblings) > 1 and len(unresolved) == len(siblings)
    assert {r["cash_status"] for r in siblings} == {"STOP"}
    assert all(r["control_sent_min_from_archive_cash"] is None and r["control_sent_max_from_archive_cash"] is None for r in siblings)

    e["lots"] = original_fe_lots
    groups, first = mod["normalize_packets"](archive,hold,evidence)
    m_state = ("M", "2020-01-31")
    group = groups[m_state]
    bad_key, _, bad_anchor, _, _ = group[-1]
    bad_anchor["nav_exact"] = F(1)
    positions, states, unresolved, _, stops, _ = mod["states_and_positions"](groups,first,frozen)
    assert len(stops) == 1 and KEY(stops[0])[:2] == m_state, stops
    assert "NAV" in stops[0]["reason"] and bad_key[-1] in stops[0]["reason"], stops
    assert sum(r["status"]=="VERIFIED" for r in states) == 35
    siblings = [r for r in positions if KEY(r)[:2]==m_state]
    assert len(siblings) > 1 and len(unresolved) == len(siblings)
    assert {r["cash_status"] for r in siblings} == {"STOP"}
    assert all(r["control_sent_min_from_archive_cash"] is None and r["control_sent_max_from_archive_cash"] is None for r in siblings)


def main(root):
    assert __debug__
    parent = root/HQ/"results/sol_1"
    out = parent/"output"
    frozen = json.loads((parent/"manifest.json").read_bytes())
    proof, summary = BASE(root)
    refs = source_fractions(root, proof)
    lots = records(out/"lots.csv")
    assert len(lots) == 666 and set(proof) == {KEY(r) for r in lots}
    by_state = defaultdict(list)
    sensitive_keys = set()
    kelly, n3, _ = refs
    for row in lots:
        key = KEY(row)
        e = proof[key]
        compare_lot(row, e)
        compare_fractions(row, refs)
        by_state["/".join(key[:2])].append(e)
        if key[0] == "M":
            text = any(int(cert["nearest_target_lots"]) != e["target"] for cert in n3[key].values())
        else:
            text = e["status"] == "HOLD" and int(kelly[key]["binary_text_delta"]) != 0
        if len(set(e["lots"])) != 1 or text:
            sensitive_keys.add(key)
        source = INDEPENDENT["N3"] if key[0]=="M" else INDEPENDENT["M4"]
        assert row["source"] == source and row["source_sha256"] == frozen["files_sha256"][source]
    representation = records(out/"representation.csv")
    same(len(representation),len(sensitive_keys),"all","sensitive_row_count")
    same({KEY(row) for row in representation},sensitive_keys,"all","sensitive_keys")
    sensitive_states = Counter("/".join(k[:2]) for k in sensitive_keys)
    compare_states(records(out/"states.csv"), by_state, summary, sensitive_states)
    note = json.loads((out/"checkpoints.json").read_bytes())
    named = {"/".join(KEY(r)):r for r in note["kelly"] + note["markowitz_january"]}
    assert set(named)==set(summary["named"])
    for key, e in summary["named"].items():
        row = named[key]
        same((row["archive_raw"],row["archive_sent"],row["control_raw"],row["control_sent"]),
             (e["before_raw"],e["before_sent"],e["after_raw"],e["after_sent"]),key,"signed_checkpoint")
        if "m2_observed_sent" in e:
            same(row["m2_sent"], e["m2_observed_sent"], key, "published_M2_sent")
        else:
            same((row["before"],row["after"]),(e["held"] + e["before_raw"],e["target"]),key,"named_target")
    assert records(out/"stops.csv") == records(out/"unresolved.csv") == []
    unknown = records(out/"unknown_measurements.csv")
    same(Counter(r["quantity"] for r in unknown), {"exact_settled_cash_usd":36,"exact_nav_usd":1}, "measurements","unknown")
    nav_row,=[r for r in unknown if r["quantity"]=="exact_nav_usd"]
    assert (nav_row["model"],nav_row["signal"],nav_row["status"]) == ("M","2019-12-31","UNKNOWN")
    bounds=summary["M_missing_NAV_cell_intersection_usd"][nav_row["signal"]]
    same(nav_row["bound"], "[" + ",".join(bounds) + ")", "M/2019-12-31","nav_cell_intersection")
    receipt=json.loads((out/"receipt.json").read_bytes())
    for fname,digest in receipt["output_sha256"].items():
        same(hashlib.sha256((out/fname).read_bytes()).hexdigest(),digest,"receipt",fname)
    for m,c in summary["counts"].items():
        r=receipt["totals"][m]
        same(r["rule"],{s:c[s] for s in ("HOLD","CELL")},m,"rule_counts")
        for col, field in (("archive_orders","archived_nonzero_submissions"),("control_orders","new_nonzero_submissions"),
                           ("raw_changes","raw_changes"),("sent_changes","submission_changes"),
                           ("text_changes_corresponding_lot","mechanical_text_diff_case"),
                           ("current_representation_changes_lot","representation_sensitive")):
            same(r[col], c[field], m, col)
    fe_row, = [r for r in lots if KEY(r)==FE]
    tests(root,parent/"run.py",out,frozen,fe_row,proof[FE])
    print("PASS 666 keys × 4 representations, available rational certificates, 36 archive/control cash intervals, 5 named witnesses, 37 UNKNOWN measurements")
    print("PASS 43 sensitive keys and state-level counts; bound manifest, source mutation and changed FE submission rejected")
    print("PASS missing FE certificate and conflicting M NAV anchor each stop only their 1/36 dependent state")


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve())
