"""Локальная сторона поставщика, независимо от приемки в coordinator"""
from fractions import Fraction
import json

from .contract import ARCHIVE, R26, R27, R28, R29, ROOT, digest, read, require, rows, unique
from .coordinator import intake, adapter

for module in (R28 / "results/sol_1/binding.py", R28 / "results/sol_2/assembly.py",
               R26 / "results/sol_2/month_ledger.py", R27 / "results/sol_2/window.py",
               R26.parent / "r22/packets.py"):
    read(ROOT, module)

from research.hq_reviews.r26.results.sol_1 import decision
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r28.results.sol_1 import binding
from research.hq_reviews.r28.results.sol_2 import assembly


def sample(root, slot, change="NONE", *, archive=False):
    key = m, t = slot["model"], slot["signal"]
    if t == intake.SHORT[0] and not archive:
        require(change == "NONE", key, "initial sample")
        state = dict(model=m, signal=t, nav_usd="100000", settled_usd="100000", unsettled_usd="0", rights_usd="0")
        positions = []
        expected = unique(rows(root, R29 / "inputs/transfers.csv"), m, t)["ledger_sha256"]
    elif t in intake.SHORT:
        state = unique(rows(root, R28 / "results/sol_2/output/state.csv"), m, t)
        positions = [r for r in rows(root, ARCHIVE / "prefix/holdings.csv")
                     if (r["model"], r["signal"]) == key]
        transfer = unique(rows(root, R29 / "inputs/transfers.csv"), m, t)
        expected = transfer["ledger_sha256"]
        if t == "2020-01-31":
            control = unique([r for r in rows(root, R29 / "inputs/january.csv") if r["change"] == change], m, t)
            if change == "NONE":
                require(expected == control["inventory_sha256"], key, "January ledger")
            expected = control["inventory_sha256"]
            delta = int(control["cash_change_usd"])
            if change == "SHARE":
                row, = [r for r in positions if r["security_id"] == control["added_share"]]
                require(int(row["held_shares"]) > 0, key, "positive position")
                row["held_shares"] = str(int(row["held_shares"])+1)
                delta = Fraction(row["mark_usd"])
            state["nav_usd"] = ledger.text(Fraction(state["nav_usd"])+delta)
            state["settled_usd"] = ledger.text(Fraction(state["settled_usd"])+int(control["cash_change_usd"]))
            require(all(state[k] == control[k] for k in ("nav_usd", "settled_usd"))
                    and len(positions) == int(control["positions"]), key, "January control")
        else:
            require(change == "NONE", key, "initial sample")
    else:
        fixture = unique(rows(root, R28 / "inputs/fixtures.csv"), m, t)
        require(fixture["complete"] == "1" and fixture["scope"] == "SYNTHETIC_ISOLATED", key, "fixture")
        state = {k: fixture[k] for k in intake.STATE}
        positions = [{k: fixture[k] for k in intake.HELD[:-1]}]
        expected = fixture["inventory_sha256"]

    catalog = intake.Catalog(root)
    obj = decision.prepare(state, positions, inventory_complete=True, inventory_as_of_utc=t+"T23:00:00+00:00",
                           **binding.window_inputs(catalog, t))
    raw = assembly.inventory_bytes(obj, slot["forecast_sha256"])
    require(digest(raw) == expected, key, "external inventory before binding")
    if archive:
        require(change == "NONE" and t in intake.SHORT and slot["path"] == "nominal", key, "sample scope")
        value = binding.bind_decision(root, obj, raw, expected)
        require(value.inventory_sha256 == transfer["bound_sha256"]
                and digest(value.packet.lock) == transfer["packet_lock_sha256"], key, "R28 transfer")
        return value

    forecast = catalog.forecast(*key)
    lock = dict(json.loads(forecast.lock), hashes=json.loads(raw)["hashes"])
    files = {**forecast.files, **binding.serialize(intake, obj)}
    packet = intake.Packet(m, t, intake.encode(lock), files, forecast.matrices)
    return adapter.PinnedPacket(packet, raw, expected)
