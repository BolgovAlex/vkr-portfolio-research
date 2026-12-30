"""Покрытие фаз, смена условия цены и ближайшие реальные лимиты"""

from collections import Counter, defaultdict
from fractions import Fraction

from limits import VARIANTS, execution_evidence, geometry, signal_evidence


VERSIONS = ("R68", "R70")
GEOMETRY = ("within", "slack_usd", "slack_bp", "touch_usd", "touch_bp", "flip_at_touch",
            "cent_flip_price", "cent_flip_usd", "cent_flip_bp")


def _session(rows, issue, date):
    if date is None:
        return None
    try:
        return rows[issue, date]
    except KeyError as error:
        raise ValueError(f"STOP: отсутствует ожидаемый ключ session {issue}/{date}") from error


def compare(order, sessions, support):
    start = _session(sessions, order.issue, order.signal)
    end = _session(sessions, order.issue, order.execution)
    signal = signal_evidence(order, start, support)
    observed = execution_evidence(order, start, end)
    actual = geometry(order.sent, order.limit, order.archive_close)
    primary = geometry(order.sent, order.limit, observed["main_close"] if observed["execution_unit"] == "OK" else None)
    paired = actual["within"] is not None and primary["within"] is not None
    return dict(
        version=order.version, year=order.year, model=order.model, signal=order.signal, execution=order.execution,
        issue=order.issue, side="BUY" if order.sent > 0 else "SELL", sent=order.sent,
        required_exit=order.required_exit if order.version == "R68" else "",
        order_ordinal=order.order_ordinal if order.version == "R70" else "",
        fill_ordinal=order.fill_ordinal if order.version == "R70" and order.fill_status != "NO_FILL_ROW" else "",
        filled=order.filled, fill_status=order.fill_status, linkage=order.linkage,
        limit=order.limit, pass_if="C<=L" if order.sent > 0 else "C>=L",
        archive_close=order.archive_close, **signal, **observed,
        **{"archive_" + field: actual[field] for field in GEOMETRY},
        **{"main_" + field: primary[field] for field in GEOMETRY if field != "within"},
        archive_main_switch=actual["within"] != primary["within"] if paired else None,
    )


