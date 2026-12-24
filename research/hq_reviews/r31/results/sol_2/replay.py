"""Сравнить короткий переход с принятыми снимками и физическим префиксом условий"""

from dataclasses import dataclass, field

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window as r27
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r30.results.sol_2 import bridge as r30
from research.hq_reviews.r30.results.sol_2 import replay as accepted
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest, encode

from . import pinned, rolling
from .source import DayFiles


NOMINAL = inputs.ARCHIVE
MARKET = pinned.R29 / "results/terra_a"
ACCOUNTS = pinned.R30 / "results/sol_2/output"
CASH_EVENTS = pinned.R30 / "results/terra_b/output"
PHASES = (("prefix", inputs.START, inputs.JAN), ("full", inputs.JAN, inputs.FEB))
MODEL_ORDER = "HBM"


def require(ok, reason, **key):
    ledger.require(ok, "verification", reason, **key)


class Packets:
    def __init__(self, pins, stage, signal):
        archive = NOMINAL / stage
        rows = lambda name, fields: r27.csv_rows(pins.read(archive / (name + ".csv")), fields)
        self.orders = rows("orders", r27.packets.FIELDS)
        self.packets = rows("packets", r27.PACKET_FIELDS)
        path = pinned.R27/"results/terra_a/output" / ("prefix_fills.csv" if stage == "prefix" else "fills.csv")
        self.outcomes = [r for r in r27.csv_rows(pins.read(path), r27.FILL_FIELDS) if r["signal"] == signal]
        self.pins = pinned.index(pins.table(MARKET/"packet_pins.csv"), "path", "model", "signal")

    def open(self, slot, reader):
        model, signal = slot["model"], slot["signal"]

        def slice_table(rows, fields):
            return r27.encode_csv(fields, [r for r in rows if (r["model"], r["signal"]) == (model, signal)])

        package = r27.PacketFiles(slice_table(self.packets, r27.PACKET_FIELDS),
                                  slice_table(self.orders, r27.packets.FIELDS),
                                  slice_table(self.outcomes, r27.FILL_FIELDS))
        proof = self.pins["nominal", model, signal]
        pin = r30.ExecutionPin(slot["path"], slot["slot"], proof["orders_sha256"], proof["packets_sha256"],
                               digest(package.fills))
        prepared = reader.prepare(slot, package.orders, pin.orders_sha256, package.packets, pin.packets_sha256,
                                  proof["commitment_sha256"])
        return package, pin, prepared


@dataclass
class Replay:
    daily: list = field(default_factory=list)
    receipts: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    transfers: list = field(default_factory=list)
    events: list = field(default_factory=list)
    event_terms: list = field(default_factory=list)


def simulate(bridge, pins, day_source, report, *, prefix_only=False):
    reader = accepted.market_reader(bridge, "nominal")
    old = {}
    for stage, signal, end in PHASES[:1] if prefix_only else PHASES:
        packets = Packets(pins, stage, signal)
        for model in MODEL_ORDER:
            slot = bridge.signals["nominal", model, signal]
            if stage == "prefix":
                initial = ledger.initial(model, signal, bridge.mode, "100000", {})
                queue, _ = bridge.bundle.fixtures.fresh(bridge.bundle.catalog, model, signal, "ARCHIVE")
                pair, before, view_sha = r30.seal_pair(slot, initial, queue)
                report.daily.append(accepted.daily_receipt(slot, bridge.mode, ledger.measure(initial, {}), None,
                                                           before, view_sha, status="OPENING"))
            else:
                pair, before = old[model]
            files, proof, sealed = packets.open(slot, reader)
            days = [d for d in bridge.bundle.catalog.sessions[signal] if d <= end]
            count = 0
            for day in days:
                raw, external_sha = day_source.read(signal, day)
                transaction = dict(execution=files, execution_pin=proof) if day == slot["execution"] else {}
                opened = None

                def quote(requested, security_id):
                    nonlocal opened
                    require(requested == day, "requested_other_market_session", date=requested)
                    if opened is None:
                        opened = reader.open_day(sealed, day)
                    return opened.quote(security_id)

                result = rolling.advance_day(bridge, slot, day, pair, before, source_terms=raw,
                                             source_sha256=external_sha, quote=quote, **transaction)
                report.issues.extend(result.issues)
                require(result.committed and result.status == "PASS" and
                        result.pin.date == result.through == day, "archive_day_refused",
                        model=model, signal=signal, date=day)
                state = decode(result.snapshots.account)
                handoff = result.handoff
                row = accepted.daily_receipt(slot, bridge.mode, result.valuation, before, result.pin,
                      state["sha256"], document=result.day_sha256, native=result.result_sha256,
                      count=len(result.outcomes), refused=sum(t.shares == 0 for t in result.outcomes),
                      events=len(result.events), rights=len(state["rights"]),
                      handoff=handoff.previous["inventory_sha256"] if handoff else "")
                row.update(source_terms_sha256=result.source_terms_sha256, origin_tape_sha256=result.origin_tape_sha256,
                           carried_terms=result.carried_terms, session_terms=result.session_terms)
                report.daily.append(row)
                pair, before = result.snapshots, result.pin
                count += len(result.outcomes)
                report.events.extend(result.events)
                report.event_terms.extend(result.event_terms)
                if handoff:
                    accepted.check_handoff(bridge, slot, handoff, state)
                    report.transfers.append(dict(model=model, date=day, previous_slot=slot["slot"],
                                                 inventory_sha256=handoff.previous["inventory_sha256"],
                                                 open_rights=len(state["rights"]),
                                                 rights_usd=ledger.text(result.valuation.rights)))
            old[model] = pair, before
            report.receipts.append(dict(path=slot["path"], slot=slot["slot"], model=model, signal=signal, through=before.date,
                                        outcomes=count, sessions=len(days), nav_usd=report.daily[-1]["nav_usd"],
                                        account_sha256=before.account_sha256, queue_sha256=before.queue_sha256))


