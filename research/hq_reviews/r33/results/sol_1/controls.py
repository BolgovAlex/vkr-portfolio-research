"""Авторская сверка порогов за 19 дат и передача изолированных входов"""

from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
from typing import TYPE_CHECKING

from .intake import prepare
from .limits import day_prices, required_nav
from .sources import (
    FIRST, HQ, LAST, MODE, R30_SOL2, R33, Refusal, digest, document, encode, require, verify,
)


if TYPE_CHECKING:
    from research.hq_reviews.r26.results.sol_2.month_ledger import State
    from research.hq_reviews.r30.results.sol_2.bridge import Handoff

LIMIT_FIELDS = ("path", "model", "slot", "signal", "date", "scope", "authorization", "positions",
                "equity_usd", "nav_80_usd", "nav_10_usd", "min_nav_usd", "tightest_security_ids",
                "account_sha256", "source_sha256", "prices_sha256", "status", "reason", "last_accepted_date")
INTAKE_FIELDS = ("case", "scope", "model", "signal", "slot", "status", "key", "reason",
                 "last_accepted_date", "account_sha256", "snapshot_sha256", "inventory_sha256",
                 "bound_sha256", "packet_lock_sha256", "forecast_sha256", "authorization")


@dataclass(frozen=True)
class Opening:
    model: str
    slot: str
    signal: str
    state: State
    nav_usd: str
    account_sha256: str


def openings(inputs):
    february = inputs.february
    folder = inputs.root/R33/"inputs"
    balances = inputs.r29.rows(inputs.read(f"{R33}/inputs/balances.csv"))
    results = []
    for model in ("H", "B", "M"):
        key = model, FIRST
        snapshot = inputs.read(f"{R33}/inputs/{model}.account.json")
        queue = inputs.read(f"{R33}/inputs/{model}.queue.json")
        pair, pin = february.load(model, folder)
        require(pair.account == snapshot and pair.queue == queue, key, "загружена другая стартовая пара")
        row, = (r for r in balances if r["model"] == model and r["through"] == FIRST)
        verify(pair.account, row["account_sha256"], key, "начального счета")
        verify(pair.queue, row["queue_sha256"], key, "начальной очереди")
        slot = inputs.schedule[pin.slot]
        require((pin.path, pin.model, pin.signal, pin.slot, pin.date) ==
                (slot["path"], model, row["signal"], row["slot"], FIRST)
                and (slot["execution"], slot["end"], row["scope"]) == (FIRST, LAST, "FIXED_PACKET"),
                key, "начальный счет другого окна")
        state = inputs.ledger.restore(document(pair.account, key, "начального счета"), None)
        require((state.model, state.as_of, state.mode) == (model, FIRST, MODE), key, "снимок другой книги, даты или конвенции")
        results.append(Opening(model, slot["slot"], slot["signal"], state, row["nav_usd"], pin.account_sha256))
    return results


def limits(inputs, books):
    for path in (f"{HQ}/r25/inputs/sessions.csv", f"{HQ}/r25/results/terra_a/closes.csv",
                 f"{HQ}/r25/results/terra_b/final/events.csv", f"{R33}/inputs/kit.csv"):
        inputs.read(path)
    rows = inputs.r29.rows(inputs.read(f"{R33}/inputs/february.csv"))
    dates = [r["date"] for r in rows]
    require(dates == sorted(set(dates)) and len(dates) == 19 and dates[0] == FIRST and dates[-1] == LAST,
            ("dates",), "другая опись 19 дат")
    failed = set()
    last = {b.model: FIRST for b in books}
    earliest = None
    for (date, source, prices), pin in zip(inputs.february.documents(), rows, strict=True):
        try:
            marks = day_prices(date, source, prices, pin)
        except Refusal as error:
            error.last_accepted_date = min(last.values())
            raise
        for book in books:
            if book.model in failed:
                continue
            key = "nominal", book.model, date
            record = dict(path="nominal", model=book.model, slot=book.slot, signal=book.signal, date=date,
                          scope=pin["role"], authorization="NOT_GRANTED", positions=len(book.state.positions),
                          equity_usd="", nav_80_usd="", nav_10_usd="", min_nav_usd="", tightest_security_ids="",
                          account_sha256=book.account_sha256, source_sha256=pin["source_sha256"], prices_sha256=pin["prices_sha256"],
                          reason="", last_accepted_date=last[book.model])
            try:
                result = required_nav(book.state.positions, marks, key=key)
                if date == FIRST:
                    measured = inputs.ledger.measure(book.state, marks)
                    require(measured.nav == Fraction(book.nav_usd), key, "начальная стоимость не совпала с контролем")
            except Refusal as error:
                failed.add(book.model)
                error.last_accepted_date = last[book.model]
                if earliest is None:
                    earliest = error
                yield dict(record, status=error.status, reason=str(error))
                continue
            last[book.model] = date
            text = inputs.ledger.text
            yield dict(record, equity_usd=text(result.equity), nav_80_usd=text(result.total_nav),
                       nav_10_usd=text(result.single_nav), min_nav_usd=text(result.minimum_nav),
                       tightest_security_ids=encode(list(result.tightest)).decode(), status="PASS", last_accepted_date=date)
    if earliest is not None:
        raise earliest


