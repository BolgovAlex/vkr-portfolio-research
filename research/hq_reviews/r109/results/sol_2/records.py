"""Датированные срезы сохраненных журналов."""

import csv
import gzip
from itertools import groupby


LEDGER_FIELDS = (
    "model", "budget", "step", "nav", "opening", "initial_reserve", "conditional_reserve", "reserve",
    "action", "gate", "required", "confirmed", "orders", "fills", "gross", "mark_value", "fee", "slippage",
    "earned", "revaluation", "paid", "sales", "cash", "claims", "nav_after", "guarantee80", "guarantee10",
    "old80", "old10", "before_rights80", "before_rights10", "trade80", "trade10", "close80", "close10",
)
ORDER_FIELDS = (
    "model", "budget", "step", "key", "active", "selected", "mark", "old", "target", "initial", "limit",
    "required", "conditional", "sent", "price", "filled", "after", "close", "units", "dividend", "sale",
)


def _rank(audit, key):
    return audit.MODELS.index(key[0]), audit.BUDGETS.index(key[1]), key[2]


def _prefix(audit, line, source):
    prefix = line.split(",", 3)
    if len(prefix) != 4:
        audit.fail(f"{source}/key")
    return audit.heading(dict(zip(("model", "budget", "step"), prefix[:3])))


def _bounded(stream, ceiling, audit, source):
    while True:
        prefix = []
        commas = 0
        while commas < 3:
            char = stream.read(1)
            if not char and not prefix:
                return
            if char in ("", "\r", "\n"):
                audit.fail(f"{source}/key")
            prefix.append(char)
            commas += int(char == ",")
        beginning = "".join(prefix)
        key = _prefix(audit, beginning, source)
        if _rank(audit, key) > ceiling:
            return
        yield key, beginning + stream.readline()


def rows(path, fields, audit, wanted=None):
    """Проверить ключ границы до разбора полей, вне среза читать только ключи."""
    opener = gzip.open if path.suffix == ".gz" else open
    ceiling = _rank(audit, max(wanted, key=lambda key: _rank(audit, key))) if wanted else None
    try:
        with opener(path, "rt", encoding="utf-8", newline="") as stream:
            header_line = stream.readline()
            if not header_line:
                audit.fail(f"{path.name}/fields", "UNKNOWN")
            header = next(csv.reader([header_line]))
            audit.same(tuple(header), fields, f"{path.name}/fields")
            source = ((_prefix(audit, line, path.name), line) for line in stream) if ceiling is None else (
                _bounded(stream, ceiling, audit, path.name)
            )
            previous = None
            for key, line in source:
                rank = _rank(audit, key)
                if previous is not None and rank < previous:
                    audit.fail(f"{path.name}/{audit.location(key)}/order")
                previous = rank
                if wanted is not None and key not in wanted:
                    continue
                values = next(csv.reader([line], strict=True))
                audit.same(len(values), len(fields), f"{path.name}/{audit.location(key)}/fields")
                yield key, dict(zip(fields, values))
    except FileNotFoundError:
        audit.fail(path.name, "UNKNOWN")
    except csv.Error as error:
        raise ValueError(f"STOP {path.name}/csv") from error


def _window(shared, audit, key):
    model, budget, step = key
    wanted = {key, (model, budget, step - 1)} if step else {key}
    ledger = {}
    detail = {}
    for ident, row in rows(shared / "ledger.csv", LEDGER_FIELDS, audit, wanted):
        if ident in ledger:
            audit.fail(f"ledger/{audit.location(ident)}/duplicate")
        ledger[ident] = row
    for ident, row in rows(shared / "orders.csv.gz", ORDER_FIELDS, audit, wanted):
        detail.setdefault(ident, []).append(row)
    for ident in sorted(wanted):
        if ident not in ledger:
            audit.fail(f"ledger/{audit.location(ident)}", "UNKNOWN")
        if ident not in detail:
            audit.fail(f"orders/{audit.location(ident)}", "UNKNOWN")
    return ledger, detail


def read_step(shared, key, audit):
    ledger, detail = _window(shared, audit, key)
    model, budget, step = key
    plan = audit.plan_view(ledger[key], detail[key])
    previous = None
    if step:
        prior = model, budget, step - 1
        previous = audit.audit_transition(ledger[prior], detail[prior])
    link = audit.check_link(plan, previous)
    posted = audit.audit_transition(ledger[key], detail[key], plan)
    return dict(model=model, budget=budget, step=step, scope="TEST", money_unit="microUSD", price_unit="cent",
                plan={**plan, **link}, result=posted, next=audit.next_account(step, posted))


def _required(iterator, key, audit, source):
    entry = next(iterator, None)
    if entry is None:
        raise ValueError(f"UNKNOWN {source}/{audit.location(key)}")
    found, values = entry
    if found != key:
        if _rank(audit, found) < _rank(audit, key):
            audit.fail(f"{source}/{audit.location(found)}/extra")
        audit.fail(f"{source}/{audit.location(key)}", "UNKNOWN")
    return values


def transitions(shared, audit):
    """Сверить опубликованные строки и передать установленный остаток соседу."""
    ledger = rows(shared / "ledger.csv", LEDGER_FIELDS, audit)
    details = rows(shared / "orders.csv.gz", ORDER_FIELDS, audit)
    groups = groupby(details, key=lambda row: row[0])
    for model in audit.MODELS:
        for budget in audit.BUDGETS:
            previous = None
            for step in range(audit.LAST + 1):
                key = model, budget, step
                summary = _required(ledger, key, audit, "ledger")
                items = [row for _, row in _required(groups, key, audit, "orders")]
                plan = audit.plan_view(summary, items)
                link = audit.check_link(plan, previous)
                posted = audit.audit_transition(summary, items, plan)
                yield key, plan, posted, link
                previous = posted
    for source, iterator in (("ledger", ledger), ("orders", groups)):
        item = next(iterator, None)
        if item is not None:
            audit.fail(f"{source}/{audit.location(item[0])}/extra")
