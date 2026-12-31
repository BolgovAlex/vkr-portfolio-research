"""Границы вложения одного кандидата до допуска"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r139 import feed


def marked(s):
    """Конечные стоимости по известным ценам в долях входящего счета"""
    return tuple(s["prices"][i] * s["target"][i] / feed.V for i in s["known"])


def exposure(s):
    """Непокрытая часть остается между нулем и X при неизменных заявках"""
    stock = feed.total(marked(s))
    flags = feed.checks(s)
    only_frozen = not flags["frozen"] and all(
        flags[name] for name in ("funds", "equity", "individual", "covered")
    )
    return dict(
        known_stock=stock,
        low=stock,
        high=stock + s["X"],
        requested=feed.total(s["w"]),
        skipped=feed.total(s["w"][i] for i in s["skipped"]),
        only_frozen=only_frozen,
    )