def verify_archive(pins, report):
    actual = pinned.index(report.daily, "model", "date")
    expected = pinned.index(pins.table(ACCOUNTS/"daily.csv"), "model", "date")
    require(len(actual) == 69 and actual.keys() == expected.keys() and len(report.events) == 24 and
            sum(row["outcomes"] for row in report.receipts) == 64 and len(report.transfers) == 3, "archive_coverage")
    numeric = {"cash_model_usd", "pending_usd", "rights_usd", "equity_usd", "nav_usd"}
    for key, row in actual.items():
        control = expected[key]
        require(all(ledger.money(row[k]) == ledger.money(control[k]) if k in numeric else str(row[k]) == control[k]
                    for k in control), "reference_daily_mismatch", model=key[0], date=key[1])
    control = pinned.index(pins.table(pinned.R31/"inputs/chain.csv"), "model", "signal")
    for row in report.receipts:
        other = control[row["model"], row["signal"]]
        require(all(str(value) == other[k] for k, value in row.items()), "reference_chain_hashes", **row)
    inputs.compare(report.events, pins.table(CASH_EVENTS/"events.csv"), assembly.EVENT_KEY, ("amount_usd",), "events")
    inputs.compare(report.event_terms, pins.table(CASH_EVENTS/"event_terms.csv"),
                   (*assembly.EVENT_KEY, "planned"), ("per_share",), "terms")


def check_physical_cut(bridge, pins, source, directory, report):
    # Второй запуск только по январскому префиксу, с удаленными файлами февраля
    all_dates = {(signal, day) for _, signal, _ in PHASES for day in bridge.bundle.catalog.sessions[signal]}
    files = DayFiles(directory, source, all_dates)
    simulate(bridge, pins, files, report)
    verify_archive(pins, report)
    removed, terms = files.remove_after(inputs.JAN)
    require(removed > 0 and terms > 0, "no_later_term_rows_removed")
    files.reads.clear()
    prefix = Replay()
    simulate(bridge, pins, files, prefix, prefix_only=True)
    baseline = [row for row in report.daily if row["date"] <= inputs.JAN]
    require(prefix.daily == baseline and prefix.events == [r for r in report.events if r["date"] <= inputs.JAN] and
            prefix.event_terms == [r for r in report.event_terms if r["date"] <= inputs.JAN] and
            len(prefix.daily) == 66 and len(files.reads) == 63 and max(date for _, date in files.reads) == inputs.JAN,
            "prefix_changes_after_physical_removal")
    # SHA фиксирует каждую проверенную строку вместе с двумя снимками и входными условиями
    receipt = digest(encode(dict(daily=prefix.daily, events=prefix.events, terms=prefix.event_terms)))
    for row in report.daily:
        row["r30_control"] = "MATCH"
        row["prefix_with_future_files_removed"] = "MATCH" if row["date"] <= inputs.JAN else ""
    return dict(status="PASS", cutoff=inputs.JAN, physical_files_removed=removed, physical_terms_removed=terms,
                january_rows=len(prefix.daily), january_transitions=len(files.reads),
                later_term_reads=sum(date > inputs.JAN for _, date in files.reads),
                equal_prefix_sha256=receipt)
