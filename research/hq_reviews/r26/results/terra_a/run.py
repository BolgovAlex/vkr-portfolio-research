#!/usr/bin/env python3
"""Проверка Terra A на фиксированных входах R25, без продолжения портфеля."""

import csv
import hashlib
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine

KIT = "research/hq_reviews/r26/inputs/kit.csv"
KIT_SHA = "d850352843d3996a2265aed5f527f535f7589aef35fa33e34739c164b48e5f3a"
R25 = "research/hq_reviews/r25/"
PILOT = R25 + "pilot/nominal/"
PACKETS_CODE = "research/hq_reviews/r22/packets.py"
PINNED = {
    PACKETS_CODE: "f8dd92f390074a0d50d26cefb2947a54945c5180584db5eb6396709edc45546f",
    PILOT + "prefix/packets.csv": "2e48f13ccf5ce8d8a3b8ab6439271e2d0c959eef3432d449b0231381bb71d37f",
    PILOT + "prefix/orders.csv": "b4bc91c00530c892f78bb179881ed15976acc4cdeb2c83125b59a875d4fca912",
    PILOT + "prefix/fills.csv": "cc2168c00b4e681e0f1c07f6669771b58e2c832755baf32f28d000a4c934c98e",
    PILOT + "full/packets.csv": "6429922c05ed01e3a9c8eb19113ff709076e8729d4b48c83255f8ab6a5a1471f",
    PILOT + "full/orders.csv": "dbf96b73b58e0f718c20748c8437eec77664aa2057845d32fdc868dcd489af50",
    PILOT + "full/fills.csv": "0eb2b72c9f9d72b345ce0403dbc4ec26dc58afacee5b8ac12013583ea4070fb3",
}
for _kind in ("prefix", "full"):
    PINNED[PILOT + _kind + "/holdings.csv"] = "bfee316f31c35adb6122fbe80aebe7405461557dbb0908147f04129ec7564ee5"
    PINNED[PILOT + _kind + "/state.csv"] = "df6b096c64a4f5fba4a8ee039313e56934f7c0514d7d9708f660feba154bb754"

TRADE = ("model", "signal", "execution", "security_id")
PRICE = ("signal", "date", "security_id")
POSITION = ("model", "signal", "security_id")
SIGNALS = {"prefix": ("2019-12-31",), "full": ("2019-12-31", "2020-01-31")}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def index(rows, columns):
    result = {}
    for row in rows:
        key = tuple(row[name] for name in columns)
        require(all(key), ("empty key", columns, key))
        require(key not in result, ("duplicate key", columns, key))
        result[key] = row
    return result


def parse_csv(raw):
    return list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


class LockedInputs:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.used = {}
        self.kit = {}
        kit = self._read(KIT, KIT_SHA)
        self.kit = {r["path"]: r["sha256"] for r in parse_csv(kit)}
        require(len(self.kit) == len(parse_csv(kit)), "duplicate kit path")

    def _read(self, rel, expected):
        path = (self.root / rel).resolve()
        require(path.is_relative_to(self.root), ("path outside root", rel))
        raw = path.read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        require(actual == expected, ("input SHA mismatch", rel, expected, actual))
        self.used[rel] = actual
        return raw

    def read(self, rel):
        expected = PINNED.get(rel) or self.kit.get(rel)
        require(expected is not None, ("input without pinned SHA", rel))
        return self._read(rel, expected)

    def rows(self, rel):
        return parse_csv(self.read(rel))


def select(rows, signals):
    return [row for row in rows if row["signal"] in signals]


def validate_inventory(holdings, states, universe, marks, signals):
    """Проверка структуры архива после независимой проверки его SHA."""
    h = index(holdings, POSITION)
    state = index(states, ("model", "signal"))
    u = index(universe, ("signal", "security_id"))
    mark = index(marks, ("signal", "security_id"))
    expected_states = {(m, s) for m in ("B", "H", "M") for s in signals}
    require(set(state) == expected_states, ("states incomplete", sorted(expected_states ^ set(state))))
    require(set(mark) == set(u), "marks and universe keys differ")
    for model, signal in sorted(expected_states):
        active = {sid for (s, sid), row in u.items() if s == signal and row["active"] == "1"}
        actual = {sid for (m, s, sid) in h if (m, s) == (model, signal)}
        require(len(active) == 16 and active <= actual, ("active holdings missing", model, signal, sorted(active - actual)))
        for sid in actual:
            row = h[(model, signal, sid)]
            shares = int(row["held_shares"])
            require(shares >= 0 and str(shares) == row["held_shares"], ("invalid holding", model, signal, sid))
            require(sid in active or shares > 0, ("inactive zero", model, signal, sid))
            require((signal, sid) in mark, ("missing mark", signal, sid))
            require(Fraction(row["mark_usd"]) == Fraction(mark[(signal, sid)]["mark_usd"]), ("mark differs", model, signal, sid))
        state_row = state[(model, signal)]
        book_value = sum((Fraction(h[(model, signal, sid)]["held_shares"]) * Fraction(h[(model, signal, sid)]["mark_usd"]) for sid in actual), Fraction(0))
        components = sum((Fraction(state_row[name]) for name in ("settled_usd", "unsettled_usd", "rights_usd")), Fraction(0))
        require(Fraction(state_row["nav_usd"]) == book_value + components, ("NAV differs", model, signal))
    require({k[:2] for k in h} == expected_states, "holding groups incomplete")
    return h, mark


