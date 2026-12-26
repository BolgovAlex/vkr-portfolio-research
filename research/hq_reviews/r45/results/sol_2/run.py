"""Проверка полноты пакета R45 и фиксация остановки до чтения цен."""

import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
INPUTS = f"{HQ}/r45/inputs"
K = ("model", "signal", "account_sha256", "queue_sha256", "targets_sha256")
MODELS = ("H", "B", "M")
TICKET_KEY = ("model", "security_id")
RIGHT_ID = ("security_id", "origin", "planned_date")
PACKET_KEY = (*K, "security_id")
RIGHT_KEY = (*K, *RIGHT_ID)
REQUEST_KEY = ("security_id", "signal")
PACKET_FIELDS = (*PACKET_KEY, "held", "target", "change", "limit_cents", "reserve_usd", "required_exit", "submission")
RIGHT_FIELDS = (*RIGHT_KEY, "amount_usd", "blocks_transition", "actual_credit", "actual_available")
REQUEST_FIELDS = (*REQUEST_KEY, "order_books", "held_books", "required_books", "source_status", "price_reads")
STATUS_FIELDS = ("policy", "event_coverage", "authorization", "transition", "submission", "price_reads")
OUTPUT_FIELDS = (*K, "rows", "changes", "rights", "blocking_rights", "price_keys", "reserve_usd", *STATUS_FIELDS)
BLOCK_FIELDS = (*K, "reason", "status", "persists_after_fe", "security_id", "planned_date", "amount_usd")
BUY_WITH_FEE = Fraction("1.0003")
CONTROL_FILES = ("bounds.csv", "ledger.csv", "portfolios.csv")
ACCOUNTS = {model: f"{HQ}/r34/inputs/{model}.account.json" for model in MODELS}


def _digest(raw):
    return sha256(raw).hexdigest()


def _rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"), newline="")))


def _select(row, fields):
    return {field: row[field] for field in fields}


