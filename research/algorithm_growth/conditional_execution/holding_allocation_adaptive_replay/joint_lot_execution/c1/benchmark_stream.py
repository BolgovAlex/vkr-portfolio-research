"""Потоковый обход искусственной задачи с двумя группами по десять имен."""

import json
import tracemalloc
from itertools import combinations
from math import comb
from time import perf_counter


def vectors():
    # Цена 100 центов, потолок один лот, бюджет 500 центов на группу
    # Коридор после допуска 2% оставляет ровно пять покупок в каждой группе
    for left in combinations(range(10), 5):
        for right in combinations(range(10, 20), 5):
            yield left + right


def measure():
    count = sum(1 for _ in vectors())
    if count != comb(10, 5) ** 2:
        raise ValueError("Разошлось число синтетических векторов")
    return count


def main():
    before = perf_counter()
    count = measure()
    elapsed = perf_counter() - before
    tracemalloc.start()
    try:
        measure()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    print(
        json.dumps(
            {
                "synthetic_vectors": count,
                "seconds": elapsed,
                "python_heap_peak_bytes": peak,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
