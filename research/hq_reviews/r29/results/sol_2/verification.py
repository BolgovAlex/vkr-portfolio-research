"""Контроль сохраненного префикса и отдельных искусственных счетов"""

from collections import Counter
from dataclasses import replace
import json

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window as r27
from research.hq_reviews.r28.results.sol_2 import verification as r28
from research.hq_reviews.r28.results.terra_b import r28_terra_b as producer, run as fixture

from . import pinned
from .consumption import consume_window
from .fixtures import DTE, JUNE, MARCH, MRK, PFE, PFE_DAY, VRSK, Sample, encode, event, sha


R28 = pinned.HQ / "r28"
GATE_OUT = R28 / "results/terra_b/output"
PFE_RIGHT = GATE_OUT / "pfe_zero_right.csv"
SOURCE_EVENTS = pinned.HQ / "r25/results/terra_b/final/events.csv"
LINKS = R28 / "inputs/links.csv"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class FixtureBook:
    def __init__(self, root):
        self.root, self.pins = root, pinned.manifest()
        self.group = {path: entry["sha256"] for path, entry in self.pins.items()}
        self.flags, self.gaps = pinned.source_keys(root, self.pins)
        self.slots = pinned.unique(pinned.table(root, pinned.SLOTS, self.pins), ("path", "model", "signal"))
        for path in (inputs.R25/"inputs/windows.csv", pinned.SESSIONS, inputs.BASE/"inputs/settlement.csv",
                     inputs.R25/"inputs/universe.csv", inputs.R25/"results/sol_1/output/marks.csv"):
            pinned.read(root, path, self.pins)
        self.grid = inputs.grid(root)
        self.native = self.native_june()
        self.pfe, = pinned.table(root, PFE_RIGHT, self.pins)
        require(self.pfe["security_id"] == PFE and self.pfe["amount_usd"] == "0" and
                self.pfe["origin"] < PFE_DAY < self.pfe["scheduled_date"] and self.pfe["source_status"] == "STOP",
                "pfe_frozen_prior_right")

    def native_june(self):
        """Результат настоящего process_window R28 для отдельно заданных семи VRSK"""
        bundle = producer.Bundle(self.root)
        window, day = self.grid.window("2020-05-29", "H", ledger.AFTER), JUNE
        rows = [r for r in bundle.catalog.source_rows(window.signal, day) if r["usability"] == "STOP"]
        require({r["security_id"] for r in rows} == {DTE, MRK} and len(rows) == 2, "native_june_keys")
        previous, context = bundle.fixtures.empty_before(bundle.catalog, "H", window.signal, day)
        expected = {self.flags[key]["queue_sha256"] for key in self.flags if key[1] == day}
        require({context} == expected, "native_prior_queue_against_r28")
        native, before, digest, _, _, proofs = fixture.synthetic_case(
            producer, bundle, window.signal, day, rows, "zero", by_date_override={day: {VRSK: 7}},
        )
        require(before == previous and digest == context and native["status"] == "CONDITIONAL" and
                len(native["events"]) == len(native["event_terms"]) == 1 and len(proofs) == 2,
                "native_joint_session")
        source, = [r for r in pinned.table(self.root, SOURCE_EVENTS, self.pins)
                   if (r["signal"], r["date"], r["security_id"]) == (window.signal, day, VRSK)]
        require((source["cash_per_share_usd"], source["scheduled_date"], source["usability"]) ==
                ("0.27", "2020-06-30", "CONDITIONAL"), "native_vrsk_independent_terms")
        ordinary, terms = event(window, day, VRSK, ledger.ENTITLEMENT, day, "1.89",
                                source["scheduled_date"], source["cash_per_share_usd"])
        require(native["events"][0] == ordinary and native["event_terms"][0] == terms, "native_vrsk_event")
        require(all(self.group[path] == value for path, value in bundle.input_versions().items()),
                "native_transitive_input_pins")
        return native, json.loads(previous), [terms]

    def sample(self, signal, through, *, path="nominal", old_right=False, positive_mrk=False):
        slot = self.slots[path, "H", signal]
        june = self.native if signal == "2020-05-29" else None
        pfe = self.pfe if signal == "2020-10-30" else None
        return Sample(self.root, self.grid, slot, self.flags, self.gaps, through, june_native=june,
                      old_right=old_right, pfe_right=pfe, positive_mrk=positive_mrk)


