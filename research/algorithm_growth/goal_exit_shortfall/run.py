"""Глубина недобора и цена срыва цели на сохраненных пятилетних книгах."""

import argparse
from fractions import Fraction as Q
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "goal_yearly_replay" / "evidence.json"
SOURCE_SHA256 = "12457ee8bcbaa281d054f2c802bb3b3c6fe21deaa71a5abc7d625f08913e9371"
GOAL = 175_000


def shortfall(end_value, goal):
    return max(Q(0), goal - end_value)


def analyze(source):
    body = source.read_bytes()
    if sha256(body).hexdigest() != SOURCE_SHA256:
        raise ValueError("Вход отличается от зафиксированных пятилетних книг")
    base = json.loads(body)
    policies = ("dynamic", "calendar")
    books = [
        tuple(Q(window["results"][policy]["real_conditional_exit_usd"]) for policy in policies)
        for window in base["windows"]
    ]
    if len(books) != 7 or not all(window["test_comparable"] for window in base["windows"]):
        raise ValueError("Изменена база сопоставления")

    def difference(goal):
        return sum(shortfall(calendar, goal) - shortfall(dynamic, goal) for dynamic, calendar in books) / len(books)

    by_policy = {}
    for policy, values in zip(policies, zip(*books)):
        shortfalls = [shortfall(value, GOAL) for value in values]
        by_policy[policy] = {
            "attained_windows": sum(value >= GOAL for value in values),
            "mean_shortfall": str(sum(shortfalls) / len(books)),
            "maximum_shortfall": str(max(shortfalls)),
        }
    points = sorted({value for book in books for value in book})
    fewer_attainments = by_policy["calendar"]["attained_windows"] - by_policy["dynamic"]["attained_windows"]
    if fewer_attainments <= 0:
        raise ValueError("Изменился порядок по частоте достижения")
    return {
        "pinned_source_sha256": SOURCE_SHA256,
        "windows": len(books),
        "target_real_opening_usd": GOAL,
        "policies": by_policy,
        "mean_shortfall_reduction": str(difference(GOAL)),
        "break_even_penalty_per_failure": str(difference(GOAL) * len(books) / fewer_attainments),
        "breakpoints": [{"goal": str(point), "calendar_minus_dynamic": str(difference(point))} for point in points],
        "non_overlapping_references": [
            {"start": window["test_first_close"], "end": window["test_last_close"],
             "shortfall_reduction": str(shortfall(calendar, GOAL) - shortfall(dynamic, GOAL))}
            for window, (dynamic, calendar) in zip(base["windows"], books)
            if window["non_overlapping_reference"]
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = analyze(args.source)
    if args.check:
        if output != json.loads((HERE / "evidence.json").read_text()):
            raise SystemExit("Сохраненный результат отличается")
        print("Недобор и точки излома совпали")
    else:
        print(json.dumps(output, indent=2, ensure_ascii=False))
