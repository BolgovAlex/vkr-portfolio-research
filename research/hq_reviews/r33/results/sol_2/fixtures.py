"""Подготовить пары документов штаба и локальный ответ поставщика"""

from dataclasses import dataclass

from research.hq_reviews.r30.results.sol_2.pinned import decode, digest
from research.hq_reviews.r31.results.sol_2.source import EventSource

from . import pinned


@dataclass(frozen=True)
class FixtureDay:
    record: dict
    source: bytes
    prices: bytes
    terms: bytes

    def provide(self, slot, date, data, expected):
        if ((slot["signal"], date) != (self.record["signal"], self.record["date"])
                or expected != self.record["source_sha256"] or data != self.source):
            raise ValueError("fixture_provider_wrong_day")
        return dict(terms=self.terms, blocked=[])


def prepare(actor, pins):
    """Использовать опубликованную подготовку перед вызовами дневного учета"""
    from research.hq_reviews.r33 import february

    if february.ROOT != pins.root:
        raise ValueError("published_preparation_requires_own_repository_root")
    manifest = pinned.schedule(pins)
    control = EventSource(actor, pins)
    days = {}
    for date, source, prices in february.documents():
        row = manifest[date,]
        if (date in days or (digest(source), digest(prices)) != (row["source_sha256"], row["prices_sha256"])
                or len(decode(source)["events"]) != int(row["source_records"])
                or len(decode(prices)["marks"]) != int(row["prices"])):
            raise ValueError("prepared_source_or_prices_disagree_with_manifest")
        terms, _ = control.document(pinned.SIGNAL, date)
        if len(decode(terms)["terms"]) != int(row["source_records"]):
            raise ValueError("unexpected_source_stop_in_fixed_holdings_fixture")
        days[date] = FixtureDay(row, source, prices, terms)
    if {(date,) for date in days} != manifest.keys():
        raise ValueError("prepared_days_do_not_match_manifest")
    pairs = {}
    folder = pins.root / pinned.R33 / "inputs"
    for model in pinned.SLOTS:
        for suffix in ("account", "queue"):
            pins.read(pinned.R33/"inputs"/f"{model}.{suffix}.json")
        pairs[model] = february.load(model, folder)
    return days, pairs


def arguments(day):
    return dict(source_day=day.source, source_sha256=day.record["source_sha256"],
                prices_day=day.prices, prices_sha256=day.record["prices_sha256"], provider=day.provide)
