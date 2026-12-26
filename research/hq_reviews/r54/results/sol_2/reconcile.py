from bridge import account
from fixture import (
    BOOKS, CENT, METHODS, POLICIES, SCOPE, Fill, fixture_packets, fixture_positions, fixture_prices,
    fixture_rights, require,
)


PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
AMOUNTS = ("cash_micro", "pending_micro", "open_micro", "equity_micro", "nav_micro",
           "unused_reserve_micro")
EFFECTS = ("locked_revaluation_micro", "gross_buy_flow_micro", "gross_sale_flow_micro",
           "quantity_mark_micro", "buy_fee_effect_micro", "sale_fee_effect_micro")


def ledger_for_fixture(folder, universe, versions, packet_rows, event_rows, old):
    schedule, snapshots = fixture_prices(universe, versions)
    universe_keys = {r["security_id"] for r in universe}
    require(len(universe_keys) == len(universe) == 24
            and {r["security_id"] for r in event_rows} == universe_keys
            and len(event_rows) == 24, "Неполный состав тестовых событий")
    rates = {r["security_id"]: int(r["rate_micro"]) for r in event_rows if r["event_type"] == "CASH"}
    require(len(rates) == 3, "Ожидаются три тестовых права CASH")
    packets = fixture_packets(packet_rows, universe_keys, set(snapshots[0]))
    ledger = []
    executed = {}
    for book in BOOKS:
        rights = {policy: fixture_rights(book, policy, packets[book], old, rates) for policy in POLICIES}
        for tick, marks in enumerate(snapshots):
            for method in METHODS:
                trades = snapshots[0] if method == "LOCKED" else marks
                position, details = fixture_positions(packets[book], trades, marks)
                executed[book, method, tick] = details
                for policy in POLICIES:
                    balances = account(folder, book, position, rights[policy])
                    ledger.append({
                        "model": book, "method": method, "policy": policy, "tick": tick,
                        **balances, "scope": SCOPE,
                    })
    return ledger, executed, schedule, snapshots


def component_shifts(ledger_index):
    rows = []
    for book in BOOKS:
        for policy in POLICIES:
            for field in AMOUNTS:
                differences = []
                for tick in range(20):
                    locked = ledger_index[book, "LOCKED", policy, tick][field]
                    restated = ledger_index[book, "RESTATED", policy, tick][field]
                    if restated != locked:
                        differences.append((tick, restated - locked))
                first = differences[0] if differences else ("", 0)
                peak = max(differences, key=lambda x: abs(x[1])) if differences else ("", 0)
                rows.append({
                    "model": book, "policy": policy, "component": field,
                    "first_tick": first[0], "first_delta_micro": first[1],
                    "peak_tick": peak[0], "peak_delta_micro": peak[1],
                    "status": "SHIFT" if differences else "UNCHANGED", "scope": SCOPE,
                })
    return rows


def ranking(values):
    order = sorted(values, key=lambda book: (-values[book], book))
    return order[0] + "".join(("=" if values[prev] == values[book] else ">") + book
                              for prev, book in zip(order, order[1:]))


def ranks(ledger_index):
    result = []
    for method in METHODS:
        for policy in POLICIES:
            for tick in range(20):
                by_field = {
                    field: {book: ledger_index[book, method, policy, tick][f"{field}_micro"]
                            for book in BOOKS}
                    for field in ("cash", "nav")
                }
                result.append({
                    "method": method, "policy": policy, "tick": tick,
                    "cash_rank": ranking(by_field["cash"]), "nav_rank": ranking(by_field["nav"]),
                    **{f"{kind}_{left}_{right}_micro": values[left] - values[right]
                       for kind, values in by_field.items() for left, right in PAIRS},
                    "scope": SCOPE,
                })
    return result


def fe_transfer(ledger_index):
    result = []
    for book in BOOKS:
        expected = None
        for method in METHODS:
            for tick in range(20):
                keep = ledger_index[book, method, "KEEP", tick]
                paid = ledger_index[book, method, "PLAN_CLOSE", tick]
                delta = {f"delta_{field}": paid[field] - keep[field] for field in AMOUNTS}
                if expected is None:
                    expected = delta
                require(delta == expected and delta["delta_cash_micro"] == -delta["delta_open_micro"]
                        and all(delta[f"delta_{field}"] == 0 for field in AMOUNTS
                                if field not in ("cash_micro", "open_micro")),
                        f"Перенос FE изменил стоимость или резерв {(book, method, tick)}")
        result.append({"model": book, **expected, "scope": SCOPE})
    return result


