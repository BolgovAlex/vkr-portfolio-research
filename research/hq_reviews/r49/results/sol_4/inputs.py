"""Локальная подготовка четырех закрепленных входов R49"""

import csv
import hashlib
import io
import json
from pathlib import Path


BASE = '85a38b107b2eba2fea62cbff3679c4431ed77dd6'
SCOPE = 'SYNTHETIC_ONLY'
CASES = ('BUY_ONLY', 'MARK', 'NONE', 'SELL_ONLY', 'TOUCH')
MODELS = ('H', 'B', 'M')
DAYS = tuple(range(5))
CALENDARS = {'REGULAR': [1, 2], 'GAP': [2, 3]}
REL = 'research/hq_reviews/r49/inputs'
KIT = f'{REL}/kit.csv'
SEED = f'{REL}/seed.json'
TAPE = f'{REL}/tape.json'
EXAMPLES = f'{REL}/examples.json'
PINS = {
    KIT: 'd1266f12616cefed021fb476f3e13bc8557496ad083f85afbf683edcc120457b',
    SEED: 'd3ae8ef344737446bdf1cf34e9db7ab330b678c3afb4e4517843a4880fd68175',
    TAPE: '84b742f8a29b633bada6aa1edb5d37b7cec767924fd4c36cf95b2f194f011d01',
    EXAMPLES: '5e8d599641f816c1af51afee4fd75855e05799aee8ddb1a5df32f1859bda3db1',
}


def require(condition, reason, key):
    if not condition:
        raise ValueError(f'{reason}: {key}')


def canonical_digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


class Sources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.hashes: dict[str, str] = {}

    def pinned(self, rel):
        require(rel in PINS, 'path outside pinned R49 inputs', rel)
        path = self.root / rel
        try:
            require(path.resolve() == path, 'pinned input follows a symlink', rel)
            raw = path.read_bytes()
        except (OSError, RuntimeError) as error:
            raise ValueError(f'pinned input unavailable: {rel}') from error
        digest = hashlib.sha256(raw).hexdigest()
        require(digest == PINS[rel], 'pinned input SHA mismatch', rel)
        self.hashes[rel] = digest
        return raw

    def json(self, rel):
        try:
            value = json.loads(self.pinned(rel))
        except (UnicodeError, json.JSONDecodeError) as error:
            raise ValueError(f'invalid pinned JSON: {rel}') from error
        require(isinstance(value, dict), 'pinned JSON is not keyed', rel)
        return value


def prepare(sources):
    try:
        reader = csv.DictReader(io.StringIO(sources.pinned(KIT).decode('utf-8-sig'), newline=''), strict=True)
        require(tuple(reader.fieldnames or ()) == ('path', 'sha256'), 'unexpected source inventory header', KIT)
        kit = list(reader)
    except (UnicodeError, csv.Error) as error:
        raise ValueError(f'invalid pinned inventory: {KIT}') from error
    require(len(kit) == len({row['path'] for row in kit}) == 7, 'unexpected source inventory coverage', KIT)
    seed = sources.json(SEED)
    tape = sources.json(TAPE)
    examples = sources.json(EXAMPLES)
    require(seed.get('scope') == SCOPE and seed.get('settlement_days') == CALENDARS and
            seed.get('market') == 'NOT_GRANTED' and seed.get('submission') == 'STOP',
            'seed scope, calendar or market admission differs from R49', SEED)
    require(len(seed['event_keys']) == 24 and len(seed['price_keys']) == 19 and
            sum(len(book['positions']) for book in seed['books'].values()) == 59,
            'seed input coverage differs from R49', SEED)
    require(set(tape) == set(examples) == set(CASES), 'case coverage differs from R49', TAPE)
    for case in CASES:
        require(isinstance(tape[case], list) and len(tape[case]) == len(DAYS) and set(examples[case]) == set(MODELS),
                'incomplete case days or example books', case)
    return seed, tape, examples
