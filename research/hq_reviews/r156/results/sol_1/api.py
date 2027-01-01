"""Счетчики влияния двух ограничений риска на долю по Келли"""

from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r156 import feed

FIELDS = ("disputed", "affected", "extra", "shrunk", "at_limit", "over_i", "over_r", "pp1", "pp5", "pp10")


def limits(rows):
    results = dict.fromkeys(FIELDS, 0)
    for row in rows:
        q_i, q_max, z_i, z_r = (row[k] for k in ("q_ind", "q_max", "z_i", "z_r"))
        changed = row["changed"]
        feed.require(
            all(type(value) in (int, Fraction) for value in (q_i, q_max, z_i, z_r))
            and type(changed) is bool,
            "Точные типы VaR и долей",
        )
        feed.require(q_i <= q_max and 0 <= z_r <= z_i <= 1, "Порядок рисков и долей")
        disputed = q_i <= feed.LIMIT < q_max
        over_i = z_i * q_max > feed.LIMIT
        protected_risk = z_r * q_max
        over_r = protected_risk > feed.LIMIT
        cut = z_i - z_r
        feed.require(
            changed == (cut > 0) == over_i and not over_r and z_i * q_i <= feed.LIMIT,
            "Эквивалентность сокращения и превышения",
        )
        feed.require(not changed or disputed or q_i > feed.LIMIT, "Группа сокращения")
        results["disputed"] += disputed
        results["affected"] += disputed and changed
        results["extra"] += not disputed and changed
        results["shrunk"] += changed
        results["at_limit"] += protected_risk == feed.LIMIT
        results["over_i"] += over_i
        results["over_r"] += over_r
        results["pp1"] += cut >= Fraction(1, 100)
        results["pp5"] += cut >= Fraction(1, 20)
        results["pp10"] += cut >= Fraction(1, 10)
    return results
