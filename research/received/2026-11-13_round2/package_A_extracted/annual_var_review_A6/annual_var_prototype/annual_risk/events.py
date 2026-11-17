"""Explicit extension point; verified corporate-event accounting is NOT supplied.

The synthetic examples have no dividends, splits, spin-offs, taxes, or corporate
events. Never combine total-return adjusted prices and cash dividends here.
A future adapter must define actual units, ex/pay dates, split/price conventions,
receivables, new security handling, and terminal receivable valuation, then pass
independent corporate-event fixtures before use with market data.
"""

from typing import Protocol

import numpy as np

from .ledger import PortfolioState


class CorporateActionHandler(Protocol):
    def apply_boundary(
        self,
        *,
        step: int,
        state: PortfolioState,
        previous_prices: np.ndarray,
        next_prices: np.ndarray,
    ) -> None:
        """Apply due events after a market interval, before the next decision.

This engine-side hook may adjust units/cash for the current boundary only;
the locked reserve must remain unchanged. It is not passed to the policy.
Adding new securities requires extending the fixed-universe state first.
"""
        ...


class NoCorporateActions:
    def apply_boundary(self, *, step, state, previous_prices, next_prices) -> None:
        return None
