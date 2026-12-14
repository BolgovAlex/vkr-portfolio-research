"""Проверка максимума и полосы C3 двумя схемами суммирования."""

import argparse
import json
from hashlib import sha256
from math import fsum
from pathlib import Path

from reserve_masks_review import (
    RUN,
    forecast,
    inspect_hashes,
    limits_from_signal,
    require,
    rows,
)

EPSILON = 1e-9


class Ranked:
    def __init__(self):
        self.positive = 0
        self.maximum = None
        self.band = []

    def add(self, score, key):
        if score <= EPSILON:
            return
        self.positive += 1
        if self.maximum is None or score > self.maximum:
            self.maximum = score
            self.band = [
                (old, rank) for old, rank in self.band if score - old <= EPSILON
            ]
        if self.maximum - score <= EPSILON:
            self.band.append((score, key))

    def lots(self, fallback):
        return min(rank for _, rank in self.band)[2] if self.band else fallback


def evaluate(directory, hashes, native):
    inspect_hashes(directory, hashes, native)
    decision = json.loads((directory / "second-decision.json").read_bytes())
    selection = decision["selection"]
    book = json.loads((directory / "common-book.json").read_bytes())
    names = tuple(sorted(dict(json.loads(native.read_bytes()))))
    price, limit, reference, _, _ = limits_from_signal(decision, names)
    gated, forced, _ = forecast(directory, decision, book, names, price, limit)
    models = {"J": tuple(map(float, gated)), "F": tuple(map(float, forced))}
    machine = {role: Ranked() for role in models}
    alternate = {role: Ranked() for role in models}
    maximum_delta = dict.fromkeys(models, 0.0)
    closest_positive_threshold = dict.fromkeys(models, float("inf"))
    verified = 0
    for _, total, reserve, q, _, control, stage in rows(
        directory / "candidates.jsonl", names
    ):
        if stage != "variance_pass":
            continue
        key = (-total, reserve, q)
        delta = [lots - matched for lots, matched in zip(q, control, strict=True)]
        for role, coef in models.items():
            terms = [change * rate for change, rate in zip(delta, coef, strict=True)]
            largest = max(terms)
            unmasked = fsum(terms)
            if largest <= 0:
                first = second = unmasked
            else:
                index = terms.index(largest)
                first = unmasked - largest
                second = fsum(terms[:index] + terms[index + 1 :])
            machine[role].add(first, key)
            alternate[role].add(second, key)
            maximum_delta[role] = max(maximum_delta[role], abs(first - second))
            closest_positive_threshold[role] = min(
                closest_positive_threshold[role], abs(second - EPSILON)
            )
        verified += 1

    require(verified == selection["variance_eligible"], "eligible count")
    result = {}
    for role, initial in machine.items():
        other = alternate[role]
        expected = tuple(
            int(selection["packages"][role]["buy_lots"][name]) for name in names
        )
        require(
            initial.positive == selection["positive_candidates"][role],
            f"machine positive {role}",
        )
        require(initial.positive == other.positive, f"explicit positive {role}")
        require(bool(initial.band) is selection["winners"][role], f"fallback {role}")
        require(
            initial.lots(reference) == other.lots(reference) == expected,
            f"band key {role}",
        )
        require(
            {rank for _, rank in initial.band} == {rank for _, rank in other.band},
            f"band set {role}",
        )
        result[role] = {
            "positive": initial.positive,
            "band_size": len(initial.band),
            "machine_max_usd": initial.maximum,
            "direct_omission_max_usd": other.maximum,
            "max_absolute_score_delta_usd": maximum_delta[role],
            "nearest_strict_positive_threshold_usd": closest_positive_threshold[role],
            "winner_matches": True,
        }
    inspect_hashes(directory, hashes, native)
    return {"role_scores": result, "variance_pass_rows_reviewed": verified}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--native", required=True, type=Path)
    parser.add_argument("--pins", required=True, type=Path)
    parser.add_argument("--pins-sha256", required=True)
    args = parser.parse_args()
    anchors = args.pins.read_bytes()
    require(
        sha256(anchors).hexdigest() == args.pins_sha256, "external pin manifest SHA"
    )
    manifest = json.loads(anchors)
    require(manifest["launch_commit"] == RUN, "external pin revision")
    print(
        json.dumps(
            evaluate(args.frozen, manifest["files_sha256"], args.native), sort_keys=True
        )
    )


if __name__ == "__main__":
    main()
