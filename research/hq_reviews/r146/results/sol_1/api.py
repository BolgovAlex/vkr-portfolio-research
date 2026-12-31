"""Порог падения и размер защищенного плана при обнулениях"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r146 import feed


def compare(row, k):
    """План в долях сигнала, без последующей оценки"""
    if type(k) is not int or k not in (0, 1, 2):
        raise ValueError("Число обнуляемых позиций")
    if k == 1:
        edge, status, plan = row["edge"], row["status"], row["guard"]
    else:
        edge = feed.tolerance(row, row["cap"], k, feed.sale_cost(10, 0))
        protected = feed.size(row, k, feed.SHOCK, 10, 0)
        if protected["cap"] != row["cap"]:
            raise ValueError("Исходный потолок расходится с общим планом")
        status, plan = protected["status"], protected["plan"]
    return dict(edge=edge, status=status,
                scale=plan["scale"] if plan is not None else None,
                stock=plan["stock"] if plan is not None else None)
