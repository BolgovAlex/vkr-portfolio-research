"""Искусственные счета и минимальный самостоятельный проверяющий по контракту R29"""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window as r27
from research.hq_reviews.r28.results.sol_2.assembly import TERM_FIELDS

from .consumption import EvidencePin, KEY, NATIVE_KEY, SKIP, consume_window


JUNE, MARCH, PFE_DAY = "2020-06-12", "2020-03-13", "2020-11-17"
DTE, MRK, VRSK, PFE = "CUSIP.233331107", "CUSIP.58933Y105", "CUSIP.92345Y106", "CUSIP.717081103"


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha(raw):
    return sha256(raw).hexdigest()


def event(window, day, sid, kind, origin, amount, planned, per_share):
    key = dict(model=window.model, date=day, security_id=sid, type=kind, origin=origin)
    return dict(**key, amount_usd=amount), dict(**key, planned=planned, per_share=per_share)


class FixtureResolver:
    """Проверить отдельные искусственные факты. Байты и опись не берутся из результата Terra B"""

    def __init__(self, path, model, signal, facts):
        self.path, self.model, self.signal, self.facts = path, model, signal, facts
        self.calls = []

    def __call__(self, root, slot, before, result, evidence, evidence_sha256):
        self.calls.append(result["conditions"][0]["date"])
        if sha(evidence) != evidence_sha256:
            raise ValueError("fixture_evidence_hash")
        proof = json.loads(evidence)
        actual = (slot["path"], slot["model"], slot["signal"], before)
        expected = (self.path, self.model, self.signal, proof["queue_sha256"])
        if actual != expected or proof["path"] != self.path or proof["scope"] != "SYNTHETIC":
            raise ValueError("fixture_evidence_context")
        today = proof["date"]
        permit, checkpoint = proof["positions_by_key"], proof["queue"]
        if (sha(encode(checkpoint)) != before or checkpoint["asof"] != self.facts[today]["previous"]
                or checkpoint["queue_complete"] is not True):
            raise ValueError("fixture_queue_binding")
        out = []
        for origin in result["conditions"]:
            key = tuple(origin[field] for field in NATIVE_KEY)
            specification = self.facts[today]["keys"][key]
            row = permit.get(key[3])
            if row is None:
                continue
            known = specification["dates"]
            if row["key"] != list(key) or set(row["quantities"]) != set(known):
                raise ValueError("fixture_position_key_or_dates")
            allow = key[4] == "dividends" and row["complete"] is True and all(
                type(row["quantities"][d]) is int and row["quantities"][d] == 0 for d in known
            )
            reason = "independent_fixture_zero" if allow else (
                "basis_event_not_new_accrual" if key[4] == "splits" else "unproved_zero_position")
            out.append(dict(zip(KEY, key), path=self.path, source_status="STOP", scope="SYNTHETIC",
                            action=SKIP if allow else "STOP", action_status="CONDITIONAL" if allow else "STOP",
                            reason=reason, queue_sha256=before, proof_sha256=sha(encode(row))))
        return out


