"""Одна книга на дату, точные суммы и уникальные ключи"""
import csv
import hashlib
import io
import json
from fractions import Fraction as Q

MODELS = {"H": "history", "B": "boosted_market"}
MODES = tuple((r, m) for r in ("separate", "once") for m in ("exact", "binary64"))
STATE = "model signal nav_usd settled_usd unsettled_usd rights_usd".split()
HOLDINGS = "model signal security_id held_shares mark_usd".split()
MARKS = "signal security_id active signal_at_utc next_session mark_usd".split()
TARGET = "model signal security_id rule_status target_shares".split()
FEE, V, U = Q(3, 10000), Q(4, 5), Q(1, 10)


class Reject(ValueError):
    def __init__(self, key, reason, status="STOP"):
        self.body = dict(status=status, key=list(key), reason=reason)
        self.code = 3 if status == "UNKNOWN" else 2
        super().__init__(str(self.body))


def require(test, key, reason, status="STOP"):
    if not test:
        raise Reject(key, reason, status)


def same_keys(key, actual, expected, what, missing="STOP"):
    a, b = set(actual), set(expected)
    if a != b:
        absent = b-a
        item = min(absent or a-b, key=str)
        extra = item if isinstance(item, tuple) else (item,)
        raise Reject(key+extra, ("missing " if absent else "extra ")+what,
                     missing if absent else "STOP")


def amount(x, key):
    require(type(x) in (str, int), key, "expected decimal or p/q")
    try:
        return Q(x)
    except (ValueError, ArithmeticError) as err:
        raise Reject(key, "invalid exact amount") from err


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2,
                       default=str, allow_nan=False)+"\n").encode()


def read_json(path):
    def unique(items):
        data = {}
        for k, v in items:
            require(k not in data, (path.name, k), "duplicate JSON key")
            data[k] = v
        return data

    def invalid(value):
        raise Reject((path.name,), "nonfinite "+value)

    return json.loads(path.read_bytes(), object_pairs_hook=unique, parse_constant=invalid)


def rows(path, fields=None):
    with path.open(encoding="utf-8", newline="") as stream:
        r = csv.reader(stream, strict=True)
        head = next(r, [])
        require(head and len(set(head)) == len(head) and (fields is None or head == fields),
                (path.name,), "header")
        for record in r:
            require(len(record) == len(head), (path.name, r.line_num), "field count")
            yield dict(zip(head, record))


def table(fields, data):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fields, lineterminator="\n", extrasaction="raise")
    writer.writeheader()
    writer.writerows(data)
    return buf.getvalue().encode()


def issue_map(data, key):
    result = {}
    for row in data:
        sec = row["security_id"]
        require(sec and sec not in result, key+(sec,), "duplicate or empty security_id")
        result[sec] = row
    return result


def face_basis(key, labels, c, e):
    """Аффинная база будущего уточнения на уже объявленной грани"""
    require(len(labels) == len(c) == 16, key, "face shape")
    buys, fixed = [], [Q(0)] * 16
    caps = []
    # Остаток объема внутренних покупок равен kA минус сумма удержаний
    a, b = e, V
    for i, (name, old) in enumerate(zip(labels, c, strict=True)):
        if name == "zero":
            a += old
        elif name == "hold":
            fixed[i] = old
            a -= old
        elif name == "buy":
            buys.append(i)
            a -= old
        elif name in ("cap+", "cap-"):
            sign = 1 if name == "cap+" else -1
            caps.append(i)
            a -= sign * old
            b += (sign - 1) * U
        else:
            raise Reject(key + (i,), "unsupported face", "UNKNOWN")
    dependent = len(caps) == labels.count("zero") == 8
    require(dependent or (buys and len(caps) < 8), key, "unsupported structure", "UNKNOWN")
    A = (1 - FEE * a) / (1 + FEE * b)
    require(0 < A <= 1, key, "capital", "UNKNOWN")
    for i in caps:
        fixed[i] = U * A
        require(fixed[i] > c[i] if labels[i] == "cap+" else fixed[i] < c[i],
                key + (i,), "cap direction", "UNKNOWN")
    return buys, A, fixed