def _coverage(rows):
    def keys(date_name, base):
        return {(r["issue"], r[date_name]) for r in base if r[date_name] is not None}

    signals = [r for r in rows if r["signal_source"] == "S04"]
    supports = [r for r in rows if r["signal_source"] == "SIGNAL_SUPPORT" and r["signal_match"] is True]
    closes = [r for r in rows if r["main_within"] is not None]
    actual = [r for r in rows if r["archive_within"] is not None]
    missing = [r for r in rows if r["fill_status"] == "NO_FILL_ROW"]
    missing_keys, actual_keys = (keys("execution", part) for part in (missing, actual))
    return dict(
        orders=len(rows), buys=sum(r["side"] == "BUY" for r in rows), sells=sum(r["side"] == "SELL" for r in rows),
        filled=sum(r["fill_status"] == "FILLED" for r in rows),
        saved_zero_fill=sum(r["fill_status"] == "UNFILLED" for r in rows), no_fill_row=len(missing),
        no_fill_row_keys=len(missing_keys),
        no_fill_row_keys_with_other_archive_price=len(missing_keys & actual_keys),
        unknown_link=sum(r["linkage"] != "OK" for r in rows),
        required_exits=sum(r["required_exit"] is True for r in rows) if rows and rows[0]["version"] == "R68" else "",
        required_exits_filled=(
            sum(r["required_exit"] is True and r["fill_status"] == "FILLED" for r in rows)
            if rows and rows[0]["version"] == "R68" else ""
        ),
        signal_keys=len(keys("signal", rows)), signal_s04_orders=len(signals),
        signal_s04_keys=len(keys("signal", signals)),
        signal_support_orders=len(supports), signal_support_keys=len(keys("signal", supports)),
        signal_rule_match=sum(r["signal_match"] is True for r in rows),
        signal_rule_mismatch=sum(r["signal_match"] is False for r in rows),
        signal_unknown=sum(r["signal_match"] is None for r in rows),
        execution_keys=len(keys("execution", rows)), execution_s04_orders=len(closes),
        execution_s04_keys=len(keys("execution", closes)), execution_archive_orders=len(actual),
        execution_archive_keys=len(actual_keys),
        archive_pass=sum(r["archive_within"] is True for r in rows),
        archive_fail=sum(r["archive_within"] is False for r in rows),
        main_pass=sum(r["main_within"] is True for r in rows),
        main_fail=sum(r["main_within"] is False for r in rows),
        cta_first_pass=sum(r["cta_first_within"] is True for r in rows),
        cta_first_fail=sum(r["cta_first_within"] is False for r in rows),
        old_1_pass=sum(r["old_1_within"] is True for r in rows),
        old_1_fail=sum(r["old_1_within"] is False for r in rows),
        old_2_pass=sum(r["old_2_within"] is True for r in rows),
        old_2_fail=sum(r["old_2_within"] is False for r in rows),
        old_2_not_applicable=sum(r["old_2_within"] == "" for r in rows),
        archive_matches_s04_price=sum(
            r["archive_main_switch"] is not None and r["archive_close"] == r["main_close"] for r in rows
        ),
        different_s04_prices=sum(
            len({r[f"{mode}_close"] for mode in VARIANTS if isinstance(r[f"{mode}_close"], Fraction)}) > 1
            for r in rows
        ),
        observed_switches=sum(r["observed_switch"] for r in rows),
        archive_s04_switches=sum(r["archive_main_switch"] is True for r in rows),
        archive_touch=sum(r["archive_touch_usd"] == 0 for r in rows),
        s04_touch=sum(r["main_touch_usd"] == 0 for r in rows),
        no_fill_row_s04_fail=sum(r["main_within"] is False for r in missing),
    )


def _support_receipt(order, row, evidence):
    return dict(
        version=order.version, year=order.year, model=order.model, signal=order.signal, issue=order.issue,
        sent=order.sent, limit=order.limit, ordinal=evidence["ordinal"], source_rows=evidence["rows"],
        support_status=evidence["status"], mark=row["signal_mark"], derived_limit=row["signal_limit"],
        match=row["signal_match"], execution=order.execution, execution_s04_close=row["main_close"],
    )


def _need_row(row, field, phase, reason):
    dt = row[phase] or row["signal"]
    return dict(
        version=row["version"], year=row["year"], model=row["model"], issue=row["issue"],
        signal=row["signal"], execution=row["execution"], order_ordinal=row["order_ordinal"],
        evidence_date=dt, field=field, phase=phase,
        reason=reason, side=row["side"], sent=row["sent"], fill_status=row["fill_status"], limit=row["limit"],
        pass_if=row["pass_if"] if phase == "execution" else "", archive_within=row["archive_within"],
        main_close=row["main_close"], main_within=row["main_within"], main_touch_usd=row["main_touch_usd"],
        main_touch_bp=row["main_touch_bp"],
    )


def _exceptions(rows):
    facts, keys = [], defaultdict(list)
    for row in rows:
        needed = []
        if row["signal_match"] is not True:
            needed.append(("SIGNAL_MARK_OR_VERSION", "signal", row["signal_reason"] or "SIGNAL_LIMIT_MISMATCH"))
        if row["linkage"] == "FILL_PRICE_UNKNOWN":
            needed.append(("ARCHIVE_EXECUTION_CLOSE", "execution", row["linkage"]))
        elif row["linkage"] != "OK":
            needed.append(("ORDER_FILL_LINK", "execution", row["linkage"]))
        elif row["fill_status"] == "NO_FILL_ROW":
            needed.append(("ARCHIVE_EXECUTION_CLOSE", "execution", "NO_FILL_ROW"))
        if row["execution_unit"] not in ("OK", "EXECUTION_OUTSIDE"):
            needed.append(("UNIT_COMPATIBILITY", "execution", row["execution_unit"]))
        elif row["observed_switch"] or row["unknown_variants"]:
            needed.append(("S04_EXECUTION_MARK", "execution", "VARIANT_SWITCH" if row["observed_switch"] else "MISSING_MARK"))
        for field, phase, reason in needed:
            fact = _need_row(row, field, phase, reason)
            facts.append(fact)
            key = row["version"], row["issue"], fact["evidence_date"], field
            keys[key].append(fact)
    registers = []
    for (version, issue, dt, field), cases in keys.items():
        registers.append(dict(
            version=version, issue=issue, date=dt, field=field, phase=cases[0]["phase"],
            order_references=len(cases), books=len({(c["year"], c["model"]) for c in cases}),
            sides=tuple(sorted({c["side"] for c in cases})),
            limits=tuple(sorted({c["limit"] for c in cases})),
            reason=cases[0]["reason"],
        ))
    return facts, registers


