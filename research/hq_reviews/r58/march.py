"""Однократное модельное продолжение трех готовых пакетов по условным данным R25"""
import argparse
import copy
import csv
import hashlib
import json
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c

R25 = c.HQ / "r25/results"
TRIAL = "US_2020_FIXED_THIRD_PLAN_CLOSE_01"
REF = "refs/heads/draft/hq-us-r58-annual"
REMOTE = "git@github.com:BolgovAlex/vkr-portfolio-research.git"
COLS = {
    "daily": "model date cash_micro unsettled_micro rights_micro equity_micro nav_micro price_micro earned_micro cost_micro paid_micro stock_over_80 issues_over_10",
    "fills": "model date security_id order limit_cents close_cents fill fee_micro status required_exit",
    "events": "model date security_id origin planned action amount_micro",
    "positions": "model date security_id shares cents",
    "coverage": "date keys registered price_keys coverage_sha256",
}


def quote(row):
    require = c.require
    key = row["security_id"]
    require(row["source_rows"] == "1" and row["source_status"] == "conditional_nominal_vendor_close"
            and row["cash_failure"] == row["basis_failure"] == "false" and row["unit"] == "USD"
            and row["admissible"] == "OK" and c.units(row["share_factor_from_anchor"]) == 1_000_000,
            "UNKNOWN_PRICE", key, row["date"], row["reason"])
    cents = c.units(row["admissible_close_usd"], 100)
    require(cents == c.units(row["source_close_usd"], 100) and cents > 0, "CENTS", key)
    return cents


def section(path):
    return [r for r in c.read(R25 / path) if r["signal"] == c.SIGNAL]


def tape(dates, universe):
    event_dir = "terra_b/final/"
    close = c.index(section("terra_a/closes.csv"), "date", "security_id")
    execution = c.index(section("terra_a/execution.csv"), "date", "security_id")
    coverage = c.index(section(event_dir + "coverage.csv"), "date", "security_id")
    expected = {(d, i) for d in dates for i in universe}
    c.require(expected == set(close) == set(coverage), "WINDOW_COVERAGE")
    c.require(set(execution) == {(c.OPEN, i) for i in universe}, "EXECUTION_GRID")
    c.require(not section(event_dir + "off_grid_events.csv"), "EVENT_OFF_GRID")
    c.require(not section(event_dir + "splits.csv"), "BASIS_CHANGE")
    actions = defaultdict(list)
    for r in section(event_dir + "events.csv"):
        key = r["date"], r["security_id"]
        c.require(key in expected, "EVENT_OUTSIDE", key)
        actions[key].append(r)
    for key, row in coverage.items():
        n = len(actions[key])
        c.require(n <= 1 and int(row["event_rows"]) == n and
                  row["source_observation"] == ("REPORTED" if n else "NO_SOURCE_ROW"), "REGISTER", key)
    settlements = c.index(c.read(R25 / (event_dir + "settlements.csv")), "sale_date")
    rule = settlements[c.OPEN,]
    c.require(rule["settlement_t_plus_2"] == dates[2] and rule["first_open_strictly_after"] == dates[3],
              "SETTLEMENT")
    return close, execution, actions, dates[3]


def accrue(action, day, a, ledger):
    i = action["security_id"]
    q = a["stock"].get(i, 0)
    key = (i, day)
    c.require(key not in a["dues"] and action["event_type"] == "dividends"
              and action["basis_failure"] == "False", "UNKNOWN_ACTION", i, day)
    if action["usability"] != "CONDITIONAL" or action["cash_failure"] != "False":
        c.require(not q, "UNKNOWN_ENTITLEMENT", i, day)
        ledger.append((i, day, "UNKNOWN", "NO_HOLDING_UNKNOWN_TERMS", "UNKNOWN"))
        return 0
    plan = c.iso(action["scheduled_date"])
    per_share = c.units(action["cash_per_share_usd"])
    c.require(action["source_status"] == "cash_amount_and_payable_supported" and plan >= day
              and per_share >= 0, "TERMS", i, day)
    amount = per_share * q
    a["dues"][key] = plan, amount
    ledger.append((i, day, plan, "EARN", amount))
    return amount


