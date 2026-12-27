"""Совместные проверки R63. Сохраненные расчеты и искусственные счета"""
import csv
from fractions import Fraction as F
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROLES = HQ / "r63/results"
sys.path.insert(0, str(ROLES / "sol_2"))
import synthetic as toy
from adapter import verify_journal, walk

spec = spec_from_file_location("equally_weighted", ROLES / "sol_1/adapter.py")
rules = module_from_spec(spec)
sys.modules[spec.name] = rules
spec.loader.exec_module(rules)


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def save(file, content):
    file.write_text(json.dumps(content, sort_keys=True, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class Coupled(toy.Fixture):
    def price(self, security, when):
        if security in toy.DUMMIES or security == toy.NEW:
            return 5000
        return super().price(security, when)

    def decision(self, request):
        model, signal, account = request["model"], request["signal"], request["account"]
        assert model == self.model == account["model"] and signal == account["date"]
        assert self.own is None or account == self.own
        outgoing = self.signals.index(signal) < 2
        names = {toy.A, toy.B, toy.EXIT if outgoing else toy.NEW, *toy.DUMMIES}
        marks = {i: self.price(i, signal) for i in sorted(names | account["stock"].keys())}
        return rules.decide(dict(request, active=sorted(names), marks_cents=marks))


def synthetic(out):
    schedule = toy.windows((2, 2, 4))
    report = []
    for model, fault in [("C", None), ("E", None), ("E", "foreign_account")]:
        fixture = Coupled(model, schedule, fault)
        result = walk(model, schedule, fixture.decision, fixture.session, fixture.save)
        log = fixture.log
        checked = verify_journal(model, schedule, log, result["journal_sha256"])
        assert checked["status"] == "OK" and checked["walk_status"] == result["status"], checked
        assert all(result[k] == checked[k] for k in ("account", "decisions", "transitions", "last_common"))
        if fault:
            assert result["status"] == "STOP" and result["transitions"] == 0
            assert result["decisions"] == 1 and len(fixture.calls) == 1
        else:
            assert (result["status"], result["decisions"], result["transitions"]) == ("OK", 3, 8), result
        packets = [row for row in log if row["kind"] == "decision"]
        sessions = [row for row in log if row["kind"] == "session"]
        assert all(log[i + 1]["kind"] == ("stop" if fault else "session")
                   for i, row in enumerate(log) if row["kind"] == "decision")
        if model == "C":
            assert all(not row["packet"]["orders"] for row in packets)
            assert all(row["response"]["advance"]["account"]["cash_micro"] ==
                       row["response"]["advance"]["account"]["nav_micro"] == 100_000_000_000 for row in sessions)
        elif not fault:
            assert len(packets[0]["packet"]["orders"]) == 16
            assert any(o["required_exit"] for o in packets[2]["packet"]["orders"])
            assert toy.NEW in result["account"]["stock"] and toy.EXIT not in result["account"]["stock"]
        name = model + ("_fault" if fault else "")
        save(out / (name + ".json"), log)
        report.append(dict(test=name, status=result["status"], transitions=result["transitions"],
                           orders=[len(row["packet"]["orders"]) for row in packets],
                           terminal_micro=result["account"]["nav_micro"], issues=result["issues"]))
    save(out / "control_summary.json", report)
    print("SYNTHETIC", report)


def capital(out):
    astra = ROLES / "astra"
    evidence = astra / "output"
    old = HQ / "r59/results/astra"
    changes = []
    for line in (astra / "program.sha256").read_text().splitlines():
        digest, name = line.split()
        assert sha256((astra / name).read_bytes()).hexdigest() == digest
        if (old / name).read_bytes() != (astra / name).read_bytes():
            changes.append(name)
    cert = read(evidence / "certificates.csv")
    modes = {(i, c) for i in ("once", "separate") for c in ("exact", "binary64")}
    assert len(cert) == 28 and len({r["case"] for r in cert}) == 7
    for case in {r["case"] for r in cert}:
        part = [r for r in cert if r["case"] == case]
        assert {(r["interpolation"], r["current"]) for r in part} == modes
        for r in part:
            assert F(r["A"]) + F(3, 10000) * F(r["T"]) == 1
            assert int(r["rank"]) == 16 and r["status"] == "OK"
    for r in read(evidence / "synthetic.csv"):
        n = int(r["reductions"])
        assert F(r["b"]) == F(4 - n, 5)
        assert F(r["T"]) == F(r["a"]) + F(r["A"]) * F(r["b"])
        assert (F(r["wrong_A"]) > F(r["A"])) == (n > 0)
    archive = read(evidence / "archive.csv")
    failed = [r for r in archive if r["command"] == "13"]
    assert len(archive) == 36 and len(failed) == 4
    assert all(r["status"] == "UNKNOWN" and r["geometry"] == "mixed" for r in failed)
    plans = json.loads((evidence / "synthetic_plans.json").read_bytes())
    for r in read(evidence / "stages.csv"):
        assert r["stage"] == "OK" and r["execution"] == "NOT_RUN"
        assert r["verify_without_execution"] == "STOP" and r["reason"] == "NO_EXECUTION"
        assert r["plan_sha256"] == plans[r["case"]]["files"]["plan.json"]
    save(out / "kelly.json", dict(changed=changes, synthetic=len(cert), fifth_signal="UNKNOWN",
                                  numeric_runs=0, new_authorization="NOT_GRANTED"))


def liquidity(out):
    cash = ROLES / "sol_3/output"
    price = ROLES / "sol_4/output"
    frontier = read(cash / "frontier.csv")
    limits = read(price / "limit_order_margins.csv")
    depth = read(price / "depth_order_bounds.csv")
    orders = read(HQ / "r63/fixed/orders.csv")
    key = lambda r: (r["model"], r["signal"], r["date"], r["security_id"])
    source = {key(r): r for r in orders}
    assert len(source) == len(limits) == len(depth) == 142
    assert {key(r) for r in limits} == source.keys() == {key(r) for r in depth}
    for r in limits:
        assert all(source[key(r)][field] == r[field] for field in ("order", "fill", "close_cents", "limit_cents"))
    for r in depth:
        order = source[key(r)]
        assert r["side"] == ("sell" if int(order["order"]) < 0 else "buy")
        assert int(r["submitted_shares"]) == abs(int(order["order"]))
        assert int(r["recorded_filled_shares"]) == abs(int(order["fill"]))
    joint = read(HERE / "study/joint.csv")
    surface = {(int(r["k"]), j): int(r["max_cents"]) for r in joint
               for j in range(int(r["j_first"]), int(r["j_last"]) + 1)}
    assert len(surface) == 84 ** 2
    for k in range(84):
        bound, = [int(r["max_div_lag_sessions"]) for r in frontier if r["stage"] == "BOTH" and
                  r["scope"] == "ALL" and r["sale_lag_from"] != "FULL_HOLD" and
                  int(r["sale_lag_from"]) <= k <= int(r["sale_lag_to"])]
        assert all((surface[k, j] >= 0) == (j <= bound) for j in range(84))
    limit = min(int(r["signed_margin_cents"]) for r in limits if int(r["fill"]))
    d = max(int(r["min_matching_depth"]) for r in depth)
    assert (limit, d) == (69, 22)
    packages = read(cash / "packages.csv")
    m, = [r for r in packages if r["model"] == "M" and r["signal"] == "2020-02-28"]
    assert int(m["reserve_slack_micro"]) == int(joint[0]["slack_micro"])
    example = read(price / "local_reversal_example.csv")
    row, = [r for r in example if r["case"] == "FIRST_WHOLE_CENT_ABOVE"]
    sale, = [r for r in orders if (r["security_id"], r["date"]) == (row["security_id"], row["date"])]
    assert sale["model"] == "M" and int(sale["fill"]) < 0
    shift = int(row["common_shift_cents"])
    loss = -int(sale["fill"]) * shift * 9997
    assert int(sale["close_cents"]) - shift >= int(sale["limit_cents"])
    assert int(row["base_gap_micro"]) + loss == int(row["conditional_gap_micro"]) > 0
    after = [r for r in packages if r["model"] == "M" and r["signal"] > sale["date"]]
    slack = min(int(r[field]) for r in after for field in ("reserve_slack_micro", "execution_slack_micro"))
    assert slack > loss
    save(out / "financing.json", dict(uniform_limit_cents=limit, matching_depth=d, joint_cents=surface[0, 0],
                                      lag_pairs=len(surface), local_shift_cents=shift, loss_micro=loss,
                                      next_slack_micro=slack - loss, H_minus_M_micro=int(row["conditional_gap_micro"])))
    print("JOINT", limit, d, surface[0, 0], slack - loss)


if __name__ == "__main__":
    dest = Path(sys.argv[1])
    dest.mkdir()
    synthetic(dest)
    capital(dest)
    liquidity(dest)
