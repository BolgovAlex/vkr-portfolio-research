"""Fail-closed opening evidence for the S04 dated settlement engine."""

from dataclasses import dataclass
from datetime import date

from integration import corporate_events_i1 as B
from tools.s04_final.terminal import TerminalConversion, TerminalLedger
from tools.s04_next.calendar import CalendarNextOpen


@dataclass(frozen=True)
class VenueOpen:
    instrument_id: str
    session: date
    mic: str
    status: str
    evidence: B.Evidence


@dataclass(frozen=True)
class OpeningPrice:
    instrument_id: str
    session: date
    mic: str
    quote: B.Price


class VenueNextOpen(CalendarNextOpen):
    """Only an exact instrument/session/MIC match can reach the opening journal."""

    def __init__(self, ledger, sessions, *, listing_mics, **config):
        if not isinstance(ledger, TerminalLedger):
            raise B.ValidationError('Venue replay requires the terminal-capable Decimal ledger')
        super().__init__(ledger, sessions, **config)
        self.listing_mics = dict(listing_mics)
        if not self.listing_mics.keys() <= ledger.instruments.keys():
            raise B.ValidationError('Listing venue requires a registered permanent security ID')

    def run(self, *, day, opens, closes, venue, before=(), payments=(), unresolved=(), blackout=False):
        statuses = {}
        accepted = {}
        status_sources = {}
        before = tuple(before)
        converting = {action.old_id for action in before if type(action) is TerminalConversion}
        canceled = converting | {key for key in self.listing_mics if self.ledger.canceled(key)}
        when = B.Moment(day, B.Phase.OPEN)
        allowed = {B.EvidenceStatus.VERIFIED}
        if self.ledger.data_mode is B.DataMode.SYNTHETIC:
            allowed.add(B.EvidenceStatus.SYNTHETIC)
        for key, listing_mic in self.listing_mics.items():
            record = venue.get(key)
            if key in canceled:
                statuses[key] = 'canceled_security'
                continue
            if (record is None or record.instrument_id != key or record.session != day
                    or not listing_mic or record.mic != listing_mic
                    or record.evidence.available_at != when
                    or record.evidence.status not in allowed):
                continue
            statuses[key] = record.status
            status_sources[key] = record.evidence.source
            opening = opens.get(key)
            if (record.status == 'quoted_regular_way' and opening is not None
                    and (opening.instrument_id, opening.session, opening.mic) == (key, day, listing_mic)
                    and opening.quote.evidence.status in allowed
                    and self._validate_quote(day, B.Phase.OPEN, opening.quote, execution=True)):
                accepted[key] = opening.quote
        current_closes = {key: quote for key, quote in closes.items() if key not in canceled}
        previous = len(self.trace)
        result = super().run(day=day, opens=accepted, closes=current_closes, status=statuses, before=before,
                             payments=payments, unresolved=unresolved, blackout=blackout)
        for entry in self.trace[previous:]:
            if entry['kind'] in {'fill', 'order_refused'}:
                key = entry['instrument_id']
                entry['listing_mic'] = self.listing_mics.get(key)
                entry['venue_status_source'] = status_sources.get(key)
        return result