@dataclass(frozen=True)
class Request:
    slot: dict
    handoff: Handoff
    account_bytes: bytes
    account_sha256: str | None
    inventory_sha256: str

    def params(self):
        return dict(next_slot=self.slot, handoff=self.handoff, account_bytes=self.account_bytes,
                    account_sha256=self.account_sha256, inventory_sha256=self.inventory_sha256)


def artificial(inputs, number):
    """Искусственное закрытие и Handoff из опубликованных типов и сериализации"""
    inputs.february
    bridge = inputs.module(f"{R30_SOL2}/bridge.py", f"{R30_SOL2}/pinned.py",
                           f"{HQ}/r27/results/sol_2/window.py", f"{HQ}/r28/results/sol_2/assembly.py")
    slot = inputs.schedule[str(number)]
    sources = inputs.r29.Sources(inputs.root)
    old, inherited = sources.prior()
    _, catalog = inherited.catalog()
    signal = bridge.r27.SignalData(**old.window_inputs(catalog, LAST))
    quote = next(row for row in signal.marks if row["active"] == "1" and row["admission"] == "CONDITIONAL")
    sid = quote["security_id"]
    prices = {sid: Fraction(quote["mark_usd"])}
    state = inputs.ledger.initial(slot["model"], LAST, MODE, Fraction(42500 + number), {sid: number-6})
    right = inputs.ledger.Right(security_id=sid, origin="2020-02-20", planned="2020-03-16", amount=Fraction(37, 100))
    state = replace(state, rights=(right,))
    value = inputs.ledger.measure(state, prices)
    decision = bridge.r27.decision_input(state, value, signal, prices)
    inventory = bridge.assembly.inventory_bytes(decision, slot["forecast_sha256"])
    snapshot = inputs.ledger.snapshot(state)
    raw = bridge.encode(snapshot)
    previous = dict(slot=inputs.schedule[slot["previous_slot"]], snapshot_sha256=snapshot["sha256"],
                    inventory_sha256=digest(inventory))
    handoff = bridge.Handoff(previous, decision, inventory)
    return Request(slot, handoff, raw, digest(raw), previous["inventory_sha256"])


def _observe(inputs, name, request, status, message=""):
    params = request.params()
    slot = params["next_slot"]
    handoff = params["handoff"]
    record = dict(case=name, scope="SYNTHETIC_ISOLATED", model=slot["model"], signal=slot["signal"], slot=slot["slot"],
                  status=status, key="", reason="", last_accepted_date="", authorization="NOT_GRANTED",
                  account_sha256=request.account_sha256 or "", snapshot_sha256=handoff.previous["snapshot_sha256"],
                  inventory_sha256=request.inventory_sha256 or "", bound_sha256="", packet_lock_sha256="", forecast_sha256="")
    try:
        packet = prepare(inputs.root, **params)
    except Refusal as error:
        require(error.status == status and message in str(error), ("intake", name), str(error))
        record.update(reason=str(error), key="/".join(map(str, error.key)), last_accepted_date=error.last_accepted_date)
        return record
    require(status == "PASS", ("intake", name), "ожидался отказ")
    require(packet.inventory == handoff.inventory and packet.inventory_sha256 == request.inventory_sha256,
            ("intake", name), "изменилась опись OWN")
    record.update(bound_sha256=packet.inventory_sha256, packet_lock_sha256=digest(packet.packet.lock),
                  forecast_sha256=digest(packet.packet.files["forecast.json"]), last_accepted_date=slot["signal"])
    return record


def intake_examples(inputs):
    h, b, m = (artificial(inputs, n) for n in (7, 8, 9))
    for sample in (h, b, m):
        yield _observe(inputs, "own_input", sample, "PASS")
    yield _observe(inputs, "different_account_file", replace(h, account_bytes=b.account_bytes), "STOP",
                   "байтов закрытого счета")
    yield _observe(inputs, "different_inner_snapshot", replace(h, account_bytes=b.account_bytes,
                   account_sha256=b.account_sha256), "STOP", "snapshot_hash_mismatch")
    wrong_book = dict(h.handoff.previous, snapshot_sha256=b.handoff.previous["snapshot_sha256"])
    yield _observe(inputs, "different_book", replace(h, account_bytes=b.account_bytes, account_sha256=b.account_sha256,
                   handoff=replace(h.handoff, previous=wrong_book)), "STOP", "другой книги")
    value = h.handoff.decision
    incorrect = replace(value, state=dict(value.state, nav_usd=inputs.ledger.text(Fraction(value.state["nav_usd"])+1)))
    yield _observe(inputs, "valuation_under_old_inventory", replace(h, handoff=replace(h.handoff, decision=incorrect)),
                   "STOP", "nav_usd не совпадает")
    prior = dict(h.handoff.previous, slot=inputs.schedule["40"])
    yield _observe(inputs, "other_path", replace(h, handoff=replace(h.handoff, previous=prior)), "STOP", "предыдущий слот")
    yield _observe(inputs, "missing_external_account_sha256", replace(h, account_sha256=None), "UNKNOWN", "закрытого счета")
