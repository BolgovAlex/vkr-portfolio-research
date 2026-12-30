"""Проверка 36 сохраненных пакетов без таблицы исполнений"""

import argparse
import csv
import json
import sys
from hashlib import sha256
from pathlib import Path


BASE = Path("research/hq_reviews/r121")
REVISION = "cc4eafe8986c973953b151d8acfbf084f313505e"
MANIFEST_SHA = "ccd70f1f1a886f74f61b7e371feab2cd70963e47147382366dfe69f76272f97e"
FOCUS = "2020-11-30"
T_ISSUE, T_ORIGIN = "3", "2020-10-08"
TABLES = {
    "calendar": "model,date",
    "batches": "model,signal,execution,lines,reserve_micro",
    "controls": "model,date,stock_micro,rights_micro,earned_micro,paid_micro,nav_micro,cash_micro,pending_micro,"
                "price_micro,cost_micro,turnover_micro",
    "lot_controls": "model,date,issue,prior,current,prior_cents,close_cents",
    "submitted": "model,signal,execution,issue,held,sent,limit_cents,required_exit",
    "entries": "model,issue,origin,date,kind,amount_micro",
}


def verify_inputs(root):
    manifest = (root / BASE / "sol_1.sha256").read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST_SHA:
        raise ValueError("STOP: опись Sol 1 расходится с закрепленным входом")
    hashes = {}
    for line in manifest.decode("utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        if sha256((root / relative).read_bytes()).hexdigest() != expected:
            raise ValueError(f"STOP: контрольная сумма не совпадает для {relative}")
        hashes[relative] = expected
    return hashes


def _read(shared, name):
    with (shared / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != TABLES[name].split(","):
            raise ValueError(f"STOP: заголовок {name} расходится с контрактом")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"STOP: нарушена форма строки {name} {reader.line_num}")
            yield row


def _insert(index, key, value, source):
    if key in index:
        raise ValueError(f"STOP: повтор ключа {source} {key}")
    index[key] = value


def _next_session(shared, models, iso_day):
    calendar = {model: set() for model in models}
    for row in _read(shared, "calendar"):
        model, day = row["model"], iso_day(row["date"], "calendar.date")
        if model not in calendar or day in calendar[model]:
            raise ValueError(f"STOP: конфликт календаря {model}/{day}")
        calendar[model].add(day)
    next_day = {}
    for model, days in calendar.items():
        ordered = sorted(days)
        if len(ordered) != 253 or ordered[0] != "2019-12-31" or ordered[-1] != "2020-12-30":
            raise ValueError(f"STOP: неполный календарь книги {model}")
        next_day.update({(model, signal): execution for signal, execution in zip(ordered, ordered[1:])})
    return next_day


def _states(shared, keys, integer):
    states, context = {}, {}
    for row in _read(shared, "controls"):
        key = row["model"], row["date"]
        if key in keys:
            state = dict(model=key[0], date=key[1], positions={},
                         known_cash_micro=integer(row["cash_micro"], "controls.cash_micro"), cash_unknown=False)
            _insert(states, key, state, "controls")
            context[key] = dict(pending_micro=integer(row["pending_micro"], "controls.pending_micro"),
                                rights_micro=integer(row["rights_micro"], "controls.rights_micro"))
    if set(states) != keys:
        raise ValueError("STOP: для части сигналов отсутствует состояние controls")
    seen = set()
    for row in _read(shared, "lot_controls"):
        key = row["model"], row["date"]
        if key not in states:
            continue
        issue = row["issue"]
        if (*key, issue) in seen:
            raise ValueError(f"STOP: повтор остатка lot_controls {key}/{issue}")
        seen.add((*key, issue))
        held = integer(row["current"], "lot_controls.current")
        if held < 0:
            raise ValueError(f"STOP: отрицательный остаток lot_controls {key}/{issue}")
        if held:
            states[key]["positions"][issue] = held
    return states, context


def _t_paid(shared, by, integer, iso_day):
    paid = {}
    for row in _read(shared, "entries"):
        if (row["issue"], row["origin"], row["kind"]) != (T_ISSUE, T_ORIGIN, "paid"):
            continue
        paid_date = iso_day(row["date"], "entries.date")
        if paid_date > by:
            continue
        amount = integer(row["amount_micro"], "entries.amount_micro")
        if paid_date < T_ORIGIN or amount < 0:
            raise ValueError("STOP: платеж T противоречит дате права или знаку")
        _insert(paid, row["model"], (paid_date, amount), "датированные погашения T")
    return paid


def calculate(root):
    from api import MODELS, integer, iso_day, packet

    hashes = verify_inputs(root)
    shared = root / BASE / "shared"
    calendar = _next_session(shared, MODELS, iso_day)
    batches, orders = {}, {}
    for row in _read(shared, "batches"):
        key = row["model"], row["signal"]
        if calendar.get(key) != row["execution"]:
            raise ValueError(f"STOP: пакет {key} не совпадает со следующей сессией")
        _insert(batches, key, row, "batches")
        orders[key] = []
    if len(batches) != 36 or any(sum(key[0] == model for key in batches) != 12 for model in MODELS):
        raise ValueError("STOP: расходится число пакетов по книгам")
    for row in _read(shared, "submitted"):
        key = row["model"], row["signal"]
        if key not in orders or batches[key]["execution"] != row["execution"]:
            raise ValueError(f"STOP: у подачи нет плановой сессии пакета {key}")
        orders[key].append(row)
    if sum(map(len, orders.values())) != 431:
        raise ValueError("STOP: расходится число подач")
    states, context = _states(shared, set(batches), integer)
    packets, lots = [], []
    saved_results = {}
    for key in sorted(orders, key=lambda group: (group[1], MODELS.index(group[0]))):
        state, rows, batch = states[key], orders[key], batches[key]
        result = packet(state, rows)
        saved_results[key] = result
        expected = integer(batch["reserve_micro"], "batches.reserve_micro")
        if result["lines"] != integer(batch["lines"], "batches.lines") or result["reserve_micro"] != expected:
            raise ValueError(f"STOP: пакет {key} расходится с числом подач или резервом batches")
        changes = {row["issue"]: int(row["sent"]) for row in rows}
        held = state["positions"]
        post = result["post_if_all"]
        packets.append(dict(
            model=key[0], signal=key[1], execution=batch["execution"], lines=result["lines"],
            buys=sum(change > 0 for change in changes.values()), sells=sum(change < 0 for change in changes.values()),
            required_exits=sum(row["required_exit"] == "True" for row in rows),
            held_lines=len(held), unchanged_without_order=len(held.keys() - changes.keys()),
            reserve_micro=result["reserve_micro"], reference_reserve_micro=expected,
            reserve_difference_micro=result["reserve_micro"] - expected,
            known_cash_micro=state["known_cash_micro"], **context[key],
            known_margin_micro=result["known_margin_micro"], coverage=result["coverage"],
        ))
        for issue in sorted(held.keys() | changes.keys()):
            lots.append(dict(model=key[0], signal=key[1], issue=issue, has_order=issue in changes,
                             held=held.get(issue, 0), sent=changes.get(issue, 0), post_if_all=post.get(issue, 0)))

    scenario = _focus(shared, states, orders, saved_results, MODELS, packet, integer, iso_day)
    receipt = dict(
        status="OK", role="sol_1", revision=REVISION, manifest_sha256=MANIFEST_SHA, input_sha256=hashes,
        packets=len(packets), submissions=sum(record["lines"] for record in packets),
        buys=sum(record["buys"] for record in packets), sells=sum(record["sells"] for record in packets),
        required_exits=sum(record["required_exits"] for record in packets),
        reserve_matches=sum(record["reserve_difference_micro"] == 0 for record in packets),
        preserved_positions_without_orders=sum(record["unchanged_without_order"] for record in packets),
        archived_covered=sum(record["coverage"] == "COVERED" for record in packets),
        focus=scenario,
        limits={
            "new_submission": "STOP", "new_portfolio_run": "STOP",
            "actual_t_credit": "UNKNOWN", "real_broker_cash": "UNKNOWN",
            "post_if_all": "Условные лоты при полном исполнении, только для проверки пакета",
        },
    )
    return (packets, lots, scenario), receipt


def _focus(shared, states, orders, saved_results, models, packet, integer, iso_day):
    recorded = _t_paid(shared, FOCUS, integer, iso_day)
    if set(recorded) != set(models):
        raise ValueError("STOP: нет отдельной исторической проводки T для каждой книги")
    if any(paid_date <= "2020-10-30" for paid_date, _ in recorded.values()):
        raise ValueError("STOP: исторический платеж T возник до контрольного октябрьского сигнала")
    output = []
    for model in models:
        key = model, FOCUS
        state, rows, original = states[key], orders[key], saved_results[key]
        paid_date, amount = recorded[model]
        after = state["known_cash_micro"] - amount
        no_credit = packet(dict(state, known_cash_micro=after), rows)
        unconfirmed = packet(dict(state, known_cash_micro=after, cash_unknown=True), rows)
        output.append(dict(
            model=model, signal=FOCUS, issue=T_ISSUE, origin=T_ORIGIN, recorded_paid_date=paid_date,
            recorded_paid_micro=amount, original_cash_micro=state["known_cash_micro"],
            reserve_micro=original["reserve_micro"], original_margin_micro=original["known_margin_micro"],
            known_cash_without_t_micro=after, known_margin_without_t_micro=no_credit["known_margin_micro"],
            coverage_if_credit_excluded=no_credit["coverage"], coverage_if_credit_unconfirmed=unconfirmed["coverage"],
        ))
    return output


def write_result(root, output):
    from report import section

    tables, receipt = calculate(root)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in zip(("packets.csv", "conditional_lots.csv", "t_sensitivity.csv"), tables, strict=True):
        with (output / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (output / "summary.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (output / "section.md").write_text(section(tables, receipt), encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        write_result(args.root, args.output)
    finally:
        sys.path.pop(0)


if __name__ == "__main__":
    main()