def compare_fill(got, expected):
    for name in TRADE:
        require(got[name] == expected[name], ("fill key differs", name, got[name], expected[name]))
    require(int(got["archived_fill"]) == int(expected["archived_fill"]), ("fill quantity differs", tuple(got[n] for n in TRADE)))
    for name in ("fill_price_usd", "commission_usd"):
        x, y = str(got[name]), expected[name]
        require((not x and not y) or (x and y and Fraction(x) == Fraction(y)), ("fill value differs", name, tuple(got[n] for n in TRADE), x, y))


def short_example(inputs, kind, output):
    signals = SIGNALS[kind]
    prefix = PILOT + kind + "/"
    orders = inputs.rows(prefix + "orders.csv")
    packet_bytes = inputs.read(prefix + "packets.csv")
    inputs.read(PACKETS_CODE)
    # Опись и ее SHA проверяются до чтения цен и до обращения к эталонным fills
    engine.verify_packets(inputs.root, packet_bytes, PINNED[prefix + "packets.csv"], orders)
    expected_groups = {(m, s) for m in ("B", "H", "M") for s in signals}
    require({(o["model"], o["signal"]) for o in orders} == expected_groups, ("unexpected books", kind))
    require(len(orders) == (30 if kind == "prefix" else 64), ("wrong order count", kind))
    windows = index(select(inputs.rows(R25 + "inputs/windows.csv"), signals), ("signal",))
    sessions = select(inputs.rows(R25 + "inputs/sessions.csv"), signals)
    for (signal,), row in windows.items():
        days = [x["date"] for x in sessions if x["signal"] == signal]
        require(days and min(days) == row["execution"], ("next session", signal))
    holdings = select(inputs.rows(prefix + "holdings.csv"), signals)
    states = select(inputs.rows(prefix + "state.csv"), signals)
    universe = select(inputs.rows(R25 + "inputs/universe.csv"), signals)
    marks = select(inputs.rows(R25 + "results/sol_1/output/marks.csv"), signals)
    h, m = validate_inventory(holdings, states, universe, marks, signals)
    # Хеш проверяет целый файл, но в примере разбираются только строки разрешенных
    # сигналов из его зафиксированного отсортированного начала
    count = sum(int(row["known"]) for row in windows.values())
    execution_bytes = inputs.read(R25 + "results/terra_a/execution.csv")
    execution = parse_csv(b"\n".join(execution_bytes.splitlines()[:count + 1]))
    execution_index = index(execution, PRICE)
    expected_prices = {(r["signal"], windows[(r["signal"],)]["execution"], r["security_id"]) for r in universe}
    require(len(execution) == count and set(execution_index) == expected_prices, "short execution price keys incomplete")
    require(all(x["date"] == windows[(x["signal"],)]["execution"] for x in execution), "unexpected execution date")
    book = engine.PriceBook(execution)
    got = []
    for order in orders:
        key = (order["model"], order["signal"], order["security_id"])
        require(key in h, ("order holding missing", key))
        q = book.quote(order["signal"], order["execution"], order["security_id"])
        mark = m[(order["signal"], order["security_id"])]
        result = engine.execute_order(order, h[key], mark, windows[(order["signal"],)]["execution"], q, inventory_complete=True)
        require(result["status"] in ("FULL", "REJECT"), ("short example unresolved", key, result["reason"]))
        # Допуск той же отметки уже проверен по закрепленному R25-источнику
        r21_fields = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")
        r21_mark = {field: mark[field] for field in r21_fields}
        adapted = engine.execute_order(order, h[key], r21_mark, windows[(order["signal"],)]["execution"], q, inventory_complete=True, mark_verified=True)
        require(adapted == result, ("R21 mark adapter differs", key))
        got.append(result)
    # Эталон читается только после формирования всех исходов соответствующего примера
    reference = index(inputs.rows(prefix + "fills.csv"), TRADE)
    calculated = index(got, TRADE)
    indexed_orders = index(orders, TRADE)
    require(reference.keys() == calculated.keys(), ("fill coverage differs", kind))
    checks = []
    for key in sorted(calculated):
        engine.validate_observed(indexed_orders[key], reference[key])
        compare_fill(calculated[key], reference[key])
        row = dict(calculated[key])
        row["match"] = "PASS"
        row["r21_mark_adapter"] = "PASS"
        checks.append(row)
    fields = (*TRADE, "archived_fill", "fill_price_usd", "commission_usd", "status", "reason", "match", "r21_mark_adapter")
    write_csv(output / (kind + "_checks.csv"), checks, fields)
    return Counter(row["status"] for row in checks)


