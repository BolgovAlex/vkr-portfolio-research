"""Track verified dividend claims on undelivered whole stock without unlocking USD."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pandas as pd

from integration.corporate_events_i1 import Instrument
from tools.s09 import s04_economic_rights as economic
from tools.s09 import wide_2020_risk_gate as gate


@dataclass(frozen=True)
class LockedDividend:
    ex_date: date
    child: str
    pay_date: date
    amount_usd: Decimal
    source: str

    def __post_init__(self):
        amount = Decimal(str(self.amount_usd))
        if (not self.child or not self.source.startswith('https://') or not amount.is_finite()
                or amount <= 0 or self.pay_date < self.ex_date):
            raise ValueError('Locked dividends require verified dated positive USD terms')
        object.__setattr__(self, 'amount_usd', amount)

    @property
    def alias(self):
        return f'LOCKED-DIV-{self.child}-{self.ex_date}'


@dataclass(frozen=True)
class LockedDividendTape:
    rights: economic.RightsTape
    dividends: tuple

    def __post_init__(self):
        dated = {(term.ex_date, term.child) for term in self.dividends}
        if len(dated) != len(self.dividends) or dated & self.rights.spin_offs.keys():
            raise ValueError('Duplicate or overlapping locked dividend')
        for term in self.dividends:
            origins = [(day, parent, grant) for (day, parent), grant in self.rights.spin_offs.items()
                       if grant.child == term.child and day < term.ex_date]
            if (not origins or term.child in self.rights.split_fractions.values()
                    or any(parent in self.rights.locked_ids or grant.numerator % grant.denominator
                           for _, parent, grant in origins)
                    or any(grant.child == term.child and day == term.ex_date
                           for (day, _), grant in self.rights.spin_offs.items())):
                raise ValueError(f'Cannot prove whole locked shares on {term.ex_date}: {term.child}')

    @property
    def blocked_cash_ids(self):
        return {term.alias for term in self.dividends}

    @property
    def economic_tape(self):
        # Each shadow unit carries the issuer's per-share USD amount as a fixed mark.
        # It is independent of broker credit and follows the verified whole-share count.
        claims = {(term.ex_date, term.child): economic.SpinOff(term.alias, 1, 1) for term in self.dividends}
        return replace(self.rights, spin_offs=self.rights.spin_offs | claims)

    def prepare(self, tape):
        marks, events, signals, clocks, releases, cta, halts, trade, instruments, files = tape
        registered = {item.instrument_id: item for item in instruments}
        if self.blocked_cash_ids & registered.keys():
            raise ValueError('A blocked cash alias collides with a registered instrument')
        edited = dict(events)
        claim_marks = []
        for term in self.dividends:
            if term.ex_date not in clocks:
                raise ValueError(f'Locked dividend ex-date absent from replay calendar: {term.ex_date}')
            if term.child not in registered:
                registered[term.child] = Instrument(term.child, term.child)
            row = edited.get(term.ex_date, {}).get(term.child)
            if row is not None:
                if row.basis_failure or row.split_ratio != 1 or row.event_type != 'dividends':
                    raise ValueError(f'Locked dividend would obscure another action: {term.child}')
                if not row.cash_failure and (Decimal(str(row.cash_usd)) != term.amount_usd
                                             or row.payable_on.date() != term.pay_date):
                    raise ValueError(f'Locked dividend would replace different confirmed terms: {term.child}')
                edited[term.ex_date] = {key: event for key, event in edited[term.ex_date].items() if key != term.child}
            days = [pd.Timestamp(day) for day in clocks if day >= term.ex_date]
            index = pd.MultiIndex.from_arrays([days, [term.alias] * len(days)], names=marks.index.names)
            quote = pd.DataFrame({economic.MARK: [float(term.amount_usd)] * len(days),
                                  'quote_status': 'locked_issuer_cash_without_broker_credit'}, index=index)
            claim_marks.append(quote)
        if claim_marks:
            marks = pd.concat([marks, *claim_marks], verify_integrity=True).sort_index()
        if any(key in self.blocked_cash_ids for frame in signals.values() for key in frame.security_id):
            raise ValueError('A blocked cash alias cannot enter the selection universe')
        return self.economic_tape.prepare((marks, edited, signals, clocks, releases, cta, halts, trade,
                                          list(registered.values()), files))

    @contextmanager
    def adapt(self):
        """Keep verified locked cash in NAV and out of market-risk weights and spendable USD."""
        aliases = self.blocked_cash_ids
        vectorize, assess, validate = gate.array_weights, gate.assess, gate.independent_assess

        def market_weights(weights):
            return {key: weight for key, weight in weights.items() if key not in aliases}

        def arrays(names, weights):
            return vectorize(names, market_weights(weights))

        def only_risky(states):
            return {label: {**record, 'weights': market_weights(record['weights'])}
                    for label, record in states.items()}

        def design(factors, names, covariance, states, profile):
            return assess(factors, names, covariance, only_risky(states), profile)

        def validation(names, history, law, covariance, states, profile, config, seed):
            return validate(names, history, law, covariance, only_risky(states), profile, config, seed)

        with (self.economic_tape.adapt(), patch.object(gate, 'array_weights', arrays),
              patch.object(gate, 'assess', design), patch.object(gate, 'independent_assess', validation)):
            yield
