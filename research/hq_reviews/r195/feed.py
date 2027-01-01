"""Снимок учебного счета после закрытия и единицы условной продажи"""

from pathlib import Path
from r184 import feed as account
from r184.feed import CENT, USD, FEE_BP, require, integer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FILE = HERE / "shared" / "accounts.json"
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r184/feed.py",
        "r185/shared/close.json",
        "r185/acceptance/output/stages.csv",
    )
)
POLICIES = ("H", "B", "M")
MODES = ("full", "half", "none")
RULES = ("caps", "exit")
BANDS = (10, 0, 100)
FIELDS = ("step", "cash", "old", "claims", "marks", "active", "nav")


def validate(s):
    account.exact(s, FIELDS)
    step = integer(s["step"], 72)
    account.check_bar({k: s[k] for k in ("step", "active", "marks")}, step)
    nav = account.check_state(step, s["cash"], s["old"], s["claims"], s["marks"])
    require(integer(s["nav"], 1) == nav, "капитал")
    return s


def from_book(book):
    snapshot = account.snapshot(book)
    return validate({**snapshot, "active": book["history"][-1]["active"].copy()})


def accounts():
    data = account.read(FILE)
    account.exact(data, [m + "/" + a for m in POLICIES for a in MODES])
    return {k: validate(v) for k, v in data.items()}


def cases():
    for path, s in accounts().items():
        for rule in RULES:
            for bp in BANDS:
                yield f"{path}/{rule}/{bp}", s, rule, bp


def band(bp):
    require(integer(bp) < 10000, "уступка")


def quote(mark, bp):
    """Цена в центах вверх до разрешенного тика"""
    band(bp)
    return (integer(mark, 1) * (10000 - bp) + 9999) // 10000


def cost(mark, bp):
    """Снижение NAV в миллионных USD от продажи одной акции"""
    price = quote(mark, bp)
    return (mark - price) * CENT + price * FEE_BP


def sells(s, x):
    """Величины продаж положительные, ключей с нулем нет"""
    require(x is not None, "нет объемов", "UNKNOWN")
    require(type(x) is dict and x.keys() <= s["old"].keys(), "ключи продаж")
    for k, q in x.items():
        require(integer(q, 1) <= s["old"][k], "размер продажи")


def once(s, rule):
    """Ориентир до расходов по лимиту выпуска со стартовым знаменателем"""
    validate(s)
    require(rule in RULES, "ограничения")
    out = {}
    for k, q in sorted(s["old"].items()):
        keep = (
            0
            if rule == "exit" and k not in s["active"]
            else s["nav"] // (10 * s["marks"][k] * CENT)
        )
        if q > keep:
            out[k] = q - keep
    return out
