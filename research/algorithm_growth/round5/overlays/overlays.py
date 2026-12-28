"""Overlay previously audited long-window S04 evidence onto a reconstructed tape."""

from collections import Counter
from datetime import date
from decimal import Decimal
from hashlib import file_digest, sha1
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pandas as pd

CACHE = Path(__file__).resolve().parent / "cache"
MARK = "nominal_close_candidate_usd"
CONTINUITY = "research/stages/s04/cash_continuity"
R3 = "research/stages/s04/evidence_r3"
R4 = "research/stages/s04/evidence_r4"
ECONOMIC = "tools/s09/s04_economic_rights.py"
DIVIDENDS = "tools/s09/s04_locked_dividends.py"
NATIVE_SHA1 = {ECONOMIC: "ba07dfb81e0707b770e1cb8bef56b1c7a2fdfd69",
               DIVIDENDS: "45aa95de3c9897a937b0340fd04a2e864342e250"}
EXTRA_HASH = {
    f"{R4}/early_cash/terms.csv": "c45e8108600fc728f44af04a74ba770bb4b0c142192f7efd181af37fe4d624c2",
    f"{R4}/cash_series/terms.csv": "c93bb29d638f88cd245a20581966207b50c92e41fb9190cd503ef56c8585b7d9",
    f"{R4}/cash_series/altria_terms.csv": "1791971a84f9a14cd5527a79faaffb33cfa7f0c65619ac23dd746afdcb153b2d",
    f"{R4}/cash_series/agilent_terms.csv": "9d3cd56189e86819794b0c25682525d3d6e4ece1e03405f73c6e628438cbfceb",
}
ARCHIVE_SHA256 = "42c80e69b854c85d7133d32d9cd43836a64aa8de7c8b4738d62986220527040f"


def source(root, evidence, path):
    return next(candidate for candidate in (root / path, evidence / path) if candidate.is_file())


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def loaded_module(name, path):
    spec = spec_from_file_location(name, path)
    obj = module_from_spec(spec)
    sys.modules[name] = obj
    spec.loader.exec_module(obj)
    return obj


def native_rights(module_set, econ_source, dividend_source):
    engine, verifier, ledger, sizing = module_set
    replay = ModuleType("h51_pinned_sizing")
    replay.ENGINE, replay.VERIFIER = engine, verifier
    replay.joint = SimpleNamespace(MARK=MARK)
    replay.nominal_orders = sizing["nominal_orders"]
    replay.independent_orders = sizing["independent_orders"]
    sizing["replay_module"] = replay
    gate = SimpleNamespace(D=Decimal, replay=replay, array_weights=None, assess=None, independent_assess=None,
                           positions_after_fills=None)
    package = ModuleType("tools.s09")
    package.wide_2020_risk_gate = gate
    integration = ModuleType("integration")
    integration.corporate_events_i1 = ledger
    with patch.dict(sys.modules, {"tools.s09": package, "integration": integration,
                                  "integration.corporate_events_i1": ledger}):
        econ = loaded_module("h51_pinned_economic", econ_source)
        package.s04_economic_rights = econ
        dvd = loaded_module("h51_pinned_dividends", dividend_source)
    return econ, dvd


def copy_event(event, **values):
    if hasattr(event, "_asdict"):
        fields = event._asdict()
    else:
        fields = vars(event)
    return SimpleNamespace(**(fields | values))


def frame_events(table, first, last):
    return table.loc[table.date.between(pd.Timestamp(first), pd.Timestamp(last))]


def add_marks(marks, values, tag, *, require_missing=False):
    if values.empty:
        return marks, set()
    assert values.index.is_unique and values.gt(0).all()
    existing = marks.reindex(values.index)[MARK].dropna()
    if require_missing:
        assert existing.empty
    missing = values.index.difference(existing.index)
    absent = missing.difference(marks.index)
    if len(absent):
        marks = pd.concat([marks, pd.DataFrame(index=absent)], verify_integrity=True).sort_index()
    marks.loc[missing, MARK] = values.loc[missing]
    marks.loc[missing, "quote_status"] = tag
    return marks, {(day.date(), key) for day, key in missing}


def prices_on(archive, symbols, first, last):
    bars = pd.read_parquet(archive,
                           columns=["date", "ticker", "close", "volume", "source", "dividends", "stock_splits"],
                           filters=[("date", ">=", pd.Timestamp(first)), ("date", "<=", pd.Timestamp(last)),
                                    ("ticker", "in", sorted(symbols))])
    bars = bars.loc[bars.source.eq("yahoo") & bars.close.gt(0) & bars.volume.gt(0)]
    return bars.set_index(["ticker", "date"]).sort_index()


