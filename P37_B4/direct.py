"""Direct synthetic check of the J1 choice on corners and coordinate midpoints."""

from collections import Counter
from hashlib import sha256
from itertools import combinations_with_replacement, product
import json

THRESHOLD = 2  # Scores passed to choose() are integers in units of e/2.
FALLBACK = 0
UNSTABLE = 255
ENDS = (-1, 1, 2, 3, 4)  # Interval endpoints in units of e.


def choose(scores):
    """Return the one-based index of the selected package, or zero for S."""
    admitted = [
        (index, score)
        for index, score in enumerate(scores, start=1)
        if score > THRESHOLD
    ]
    if not admitted:
        return FALLBACK

    best_score = max(score for _, score in admitted)
    return next(
        index for index, score in admitted if best_score - score <= THRESHOLD
    )


def axis_samples(lower, upper):
    """Pair each score in units of e/2 with its endpoint status."""
    if lower == upper:
        return ((2 * lower, True),)
    return ((2 * lower, True), (lower + upper, False), (2 * upper, True))


def stability_code(choices):
    return next(iter(choices)) if len(choices) == 1 else UNSTABLE


def check_boundaries():
    cases = (
        ((), FALLBACK),
        ((2,), FALLBACK),
        ((3,), 1),
        ((2, 4), 2),
        ((3, 5), 1),
        ((3, 6), 2),
        ((3, 3), 1),
        ((3, 5, 7), 2),
    )
    for scores, expected in cases:
        actual = choose(scores)
        if actual != expected:
            raise AssertionError((scores, actual, expected))


def run():
    check_boundaries()
    intervals = tuple(combinations_with_replacement(ENDS, 2))
    axes = {interval: axis_samples(*interval) for interval in intervals}
    codes = bytearray()
    sampled_points = 0
    corner_points = 0
    for dimensions in range(5):
        for rectangle in product(intervals, repeat=dimensions):
            corner_choices = set()
            sample_choices = set()
            for point in product(*(axes[interval] for interval in rectangle)):
                choice = choose(tuple(score for score, _ in point))
                sample_choices.add(choice)
                sampled_points += 1
                if all(is_endpoint for _, is_endpoint in point):
                    corner_choices.add(choice)
                    corner_points += 1

            corner_code = stability_code(corner_choices)
            sample_code = stability_code(sample_choices)
            if corner_code != sample_code:
                raise AssertionError((rectangle, corner_choices, sample_choices))
            codes.append(sample_code)

    counts = Counter(codes)
    return {
        "rectangles": len(codes),
        "stable_S": counts[FALLBACK],
        "stable_winner": sum(counts[index] for index in range(1, 5)),
        "unstable": counts[UNSTABLE],
        "sampled_points": sampled_points,
        "corner_points": corner_points,
        "sha256": sha256(codes).hexdigest(),
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