def step(model, day, prior, prices, actions, release):
    a = copy.deepcopy(prior)
    events, fills = [], []
    stock, dues = a["stock"], a["dues"]
    carried = sum(prices[i] * q for i, q in stock.items()) * 10000
    price_move = carried - sum(a["marks"][i] * q for i, q in stock.items()) * 10000
    if day == release:
        a["cash"] += a["unsettled"]
        a["unsettled"] = 0
    earned = sum(accrue(r, day, a, events) for r in actions)
    cost = 0
    if day == c.OPEN:
        for i, (q, limit, required) in sorted(a["orders"].items()):
            p = prices[i]
            fill = q if (q > 0 and p <= limit) or (q < 0 and p >= limit) else 0
            fee = abs(fill) * p * c.FEE
            cost += fee
            if fill > 0:
                a["cash"] -= fill * p * 10000 + fee
            elif fill < 0:
                a["unsettled"] += -fill * p * 10000 - fee
            new = stock.get(i, 0) + fill
            c.require(a["cash"] >= 0 and new >= 0, "BUDGET", model, day, i)
            if new:
                stock[i] = new
            else:
                stock.pop(i, None)
            fills.append((model, day, i, q, limit, p, fill, fee, "FILLED" if fill else "REFUSED", int(required)))
        a["orders"] = {}
    paid = 0
    for (i, origin), (planned, amount) in sorted(list(dues.items())):
        if planned <= day:
            events.append((i, origin, planned, "PAY_AFTER_TRADE", amount))
            paid += amount
            del dues[i, origin]
    a["cash"] += paid
    a["marks"] = {i: prices[i] for i in stock}
    values = {i: q * prices[i] * 10000 for i, q in stock.items()}
    rights = sum(v for _, v in dues.values())
    equity = sum(values.values())
    nav = a["cash"] + a["unsettled"] + equity + rights
    c.require(nav == prior["nav"] + price_move + earned - cost and nav > 0, "CONSERVATION", model, day)
    a["nav"] = nav
    row = (model, day, a["cash"], a["unsettled"], rights, equity, nav, price_move, earned, cost, paid,
           int(equity * 5 > nav * 4), sum(v * 10 > nav for v in values.values()))
    return a, dict(daily=[row], fills=fills, events=[(model, day, *e) for e in events],
                   positions=[(model, day, i, q, prices[i]) for i, q in sorted(stock.items())])


