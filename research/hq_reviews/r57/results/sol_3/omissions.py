"""Точные границы после пропуска общих датированных событий."""

from itertools import combinations
from typing import NamedTuple

from comparison import sign
from ledger import FEES, MODELS, PAIRS, SCOPE, require


class Scenario(NamedTuple):
    date: str
    keys: tuple[str, ...]
    nav: dict[str, int]

    def gap(self, pair):
        left, right = pair
        return self.nav[left] - self.nav[right]


def scenarios_on(date, books, events):
    for count in range(len(events) + 1):
        for omitted in combinations(events, count):
            yield Scenario(date, tuple(e.key for e in omitted), {
                m: books[m] - sum(e.grants[m] for e in omitted) for m in MODELS
            })


def eligible(scenario, pair, baseline, test):
    original = baseline[scenario.date].gap(pair)
    changed = scenario.gap(pair)
    return original != 0 and test(original, changed)


def omission_tables(dates, levels, active):
    daily, witnesses = [], []
    for fee in FEES:
        all_cases = {
            date: list(scenarios_on(date, {m: levels[fee, date, m].nav for m in MODELS}, active[date]))
            for date in dates
        }
        base = {date: cases[0] for date, cases in all_cases.items()}
        strict_tests = (
            ("MIN_OMISSIONS_REVERSAL", lambda old, new: old * new < 0),
            ("MIN_OMISSIONS_TIE", lambda old, new: new == 0),
        )
        for pair in PAIRS:
            left, right = pair
            key = dict(scope=SCOPE, pair=f"{left}-{right}", fee_bp=fee, status="FIXED")
            candidates = []
            for date, cases in all_cases.items():
                gap = base[date].gap(pair)
                original_sign = sign(gap)
                gaps = [item.gap(pair) for item in cases]
                effects = [e.grants[left] - e.grants[right] for e in active[date]]
                low = gap - sum(max(part, 0) for part in effects)
                high = gap - sum(min(part, 0) for part in effects)
                require(min(gaps) == low and max(gaps) == high, f"граница пропусков {date}/{left}-{right}")
                weaker = [len(item.keys) for item in cases if gap and original_sign * item.gap(pair) <= 0]
                reverse = [len(item.keys) for item in cases if gap and original_sign * item.gap(pair) < 0]
                ties = [len(item.keys) for item in cases if gap and item.gap(pair) == 0]
                daily.append(dict(
                    **key, date=date, baseline_gap_micro=gap, baseline_sign=original_sign,
                    active_events=len(active[date]), combinations=len(cases),
                    min_gap_micro=low, max_gap_micro=high,
                    min_signed_margin_micro=min(original_sign * v for v in gaps) if gap else None,
                    min_omitted_to_lose_strict=min(weaker, default=None), min_omitted_to_reverse=min(reverse, default=None),
                    min_omitted_to_tie=min(ties, default=None),
                ))
                if gap:
                    candidates.extend(cases)

            def by_count(row):
                return len(row.keys), abs(row.gap(pair)), row.date, row.keys

            def by_nearness(row):
                return abs(row.gap(pair)), len(row.keys), row.date, row.keys

            def by_margin(row):
                return sign(base[row.date].gap(pair)) * row.gap(pair), len(row.keys), row.date, row.keys

            picks = [
                (name, min((row for row in candidates if eligible(row, pair, base, test)), key=by_count, default=None))
                for name, test in strict_tests
            ]
            material = (row for row in candidates if row.gap(pair) != base[row.date].gap(pair))
            picks.extend((
                ("WORST_SIGNED_MARGIN", min(candidates, key=by_margin, default=None)),
                ("NEAREST_EQUALITY", min(candidates, key=by_nearness, default=None)),
                ("NEAREST_EQUALITY_WITH_PAIR_EFFECT", min(material, key=by_nearness, default=None)),
            ))
            for name, pick in picks:
                row = dict(**key, criterion=name, attainable=pick is not None)
                if pick is not None:
                    original = base[pick.date]
                    was, now = original.gap(pair), pick.gap(pair)
                    row.update(
                        date=pick.date, omitted_count=len(pick.keys), omitted_keys=" ".join(pick.keys),
                        baseline_gap_micro=was, resulting_gap_micro=now, signed_margin_micro=sign(was) * now,
                        **{f"{m}_mark_micro": original.nav[m] for m in MODELS},
                        **{f"{m}_after_omission_micro": pick.nav[m] for m in MODELS},
                    )
                witnesses.append(row)
    return daily, witnesses