def _nearest_row(rows, mode, condition, metric):
    distance = f"{mode}_touch_{metric}"
    smallest = min(r[distance] for r in rows)
    ties = [r for r in rows if r[distance] == smallest]
    row = min(ties, key=lambda r: (r["execution"], r["issue"], r["model"]))
    return dict(
        **{f: row[f] for f in ("version", "year", "model", "side", "signal", "execution", "issue", "limit", "fill_status")},
        mode=mode, condition=condition, metric=metric, ties=len(ties), close=row[mode + "_close"],
        **{f: row[mode + "_" + f] for f in GEOMETRY},
    )


def _nearest(rows):
    table = []
    for mode in ("archive", "main"):
        for side in ("BUY", "SELL"):
            known = [r for r in rows if r["side"] == side and r[mode + "_within"] is not None]
            conditions = (("ALL", known), ("PASS", [r for r in known if r[mode + "_within"]]),
                          ("FAIL", [r for r in known if not r[mode + "_within"]]))
            for label, scope in conditions:
                if scope:
                    table.extend(_nearest_row(scope, mode, label, metric) for metric in ("usd", "bp"))
    return table


def analyze(orders, sessions, support, unused, scope):
    rows, support_table = [], []
    unused_support = dict(support)
    for order in orders:
        if order.sent == 0:
            continue
        evidence = unused_support.pop(order.support_key, None)
        row = compare(order, sessions, evidence)
        rows.append(row)
        if evidence is not None:
            support_table.append(_support_receipt(order, row, evidence))
    if unused_support:
        raise ValueError("STOP: сигнальные опоры без подач")
    supplied = {(r["signal"], r["issue"]) for r in support_table}
    counts = dict(Counter(r["version"] + "_MATCH" for r in support_table if r["match"] is True))
    if counts != scope["order_limits"] or len(supplied) != scope["signal_keys"]:
        raise ValueError("STOP: расходится контроль сигнальной опоры штаба")

    facts, registers = _exceptions(rows)
    summary, coverage, nearest = {}, [], []
    for version in VERSIONS:
        matched = [r for r in rows if r["version"] == version]
        summary[version] = dict(
            **_coverage(matched), sides={side: _coverage([r for r in matched if r["side"] == side])
                                         for side in ("BUY", "SELL")},
            evidence_keys=sum(r["version"] == version for r in registers),
            evidence_references=sum(r["version"] == version for r in facts),
        )
        for year, model, side in sorted({(r["year"], r["model"], r["side"]) for r in matched}):
            part = [r for r in matched if (r["year"], r["model"], r["side"]) == (year, model, side)]
            coverage.append(dict(version=version, year=year, model=model, side=side, **_coverage(part)))
        nearest.extend(_nearest(matched))
    ordered_support = sorted(support_table, key=lambda r: (r["signal"], r["issue"], r["version"], r["model"]))
    data = dict(versions=summary, nearest=nearest, evidence_needs=registers, support_keys=len(supplied),
                support_matches=counts, unlinked_r70_fills=unused)
    return (rows, coverage, ordered_support, facts, registers, nearest), data
