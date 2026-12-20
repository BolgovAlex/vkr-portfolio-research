"""Extract only pre-decision state, ex-ante market inputs and fixed-face witnesses."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c

ROOT = c.HERE.parents[4]
MARKET = c.HERE.parents[1]/"market"
OLD = ROOT/"research/hq_reviews/r20/prefix"
PIN = "22922e5b2d5938b71899c0d3e9aee6e3dd5b40f84b58e1d9e67ae571b802a62f"


def pins(reference=False):
    path = c.HERE/"inputs.json"
    c.require(c.digest(path.read_bytes()) == PIN, ("inputs.json",), "pinned manifest")
    spec = c.read_json(path)
    for name, sha in spec["sha256"].items():
        if (name == spec["check_only"]) != reference:
            continue
        b = (ROOT/name).read_bytes()
        c.require(c.digest(b) == sha, (name,), "SHA-256 mismatch")
        if name in spec["data_blobs"]:
            git = hashlib.sha1(f"blob {len(b)}".encode()+b"\x00"+b).hexdigest()
            c.require(git == spec["data_blobs"][name], (name,), "input Git blob mismatch")
    return spec


def select(obj, fields):
    return {f: obj[f] for f in fields.split()}


def extract_witness(key, forecast):
    doc = c.read_json(ROOT/"S09_M4/certificates"/("_".join(key)+".json"))
    s = doc["state"]
    state = select(s, "model day branch forecast ids outside training_dates last_train_exit last_rank_exit "
                      "available_usd claims_usd unsettled_usd nav_usd")
    state["positions"] = {k: select(v, "held price") for k, v in s["positions"].items()}
    cases = []
    for case in doc["cases"]:
        item = select(case, "model day ids status face active_total dependent_total free_indices "
                            "pivot_indices current rounding sha256 current_weights x_bounds "
                            "lambda_bounds beta_bounds h_bounds margin zero_slack")
        item["inverse"] = case["inclusion"].get("approx_inverse", [])
        cases.append(item)
    return dict(state=state, cases=cases, forecast_sha256=c.digest(c.encode(forecast)))


def build(key):
    model, day = key
    calendar = [r["date"] for r in c.rows(OLD/"calendar.csv", ["date"]) if r["date"] <= c.NEXT[day]]
    c.require(calendar == sorted(set(calendar)) and calendar[-2:] == [day, c.NEXT[day]],
              key, "signal and next session")
    bal = [r for r in c.rows(OLD/"balances.csv") if (r["model"], r["signal"]) == key]
    daily = [r for r in c.rows(OLD/"expected_daily.csv") if (r["book"], r["date"]) == key]
    c.require(len(bal) == len(daily) == 1, key, "state row missing or duplicated")
    daily, bal = daily[0], bal[0]
    for field in ("settled_usd", "nav_usd"):
        c.require(c.amount(bal[field], key) == c.amount(daily["archive_"+field], key),
                  key, field+" vs daily")
    state = dict(bal, unsettled_usd=daily["archive_unsettled_usd"], rights_usd=daily["archive_rights_usd"])
    positions = [r for r in c.rows(OLD/"instruments.csv", c.HOLDINGS) if (r["model"], r["signal"]) == key]
    c.issue_map(positions, key)
    equity = sum(c.amount(r["held_shares"], key)*c.amount(r["mark_usd"], key) for r in positions)
    c.require(equity == c.amount(daily["archive_equity_usd"], key), key, "equity vs daily")
    f = c.read_json(MARKET/day/"forecast.json")
    f["forecasts"] = {c.MODELS[model]: f["forecasts"][c.MODELS[model]]}
    witness = extract_witness(key, f)
    return {"state.csv": c.table(c.STATE, [state]), "holdings.csv": c.table(c.HOLDINGS, positions),
            "marks.csv": (MARKET/day/"marks.csv").read_bytes(),
            "forecast.json": c.encode(f), "witness.json": c.encode(witness)}


def prepare(destination):
    pins()
    destination.mkdir()
    failures = []
    for key in c.GROUPS:
        try:
            files = build(key)
            folder = destination/"_".join(key)
            folder.mkdir()
            for name, raw in files.items():
                (folder/name).write_bytes(raw)
            print("INPUT", folder.name, len(files))
        except c.Reject as e:
            failures.append(e)
            print(json.dumps(e.body), file=sys.stderr)
    return max((e.code for e in failures), default=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    try:
        sys.exit(prepare(parser.parse_args().destination))
    except c.Reject as e:
        print(json.dumps(e.body), file=sys.stderr)
        sys.exit(e.code)
    except (OSError, KeyError, ValueError, IndexError, TypeError) as e:
        print(json.dumps(dict(status="STOP", key=["prepare"], reason=str(e))), file=sys.stderr)
        sys.exit(2)