def archive(book):
    root, grid, pins = book.root, book.grid, book.pins
    pinned.read(root, r28.FORECASTS, pins)
    r28_forecast = r28.forecasts(root, grid)
    links = pinned.unique(pinned.table(root, LINKS, pins), ("model", "signal", "mode"))
    mode, model = ledger.AFTER, "H"
    initial = ledger.initial(model, inputs.START, mode, "100000", {})
    start, values, evidence = ledger.snapshot(initial), [ledger.measure(initial, {}).row()], []
    for phase, signal, cut in (("prefix", inputs.START, inputs.JAN), ("full", inputs.JAN, inputs.FEB)):
        w = grid.window(signal, model, mode)
        control = links[model, signal, mode]
        data, anchored, quote, events, _ = r28.archive_phase(root, book.group, book.group, phase, signal, cut)
        files = data.packet(w)
        following = r28.next_input(grid, r28_forecast, model, cut) if phase == "prefix" else None
        result = consume_window(root, book.slots["nominal", model, signal], w, grid.sessions, start, files,
                                inputs.trusted(control["from_sha256"], files), quote=quote,
                                event_day=lambda day: events(model, day), origin_tape=anchored[model],
                                origin_sha256=sha(anchored[model]), through=cut, next_signal=following)
        require(result.status == "PASS" and result.checkpoint_sha256 == control["snapshot_sha256"] and
                not result.conditions and not result.issues and result.last_valuation.date == cut,
                "archive_snapshot_" + phase)
        if phase == "prefix":
            require(result.handoff is not None and
                    any(r["security_id"] == inputs.FE and r["held_shares"] == "148"
                        for r in result.handoff.decision.holdings), "archive_january_148_fe")
        require(len(result.daily) == (21 if phase == "prefix" else 1), "archive_daily_" + phase)
        values.extend(day.row() for day in result.daily)
        control_rows = [r for r in pinned.table(root, inputs.ARCHIVE/phase/"expected_daily.csv", pins)
                        if r["book"] == model]
        inputs.compare(values, control_rows, ("book", "date"), ledger.DAILY_FIELDS[2:], "archive_adapter")
        evidence.append(dict(phase=phase, model=model, signal=signal, path=result.path, mode=mode, through=cut,
                             rows_with_initial=len(values), start_sha256=start["sha256"],
                             snapshot_sha256=result.checkpoint_sha256, status=result.status))
        start = result.checkpoint
    return evidence


def check_no_continuation(result, wanted="STOP"):
    require(result.status == wanted and result.checkpoint is None and result.checkpoint_sha256 is None and
            result.handoff is None, "unsafe_checkpoint_or_unexpected_status")


def june_cases(book):
    make = lambda **kwargs: book.sample("2020-05-29", JUNE, **kwargs)
    baseline = make()
    yield "baseline", baseline, baseline.run(synthetic=False)
    absent = make()
    yield "no_resolver", absent, absent.run(resolve=False)
    partial = make()
    original = json.loads(partial.proofs[JUNE])
    del original["positions_by_key"][MRK]
    evidence = encode(original)
    yield "one_key_unconfirmed", partial, partial.run(
        proofs={JUNE: evidence}, pins={JUNE: replace(partial.pins[JUNE], evidence_sha256=sha(evidence))}
    )
    queue = make()
    queue.frames[JUNE]["conditions"][0]["queue_sha256"] = "0"*64
    yield "queue_substitution", queue, queue.run()
    nominal, zero = make(), make(path="zero")
    require(nominal.pins[JUNE].queue_sha256 == zero.pins[JUNE].queue_sha256, "same_prior_bytes_two_paths")
    yield "borrowed_path", zero, zero.run(proofs=nominal.proofs, pins=nominal.pins)
    rebound = make(path="zero")
    yield "borrowed_path_rebound", rebound, rebound.run(
        proofs=nominal.proofs, pins={JUNE: replace(nominal.pins[JUNE], path="zero")}
    )
    own = make(path="zero")
    yield "own_zero_path", own, own.run()
    price = make()
    price.missing_prices.add((JUNE, VRSK))
    yield "required_price_unknown", price, price.run()
    together = make()
    together.missing_prices.add((JUNE, VRSK))
    yield "two_flags_and_required_price", together, together.run(synthetic=False)
    positive = make(positive_mrk=True)
    positive.missing_prices.add((JUNE, MRK))
    yield "positive_position_behind_zero", positive, positive.run()


