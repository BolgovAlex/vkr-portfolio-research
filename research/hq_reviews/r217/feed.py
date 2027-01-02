"""США. Максимальные наборы годовых окон без повторного использования месяцев"""

from hashlib import sha256
from itertools import combinations_with_replacement
from math import comb
from pathlib import Path
import json, os

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r132/local.sha256",
        "r133/results/sol_2/output/horizons.csv",
        "r141/results/sol_2/output/risk.csv",
        "r190/shared/months.csv",
    )
)
BOOKS = ("H", "B", "M", "E")
PAIRS = ("B-M", "H-M", "B-H", "H-E", "B-E", "M-E")
MONTHS = 270
WIDTH = 12
SIZE, SLACK = divmod(MONTHS, WIDTH)
N = comb(SIZE + SLACK, SLACK)
WINDOWS = MONTHS - WIDTH + 1
UNIT = 10**12
TOL = 100
LIMIT = UNIT // 4
DELTA = 4987541511
CALENDAR = tuple(range(0, SIZE * WIDTH, WIDTH))


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def selections(months=MONTHS, width=WIDTH):
    """Каждый элемент - индексы начала непересекающихся окон в одном наборе"""
    require(
        type(width) is int and type(months) is int and 0 < width <= months, "календарь"
    )
    n, k = divmod(months, width)
    starts = tuple(range(0, n * width, width))
    for offsets in combinations_with_replacement(range(k + 1), n):
        yield tuple(map(int.__add__, starts, offsets))


def sign(value, den=1):
    """Знак value/den в целочисленном масштабе UNIT с общей полосой близости"""
    require(den > 0, "знаменатель")
    return int(value > den * TOL) - int(value < -den * TOL)


def cases():
    value = os.environ.get("R217_DATA")
    if not value:
        raise ValueError("STOP нет локального R217_DATA")
    try:
        p = Path(value).resolve()
        require(p.is_file() and not p.is_relative_to(ROOT), "отдельный вход")
        raw = p.read_bytes()
        stamp = json.loads((HERE / "shared/identity.json").read_bytes())
        require(sha256(raw).hexdigest() == stamp["sha256"], "версия R217")
        return [json.loads(raw)]
    except OSError:
        raise ValueError("STOP недоступен локальный вход") from None
