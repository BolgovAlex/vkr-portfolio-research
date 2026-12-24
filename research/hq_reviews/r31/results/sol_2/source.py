"""Подготовить посессионные байты условий из закрепленной ленты R25"""

from collections import defaultdict

from research.hq_reviews.r30.results.sol_2.pinned import decode, digest, encode

from . import pinned


SOURCE = pinned.R25 / "results/terra_b/final/events.csv"


def pack(signal, date, terms, *, scope="SOURCE", complete=True):
    return encode(dict(signal=signal, date=date, authorization="NOT_GRANTED", scope=scope,
                       complete=complete, terms=terms))


class EventSource:
    def __init__(self, bridge, pins):
        table = defaultdict(list)
        seen = set()
        for row in pins.table(SOURCE):
            signal, date, sid, kind = (row[k] for k in ("signal", "date", "security_id", "event_type"))
            key = signal, date, sid, kind
            if key in seen or date not in bridge.bundle.catalog.sessions[signal]:
                raise ValueError("invalid_source_event_key")
            seen.add(key)
            try:
                bridge.bundle.window.base_gate(row)
            except bridge.bundle.window.Stop:
                # Исходные STOP остаются за проверкой событий Terra B R30
                continue
            table[signal, date].append(dict(security_id=sid, origin=date, known_on=date,
                                            planned=row["scheduled_date"], per_share=row["cash_per_share_usd"]))
        self.table = {key: sorted(rows, key=lambda row: row["security_id"]) for key, rows in table.items()}

    def document(self, signal, date):
        data = pack(signal, date, self.table.get((signal, date), []))
        return data, digest(data)


class DayFiles:
    """Граница архива. Для каждого вызова открывается только документ указанной сессии"""

    def __init__(self, directory, source, keys):
        self.directory = directory
        directory.mkdir()
        self.hashes = {}
        self.reads = []
        for key in sorted(keys):
            data, expected = source.document(*key)
            self.hashes[key] = expected
            self.path(key).write_bytes(data)

    def path(self, key):
        return self.directory / ("_".join(key) + ".json")

    def read(self, signal, date):
        key = signal, date
        expected = self.hashes[key]
        self.reads.append(key)
        return self.path(key).read_bytes(), expected

    def remove_after(self, cut):
        """Удалить только созданные этой проверкой файлы следующих дат"""
        later = [key for key in self.hashes if key[1] > cut]
        count = 0
        for key in later:
            data = self.path(key).read_bytes()
            if digest(data) != self.hashes[key]:
                raise ValueError("unexpected_source_file_before_removal")
            count += len(decode(data)["terms"])
            self.path(key).unlink()
            del self.hashes[key]
        if any(self.path(key).exists() for key in later):
            raise ValueError("future_files_still_present")
        return len(later), count
