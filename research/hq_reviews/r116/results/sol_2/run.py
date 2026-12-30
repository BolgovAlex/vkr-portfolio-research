"""Итоги пригодности оценки по наблюдаемым датам и по полным интервалам."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, field
from fractions import Fraction
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


ROLE = Path(__file__).resolve().parent
TASK = Path("research/hq_reviews/r116")
BASE = "3da4708a987c42089328151168c909224444af7a"
COMPARISONS = (("old", "main"), ("old", "cta_first"), ("main", "cta_first"))
MOVEMENTS = ("KEPT", "GAINED", "LOST", "BLOCKED")


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass(slots=True)
class Track:
    ready_days: int = 0
    first_bad: tuple[str, str, str] | None = None
    first_bad_prices: tuple[Fraction | None, Fraction | None] = (None, None)
    runs: list = field(default_factory=list)
    recoveries: list = field(default_factory=list)
    previous_ready: bool | None = None

    def observe(self, date, status, price_reason, consecutive):
        ready = status == "READY"
        first_failure = False
        recovered = False
        if ready:
            self.ready_days += 1
            if self.previous_ready and consecutive:
                span = self.runs[-1]
                span[1] = date
                span[2] += 1
            else:
                self.runs.append([date, date, 1])
                if self.previous_ready is False:
                    self.recoveries.append(date)
                    recovered = True
        elif self.first_bad is None:
            self.first_bad = (date, status, price_reason)
            first_failure = True
        self.previous_ready = ready
        return first_failure, recovered


@dataclass(slots=True)
class PathCoverage:
    first: str
    last: str
    first_index: int
    last_index: int
    rows: int = 0
    closing_group_size: int = 0
    unit_break: tuple[str, str] | None = None
    tracks: list = field(default_factory=lambda: [Track(), Track(), Track()])

    def add(self, observation, index):
        consecutive = self.rows > 0 and index == self.last_index + 1
        self.rows += 1
        self.last = observation["date"]
        self.last_index = index
        self.closing_group_size = observation["group_size"]
        self.unit_break = observation["unit_break"]
        checks = []
        for track, status, reason, value in zip(self.tracks, observation["status"], observation["price_reasons"],
                                               observation["prices"]):
            first, recovered = track.observe(self.last, status, reason, consecutive)
            if first:
                track.first_bad_prices = (observation["prices"][0], value)
            checks.append((first, recovered))
        return checks


def _month_after(date, months=1):
    index = int(date[:4]) * 12 + int(date[5:7]) - 1 + months
    year, month = divmod(index, 12)
    return f"{year:04d}-{month + 1:02d}"


def _interval(profile, signal, first_days, indices):
    begin = first_days.get(_month_after(signal))
    end_month = _month_after(signal, 2)
    end = first_days.get(end_month)
    if end is None and end_month > next(reversed(first_days)):
        return "CENSORED", begin, end
    if (begin is not None and end is not None and profile.first == begin and profile.last == end
            and profile.rows == indices[end] - indices[begin] + 1):
        return "COMPLETE", begin, end
    return "INCOMPLETE", begin, end


def _movement(old_ready, new_ready):
    if old_ready:
        return "KEPT" if new_ready else "LOST"
    return "GAINED" if new_ready else "BLOCKED"


def _path_row(signal, issue, profile, interval, begin, end, daily):
    result = dict(signal=signal, issue=issue, first_observed=profile.first, last_observed=profile.last,
                  expected_entry=begin, expected_shared_exit=end, interval_status=interval, observed_rows=profile.rows,
                  first_unit_break=profile.unit_break[0] if profile.unit_break else None,
                  unit_reason=profile.unit_break[1] if profile.unit_break else "",
                  closing_path_rows=profile.closing_group_size)
    for method, track in zip(daily.METHODS, profile.tracks):
        first, reason, source = track.first_bad or (None, "", "")
        result.update({
            f"{method}_ready_days": track.ready_days,
            f"{method}_observed": "READY" if first is None else "UNKNOWN",
            f"{method}_interval": "READY" if first is None and interval == "COMPLETE" else "UNKNOWN",
            f"{method}_first_bad": first,
            f"{method}_reason": reason,
            f"{method}_price_reason": source,
            f"{method}_first_bad_old_usd": track.first_bad_prices[0],
            f"{method}_first_bad_mark_usd": track.first_bad_prices[1],
            f"{method}_ready_runs": "|".join(f"{start}..{end}({n})" for start, end, n in track.runs),
            f"{method}_returns": "|".join(track.recoveries),
        })
    for older, newer in COMPARISONS:
        result[f"{older}_to_{newer}"] = _movement(result[f"{older}_observed"] == "READY",
                                                  result[f"{newer}_observed"] == "READY")
    return result


def _receive(source, api, daily):
    profiles, indices, first_days = {}, {}, {}
    daily_bins = defaultdict(Counter)
    changes = {method: Counter() for method in daily.METHODS[1:]}
    direct = Counter()
    seam = None
    seam_examples = []
    for row in daily.stream(source, api):
        date, issue, signal = row["date"], row["issue"], row["signal"]
        idx = indices.setdefault(date, len(indices))
        first_days.setdefault(date[:7], date)
        path = (signal, issue)
        if path not in profiles:
            profiles[path] = PathCoverage(date, date, idx, idx)
        checks = profiles[path].add(row, idx)
        bins = daily_bins[date]
        bins["rows"] += 1
        bins["cash_failure_rows"] += int(row["cash_failure"])
        direct["event_rows"] += row["event_rows"]
        price_flags = row["price_known"]
        if row["first_in_group"]:
            bins["keys"] += 1
            direct["shared_keys"] += int(row["group_size"] == 2)
            direct["overlay_keys"] += int(row["has_patch"])
            direct["main_missing_keys"] += int(not price_flags[1])
            direct["cta_first_missing_keys"] += int(not price_flags[2])
            seam = row if row["group_size"] == 2 else None
        elif seam is not None:
            old, new = sorted((seam, row), key=lambda item: item["signal"])
            if old["unit_break"] is not None and new["unit_break"] is None:
                for method, known in zip(daily.METHODS[1:], price_flags[1:]):
                    direct[f"{method}_old_unit_unknown_new_known"] += int(known)
                if price_flags[1] and len(seam_examples) < 3:
                    seam_examples.append(dict(date=date, issue=issue, old_signal=old["signal"],
                                              new_signal=new["signal"], old_status=old["status"][1],
                                              new_status=new["status"][1], old_break=old["unit_break"][0]))
            seam = None
        for method, status, (first, recovered) in zip(daily.METHODS, row["status"], checks):
            bins[f"{method}_{status.lower()}"] += 1
            bins[f"{method}_first_bad"] += int(first)
            bins[f"{method}_returns"] += int(recovered)
        for index, method in enumerate(daily.METHODS[1:], start=1):
            counts = changes[method]
            if not price_flags[0] and price_flags[index]:
                counts[f"new_price_{row['old_quote']}"] += 1
                counts["new_price_unit_unknown"] += int(row["unit_break"] is not None)
            if price_flags[0] and not price_flags[index]:
                counts["lost_price"] += 1
            outcome = _movement(row["status"][0] == "READY", row["status"][index] == "READY")
            counts[f"rows_{outcome.lower()}"] += 1
    return profiles, indices, first_days, daily_bins, direct, changes, seam_examples


def _profiles(profiles, indices, first_days, daily):
    affected = []
    methods = {method: Counter(first_price=0, first_unit=0, first_price_and_unit=0) for method in daily.METHODS}
    coverage = Counter(COMPLETE=0, CENSORED=0, INCOMPLETE=0)
    movement = {kind: {f"{a}_to_{b}": Counter() for a, b in COMPARISONS}
                for kind in ("observed", "complete")}
    no_neighbor = Counter()
    for (signal, issue), profile in sorted(profiles.items()):
        status, begin, end = _interval(profile, signal, first_days, indices)
        coverage[status] += 1
        if profile.unit_break is not None:
            coverage["unit_unknown_paths"] += 1
        ready = {}
        for method, track in zip(daily.METHODS, profile.tracks):
            observed = track.first_bad is None
            ready[method] = observed
            counts = methods[method]
            counts["observed_ready"] += int(observed)
            counts["complete_ready"] += int(observed and status == "COMPLETE")
            counts["censored_observed_ready"] += int(observed and status == "CENSORED")
            counts["ready_runs"] += len(track.runs)
            counts["recovery_paths"] += int(bool(track.recoveries))
            counts["recovery_days"] += len(track.recoveries)
            if track.first_bad is not None:
                counts[f"first_{track.first_bad[1].lower()}"] += 1
        if status != "COMPLETE" or not all(ready.values()):
            affected.append(_path_row(signal, issue, profile, status, begin, end, daily))
        for older, newer in COMPARISONS:
            change = _movement(ready[older], ready[newer])
            label = f"{older}_to_{newer}"
            movement["observed"][label][change] += 1
            if status == "COMPLETE":
                movement["complete"][label][change] += 1
        if status == "COMPLETE" and profile.closing_group_size == 1:
            no_neighbor["paths"] += 1
            for method, track in zip(daily.METHODS, profile.tracks):
                no_neighbor[f"{method}_last_ready"] += int(track.previous_ready is True)
    comparison = {scope: {label: {name: counts[name] for name in MOVEMENTS} for label, counts in item.items()}
                  for scope, item in movement.items()}
    return affected, methods, coverage, comparison, no_neighbor


def _daily(by_date, daily):
    fields = ("rows", "keys", "cash_failure_rows")
    checks = tuple(f"{method}_{state}" for method in daily.METHODS
                   for state in (*[code.lower() for code in daily.CLASSES], "first_bad", "returns"))
    return [dict(date=date, **{field: counts[field] for field in (*fields, *checks)})
            for date, counts in sorted(by_date.items())]


def _check_input_counts(source, direct, totals, profiles, scopes, changes, daily):
    counts = json.loads((source / "counts.json").read_text(encoding="utf-8"))["coverage"]
    known = json.loads((source / "scope.json").read_text(encoding="utf-8"))
    observed = dict(rows=totals["rows"], keys=totals["keys"], paths=len(profiles),
                    issues=len({issue for _, issue in profiles}), shared=direct["shared_keys"],
                    events=direct["event_rows"])
    if observed != {"rows": known["daily"], **{key: known[key] for key in ("keys", "paths", "issues", "shared", "events")}}:
        raise ValueError("STOP численности по панели не сверены со scope")
    selected = dict(
        overlay_keys=direct["overlay_keys"],
        main_missing=direct["main_missing_keys"],
        cta_first_missing=direct["cta_first_missing_keys"],
        new_BAR=changes["main"]["new_price_BAR"],
        new_BASIS=changes["main"]["new_price_BASIS"],
        previously_priced_rows_now_pending=changes["main"]["lost_price"],
        old_missing_rows=sum(totals[f"old_{name}"] for name in ("price", "price_and_unit")),
    )
    if any(counts[key] != value for key, value in selected.items()):
        raise ValueError("STOP ценовые численности не сверены с counts")
    for method in daily.METHODS:
        if sum(totals[f"{method}_{status.lower()}"] for status in daily.CLASSES) != totals["rows"]:
            raise ValueError("STOP неполное разбиение дневных строк")
        if totals[f"{method}_first_bad"] != len(profiles) - scopes[method]["observed_ready"]:
            raise ValueError("STOP не согласованы первые отказы по путям и дням")
    return observed


def calculate(repo):
    api, daily = load("api"), load("daily")
    root = repo / TASK
    source = root / "shared"
    profiles, indices, first_days, by_date, direct, changes, seams = _receive(source, api, daily)
    chronology = _daily(by_date, daily)
    totals = Counter()
    for date in by_date.values():
        totals.update(date)
    affected, scopes, coverage, membership, no_neighbor = _profiles(profiles, indices, first_days, daily)
    controls = _check_input_counts(source, direct, totals, profiles, scopes, changes, daily)
    examples = {}
    for row in affected:
        if row["old_to_main"] == "GAINED":
            examples.setdefault("price_restored", {key: row[key] for key in ("issue", "signal", "old_first_bad",
                                                                            "old_price_reason", "old_returns")})
        if row["old_to_main"] == "LOST":
            examples.setdefault("price_conflict", {key: row[key] for key in ("issue", "signal", "main_first_bad",
                                                                            "main_price_reason")})
        if row["main_reason"] == "UNIT" and row["main_first_bad"] == row["old_first_bad"]:
            examples.setdefault("price_without_unit", {key: row[key] for key in ("issue", "signal", "main_first_bad",
                                                                                 "first_unit_break")})
    summary = dict(
        revision=BASE, scope="S04_US_DEVELOPMENT_PANEL", python="CPython 3.13",
        input_manifest_sha256=sha256((root / "sol_2.sha256").read_bytes()).hexdigest(),
        market_admission="STOP", historical_NAV="UNKNOWN", wide_market_completed_years=0,
        input_counts=controls, sessions=len(indices), first_session=min(indices), last_session=max(indices),
        first_signal=min(signal for signal, _ in profiles), last_signal=max(signal for signal, _ in profiles),
        coverage=dict(coverage),
        daily_totals={field: totals[field] for field in chronology[0] if field != "date"},
        path_methods={method: dict(counts) for method, counts in scopes.items()},
        path_membership=membership, daily_changes={method: dict(counts) for method, counts in changes.items()},
        seam_counts={key: direct[key] for key in ("main_old_unit_unknown_new_known", "cta_first_old_unit_unknown_new_known")},
        seam_examples=seams, complete_without_next_path=dict(no_neighbor),
        affected_rows=len(affected), examples=examples,
    )
    return {"by_date": chronology, "affected_paths": affected}, summary


def build(repo, output):
    tables, summary = calculate(repo)
    section = load("section")
    output.mkdir(parents=True)
    for name, rows in tables.items():
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()} for row in rows)
    encoded = json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    (output / "summary.json").write_text(encoded, encoding="utf-8")
    (output / "section.md").write_text(section.render(summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
