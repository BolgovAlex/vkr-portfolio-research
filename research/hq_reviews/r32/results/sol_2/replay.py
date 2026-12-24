"""Короткая сверка R32 на фиксированных пакетах H, B и M"""

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r30.results.sol_2 import bridge as r30
from research.hq_reviews.r30.results.sol_2.pinned import decode
from research.hq_reviews.r31.results.sol_2 import replay as prior

from . import day, pinned
from .fixtures import PhysicalDays


MODELS = "HBM"
R31_DAILY = pinned.R31/"results/sol_2/output/daily.csv"


def simulate(bridge, pins, reader, phase, signal, last, source, report, carried):
    packages = prior.Packets(pins, phase, signal)
    sessions = [d for d in bridge.bundle.catalog.sessions[signal] if d <= last]
    for model in MODELS:
        slot = bridge.signals["nominal", model, signal]
        if phase == "prefix":
            initial = ledger.initial(model, signal, bridge.mode, "100000", {})
            queue, _ = bridge.bundle.fixtures.fresh(bridge.bundle.catalog, model, signal, "ARCHIVE")
            pair, before, view_sha = r30.seal_pair(slot, initial, queue)
            report.daily.append(prior.accepted.daily_receipt(slot, bridge.mode, ledger.measure(initial, {}), None,
                                                             before, view_sha, status="OPENING"))
        else:
            pair, before, transfer = carried[model]
            prior.require(before.date == signal and transfer is not None, "missing_january_handoff", model=model)
        files, lock, prepared = packages.open(slot, reader)
        count = today = older = event_count = 0
        for date in sessions:
            raw, expected = source.read(signal, date)
            run = dict(execution=files, execution_pin=lock) if date == slot["execution"] else {}
            opened = None

            def quote(requested, security_id):
                nonlocal opened
                prior.require(requested == date, "price_requested_for_other_session", date=requested)
                if opened is None:
                    opened = reader.open_day(prepared, date)
                return opened.quote(security_id)

            calls_before = len(source.calls)
            result = day.advance(bridge, slot, date, pair, before, quote=quote, source_day=raw, source_sha256=expected,
                                 provider=source.provider, **run)
            report.issues.extend(result.issues)
            prior.require(result.status == "PASS" and result.committed and result.through == date
                          and source.calls[calls_before:] == [(signal, date)], "short_day_refused_or_bad_provider_count",
                          model=model, signal=signal, date=date)
            state = decode(result.snapshots.account)
            transfer = result.handoff
            row = prior.accepted.daily_receipt(slot, bridge.mode, result.valuation, before, result.pin, state["sha256"],
                      document=result.day_sha256, native=result.result_sha256, count=len(result.outcomes),
                      refused=sum(t.shares == 0 for t in result.outcomes), events=len(result.events),
                      rights=len(state["rights"]), handoff=transfer.previous["inventory_sha256"] if transfer else "")
            row.update(source_day_sha256=expected, source_records=len(decode(raw)["events"]), provider_calls=1,
                       source_terms_sha256=result.source_terms_sha256, origin_tape_sha256=result.origin_tape_sha256,
                       carried_terms=result.carried_terms, session_terms=result.session_terms)
            report.daily.append(row)
            pair, before = result.snapshots, result.pin
            count += len(result.outcomes)
            today += result.session_terms
            older += result.carried_terms
            event_count += len(result.events)
            report.events.extend(result.events)
            report.event_terms.extend(result.event_terms)
            if transfer:
                prior.accepted.check_handoff(bridge, slot, transfer, state)
                report.transfers.append(transfer)
        carried[model] = pair, before, transfer
        report.receipts.append(dict(model=model, signal=signal, through=before.date, sessions=len(sessions),
                                    events=event_count, outcomes=count, term_days=older, session_terms=today,
                                    rights=len(state["rights"]), nav_usd=report.daily[-1]["nav_usd"],
                                    account_sha256=before.account_sha256, queue_sha256=before.queue_sha256,
                                    scope="FIXED_PACKET"))


def confirm(pins, report):
    expected = pinned.index(pins.table(R31_DAILY), "model", "date")
    actual = pinned.index(report.daily, "model", "date")
    prior.require(len(actual) == 69 and actual.keys() == expected.keys() and len(report.events) == 24 and
                  sum(row["outcomes"] for row in report.receipts) == 64 and len(report.transfers) == 3,
                  "short_replay_coverage")
    skip = {"r30_control", "prefix_with_future_files_removed"}
    for key, row in actual.items():
        prior.require(all(str(row.get(k, "")) == v for k, v in expected[key].items() if k not in skip),
                      "daily_or_snapshot_mismatch", model=key[0], date=key[1])
        row["r31_control"] = "MATCH"
        row["scope"] = "FIXED_PACKET"
    endpoints = pinned.index(pins.table(pinned.R32/"inputs/days.csv"), "model", "signal")
    prior.require(len(report.receipts) == len(endpoints) == 6, "short_endpoint_coverage")
    for row in report.receipts:
        want = endpoints[row["model"], row["signal"]]
        prior.require({k: str(v) for k, v in row.items()} == want, "short_endpoint_mismatch",
                      model=row["model"], date=row["through"])
    inputs.compare(report.events, pins.table(prior.CASH_EVENTS/"events.csv"), assembly.EVENT_KEY,
                   ("amount_usd",), "events")
    inputs.compare(report.event_terms, pins.table(prior.CASH_EVENTS/"event_terms.csv"),
                   (*assembly.EVENT_KEY, "planned"), ("per_share",), "terms")


def short(bridge, pins, prepared, directory, report):
    reader = prior.accepted.market_reader(bridge, "nominal")
    carried = {}
    january_keys = {key for key, item in prepared.items() if item.record["example"] == "SHORT" and key[1] <= inputs.JAN}
    february_keys = {(inputs.JAN, inputs.FEB)}
    january = PhysicalDays(directory/"january", prepared, january_keys)
    february_path = directory/"february"
    count_before = len(list(directory.rglob("*2020-02-03*.json")))
    prior.require(count_before == 0 and not february_path.exists(), "february_document_present_before_january")
    simulate(bridge, pins, reader, "prefix", inputs.START, inputs.JAN, january, report, carried)
    count_after = len(list(directory.rglob("*2020-02-03*.json")))
    january_reads = len(january.reads)
    prior.require(len(january_keys) == 21 and len(report.daily) == 66 and january_reads == 63 and
                  january.reads == january.calls and set(january.calls) == january_keys and count_after == 0,
                  "january_saw_other_document")

    february = PhysicalDays(february_path, prepared, february_keys)
    simulate(bridge, pins, reader, "full", inputs.JAN, inputs.FEB, february, report, carried)
    prior.require(february.reads == february.calls == [(inputs.JAN, inputs.FEB)] * 3, "unexpected_february_access")
    confirm(pins, report)
    prefix = dict(status="PASS", cutoff=inputs.JAN, january_source_documents=len(january_keys),
                  january_valuations=66, january_source_reads=january_reads, january_provider_calls=len(january.calls),
                  february_files_during_january=count_after,
                  february_reads_during_january=sum(d > inputs.JAN for _, d in january.reads),
                  february_new_origins=int(prepared[inputs.JAN, inputs.FEB].record["records"]))
    return prefix, february
