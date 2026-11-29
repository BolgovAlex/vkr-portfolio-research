"""Resolve dated changes of legal keys for one-for-one continuity audits."""

import csv
import hashlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd


PRICE = 'nominal_close_candidate_usd'
ACTION_FIELDS = ('event_type', 'cash_failure', 'basis_failure', 'cash_usd', 'payable_on', 'split_ratio')


@dataclass(frozen=True)
class Move:
    ticker: str
    old_id: str
    new_id: str
    first_session: date
    policy: str = 'native'
    archive_path: Path | None = None
    archive_sha256: str = ''
    source_url: str = ''


class IdentityBridge:
    def __init__(self, moves):
        self.moves = tuple(moves)
        assert all(move.policy in ('native', 'valuation_only') for move in self.moves)
        old_ids = {move.old_id for move in self.moves}
        new_ids = {move.new_id for move in self.moves}
        assert len(self.moves) == len(old_ids) == len(new_ids)
        assert old_ids.isdisjoint(new_ids)
        self.by_old = {move.old_id: move for move in self.moves}
        self.valuation_only_from = {issue: move.first_session for move in self.moves
                                    if move.policy == 'valuation_only' for issue in (move.old_id, move.new_id)}

    @classmethod
    def read(cls, path):
        with path.open(newline='') as stream:
            rows = list(csv.DictReader(stream))
        assert all(Decimal(row['shares_after_per_before']) == 1 and row['source_url'].startswith('https://')
                   for row in rows)
        return cls(Move(row['ticker'], row['old_id'], row['new_id'], date.fromisoformat(row['first_session']),
                        row.get('policy') or 'native',
                        path.parent / row['archive_path'] if row.get('archive_path') else None,
                        row.get('archive_sha256', ''), row['source_url'])
                   for row in rows)

    def issue(self, day, issue):
        move = self.by_old.get(issue)
        return move.new_id if move is not None and day >= move.first_session else issue

    def keys(self, keys):
        return {(day, self.issue(day, issue)) for day, issue in keys}

    def market_keys(self, keys):
        return self.keys((day, issue) for day, issue in keys
                         if issue not in self.valuation_only_from or day < self.valuation_only_from[issue])

    def market_days(self, sets):
        return {day: {issue for d, issue in self.market_keys((day, issue) for issue in issues)}
                for day, issues in sets.items()}

    def day_sets(self, sets):
        return {day: {self.issue(day, issue) for issue in issues} for day, issues in sets.items()}

    def apply_at_open(self, day, issues):
        for move in self.moves:
            if day == move.first_session and move.old_id in issues:
                issues = (issues - {move.old_id}) | {move.new_id}
        return issues

    def check_inputs(self, marks, actions, nominations, valuation=None, market_keys=()):
        result = {}
        native_ids = set(marks.index.get_level_values('security_id'))
        for move in self.moves:
            old = marks.xs(move.old_id, level='security_id')[PRICE]
            start = pd.Timestamp(move.first_session)
            if move.policy == 'valuation_only':
                assert move.new_id not in native_ids and move.archive_path is not None, move
                assert move.new_id in (valuation or {}).get(move.first_session, set()), move
                assert move.source_url.startswith('https://') and len(move.archive_sha256) == 64, move
                assert hashlib.sha256(move.archive_path.read_bytes()).hexdigest() == move.archive_sha256, move
                with move.archive_path.open(newline='') as stream:
                    archive_rows = list(csv.DictReader(stream))
                archive = {pd.Timestamp(row['date']): Decimal(row['close_usd']) for row in archive_rows}
                assert len(archive) == len(archive_rows), move
                legacy = old.loc[old.index >= start].dropna()
                assert all(day in archive and Decimal(str(value)) == archive[day]
                           for day, value in legacy.items()), move
                new = old.iloc[:0]
            elif move.new_id in native_ids:
                new = marks.xs(move.new_id, level='security_id')[PRICE]
            else:
                assert move.new_id in (valuation or {}).get(move.first_session, set()), move
                assert not old.loc[old.index >= start].notna().any(), move
                assert all(move.old_id not in issues and move.new_id not in issues
                           for day, issues in nominations.items() if day >= move.first_session), move
                assert not any(day >= move.first_session and issue in (move.old_id, move.new_id)
                               for day, issue in market_keys), move
                new = old.iloc[:0]

            joined = pd.concat([old.loc[old.index >= start], new.loc[new.index >= start]],
                               axis=1, join='inner', keys=['old', 'new'])
            quoted = joined.dropna()
            assert quoted.old.eq(quoted.new).all(), move
            touched = []
            duplicates = []
            for day, entries in actions.items():
                if day < move.first_session or move.old_id not in entries:
                    continue
                old_event = entries[move.old_id]
                assert old_event.source_symbol == move.ticker, (move, day)
                touched.append(str(day))
                new_event = entries.get(move.new_id)
                if new_event is not None:
                    assert new_event.source_symbol == move.ticker, (move, day)
                    for field in ACTION_FIELDS:
                        left, right = getattr(old_event, field), getattr(new_event, field)
                        if pd.isna(left) or pd.isna(right):
                            assert pd.isna(left) and pd.isna(right), (move, day, field)
                        else:
                            assert left == right, (move, day, field)
                    duplicates.append(str(day))
            result[move.ticker] = {
                'old_id': move.old_id,
                'successor_id': move.new_id,
                'first_session': str(move.first_session),
                'overlapping_known_prices': {str(day.date()): float(value) for day, value in quoted.old.items()},
                'old_event_dates_remapped': sorted(touched),
                'equal_dual_event_dates': sorted(duplicates),
                'old_nomination_dates_remapped': sorted(str(day) for day, issues in nominations.items()
                                                       if day >= move.first_session and move.old_id in issues),
            }
            if move.new_id not in native_ids:
                result[move.ticker]['successor_supported_only_by_valuation'] = True
            if move.policy == 'valuation_only':
                result[move.ticker]['legacy_archive_checked_rows'] = len(legacy)
                result[move.ticker]['legacy_archive_checked_dates'] = len(set(legacy.index))
                result[move.ticker]['legacy_market_keys_discarded'] = sorted(
                    (str(day), issue) for day, issue in market_keys
                    if day >= move.first_session and issue in (move.old_id, move.new_id))
        return result