class Sample:
    """Независимый искусственный счет на одно окно. Заявки и исполнения пусты"""

    def __init__(self, root, grid, slot, flags, gaps, through, *, june_native=None, old_right=False,
                 pfe_right=None, positive_mrk=False):
        self.root, self.grid, self.slot, self.through = root, grid, slot, through
        self.window = grid.window(slot["signal"], slot["model"], ledger.AFTER)
        w = self.window
        holdings = {VRSK: 7} if june_native else {}
        if positive_mrk:
            holdings[MRK] = 1
        opening = ledger.initial(w.model, w.signal, w.mode, "100000", holdings)
        self.scheduled, self.anchors = {}, []
        self.open_right = None
        if old_right:
            origin, old_rate = "2020-02-14", "0.5"
            self.open_right = ledger.Right(DTE, origin, MARCH, ledger.money(old_rate))
            opening = replace(opening, rights=(self.open_right,))
            self.add(event(w, MARCH, DTE, ledger.PAYMENT, origin, old_rate, MARCH, old_rate))
            self.anchors.append(event(w, origin, DTE, ledger.ENTITLEMENT, origin, old_rate, MARCH, old_rate)[1])
        if pfe_right:
            origin, due, per_share = (pfe_right[field] for field in ("origin", "scheduled_date", "per_share_usd"))
            self.add(event(w, origin, PFE, ledger.ENTITLEMENT, origin, "0", due, per_share))
        if june_native:
            self.anchors.extend(june_native[2])
        self.basis_right = pfe_right
        self.snapshot = ledger.snapshot(opening)
        self.files = inputs.seal_files(w, [], [])
        self.trust = inputs.trusted(self.snapshot["sha256"], self.files)
        self.facts, self.frames, self.proofs, self.pins = {}, {}, {}, {}
        self.events_seen, self.prices_seen = [], []
        self.missing_prices = set()
        days = tuple(date for date in grid.sessions.sessions if w.signal < date <= through)
        prev = dict(zip(days, (w.signal, *days)))
        for key in flags:
            signal, day, sid, kind, origin = key
            if signal != w.signal or day not in prev:
                continue
            alternative = gaps[key[:3]]["alternative"]
            possibles = [day, alternative] if alternative else [day]
            self.facts.setdefault(day, dict(previous=prev[day], keys={}))["keys"][
                (w.model, signal, day, sid, kind, origin)
            ] = dict(dates=possibles)
        for day in days:
            self.build(day, june_native if day == JUNE else None)
        self.verifier = FixtureResolver(slot["path"], w.model, w.signal, self.facts)

    def add(self, pair):
        amount, terms = pair
        self.scheduled.setdefault(amount["date"], []).append(pair)
        if amount["type"] == ledger.ENTITLEMENT:
            self.anchors.append(terms)

    def queue(self, previous):
        rights = []
        if self.open_right and previous < self.open_right.planned:
            rights.append(dict(security_id=DTE, origin=self.open_right.origin, amount_usd="0.5", planned=MARCH))
        if self.basis_right and self.basis_right["origin"] <= previous:
            rights.append({field: self.basis_right[field] for field in ("security_id", "amount_usd", "origin")})
        return dict(asof=previous, queue_complete=True, rights=rights)

    def build(self, day, june_native):
        w = self.window
        spec = self.facts.get(day)
        events, terms = map(list, zip(*self.scheduled[day])) if day in self.scheduled else ([], [])
        raw = dict(status="CONDITIONAL", last_closed_date=day, events=events, event_terms=terms,
                   conditions=[], source_completeness="SYNTHETIC_ONLY", stop={})
        if spec is not None:
            previous = spec["previous"]
            queue = self.queue(previous)
            if june_native:
                raw, queue = deepcopy(june_native[:2])
            queue_hash = sha(encode(queue))
            if not june_native:
                for key in spec["keys"]:
                    row = dict(zip(NATIVE_KEY, key), source_status="STOP", asof=previous,
                               queue_sha256=queue_hash, reason="source_stop_before_quantity")
                    raw["conditions"].append(row)
                    if key[4] == "splits":
                        raw.update(status="STOP", last_closed_date=previous,
                                   stop=dict(reason="basis_event_not_new_accrual"))
            positions = {key[3]: dict(key=list(key), quantities=dict.fromkeys(fact["dates"], 0), complete=True)
                         for key, fact in spec["keys"].items()}
            proof = encode(dict(path=self.slot["path"], date=day, scope="SYNTHETIC", queue=queue,
                                queue_sha256=queue_hash, positions_by_key=positions))
            self.proofs[day] = proof
            self.pins[day] = EvidencePin(self.slot["path"], w.model, w.signal, day, previous, queue_hash, sha(proof))
        self.frames[day] = raw

    def quote(self, day, sid):
        self.prices_seen.append((day, sid))
        missing = (day, sid) in self.missing_prices
        return dict(signal=self.window.signal, date=day, security_id=sid, status="UNKNOWN" if missing else "OK",
                    value_usd=None if missing else "100", reason="fixture_required_price_missing" if missing else "",
                    source_status="UNKNOWN" if missing else "SYNTHETIC")

    def event_day(self, day):
        self.events_seen.append(day)
        return self.frames[day]

    def run(self, *, synthetic=True, resolve=True, slot=None, proofs=None, pins=None):
        terms = r27.encode_csv(TERM_FIELDS, self.anchors)
        verify = self.verifier if resolve is True else resolve if callable(resolve) else None
        self.used_pins = self.pins if pins is None else pins
        return consume_window(
            self.root, self.slot if slot is None else slot, self.window, self.grid.sessions,
            self.snapshot, self.files, self.trust, quote=self.quote, event_day=self.event_day,
            origin_tape=terms, origin_sha256=sha(terms), synthetic=synthetic, resolve=verify,
            evidence_for_day=(self.proofs if proofs is None else proofs).get,
            evidence_pins=self.used_pins, through=self.through,
        )