def staged_cash(actions, terms, first, last):
    count = Counter()
    for term in frame_events(terms, first, last).itertuples(index=False):
        day, key = term.date.date(), term.security_id
        event = actions.get(day, {}).get(key)
        if event is None or event.source_symbol != term.symbol or event.basis_failure:
            count["not_same_ordinary_event"] += 1
            continue
        if not event.cash_failure:
            count["already_resolved"] += 1
            assert Decimal(str(event.cash_usd)) == Decimal(str(term.amount_usd)) and event.payable_on == term.pay_date
            continue
        if event.event_type != "dividends" or not event.cash_failure:
            count["not_same_ordinary_event"] += 1
            continue
        actions[day][key] = copy_event(event, payable_on=term.pay_date, cash_usd=float(term.amount_usd),
                                       event_status="confirmed_nominal_cash_from_issuer",
                                       event_evidence=term.source_url, cash_failure=False)
        count["restored"] += 1
    return dict(count)


def fixed_split(marks, actions, raw, item, last, *, fully_recovered_dates=None):
    key = item["security_id"]
    stamp = pd.Timestamp(item["ex_date"])
    symbol = item["ticker"]
    ratio = item["split_new_for_old"]
    final = min(pd.Timestamp(item["last_restored_mark"]), pd.Timestamp(last))
    if final < stamp:
        return marks, set()
    old = actions[stamp.date()][key]
    assert old.event_type == "splits" and old.basis_failure and not old.cash_failure and old.split_ratio == 1
    quotes = raw.loc[symbol].loc[stamp:final, "close"] * item["new_provider_to_nominal_scale"]
    assert quotes.round(2).iloc[0] == item["reconstructed_ex_nominal_close_usd"]
    if fully_recovered_dates is not None:
        quotes = quotes.reindex(pd.DatetimeIndex(fully_recovered_dates))
    elif final == pd.Timestamp(item["last_restored_mark"]):
        assert len(quotes) == item["valuation_marks"]
    assert quotes.notna().all()
    values = pd.Series(quotes.round(2).to_numpy(), index=pd.MultiIndex.from_arrays(
        [quotes.index, [key] * len(quotes)], names=marks.index.names))
    actions[stamp.date()][key] = copy_event(old, basis_failure=False, split_ratio=ratio,
                                          event_status="quantity_split_with_document",
                                          event_evidence=f'{item["issuer_evidence"]} | {item["exchange_evidence"]}')
    return add_marks(marks, values, "issuer_split_basis_valuation_only")


def values_by_issue(dated_prices, key, first, last):
    prices = pd.Series(tuple(dated_prices.values()),
                       index=pd.to_datetime(tuple(dated_prices.keys())), dtype=float).sort_index()
    prices = prices.loc[pd.Timestamp(first):pd.Timestamp(last)]
    prices.index = pd.MultiIndex.from_arrays([prices.index, [key] * len(prices)],
                                              names=["date", "security_id"])
    return prices