def compute(output, state, dates, ids):
    c.pins("close", "actions")
    close, execution, actions, release = tape(dates, ids)
    for a in state.values():
        a["unsettled"] = 0
    for day in dates:
        output["attempted"] = day
        needed = set().union(*(set(a["stock"]) | set(a["orders"]) for a in state.values()))
        prices, fail, outcomes = {}, [], {}
        for i in sorted(needed):
            try:
                c.require(i in ids, "UNIVERSE", i)
                prices[i] = quote(close[day, i])
                if day == c.OPEN:
                    c.require(quote(execution[day, i]) == prices[i], "PRICE_CONFLICT", i)
            except c.Stop as err:
                fail.append(str(err))
        terms = [r for i in ids for r in actions[day, i]]
        for m, a in state.items():
            for r in terms:
                try:
                    accrue(r, day, copy.deepcopy(a), [])
                except c.Stop as err:
                    fail.append(m + " " + str(err))
        c.require(not fail, " | ".join(fail))
        for m, a in state.items():
            outcomes[m] = step(m, day, a, prices, terms, release)
        for m, (new, outputs) in outcomes.items():
            state[m] = new
            for name, rows in outputs.items():
                output[name].extend(rows)
        signed = {"universe": ids, "date": day, "events": terms}
        sha = hashlib.sha256(json.dumps(signed, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        output["coverage"].append((day, len(ids), len(terms), len(prices), sha))
        output["last_complete"] = day
    c.require(len(output["fills"]) == 41 and len(output["daily"]) == 66, "COMPLETE")


def checkpoint(state, out):
    out["open_rights"] = {m: [[i, ex, plan, value] for (i, ex), (plan, value) in sorted(a["dues"].items())]
                          for m, a in state.items()}
    out["unfilled_exits"] = {
        m: {i: a["stock"][i] for i in sorted(a["required"]) if a["stock"].get(i, 0) > 0}
        for m, a in state.items()
    }
    out["balances"] = {m: {k: a.get(k, 0) for k in ("cash", "unsettled", "nav", "stock")}
                       for m, a in state.items()}


def write(folder):
    folder.mkdir()
    out = {k: [] for k in COLS}
    out.update(trial=TRIAL, last_complete=c.SIGNAL, attempted=None, result="STOP",
               real_execution="UNKNOWN", actual_cash="UNKNOWN", strict="STOP",
               annual_calls=0, policy="PLAN_CLOSE", event_scope="R25_REGISTER_ONLY")
    state = {}
    try:
        c.pins("calendar", "feb")
        dates, ids = c.calendar()[c.SIGNAL]
        c.require(dates[0] == c.OPEN and dates[-1] == c.END and len(dates) == 22 and len(ids) == 29,
                  "SCOPE")
        state = c.initial()
        for a in state.values():
            a["required"] = [i for i, (_, _, required) in a["orders"].items() if required]
        c.require(sum(len(a["required"]) for a in state.values()) == 11, "EXITS")
        compute(out, state, dates, ids)
        out["result"] = "COMPLETE_CONDITIONAL"
    except Exception as err:
        out["reason"] = type(err).__name__ + " " + str(err)
    if state:
        checkpoint(state, out)
    else:
        out["initial_state"] = "UNVERIFIED"
    for name, fields in COLS.items():
        with (folder / (name + ".csv")).open("w", newline="", encoding="utf-8") as dst:
            csv.writer(dst, lineterminator="\n").writerows([fields.split(), *out.pop(name)])
    (folder / "status.json").write_text(json.dumps(out, indent=2, sort_keys=True) + "\n")
    print(out["result"], out["last_complete"], out.get("reason", ""))


def git(*args):
    return subprocess.check_output(["git", *args], cwd=c.ROOT, text=True).strip()


def consent_file():
    consent = c.HERE / "ADMISSION.json"
    seal = json.loads(consent.read_text())
    c.require(seal["trial"] == TRIAL and seal["decision"] == "ONE_FIXED_PATH" and
              seal["manifest"] == c.MANIFEST and seal["annual_calls"] == 0, "NO_APPROVAL")
    c.require(set(seal["code"]) == {"march.py", "common.py", "PROTOCOL.md"} and
              all(c.digest(c.HERE / name) == sha for name, sha in seal["code"].items()), "VERSION")
    return consent


def launch():
    consent = consent_file()
    c.require(not git("status", "--porcelain") and not (c.HERE / "record").exists(), "WORKTREE")
    parent = git("rev-parse", "HEAD")
    c.require(git("symbolic-ref", "HEAD") == REF and
              git("ls-remote", REMOTE, REF).split()[0] == parent, "REMOTE")
    with (c.HERE / "START.json").open("x") as dst:
        json.dump(dict(parent=parent, trial=TRIAL, approval=c.digest(consent),
                       nonce=os.urandom(16).hex()), dst, sort_keys=True)
        dst.write("\n")
    git("add", "research/hq_reviews/r58/START.json")
    git("commit", "-qm", "R58: занять единственную попытку продолжения до конца марта")
    git("push", REMOTE, "HEAD:" + REF)
    c.require(git("rev-parse", "HEAD") == git("ls-remote", REMOTE, REF).split()[0], "NO_RECEIPT")
    write(c.HERE / "record")


def replayable(status):
    c.require(status["trial"] == TRIAL and status["result"] == "COMPLETE_CONDITIONAL"
              and status["last_complete"] == c.END, "NO_RESUME_AFTER_STOP")


def published(commit):
    refs = git("ls-remote", REMOTE, REF, "refs/heads/main").splitlines()
    for ref in refs:
        sha, name = ref.split()
        if name in (REF, "refs/heads/main") and (commit == sha or subprocess.run(
                ["git", "merge-base", "--is-ancestor", commit, sha], cwd=c.ROOT,
                env={**os.environ, "GIT_NO_LAZY_FETCH": "1"}, capture_output=True).returncode == 0):
            return
    raise c.Stop("NO_PUBLISHED_RECORD")


def replay(dest):
    saved = c.HERE / "record"
    c.require((saved / "status.json").is_file() and (c.HERE / "START.json").is_file(), "NO_RUN")
    replayable(json.loads((saved / "status.json").read_text()))
    receipt = json.loads((c.HERE / "RELEASE.json").read_text())
    commit = receipt["record_commit"]
    c.require(len(commit) == 40 and all(h in "0123456789abcdef" for h in commit), "PUBLICATION")
    c.require(json.loads((c.HERE / "START.json").read_text())["approval"] == c.digest(consent_file()),
              "START_APPROVAL")
    files = [k + ".csv" for k in COLS] + ["status.json"]
    base = "research/hq_reviews/r58/"
    for name in ["START.json", "ADMISSION.json"] + ["record/" + f for f in files]:
        c.require(git("rev-parse", commit + ":" + base + name) == git("hash-object", base + name),
                  "RELEASE_MISMATCH", name)
    published(commit)
    write(dest)
    for name in files:
        c.require(c.digest(saved / name) == c.digest(dest / name), "MISMATCH", name)
    print("MATCH")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    args = parser.add_mutually_exclusive_group(required=True)
    args.add_argument("--launch", action="store_true")
    args.add_argument("--replay", type=Path)
    options = parser.parse_args()
    if options.launch:
        launch()
    else:
        replay(options.replay)