def price_gates(inputs, output):
    gaps = inputs.rows("research/hq_reviews/r26/inputs/gaps.csv")
    candidates = inputs.rows("research/hq_reviews/r26/inputs/candidates.csv")
    closes = inputs.rows(R25 + "results/terra_a/closes.csv")
    issues = inputs.rows(R25 + "results/terra_a/issues.csv")
    gaps_by_key = index(gaps, PRICE)
    cand_by_key = index(candidates, PRICE)
    close_by_key = index(closes, PRICE)
    issue_by_key = index(issues, PRICE)
    unknown = {k for k, row in close_by_key.items() if row["admissible"] == "UNKNOWN"}
    require(len(close_by_key) == 10319 and len(unknown) == 43, "unexpected price coverage")
    require(set(gaps_by_key) == unknown == set(issue_by_key), "gap keys differ across inputs")
    cash_keys = {k for k in unknown if close_by_key[k]["cash_failure"] == "true"}
    require(len(cash_keys) == 13 and cash_keys == set(cand_by_key), "cash candidate keys differ")
    require(all("2019-12-31" <= row["signal"] <= "2020-12-30" and "2020-01-02" <= row["date"] <= "2020-12-30" for row in gaps), "gap outside allowed period")
    book = engine.PriceBook(closes)
    scenarios = {
        "zero_no_order": (0, 0, True),
        "zero_order": (0, 1, True),
        "positive_no_order": (1, 0, True),
        "positive_order": (1, -1, True),
        "unknown_no_order": (None, 0, None),
    }
    dimensions = ("submission", "execution", "valuation", "old_rights")
    rows = []
    candidate_rows = []
    issue_rows = []
    for key in sorted(unknown):
        src, gap = close_by_key[key], gaps_by_key[key]
        require(src["reason"] == gap["reason"] == issue_by_key[key]["reason"], ("reason differs", key))
        q = book.quote(*key)
        require(q["status"] == "UNKNOWN" and q["value_usd"] is None and q["candidate_usd"] is None, ("source uncertainty changed", key))
        row = {name: value for name, value in zip(PRICE, key)}
        row.update(symbol=gap["symbol"], price_source_rows=src["source_rows"], price_source_status=src["source_status"], original_admissible=src["admissible"], reason=src["reason"], event_source_status=gap["event_status"], possible_position_context=gap["position_at_close_possible"], candidate_source_status=cand_by_key[key]["status"] if key in cand_by_key else "")
        for name, args in scenarios.items():
            decision = engine.gate(q, *args)
            row.update({name + "_" + d: decision[d] for d in dimensions})
        rows.append(row)
        issue_rows.append(dict(zip(PRICE, key), status="UNKNOWN", event_source_status=gap["event_status"], dependent_action="valuation_if_position;execution_if_order;old_rights_independent", reason=src["reason"]))
        if key in cash_keys:
            candidate_rows.append(dict(zip(PRICE, key), source_candidate_status=cand_by_key[key]["status"], confirmation="UNCONFIRMED", original_price_status="UNKNOWN", candidate_price=""))
    fields = (*PRICE, "symbol", "price_source_rows", "price_source_status", "original_admissible", "reason", "event_source_status", "possible_position_context", "candidate_source_status", *(name + "_" + d for name in scenarios for d in dimensions))
    write_csv(output / "price_gate.csv", rows, fields)
    write_csv(output / "candidate_checks.csv", candidate_rows, (*PRICE, "source_candidate_status", "confirmation", "original_price_status", "candidate_price"))
    write_csv(output / "issues.csv", issue_rows, (*PRICE, "status", "event_source_status", "dependent_action", "reason"))
    return {"total": len(closes), "unknown": len(unknown), "cash_failure": len(cash_keys), "event_source_status": dict(sorted(Counter(x["event_status"] for x in gaps).items())), "source_candidate_status": dict(sorted(Counter(x["status"] for x in candidates).items()))}


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    inputs = None
    try:
        inputs = LockedInputs(root)
        prefix = short_example(inputs, "prefix", output)
        full = short_example(inputs, "full", output)
        gaps = price_gates(inputs, output)
        summary = {"role": "terra_a", "code_status": "PASS", "source_status": "UNKNOWN", "prefix": dict(sorted(prefix.items())), "full": dict(sorted(full.items())), "price_coverage": gaps, "limitations": ["conditional close is not actual order execution", "cash candidates unconfirmed", "possible holdings are not actual holdings", "old rights require separate evidence"]}
        (output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    except Exception as exc:
        message = str(exc)
        write_csv(output / "issues.csv", [{"signal": "", "date": "", "security_id": "", "status": "STOP", "event_source_status": "", "dependent_action": "role_build", "reason": message}], (*PRICE, "status", "event_source_status", "dependent_action", "reason"))
        (output / "summary.json").write_text(json.dumps({"role": "terra_a", "code_status": "STOP", "source_status": "UNKNOWN", "reason": message}, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        raise
    finally:
        if inputs:
            hashes = [{"path": k, "sha256": v} for k, v in sorted(inputs.used.items())]
            write_csv(output / "input_hashes.csv", hashes, ("path", "sha256"))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT NEW_OUTPUT_DIRECTORY")
    main(sys.argv[1], sys.argv[2])