def add_continuity(tape, get, first, last):
    marks, events, signals, clocks, releases, references, halts, trade, universe, files = tape
    marks = marks.copy()
    actions = {stamp: dict(rows) for stamp, rows in events.items()}
    trade, halts = set(trade), set(halts)
    dates = ["date", "signal_date"]
    path = f"{CONTINUITY}/exits"
    continuation = frame_events(pd.read_csv(get(f"{path}/continuation_marks.csv"), parse_dates=dates), first, last)
    continuation = continuation.set_index(["date", "security_id"], verify_integrity=True)
    # Its release checks the historical anchor clock, whether or not the name is still active.
    dated_marks = pd.concat([group[["signal_date", "security_id", "signal_at_utc"]]
                             for group in signals.values()], ignore_index=True)
    needed = continuation.reset_index().merge(dated_marks, on=["signal_date", "security_id"], how="left", validate="m:1")
    assert needed.signal_at_utc.notna().all()
    assert (pd.to_datetime(needed.latest_anchor_published_at_utc, utc=True, format="mixed")
            <= needed.signal_at_utc).all()
    values = continuation[MARK].dropna()
    known = marks.reindex(values.index)[MARK].dropna()
    assert (known - values.reindex(known.index)).abs().le(0.0100001).all()
    marks, carried = add_marks(marks, values, "conditional_nominal_carried_evidence")

    rights_events = frame_events(pd.read_csv(get(f"{path}/continuation_events.csv"),
                                            parse_dates=["date", "signal_date", "payable_on"]), first, last)
    for event in rights_events.itertuples(index=False):
        day = event.date.date()
        assert (event.date, event.security_id) in continuation.index
        existing = actions.setdefault(day, {}).get(event.security_id)
        if existing is not None and getattr(existing, "event_status", "") != "unresolved_vendor_event_missing_s04":
            assert existing.event_type == event.event_type and existing.cash_usd == event.cash_usd
        actions[day][event.security_id] = event

    exits = frame_events(pd.read_csv(get(f"{path}/exit_execution.csv"), parse_dates=dates), first, last)
    proposed = {(row.next_scheduled_session.date(), row.security_id)
                for frame in signals.values() for row in frame.itertuples(index=False)}
    for row in exits.itertuples(index=False):
        pair = row.date.date(), row.security_id
        if row.blocks_close:
            halts.add(pair)
        if not (row.sell_reference_supported and row.positive_regular_session_volume):
            continue
        assert pair not in proposed, f"Reinstated exit may overlap a new buy nomination: {pair}"
        assert isinstance(row.identity_for_exit, bool) and row.identity_for_exit
        assert not row.basis_failure and not row.cash_failure
        trade.add(pair)
    source_hints = {"carried_nominal_marks": len(carried), "carried_cash_events": len(rights_events),
                    "exit_sessions_trading_evidence": len(trade - tape[7])}
    return (marks, actions, signals, clocks, releases, references, halts, trade, universe, files), source_hints