def _index(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if not all(key) or key in result:
            raise ValueError(f"{label} duplicate or empty key: {key}")
        result[key] = row
    return result


def _integer(value):
    if re.fullmatch(r"[+-]?[0-9]+", value) is None:
        raise ValueError(f"invalid integer: {value}")
    return int(value)


def _amount(value):
    if re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", value) is None:
        raise ValueError(f"invalid decimal USD: {value}")
    return Fraction(value)


def _usd(value):
    # Все резервы кратны 0,000001 USD при лимитах в центах
    micros = value * 1_000_000
    if micros.denominator != 1:
        raise ValueError("reserve precision")
    sign = "-" if micros < 0 else ""
    whole, remainder = divmod(abs(int(micros)), 1_000_000)
    return f"{sign}{whole}.{remainder:06d}".rstrip("0").rstrip(".")


def _verified_inputs(root):
    pins = json.loads((HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
    payload = {}
    for name, digest in pins.items():
        try:
            raw = (root / name).read_bytes()
        except OSError as exc:
            raise ValueError(f"missing input: {name}") from exc
        if _digest(raw) != digest:
            raise ValueError(f"input_hash: {name}")
        payload[name] = raw

    request = json.loads(payload[f"{INPUTS}/request.json"])
    kit = _rows(payload[f"{INPUTS}/kit.csv"])
    legacy = {row["path"]: row["sha256"] for row in kit}
    if len(kit) != 11 or len(legacy) != 11 or legacy != request["inputs"] or any(
        pins.get(name) != digest for name, digest in legacy.items()
    ):
        raise ValueError("R45 kit differs from the request")
    controls = {name: pins[f"{INPUTS}/{name}"] for name in CONTROL_FILES}
    if request["synthetic_only"] != controls or any(
        row["scope"] != "SYNTHETIC_ONLY" for name in CONTROL_FILES
        for row in _rows(payload[f"{INPUTS}/{name}"])
    ):
        raise ValueError("R44 fixture scope differs")
    if any(row["scope"] != "SYNTHETIC_ONLY" for row in _rows(payload[f"{HQ}/r44/results/sol_3/output/transfers.csv"])):
        raise ValueError("R44 transfer scope differs")

    if (
        (request["market"], request["signal"], request["boundary"], request["scope"])
        != ("US", "2020-02-28", "2020-03-02", "PREPARATION_ONLY")
        or tuple(request["models"]) != MODELS
        or tuple(request[field] for field in STATUS_FIELDS) != ("STRICT", "UNKNOWN", "NOT_GRANTED", "STOP", "STOP", 0)
        or any(request[field] != 0 for field in (
            "allowed_new_observations", "allowed_trades", "allowed_optimizations", "annual_slots_granted",
        ))
    ):
        raise ValueError("R45 request permits preparation only")
    return request, payload


def _packet_reference(tickets, terms, preflight):
    if terms.keys() != {key for key, row in tickets.items() if _integer(row["change"])}:
        raise ValueError("R43 limits do not cover the decision")
    packets = []
    for (model, sid), row in tickets.items():
        identity = _select(preflight[model,], K)
        held, target, change = (_integer(row[field]) for field in ("held", "target", "change"))
        exit_required = row["active"] == "False" and held > 0
        if (
            _select(row, K) != identity or row["submission"] != "STOP"
            or min(held, target, held + change) < 0
            or (exit_required and (target != 0 or held + change != 0))
        ):
            raise ValueError(f"R43 ticket differs: {model} {sid}")
        reserve = Fraction(0)
        limit = "NOT_APPLICABLE"
        if change:
            term = terms[model, sid]
            cents = _amount(term["limit_usd"]) * 100
            if (
                _select(term, K) != identity
                or (term["trade_side"], _integer(term["quantity"]))
                != ("BUY" if change > 0 else "SELL", abs(change))
                or cents.denominator != 1 or cents <= 0
                or (term["actual_depth"], term["actual_execution"]) != ("UNKNOWN", "UNKNOWN")
            ):
                raise ValueError(f"R43 limit differs: {model} {sid}")
            limit = str(int(cents))
            if change > 0:
                reserve = change * cents * BUY_WITH_FEE / 100
        packets.append(dict(
            **identity, security_id=sid, held=str(held), target=str(target), change=str(change),
            limit_cents=limit, reserve_usd=_usd(reserve),
            required_exit="YES" if exit_required else "NO", submission="STOP",
        ))
    return packets


def _right_reference(legacy, registry, accounts, preflight, boundary):
    before = {
        (model, row["security_id"], row["origin"], row["planned"]): Fraction(row["amount"])
        for model, account in accounts.items() for row in account["rights"]
    }
    if before.keys() != legacy.keys() or before.keys() != registry.keys():
        raise ValueError("R45 rights keys differ from the accounts or registry")
    rights = []
    for key, amount in before.items():
        model, sid, _, planned = key
        old, prior = legacy[key], registry[key]
        identity = _select(preflight[model,], K)
        blocks = old["action"] == "STOP"
        if (
            _select(old, K) != identity or amount != _amount(old["amount_usd"])
            or amount != _amount(prior["amount_usd"]) or prior["status_at_2020_02_28"] != "OPEN"
            or old["action"] not in ("STOP", "PRESERVE")
            or (old["actual_credit"], old["actual_available"]) != ("UNKNOWN", "UNKNOWN")
            or (blocks and (prior["planned_session"] != "NO" or planned > boundary))
        ):
            raise ValueError(f"R45 right differs: {model} {sid}")
        rights.append(dict(
            **identity, **_select(old, (*RIGHT_ID, "amount_usd")),
            blocks_transition="YES" if blocks else "NO", actual_credit="UNKNOWN", actual_available="UNKNOWN",
        ))
    return rights


def _books_text(books):
    return "|".join(sorted(books)) if books else "NONE"


def _request_reference(packets, conditions, signal):
    orders, held = defaultdict(set), defaultdict(set)
    for row in packets:
        sid, model = row["security_id"], row["model"]
        if _integer(row["change"]):
            orders[sid].add(model)
        if _integer(row["held"]) > 0:
            held[sid].add(model)
    if conditions.keys() != {(sid,) for sid in orders.keys() | held.keys()}:
        raise ValueError("R44 price dependencies differ from the decision")
    requests = []
    for sid, in sorted(conditions):
        condition = conditions[sid,]
        order_books = _books_text(orders[sid])
        required_books = _books_text(orders[sid] | held[sid])
        if (
            (condition["order_books"], condition["valuation_or_order_books"]) != (order_books, required_books)
            or (condition["price_reads"], condition["submission"]) != ("0", "STOP")
        ):
            raise ValueError(f"R44 price dependencies differ: {sid}")
        requests.append(dict(
            security_id=sid, signal=signal, order_books=order_books, held_books=_books_text(held[sid]),
            required_books=required_books, source_status="NOT_REQUESTED", price_reads="0",
        ))
    return requests


@dataclass(frozen=True)
class Reference:
    request: dict
    preflight: dict
    packets: list
    rights: list
    requests: list


def _reference(root):
    request, content = _verified_inputs(root)
    preflight = _index(_rows(content[f"{HQ}/r44/inputs/preflight.csv"]), ("model",), "R44 preflight")
    if preflight.keys() != {(m,) for m in MODELS}:
        raise ValueError("R44 preflight book coverage differs")
    tickets = _index(_rows(content[f"{HQ}/r43/inputs/tickets.csv"]), TICKET_KEY, "R43 tickets")
    terms = _index(_rows(content[f"{HQ}/r43/results/sol_4/output/prices.csv"]), TICKET_KEY, "R43 terms")
    packets = _packet_reference(tickets, terms, preflight)
    accounts = {model: json.loads(content[name]) for model, name in ACCOUNTS.items()}
    for model, name in ACCOUNTS.items():
        account, boundary = accounts[model], preflight[model,]
        rows = [row for row in packets if row["model"] == model]
        holdings = {row["security_id"]: _integer(row["held"]) for row in rows if _integer(row["held"])}
        reserve = sum(_amount(row["reserve_usd"]) for row in rows)
        if (
            (account["model"], account["as_of"], boundary["signal"]) != (model, request["signal"], request["signal"])
            or boundary["account_sha256"] != _digest(content[name])
            or _select(boundary, ("transition", "submission", "price_reads"))
            != {field: str(request[field]) for field in ("transition", "submission", "price_reads")}
            or holdings != dict(account["positions"])
            or len(rows) != _integer(boundary["rows"])
            or sum(bool(_integer(row["change"])) for row in rows) != _integer(boundary["nonzero"])
            or reserve != _amount(boundary["reserve_usd"])
            or Fraction(account["cash"]) - reserve != _amount(boundary["unused_usd"])
        ):
            raise ValueError(f"opening account differs: {model}")

    legacy_key = ("model", *RIGHT_ID)
    legacy = _index(_rows(content[f"{HQ}/r43/results/sol_3/output/rights.csv"]), legacy_key, "R43 rights")
    registry = _index(_rows(content[f"{HQ}/r34/results/terra_b/output/prior.csv"]), legacy_key, "R34 register")
    rights = _right_reference(legacy, registry, accounts, preflight, request["boundary"])
    conditions = _index(_rows(content[f"{HQ}/r44/inputs/conditions.csv"]), ("security_id",), "R44 conditions")
    return Reference(request, preflight, packets, rights, _request_reference(packets, conditions, request["signal"]))


def _accept(rows, reference, fields, keys, label):
    allowed = set(fields)
    snapshots = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{label} row must be a dict")
        snapshot = row.copy()
        if snapshot.keys() != allowed or any(not isinstance(value, str) for value in snapshot.values()):
            raise ValueError(f"{label} row has invalid fields")
        snapshots.append(snapshot)
    received = _index(snapshots, keys, label)
    expected = _index(reference, keys, f"{label} reference")
    if received.keys() != expected.keys():
        missing = len(expected.keys() - received.keys())
        extra = len(received.keys() - expected.keys())
        raise ValueError(f"{label} keys: missing={missing}, extra={extra}")

    value_fields = [field for field in fields if field not in keys]
    for key, row in received.items():
        for field in value_fields:
            value, target = row[field], expected[key][field]
            if field.endswith("_usd"):
                matches = _amount(value) == _amount(target)
            elif field in ("held", "target", "change", "price_reads") or (
                field == "limit_cents" and target != "NOT_APPLICABLE"
            ):
                matches = _integer(value) == _integer(target)
            else:
                matches = value == target
            if not matches:
                raise ValueError(f"{label} {field} differs: {key}")
    return list(received.values())


def _project(reference, packets, rights, requests):
    request = reference.request
    decisions, blockers = [], []
    for model in MODELS:
        boundary = reference.preflight[model,]
        identity = _select(boundary, K)
        book_packets = [row for row in packets if row["model"] == model]
        book_rights = [row for row in rights if row["model"] == model]
        book_blocks = [row for row in book_rights if row["blocks_transition"] == "YES"]
        if len(book_rights) != _integer(boundary["open_rights"]) or len(book_blocks) != _integer(boundary["blocking_rights"]):
            raise ValueError(f"rights counts differ: {model}")
        prices = sum(model in row["required_books"].split("|") for row in requests)
        decisions.append(dict(
            **identity, rows=str(len(book_packets)),
            changes=str(sum(bool(_integer(row["change"])) for row in book_packets)),
            rights=str(len(book_rights)), blocking_rights=str(len(book_blocks)), price_keys=str(prices),
            reserve_usd=_usd(sum(_amount(row["reserve_usd"]) for row in book_packets)),
            **{field: str(request[field]) for field in STATUS_FIELDS},
        ))
        for row in sorted(book_blocks, key=lambda row: tuple(row[field] for field in RIGHT_ID)):
            blockers.append(dict(
                **identity, reason="FE_NONSESSION", status="STOP", persists_after_fe="NO",
                **_select(row, ("security_id", "planned_date")), amount_usd=_usd(_amount(row["amount_usd"])),
            ))
        for reason, field in (
            ("EVENT_COVERAGE", "event_coverage"),
            ("AUTHORIZATION", "authorization"),
            ("NEW_OBSERVATION_BUDGET", "allowed_new_observations"),
        ):
            blockers.append(dict(
                **identity, reason=reason, status=str(request[field]), persists_after_fe="YES",
                **dict.fromkeys(("security_id", "planned_date", "amount_usd"), "NOT_APPLICABLE"),
            ))
    return decisions, blockers


def _check(reference, packets, rights, requests):
    packets = _accept(packets, reference.packets, PACKET_FIELDS, PACKET_KEY, "packets")
    rights = _accept(rights, reference.rights, RIGHT_FIELDS, RIGHT_KEY, "rights")
    requests = _accept(requests, reference.requests, REQUEST_FIELDS, REQUEST_KEY, "requests")
    return _project(reference, packets, rights, requests)


def decide(root: Path, packets: list[dict[str, str]], rights: list[dict[str, str]],
           requests: list[dict[str, str]]) -> list[dict[str, str]]:
    """Сверить полный пакет до выдачи трех решений об остановке."""
    decisions, _ = _check(_reference(root), packets, rights, requests)
    return decisions


def run(root, output):
    reference = _reference(root)
    decisions, blockers = _check(reference, reference.packets, reference.rights, reference.requests)
    output.mkdir(parents=True, exist_ok=False)
    digests = []
    for name, fields, rows in (
        ("decision.csv", OUTPUT_FIELDS, decisions),
        ("blockers.csv", BLOCK_FIELDS, blockers),
    ):
        path = output / name
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        digests.append(f"{_digest(path.read_bytes())}  {name}\n")
    (output / "output.sha256").write_text("".join(digests), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