def release_effect(original, locked, restated):
    """Мост одного выпуска между первоначальной оценкой и новой версией"""
    return {
        "locked_revaluation_micro": (locked.mark_cents - original.mark_cents) * locked.close_shares * CENT,
        "gross_buy_flow_micro": locked.buy_nominal - restated.buy_nominal,
        "gross_sale_flow_micro": restated.sale_nominal - locked.sale_nominal,
        "quantity_mark_micro": (restated.close_shares - locked.close_shares) * locked.mark_cents * CENT,
        "buy_fee_effect_micro": locked.buy_fee - restated.buy_fee,
        "sale_fee_effect_micro": locked.sale_fee - restated.sale_fee,
    }


def summarize_effect(effect):
    main = sum(effect[field] for field in ("gross_buy_flow_micro", "gross_sale_flow_micro",
                                           "quantity_mark_micro"))
    fee = effect["buy_fee_effect_micro"] + effect["sale_fee_effect_micro"]
    return main, fee, main + fee


def navigation_bridge(ledger_index, executed, schedule, snapshots):
    by_release = []
    nav = []
    for book in BOOKS:
        base_pos = executed[book, "LOCKED", 0]
        base = ledger_index[book, "LOCKED", "PLAN_CLOSE", 0]["nav_micro"]
        cumulative = dict.fromkeys(EFFECTS, 0)
        for tick in range(20):
            if tick:
                security = schedule[tick]
                here = executed[book, "LOCKED", tick].get(security, Fill())
                retro = executed[book, "RESTATED", tick].get(security, Fill())
                original = base_pos.get(security, Fill())
                current = release_effect(original, here, retro)
                for field in EFFECTS:
                    cumulative[field] += current[field]
                main, fee, revision = summarize_effect(current)
                by_release.append({
                    "model": book, "tick": tick, "security_id": security,
                    "held_shares": here.held, "locked_filled": here.shares, "restated_filled": retro.shares,
                    "locked_close_shares": here.close_shares, "restated_close_shares": retro.close_shares,
                    "before_cents": snapshots[0][security], "after_cents": snapshots[tick][security],
                    **current, "ex_fee_revision_micro": main, "fee_effect_micro": fee,
                    "revision_micro": revision,
                    "restated_step_micro": current["locked_revaluation_micro"] + revision,
                    "fee_opposes": "YES" if main * fee < 0 else "NO", "scope": SCOPE,
                })

            locked = ledger_index[book, "LOCKED", "PLAN_CLOSE", tick]
            restated = ledger_index[book, "RESTATED", "PLAN_CLOSE", tick]
            revaluation = cumulative["locked_revaluation_micro"]
            main, fee, revision = summarize_effect(cumulative)
            require(
                locked["nav_micro"] - base == revaluation
                and restated["nav_micro"] - base == revaluation + revision
                and restated["cash_micro"] - locked["cash_micro"]
                == cumulative["gross_buy_flow_micro"] + cumulative["buy_fee_effect_micro"]
                and restated["pending_micro"] - locked["pending_micro"]
                == cumulative["gross_sale_flow_micro"] + cumulative["sale_fee_effect_micro"]
                and restated["equity_micro"] - locked["equity_micro"] == cumulative["quantity_mark_micro"]
                and restated["open_micro"] == locked["open_micro"],
                f"Разложение не сошлось {(book, tick)}",
            )
            nav.append({
                "model": book, "tick": tick, "base_nav_micro": base, **cumulative,
                "ex_fee_revision_micro": main, "fee_effect_micro": fee,
                "revision_micro": revision, "restated_change_from_0_micro": revaluation + revision,
                "locked_nav_micro": locked["nav_micro"], "restated_nav_micro": restated["nav_micro"],
                "scope": SCOPE,
            })
    return by_release, nav


def calculate(folder, loaded):
    ledger, details, schedule, snapshots = ledger_for_fixture(
        folder, loaded["universe.csv"], loaded["versions.csv"], loaded["packets.csv"],
        loaded["events.csv"], loaded["old.csv"],
    )
    index = {(r["model"], r["method"], r["policy"], r["tick"]): r for r in ledger}
    fees = fe_transfer(index)
    by_release, bridge = navigation_bridge(index, details, schedule, snapshots)
    return {
        "ledger.csv": ledger, "component_shifts.csv": component_shifts(index),
        "ranks.csv": ranks(index), "fe_transfer.csv": fees,
        "decomposition.csv": by_release, "nav_bridge.csv": bridge,
    }
