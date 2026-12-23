"""Поставщик коротких и искусственных входов из учета и привязки R29"""
from .contract import PRIOR, R29, ROOT, coordinator, digest, read, require, rows, unique

read(ROOT, PRIOR / "samples.py")
for file in ("binding.py", "sources.py", "manifest.json"):
    read(ROOT, R29 / "results/sol_1" / file)

from research.hq_reviews.r29.results.astra import samples
from research.hq_reviews.r29.results.sol_1 import binding


def packet(root, slot, mode, change="NONE"):
    key = m, t = slot["model"], slot["signal"]
    # Сначала восстанавливаем канонические таблицы до архивной сериализации
    raw = samples.sample(root, slot, change)
    fields = raw.packet.files
    records = coordinator.kelly.records
    state, = records(fields["state.csv"])
    account = samples.decision.DecisionInput(state, tuple(records(fields["holdings.csv"])),
                                            tuple(records(fields["marks.csv"])))
    inventory = samples.assembly.inventory_bytes(account, slot["forecast_sha256"])
    require(inventory == raw.inventory and digest(inventory) == raw.inventory_sha256, key, "ledger bytes")
    value = binding.bind_decision(root, account, inventory, raw.inventory_sha256, mode=mode)
    if mode == "REPLAY":
        receipt = unique(rows(root, R29 / "inputs/transfers.csv"), m, t)
        require(receipt["ledger_sha256"] == raw.inventory_sha256, key, "ledger pin")
    else:
        require(value.inventory == inventory and value.inventory_sha256 == raw.inventory_sha256,
                key, "OWN inventory")
    return value


def archive(root, slot):
    directory = coordinator.ARCHIVE / "decisions" / (slot["model"]+"_"+slot["signal"])
    names = ("certificates.json",) if slot["model"] == "M" else coordinator.kelly.legacy.EVIDENCE
    for name in names:
        read(root, directory / name)
    return root / directory


def scaled(root, slot, own):
    from fractions import Fraction
    from .contract import ROLE
    m, t = slot["model"], slot["signal"]
    control = unique(rows(root, ROLE / "scaled.csv"), m, t)
    factor = int(control["factor"])
    require(control["scope"] == "SYNTHETIC_ISOLATED" and factor == 2, (m,t), "scale")
    files = own.packet.files
    records = coordinator.kelly.records
    state, = records(files["state.csv"])
    for field in coordinator.intake.STATE[2:]:
        state[field] = samples.ledger.text(factor*Fraction(state[field]))
    holdings = records(files["holdings.csv"])
    for row in holdings:
        row["held_shares"] = str(factor*int(row["held_shares"]))
    obj = samples.decision.DecisionInput(state, tuple(holdings), tuple(records(files["marks.csv"])))
    raw = samples.assembly.inventory_bytes(obj, slot["forecast_sha256"])
    require(state["nav_usd"] == control["nav_usd"] and digest(raw) == control["inventory_sha256"]
            and raw != own.inventory, (m,t), "independent scaled inventory")
    return binding.bind_decision(root, obj, raw, control["inventory_sha256"], mode="OWN")
