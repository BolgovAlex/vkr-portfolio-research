"""Доступ к закрепленным входам R52"""

import csv
import hashlib
import io
import re
from pathlib import Path


BASE = 'a21c54b9b36397fc08d1a9ab3f009daeb8c15db3'
SCOPE = 'PREFIX_R25_R33'
MODELS = ('H', 'B', 'M')
PAIRS = (('B', 'H'), ('H', 'M'), ('B', 'M'))
MICRO_PER_CENT = 10_000
REL = 'research/hq_reviews/r52/inputs'
KIT = f'{REL}/kit.csv'
KEYS = f'{REL}/keys.csv'
FORMS = f'{REL}/forms.csv'
POSITIONS = 'research/hq_reviews/r51/inputs/positions.csv'
PINS = {
    KIT: '76ae6f8706c9477905c7801da85422470ac62ac41452928a0e569d85545c6fbc',
    KEYS: '3f6f6dce1ca3038b66e33f9139d297f6138a957669feb4ab3fc061ede8d10e9a',
    FORMS: '8c0914adcf9e34f99268809288a78ba8e716f023c46200c2a59772bf8a83bc7f',
    POSITIONS: '1817f24c0c9fa89d828f54aebc80c33e3354bf9b446f0f51d11d0cf1122aca18',
}


class Stop(ValueError):
    def __init__(self, reason, key=None):
        super().__init__(reason)
        self.key = {} if key is None else key


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


def integer(text, key):
    if not isinstance(text, str) or re.fullmatch(r'[+-]?[0-9]+', text) is None:
        raise Stop('invalid integer in the prepared input', key)
    try:
        return int(text)
    except ValueError as error:
        raise Stop('invalid integer in the prepared input', key) from error


class Sources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.hashes: dict[str, str] = {}

    def pinned(self, rel):
        key = {'path': rel}
        require(rel in PINS, 'path outside pinned R52 inputs', key)
        path = self.root / rel
        try:
            require(path.resolve() == path, 'pinned input follows a symlink', key)
            raw = path.read_bytes()
        except (OSError, RuntimeError) as error:
            raise Stop('pinned input unavailable', key) from error
        digest = hashlib.sha256(raw).hexdigest()
        require(digest == PINS[rel], 'pinned input SHA mismatch', key)
        self.hashes[rel] = digest
        return raw

    def table(self, rel, fields, *, project=False):
        key = {'path': rel}
        try:
            reader = csv.reader(io.StringIO(self.pinned(rel).decode('utf-8-sig'), newline=''), strict=True)
            header = tuple(next(reader, ()))
            require((project and set(fields).issubset(header)) or header == tuple(fields), 'unexpected CSV header', key)
            require(len(set(header)) == len(header), 'duplicate CSV columns', key)
            indices = tuple(header.index(field) for field in fields)
            rows = []
            for row in reader:
                require(len(row) == len(header), 'invalid row width', key)
                rows.append(dict(zip(fields, (row[i] for i in indices), strict=True)))
        except (UnicodeError, csv.Error) as error:
            raise Stop('invalid input CSV', key) from error
        return rows
