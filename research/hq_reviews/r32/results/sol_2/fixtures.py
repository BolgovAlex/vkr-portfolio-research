"""Подготовить контрольный ответ соседней роли и физически разделенные дни"""

from dataclasses import dataclass

from research.hq_reviews.r30.results.sol_2.pinned import decode, digest
from research.hq_reviews.r31.results.sol_2.source import EventSource

from . import pinned


@dataclass(frozen=True)
class FixtureDay:
    record: dict
    raw: bytes
    terms: bytes
    blocked: tuple[tuple[str, str], ...]


def prepare(bridge, pins):
    """Вызвать опубликованную подготовку один раз, отдельно от работы потребителя"""
    from research.hq_reviews.r32 import source_days

    if source_days.ROOT != pins.root:
        raise ValueError("published_preparation_requires_own_repository_root")
    expected = pinned.days(pins.root)
    control = pinned.index(pins.table(pinned.R32/"inputs/events.csv"), "signal", "date", "security_id")
    independent_terms = EventSource(bridge, pins)
    prepared = {}
    seen = set()
    for record, raw in source_days.prepare():
        key = record["signal"], record["date"]
        if key in prepared or {k: str(v) for k, v in record.items()} != expected[key]:
            raise ValueError("source_day_manifest_does_not_match_preparation")
        if digest(raw) != expected[key]["source_sha256"]:
            raise ValueError("source_day_bytes_do_not_match_preparation")
        rows = decode(raw)["events"]
        terms, _ = independent_terms.document(*key)
        blocked = []
        for item in rows:
            sid = item["security_id"]
            if (*key, sid) in control:
                blocked.append((sid, item["event_type"]))
                seen.add((*key, sid))
        prepared[key] = FixtureDay(expected[key], raw, terms, tuple(blocked))
    if prepared.keys() != expected.keys() or seen != control.keys() or len(seen) != 14:
        raise ValueError("wrong_fixture_day_or_blocked_coverage")
    return prepared


class PhysicalDays:
    """Файлы текущего набора. Заглушка получает только текущий документ и его SHA"""

    def __init__(self, path, prepared, keys):
        self.path = path
        path.mkdir()
        self.pins = {}
        self.reads, self.calls = [], []
        for key in sorted(keys):
            entry = prepared[key]
            self.pins[key] = entry.record["source_sha256"], entry.blocked
            self.file(key, "source").write_bytes(entry.raw)
            self.file(key, "terms").write_bytes(entry.terms)

    def file(self, key, kind):
        return self.path / ("_".join((*key, kind)) + ".json")

    def read(self, signal, date):
        key = signal, date
        self.reads.append(key)
        return self.file(key, "source").read_bytes(), self.pins[key][0]

    def provider(self, slot, date, source_day, source_sha256):
        key = slot["signal"], date
        self.calls.append(key)
        expected, blocked = self.pins[key]
        if digest(source_day) != source_sha256 or source_sha256 != expected:
            raise ValueError("fixture_source_pin_mismatch")
        return dict(terms=self.file(key, "terms").read_bytes(), blocked=list(blocked))
