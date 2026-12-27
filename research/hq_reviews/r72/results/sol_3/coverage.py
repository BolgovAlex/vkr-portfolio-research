"""Покрытие соседних оценок и целых окон по выпускам"""

from dataclasses import dataclass
from fractions import Fraction

from audit import PRICE_FIELDS, require


@dataclass(frozen=True, slots=True)
class Chain:
    signal: str
    security_id: str
    active: bool
    dates: tuple[str, ...]
    available: tuple[bool, ...]
    candidates: tuple[tuple[str, str, str] | None, ...]

    def included(self, hypothetical):
        return [known or key in hypothetical for known, key in zip(self.available, self.candidates, strict=True)]


def bp(first, last):
    return str(Fraction(10_000 * (last - first), first))


def price_gap(status, layout, event):
    if status == "OK":
        return ""
    if event is not None:
        if event["basis_failure"] == "True":
            return "EVENT_BASIS_FAILURE"
        if event["cash_failure"] == "True":
            return "EVENT_CASH_FAILURE"
    if not layout["basis_failure"] and not layout["cash_failure"]:
        return "ABSENT_PRICE_FLAGS"
    return "UNEXPLAINED_PRICE_GAP"


def links_and_chains(calendar, phases, mapping, events, projection, coverage):
    links, chains = [], {}
    for signal in calendar.signals:
        dates = (signal, *calendar.days[signal])
        for sid, active in sorted(calendar.issues[signal].items()):
            current_keys = [(signal, day, sid) for day in dates[1:]]
            mark = phases["signal"][signal, signal, sid]
            close_rows = [phases["close"][key] for key in current_keys]
            nodes = [mark, *close_rows]
            available = tuple(row["status"] == "OK" for row in nodes)
            candidates = (None, *(key if mapping[key]["candidate"] else None for key in current_keys))
            chain = Chain(signal, sid, active, dates, available, candidates)
            chains[signal, sid] = chain
            for i, key in enumerate(current_keys, start=1):
                first, last = nodes[i - 1:i + 1]
                strict = available[i - 1] and available[i]
                potential = (available[i - 1] or candidates[i - 1] is not None) and (available[i] or candidates[i] is not None)
                changes = [bp(int(first[f]), int(last[f])) for f in PRICE_FIELDS] if strict else [None] * len(PRICE_FIELDS)
                event = events.get(key)
                base, proposal = mapping[key]["base_status"], mapping[key]["candidate"]
                disposition = "ORDINARY" if base == "OK" else "SCENARIO_ONLY" if proposal else "UNKNOWN"
                links.append(dict(signal=signal, date=key[1], security_id=sid, active_on_signal=active,
                                  first_phase=first["phase"], first_date=first["date"], first_status=first["status"],
                                  base_status=base, separate_candidate=proposal, close_disposition=disposition,
                                  coverage=coverage[key]["source_observation"], event_type=event["event_type"] if event else None,
                                  event_status=event["usability"] if event else "UNKNOWN",
                                  event_source_status=event["source_status"] if event else None,
                                  close_cash_failure=projection[key]["cash_failure"], close_basis_failure=projection[key]["basis_failure"],
                                  close_gap=price_gap(base, projection[key], event),
                                  strict_price_change_status="OK" if strict else "UNKNOWN", edge_potential=potential,
                                  source_change_bp=changes[0], m0_change_bp=changes[1], m1_change_bp=changes[2], m2_change_bp=changes[3],
                                  total_return_status="UNKNOWN"))
    return links, chains


def pair_coverage(chains, hypothetical):
    possible_edges, covered_edges, full_chains = 0, 0, 0
    for chain in chains:
        flags = chain.included(hypothetical)
        possible_edges += len(flags) - 1
        covered_edges += sum(a and b for a, b in zip(flags, flags[1:]))
        full_chains += all(flags)
    return possible_edges, covered_edges, len(chains), full_chains


def gaps_report(calendar, chains, candidates):
    cohort_names = ("ALL_KNOWN_KEYS", "ACTIVE")
    cases = [("STRICT", None, set()), ("ALL_CANDIDATES", None, candidates)]
    cases.extend(("OMIT_ONE", k, candidates - {k}) for k in sorted(candidates))
    result = []
    for window in (None, *calendar.signals):
        window_chains = [chain for chain in chains.values() if window is None or chain.signal == window]
        for cohort in cohort_names:
            scope = [chain for chain in window_chains if cohort == "ALL_KNOWN_KEYS" or chain.active]
            n, strict_e, count, strict_c = pair_coverage(scope, set())
            for scenario, omitted, enabled in cases:
                edge_total, covered, chain_total, full = pair_coverage(scope, enabled)
                require((edge_total, chain_total) == (n, count), "scenario denominator changed")
                result.append(dict(window=window or "ALL_WINDOWS", cohort=cohort, scenario=scenario,
                                   omitted_signal=omitted[0] if omitted else None, omitted_date=omitted[1] if omitted else None,
                                   omitted_security_id=omitted[2] if omitted else None, eligible_intervals=n,
                                   covered_intervals=covered, interval_share=str(Fraction(covered, n)),
                                   eligible_chains=count, complete_chains=full, chain_share=str(Fraction(full, count)),
                                   intervals_added_vs_strict=covered - strict_e, chains_added_vs_strict=full - strict_c))
    return result


def conditional_report(chains, candidates, proposals):
    output = []
    for k in sorted(candidates):
        signal, day, sid = k
        chain = chains[signal, sid]
        pos = chain.dates.index(day)
        with_all = chain.included(candidates)
        without_this = chain.included(candidates - {k})
        left, right = chain.dates[pos - 1], chain.dates[pos + 1] if pos + 1 < len(chain.dates) else None
        lost = sum(1 for i in (pos - 1, pos) if i + 1 < len(chain.dates)
                   and with_all[i] and with_all[i + 1] and not (without_this[i] and without_this[i + 1]))
        lost_chain = int(all(with_all) and not all(without_this))
        output.append(dict(signal=signal, date=day, security_id=sid, active_on_signal=chain.active,
                           prior_date=left, next_date=right, base_status="UNKNOWN", candidate_status="SCENARIO_ONLY",
                           scheduled=proposals[k]["scheduled"], strict_interval_before=chain.available[pos - 1] and chain.available[pos],
                           strict_interval_after=bool(right and chain.available[pos] and chain.available[pos + 1]),
                           potential_interval_before=with_all[pos - 1] and with_all[pos],
                           potential_interval_after=bool(right and with_all[pos] and with_all[pos + 1]),
                           strict_full_chain=all(chain.available), potential_full_chain=all(with_all),
                           omit_intervals_lost_all_known=lost, omit_chains_lost_all_known=lost_chain,
                           omit_intervals_lost_active=lost if chain.active else 0,
                           omit_chains_lost_active=lost_chain if chain.active else 0, account_use="NOT_GRANTED"))
    return output
