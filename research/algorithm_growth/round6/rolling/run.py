"""Audit annual closes on previously reconciled H51 and H53 ledgers."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from decimal import Decimal as D, localcontext
import gzip
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
METHODS = ("kelly", "markowitz")
JOINT = "joint_h45"
MARKS = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd", "marked_positions_usd")
INPUTS = {
    "h51": ("research/algorithm_growth/round5/history/result.json.gz",
            "h51.json.gz", "28938a8e0b98ed7d5eb1b114e41fa70892ca0fbd101d6b8e2e80bb5152f5bfdc"),
    "h53": ("research/algorithm_growth/round5/m05/year_result.json.gz",
            "h53.json.gz", "966bdd7db148f86d6f131e0f09fde41a8cae4ba2ea3498a0925e035117e5aa51"),
    "calendar": ("data/release_v1/market_inputs/sessions.csv",
                 "sessions.csv", "0d452023f1d2dc6af0c342fcf69de00c7c3f1eb5050cecc12a78302b98c3b655"),
    "baseline": ("research/completion/m05_rolling_realized_audit/summary.json",
                 "reference.json", "03335649480d36ab9095091f3e3520ebdaf73e8b0f71012b409e074303175ca6"),
    "profiles": ("research/studies/path_allocation/protocol.json",
                 "profiles.json", "cbabe60e51d5c0c3e212ff793c414b45d5aa1e92e3e562f806ae982a22987c91"),
}
METRICS = ("terminal_loss", "starting_floor_loss", "maximum_drawdown")


def read_inputs(root, flat):
    values, receipts = {}, {}
    for key, (relative, fallback, fingerprint) in INPUTS.items():
        source = (root / relative) if (root / relative).is_file() else flat / fallback
        raw = source.read_bytes()
        assert sha256(raw).hexdigest() == fingerprint, source
        receipts[key] = {"path": relative, "sha256": fingerprint, "bytes": len(raw)}
        if key == "calendar":
            values[key] = tuple(row["session_date"] for row in csv.DictReader(StringIO(raw.decode())))
        else:
            values[key] = json.loads(gzip.decompress(raw) if relative.endswith(".gz") else raw, parse_float=D)
    return values, receipts


def books(values):
    h51, h53 = values["h51"], values["h53"]
    assert h51["tested"] == "H51" and h51["monetary"]["compared"]
    assert h53["id"] == "M05-H53-native-annual-replay-extension" and h53["profile"] == "native_moderate"
    assert not any(h53[k] for k in ("archived_targets_used_for_orders", "archived_gate_status_used_for_orders"))
    exposures = {method: h51["monetary"]["methods"][method]["exposure_matched_fixed_ratio"] for method in METHODS}
    return {
        "H51": {
            "methods": h51["traces"], "start": "2017-03-31", "end": "2019-04-01", "marks": 503,
            "origin_cutoff": h51["monetary"]["calibration_end"],
            "original": "1.00", "preselected_controls": exposures, "archived_target_weights": True,
        },
        "H53": {
            "methods": {m: {mode: record["ledger"] for mode, record in group["arms"].items()}
                        for m, group in h53["outcomes"].items()},
            "start": h53["first"], "end": h53["last"], "marks": 254,
            "origin_cutoff": None, "original": "original",
            "preselected_controls": {}, "archived_target_weights": False,
        },
    }


def verify_dates(ledger, expected):
    assert tuple(row["date"] for row in ledger["daily_common"]) == expected
    nav = [D(row["nav_usd"]) for row in ledger["daily_common"]]
    for value, row in zip(nav, ledger["daily_common"]):
        components = [D(row[field]) for field in MARKS]
        assert value > 0 and sum(components) == value
    fills = defaultdict(list)
    for day, _, quantity, price, fee in ledger["fills_common"]:
        volume = abs(D(quantity)) * D(price)
        assert volume > 0 and D(fee) == volume * D(".0003")
        fills[day].append((D(fee), volume))
    assert fills.keys() <= set(expected)
    return nav, fills


def measure(tape, method, arm, dates, nav, fills, first, last, profiles, cutoff):
    start, end = nav[first], nav[last]
    low = min(nav[first:last + 1])
    peak, draw_peak, draw_low = start, start, start
    low_index = first
    for i in range(first, last + 1):
        value = nav[i]
        peak = max(peak, value)
        if value * draw_peak < draw_low * peak:
            draw_low, draw_peak, low_index = value, peak, i
    transactions = [fill for day in dates[first + 1:last + 1] for fill in fills[day]]
    row = {
        "tape": tape, "method": method, "arm": arm, "origin": dates[first], "terminal": dates[last],
        "sessions": last - first,
        "h51_origin_after_or_on_calibration": tape == "H51" and dates[first] >= cutoff,
        "origin_nav_usd": start, "terminal_nav_usd": end, "minimum_nav_usd": low,
        "minimum_nav_date": dates[nav.index(low, first, last + 1)],
        "drawdown_trough": dates[low_index],
        "terminal_loss": 1 - end / start, "starting_floor_loss": 1 - low / start,
        "maximum_drawdown": 1 - draw_low / draw_peak,
        "fees_after_origin_usd": sum((x[0] for x in transactions), D(0)),
        "turnover_after_origin_usd": sum((x[1] for x in transactions), D(0)),
        "fills_after_origin": len(transactions),
    }
    for name, profile in profiles.items():
        budget = 1 - profile["annual_loss_limit"]
        row[f"terminal_exceeds_{name}"] = end < start * budget
        row[f"floor_touched_{name}"] = low <= start * budget
        row[f"drawdown_exceeds_{name}"] = draw_low < draw_peak * (1 - profile["drawdown_limit"])
    return row


def key_flags(profiles):
    return [f"{measure}_{profile}" for measure in ("terminal_exceeds", "floor_touched", "drawdown_exceeds")
            for profile in profiles]


def arm_summary(rows, flags):
    result = {"windows": len(rows), "threshold_counts": {f: sum(r[f] for r in rows) for f in flags}}
    for metric in METRICS:
        row = max(rows, key=lambda r: r[metric])
        result[f"worst_{metric}"] = {"origin": row["origin"], "terminal": row["terminal"],
                                    "fraction": str(row[metric])}
    return result


def paired_summary(joint, baseline, joint_name, baseline_name, flags):
    assert len(joint) == len(baseline)
    by_metric, by_flag = {}, {}
    for m in METRICS:
        differences = [a[m] - b[m] for a, b in zip(joint, baseline)]
        by_metric[m] = {
            "joint_lower_loss": sum(x < 0 for x in differences),
            "equal_loss": sum(x == 0 for x in differences),
            "joint_higher_loss": sum(x > 0 for x in differences),
            "minimum_joint_minus_control": str(min(differences)),
            "maximum_joint_minus_control": str(max(differences)),
        }
    for flag in flags:
        by_flag[flag] = {"joint_only": sum(a[flag] and not b[flag] for a, b in zip(joint, baseline)),
                         "control_only": sum(b[flag] and not a[flag] for a, b in zip(joint, baseline)),
                         "both": sum(a[flag] and b[flag] for a, b in zip(joint, baseline))}
    return {"joint": joint_name, "control": baseline_name, "windows": len(joint),
            "metrics": by_metric, "threshold_transitions": by_flag}


def summarize(tape, rows, flags, cutoff):
    results = {}
    for method in METHODS:
        subset = [r for r in rows if r["method"] == method]
        modes = {arm: [r for r in subset if r["arm"] == arm] for arm in tape["methods"][method]}
        pairs = sorted((r["origin"], r["terminal"]) for r in modes[tape["original"]])
        assert all([(r["origin"], r["terminal"]) for r in records] == pairs for records in modes.values())
        controls = (tape["original"], "0.25", "0.50", "0.75")
        contrasts = {arm: paired_summary(modes[JOINT], modes[arm], JOINT, arm, flags) for arm in controls}
        info = {"arms": {arm: arm_summary(records, flags) for arm, records in modes.items()},
                "paired_contrasts": contrasts}
        if cutoff is not None:
            control = tape["preselected_controls"][method]
            later = {arm: [r for r in records if r["origin"] >= cutoff] for arm, records in modes.items()}
            info["after_calibration"] = {
                "origin_cutoff": cutoff, "selected_control": control,
                "arms": {arm: arm_summary(records, flags) for arm, records in later.items()},
                "selected_paired_contrast": paired_summary(later[JOINT], later[control], JOINT, control, flags),
            }
        results[method] = info
    return results


def assert_baselines(summaries, values):
    reference = values["baseline"]["tapes"]
    count = 0
    for name, i, original in (("H51", 0, "1.00"), ("H53", 2, "original")):
        for method in METHODS:
            a, b = summaries[name]["methods"][method]["arms"][original], reference[i]["policies"][method]
            assert a["windows"] == b["windows"]
            for measure, old in (("terminal_loss", "maximum_realized_terminal_loss"),
                                 ("starting_floor_loss", "maximum_realized_loss_from_origin"),
                                 ("maximum_drawdown", "maximum_realized_drawdown")):
                new = a[f"worst_{measure}"]
                assert all(new[field] == b[old][field] for field in ("origin", "terminal"))
                assert abs(D(new["fraction"]) - D(b[old]["fraction"])) <= D("1e-48")
                count += 1
            for p in values["profiles"]["profiles"]:
                assert a["threshold_counts"][f"terminal_exceeds_{p}"] == b["terminal_exceedances"][p]
                assert a["threshold_counts"][f"floor_touched_{p}"] == b["floor_touches"][p]
                count += 2
    return count


def analyze(values):
    all_dates = values["calendar"]
    assert tuple(sorted(set(all_dates))) == all_dates
    profiles = values["profiles"]["profiles"]
    horizon = values["profiles"]["sessions_per_year"]
    assert horizon == 252 and set(profiles) == {"conservative", "moderate"}
    results, measured, extra, endpoints = {}, [], [], []
    for name, box in books(values).items():
        dates = all_dates[all_dates.index(box["start"]):all_dates.index(box["end"]) + 1]
        assert len(dates) == box["marks"]
        endpoints.extend((dates[i], dates[i + horizon]) for i in range(0, len(dates) - horizon, horizon))
        locks = []
        for method, modes in box["methods"].items():
            for arm, ledger in modes.items():
                nav, fills = verify_dates(ledger, dates)
                for i in range(len(dates) - horizon):
                    row = measure(name, method, arm, dates, nav, fills, i, i + horizon, profiles, box["origin_cutoff"])
                    locks.append(row)
                    if name == "H53" and i == 0:
                        a = values["h53"]["annual_realized_losses"][method][arm]
                        assert (row["origin"], row["terminal"]) == (a["start_date"], a["terminal_date"])
                        assert row["origin_nav_usd"] - row["terminal_nav_usd"] == D(a["terminal_loss_usd"])
                        assert row["terminal_loss"] == D(a["terminal_loss_fraction"])
                        assert row["terminal_exceeds_conservative"] == a["observed_exceeds_10pct"]
                        assert row["terminal_exceeds_moderate"] == a["observed_exceeds_25pct"]
                if name == "H53":
                    extra.append(measure(name, method, arm, dates, nav, fills, 0, len(dates) - 1, profiles, None))
        flags = key_flags(profiles)
        results[name] = {"valuation_closes": len(dates), "earliest_mark": dates[0], "last_mark": dates[-1],
                         "uses_archived_target_weights": box["archived_target_weights"],
                         "windows_per_arm": len(dates) - horizon,
                         "maximum_disjoint_windows": (len(dates) - 1) // horizon,
                         "methods": summarize(box, locks, flags, box["origin_cutoff"])}
        measured.extend(locks)
    iid = {p: next(n for n in range(1, 1000)
                   if 1 - cfg["var_confidence"] ** n >= D(".95")) for p, cfg in profiles.items()}
    total = {(r["origin"], r["terminal"]) for r in measured}
    return ({
        "session_horizon": horizon, "distinct_paired_historical_windows": len(total),
        "maximum_nonoverlapping_return_windows": len(endpoints),
        "earliest_nonoverlapping_windows": endpoints,
        "iid_illustration_minimum_for_95pct_upper_var_bound": iid,
        "iid_assumed_for_these_books": False, "annual_tail_estimate_produced": False,
        "archived_baseline_checks": assert_baselines(results, values), "h53_primary_anchor_checks": 10,
        "tapes": results,
    }, measured, extra)


def discounted(row):
    return {k: format(v, ".12f") if k in METRICS else str(v) if isinstance(v, D) else v
            for k, v in row.items()}


def serialized_csv(rows):
    dest = StringIO()
    writer = csv.DictWriter(dest, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(discounted(r) for r in rows)
    return dest.getvalue().encode()


def zipped(payload):
    destination = BytesIO()
    with gzip.GzipFile(filename="", fileobj=destination, mode="wb", mtime=0) as file:
        file.write(payload)
    return destination.getvalue()


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--repository", type=Path, required=True)
    p.add_argument("--inputs", type=Path, default=HERE / "inputs")
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    values, receipts = read_inputs(args.repository, args.inputs)
    with localcontext() as info:
        info.prec = 60
        summary, measured, extra = analyze(values)
    summary["inputs"] = receipts
    summary["protocol_sha256"] = sha256((HERE / "protocol.json").read_bytes()).hexdigest()
    summary["code_sha256"] = sha256(Path(__file__).read_bytes()).hexdigest()
    outputs = {"summary.json": (json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode(),
               "windows.csv.gz": zipped(serialized_csv(measured)),
               "year_end_sensitivity.csv": serialized_csv([r for r in measured if r["tape"] == "H53"] + extra)}
    for name, payload in outputs.items():
        output = HERE / name
        if args.check:
            assert output.read_bytes() == payload, output
        else:
            output.write_bytes(payload)
    print(f"{len(measured)} arm windows on {summary['distinct_paired_historical_windows']} distinct origins, "
          f"{summary['maximum_nonoverlapping_return_windows']} disjoint.")


if __name__ == "__main__":
    main()