def cases(book):
    last_by_signal = {}
    for signal, day, *_ in sorted(book.flags):
        last_by_signal[signal] = day
    success = set()
    for signal, day in last_by_signal.items():
        sample = book.sample(signal, day, old_right=day == MARCH)
        result = sample.run()
        frozen = {key for key in book.flags if key[0] == signal}
        seen = {(r["signal"], r["date"], r["security_id"], r["type"], r["origin"]) for r in result.conditions}
        require(seen == frozen and all(r["source_status"] == "STOP" for r in result.conditions),
                "coverage_or_lost_source_stop")
        if day == PFE_DAY:
            check_no_continuation(result)
            require(result.last_valuation.date == "2020-11-16" and result.last_valuation.rights == 0 and
                    result.conditions[-1]["reason"] == "basis_event_not_new_accrual" and
                    not result.conditions[-1]["applied"], "pfe_basis_after_zero_right")
        else:
            require(result.status == "CONDITIONAL" and result.checkpoint_sha256 and
                    all(r["applied"] for r in result.conditions), "conditional_not_applied")
        success.update(r["security_id"] + "|" + r["date"] for r in result.conditions if r["applied"])
        if day == JUNE:
            right, = result.checkpoint["rights"]
            require(right["security_id"] == VRSK and ledger.money(right["amount"]) == ledger.money("1.89") and
                    result.last_valuation.nav == ledger.money("100701.89") and (JUNE, VRSK) in sample.prices_seen,
                    "ordinary_vrsk_entitlement_must_survive")
        if day == MARCH:
            require(result.last_valuation.settled == ledger.money("100000.5") and not result.checkpoint["rights"] and
                    (DTE, sample.open_right.origin) in result.checkpoint["paid_rights"],
                    "prior_right_on_same_security_must_be_paid")
        yield "isolated_source", sample, result
    require(len(success) == 13, "conditional_money_key_count")

    for label, sample, result in june_cases(book):
        if label == "own_zero_path":
            require(result.status == "CONDITIONAL" and result.path == "zero" and
                    all(r["applied"] and r["path"] == "zero" for r in result.conditions), "own_zero_path")
        else:
            check_no_continuation(result, "UNKNOWN" if label == "required_price_unknown" else "STOP")
            require(result.last_valuation.date == "2020-06-11" and not any(r["applied"] for r in result.conditions)
                    and {r["security_id"] for r in result.conditions} == {DTE, MRK} and
                    sample.events_seen[-1] == JUNE and (JUNE, VRSK) in sample.prices_seen, label + "_last_valid")
        yield label, sample, result


def summary(cases, archived, source):
    return dict(status="PASS", calendar_experiment="NOT_GRANTED", new_orders=0, new_searches=0,
                annual_path="NOT_RUN", annual_risk="NOT_RUN", actual_cash="UNKNOWN", annual_inputs="UNKNOWN",
                archived_days=archived[-1]["rows_with_initial"], archived_windows=len(archived),
                source_event_stop=sum(row["event"] == "STOP" for row in source.values()),
                source_price_unknown=sum(row["price"] == "UNKNOWN" for row in source.values()),
                artificial_windows=dict(Counter(result.status for _, _, result in cases)),
                synthetic_conditional_keys=sum(row["applied"] for tag, _, result in cases if tag == "isolated_source"
                                               for row in result.conditions))