def apply(tape, *, module_set, archive_root, event_book, evidence_dir=None):
    """Return the prepared tape, pinned rights context, and a compact source receipt."""
    evidence = CACHE if evidence_dir is None else Path(evidence_dir)
    root = Path(archive_root)
    edition = event_book["evidence_edition"]
    first, last = min(tape[3]), max(tape[3])
    assert sorted(tape[3]) == list(tape[3])
    receipts = {row["path"]: row["sha256"] for row in
                [*event_book["receipts"], *edition["inputs"],
                 *edition["avgo_identity"]["evidence"], edition["cash_edition"]["receipt"]]}
    receipts.update(EXTRA_HASH)
    used = {}

    def get(path):
        value = source(root, evidence, path)
        got = digest(value)
        if path in receipts:
            assert got == receipts[path], path
        used[path] = got
        return value

    kwargs, stats = add_continuity(tape, get, first, last)
    marks, actions, signals, clocks, releases, reference, halts, trade, universe, files = kwargs
    for path in (f"{CONTINUITY}/cash_overlay.csv", f"{R3}/cash/cash_overlay.csv", *EXTRA_HASH):
        restored = pd.read_csv(get(path), parse_dates=["date", "pay_date"])
        stats[path] = staged_cash(actions, restored, first, last)

    quote_patch = frame_events(pd.read_csv(get(f"{R3}/market/xel_mark_overlay.csv"), parse_dates=["date"]), first, last)
    marks, _ = add_marks(marks, quote_patch.set_index(["date", "security_id"]).nominal_close_usd,
                         "issuer_historical_session_close")

    aon = json.loads(get(f"{R3}/cash/aon_2018_dividend_correction.json").read_text())
    canceled, effective = (date.fromisoformat(aon[name]) for name in ("superseded_archive_ex_date", "effective_ex_date"))
    if first <= canceled <= last:
        key = aon["security_id"]
        pre, fixed = actions[canceled][key], actions[effective][key]
        assert pre.event_type == fixed.event_type == "dividends" and pre.cash_failure and not fixed.cash_failure
        assert Decimal(str(fixed.cash_usd)) == Decimal(aon["cash_usd_per_share"])
        assert fixed.payable_on == pd.Timestamp(aon["pay_date"])
        del actions[canceled][key]
        actions[effective][key] = copy_event(fixed, event_status="confirmed_revised_nominal_cash_from_issuer",
                                              event_evidence=aon["official_correction_url"])

    terms = edition["cash_edition"]["cash_terms"]
    dated = pd.read_csv(get(edition["cash_edition"]["receipt"]["path"]), dtype=str).fillna("")
    keyed = {(row["ex_date"], row["security_id"]): row for row in terms}
    for rec in dated.to_dict("records"):
        assert all(keyed[(rec["ex_date"], rec["security_id"])][column] == rec[column]
                   for column in ("ticker", "amount_usd", "pay_date", "tier", "primary_url"))
    for term in terms:
        day, key = date.fromisoformat(term["ex_date"]), term["security_id"]
        if not first <= day <= last:
            continue
        event = actions[day][key]
        assert event.event_type == "dividends" and event.source_symbol == term["ticker"]
        assert event.split_ratio == 1 and not event.basis_failure
        amount, pay = Decimal(term["amount_usd"]), pd.Timestamp(term["pay_date"])
        if not event.cash_failure:
            assert Decimal(str(event.cash_usd)) == amount and event.payable_on == pay
            continue
        actions[day][key] = copy_event(event, cash_failure=False, cash_usd=float(amount), payable_on=pay,
                                       event_status="long_development_" + term["tier"],
                                       event_evidence=term["primary_url"])

    raw_path = root / ".research_work/long_history/prices/johnbrick_prices.parquet"
    if not raw_path.is_file():
        raw_path = root / "prices/johnbrick_prices.parquet"
    assert digest(raw_path) == ARCHIVE_SHA256
    raw = prices_on(raw_path, {"CNC", "HSIC", "ISRG", "FISV", "MET"}, first, last)
    valuation = set()
    early = edition["early_basis"]
    for item in early["splits"]["restored"]:
        marks, moved = fixed_split(marks, actions, raw, item, last)
        valuation.update(moved)

    centene = edition["centene"]
    day = pd.Timestamp(centene["ex_date"])
    if day.date() <= last:
        item = {"security_id": centene["key"], "ex_date": str(day.date()), "ticker": "CNC",
                "split_new_for_old": 2, "last_restored_mark": str(last),
                "reconstructed_ex_nominal_close_usd": float(centene["close_at_split_usd"]),
                "new_provider_to_nominal_scale": 1, "issuer_evidence": centene["sources"][0],
                "exchange_evidence": centene["sources"][1]}
        dates = pd.to_datetime([point for point in centene["valuation_only_sessions"] if point <= str(last)])
        marks, moved = fixed_split(marks, actions, raw, item, last, fully_recovered_dates=dates)
        valuation.update(moved)

    source_paths = {name: get(name) for name in NATIVE_SHA1}
    for path, artifact in source_paths.items():
        info = artifact.read_bytes()
        assert sha1(f"blob {len(info)}\0".encode() + info).hexdigest() == NATIVE_SHA1[path]
    econ, dividend_native = native_rights(module_set, source_paths[ECONOMIC], source_paths[DIVIDENDS])
    grants = {}
    met = early["met_spin_off_evidence"]
    event_day, parent, child = date.fromisoformat(met["ex_date"]), met["parent_id"], met["locked_child_id"]
    if first <= event_day <= last:
        assert actions[event_day][parent].basis_failure
        del actions[event_day][parent]
        marks, moved = add_marks(marks, values_by_issue(met["parent_marks_valuation_only_usd"], parent, first, last),
                                 "issuer_spin_off_basis_valuation_only")
        valuation.update(moved)
        marks, moved = add_marks(marks, values_by_issue(met["child_marks_valuation_only_usd"], child, first, last),
                                 "locked_spinoff_valuation_only", require_missing=True)
        valuation.update(moved)
        grants[event_day, parent] = econ.SpinOff(child, *met["ratio"])

    bridge_csv = "research/completion/m03_quote_bridge/valuation_marks.csv"
    bridge = pd.read_csv(get(bridge_csv), dtype={"date": str})
    assert bridge.scope.eq("valuation_only").all() and (~bridge.execution_allowed).all()
    quotes = {key: group.set_index("date", verify_integrity=True).nominal_close_usd.to_dict()
              for key, group in bridge.groupby("security_id")}
    quotes["CUSIP.22304C100"] = pd.read_csv(get("research/completion/m03_long_common/cvet_quotes.csv")).set_index(
        "date", verify_integrity=True).Close.to_dict()
    parents = {term["parent"] for term in edition["additional_distributions"]}
    for key in sorted(parents | {"CUSIP.74251V102", "CUSIP.98389B100"}):
        series = values_by_issue(quotes[key], key, first, last)
        marks, moved = add_marks(marks, series, "supplemental_nominal_valuation_only")
        valuation.update(moved)
    nvent = None
    for term in edition["additional_distributions"]:
        action_day = date.fromisoformat(term["ex_date"])
        if not first <= action_day <= last:
            continue
        parent, alias = term["parent"], term["alias"]
        event = actions[action_day][parent]
        assert event.basis_failure and event.event_type == "splits"
        assert marks.at[(pd.Timestamp(action_day), parent), MARK] > 0
        del actions[action_day][parent]
        marks, moved = add_marks(marks, values_by_issue(quotes[term["child"]], alias, action_day, last),
                                 "locked_spinoff_valuation_only", require_missing=True)
        assert {day for day, key in moved} == {day for day in clocks if day >= action_day}
        valuation.update(moved)
        grants[action_day, parent] = econ.SpinOff(alias, *term["ratio"])
        if term["child"] == "CUSIP.G6700G107":
            nvent = alias
    dividends = tuple(dividend_native.LockedDividend(date.fromisoformat(ex), nvent, date.fromisoformat(pay),
                                                     Decimal("0.175"), url)
                      for ex, pay, url in edition["nvt_dividend_terms"]
                      if nvent is not None and first <= date.fromisoformat(ex) <= last)

    retained = edition["retained_metlife_after_roster_exit"]
    met_start = pd.Timestamp("2017-11-02")
    if met_start.date() <= last:
        symbol, key = "MET", "CUSIP.59156R108"
        native = raw.loc[symbol].loc[met_start:]
        assert native.close.round(2).iloc[0] == float(retained["nominal_close_usd_on_first_gap"])
        amounts = {stamp.date(): Decimal(str(cash)).quantize(Decimal(".001"))
                   for stamp, cash in native.dividends.items() if cash > 0}
        for ex, _, pay, amount in retained["issuer_ex_record_pay_amount"]:
            date_ex = date.fromisoformat(ex)
            if not first <= date_ex <= last:
                continue
            assert amounts.get(date_ex) == Decimal(amount)
            old = actions.setdefault(date_ex, {}).get(key)
            if old is None or old.cash_failure:
                actions[date_ex][key] = SimpleNamespace(
                    security_id=key, source_symbol=symbol, event_type="dividends", split_ratio=1,
                    basis_failure=False, cash_failure=False, cash_usd=float(amount), payable_on=pd.Timestamp(pay),
                    event_status="issuer_confirmed_retained_parent_dividend", event_evidence=retained["issuer"])
            else:
                assert Decimal(str(old.cash_usd)) == Decimal(amount) and old.payable_on == pd.Timestamp(pay)
        values = values_by_issue({str(stamp.date()): close for stamp, close in native.close.round(2).items()},
                                 key, first, last)
        assert set(values.index.get_level_values("date").date) == {day for day in clocks if day >= met_start.date()}
        known = marks.reindex(values.index)[MARK].dropna()
        assert (known - values.reindex(known.index)).abs().le(0.0100001).all()
        marks, moved = add_marks(marks, values, "supplemental_nominal_valuation_only")
        valuation.update(moved)

    avgo = edition["avgo_identity"]
    avgo_proof = json.loads(get(avgo["evidence"][0]["path"]).read_text())
    assert avgo_proof["one_for_one_without_cash"] and avgo_proof["net_new_volume_observations"] == 0
    ex = date.fromisoformat(avgo["june_cash_ex_date"])
    if first <= ex <= last:
        old = avgo["internal_continuity_key"]
        new = avgo["legal_key_after"]
        assert new not in actions[ex]
        event = actions[ex][old]
        assert event.source_symbol == "AVGO" and event.event_type == "dividends" and not event.basis_failure
        actions[ex][old] = copy_event(event, cash_failure=False, cash_usd=float(avgo["june_cash_per_share_usd"]),
                                      payable_on=pd.Timestamp("2018-06-29"),
                                      event_status="verified_successor_cash_internal_alias",
                                      event_evidence=avgo_proof["issuer_and_exchange"][0])

    model = dividend_native.LockedDividendTape(econ.RightsTape(spin_offs=grants,
                                                               valuation_only=frozenset(valuation)), dividends)
    out = model.prepare((marks, actions, signals, clocks, releases, reference, halts, trade, universe, files))
    assert out[2] is signals and out[3] is clocks and out[7] <= trade and not out[7] & valuation
    stats.update(valuation_only=len(valuation), registered_distribution_rights=len(grants),
                 blocked_dividends=len(dividends), trading_sessions_removed=len(trade - out[7]),
                 source_sha256=used)
    return out, model, stats
