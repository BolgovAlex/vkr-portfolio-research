"""Поданные заявки из сохраненных целей и собственных состояний"""

from dataclasses import dataclass
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from binding import INTAKE, POSITION_KEY, R25, R26, R27, compare, csv_rows, digest, index, require


PILOT = str(R25 / "pilot/nominal")
R20 = "research/hq_reviews/r20/results/sol_1/run.py"
R22 = "research/hq_reviews/r22/packets.py"
CHECKS = f"{R26}/results/sol_1/checks.py"
STATE_ORDERS = ("model", "signal", "execution")
ORDER_KEY = (*STATE_ORDERS, "security_id")
ORDERS = (*ORDER_KEY, "held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
PACKETS = (*STATE_ORDERS, "order_count", "orders_sha256")
TARGET_FILES = [f"{R27}/results/{role}/output/targets.csv" for role in ("astra", "sol_1")]


class AcceptedTargets:
    """Доступ R26 к целям из принятой сборки R27"""

    def __init__(self, sources):
        self.sources = sources
        self.data = index((row for path in TARGET_FILES for row in csv_rows(sources.read(path))), POSITION_KEY)
        require(len(self.data) == 106, ("targets.csv",), "должно быть 106 принятых целей")

    def table(self, path, *columns):
        require(columns == POSITION_KEY, ("targets.csv",), "запрошен другой ключ целей")
        return {key:row for key,row in self.data.items()
                if path == f"{PILOT}/decisions/{key[0]}_{key[1]}/targets.csv"}

    def read(self, name):
        require(name == R20, (name,), "запрошена другая программа")
        return self.sources.read(name)


@dataclass(frozen=True)
class SealedSubmissions:
    rows: tuple[dict, ...]
    orders: bytes
    packets: bytes
    orders_sha256: str
    packets_sha256: str


def canonical_mark(text):
    value = format(Decimal(text), "f")
    return value.rstrip("0").rstrip(".") if "." in value else value


def nominal_orders(orders):
    fields = ("signal", "model", "execution", "security_id")
    return sorted((dict(row, signal_mark_usd=canonical_mark(row["signal_mark_usd"])) for row in orders),
                  key=lambda row: tuple(row[field] for field in fields))


def build(sources, bound_decisions):
    checks = sources.module(CHECKS, local_imports=True)
    sealer = sources.module(R22)
    intake = sources.module(INTAKE)
    targets = AcceptedTargets(sources)
    submissions, orders, packages = [], [], []
    with TemporaryDirectory(prefix="r28-sol1-r20-") as directory:
        for decision, bound in bound_decisions:
            data = bound.packet
            lock = json.loads(data.lock)
            key = data.model, data.signal
            require(key == (decision.state["model"], decision.state["signal"]), key, "пакет другой книги или даты")
            rows, sent = checks.run_submission(targets, decision, Path(directory) / "_".join(key))
            submissions.extend(rows)
            orders.extend(sent)
            packages.append(dict(model=key[0], signal=key[1], execution=lock["execution"]))
    require(len(packages) == 6 and len(submissions) == 106 and len(orders) == 64,
            ("submissions",), "неполный архивный контроль")
    prior = sources.read(f"{R26}/results/sol_1/output/submissions.csv")
    compare(submissions, csv_rows(prior), POSITION_KEY, ("held_shares", "mark_usd", "target", "raw", "sent"))
    archive_orders = sources.read(f"{PILOT}/full/orders.csv")
    compare(orders, csv_rows(archive_orders), ORDER_KEY, ("held_at_signal", "signed_order", "signal_mark_usd"))
    normalized = nominal_orders(orders)
    payload = intake.table(normalized, ORDERS)
    require(payload == archive_orders, ("orders.csv",), "точные байты подач отличаются от nominal")
    packets = sealer.seal(packages, normalized)
    sealer.verify(packets, normalized)
    manifest = intake.table(packets, PACKETS)
    require(manifest == sources.read(f"{PILOT}/full/packets.csv"), ("packets.csv",), "опись отличается от nominal")
    return SealedSubmissions(tuple(submissions), payload, manifest, digest(payload), digest(manifest))
