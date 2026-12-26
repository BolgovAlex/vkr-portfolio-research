"""Денежные слагаемые одной фиксированной заявки R54"""

from .bridge import SCOPE


MICRO_PER_CENT = 10_000
FEE_PER_CENT = 3
BUY_PER_CENT = MICRO_PER_CENT + FEE_PER_CENT
MODELS = ('H', 'B', 'M')


def fill_at(row, cents):
    """Рассчитать исход фиксированной ненулевой заявки по одной условной цене"""
    change, limit = row['change'], row['limit_cents']
    if (type(change) is not int or change == 0 or type(limit) is not int or limit <= 0
            or type(cents) is not int or cents <= 0 or (change < 0 and -change > row['held'])):
        raise ValueError(f"{row.get('security_id', '')}: invalid fixed order or trade quote")
    accepted = cents <= limit if change > 0 else cents >= limit
    quantity = change if accepted else 0
    gross = abs(quantity) * cents * MICRO_PER_CENT
    fee = abs(quantity) * cents * FEE_PER_CENT
    debit = gross + fee if quantity > 0 else 0
    sales = gross - fee if quantity < 0 else 0
    return {
        'signed_qty': quantity, 'trade_cents': cents if accepted else None,
        'gross_micro': gross, 'fee_micro': fee, 'buy_debit_micro': debit, 'sales_net_micro': sales,
        'trade_flow_micro': sales - debit, 'reserve_micro': change * limit * BUY_PER_CENT if change > 0 else 0,
        'reason': 'FILLED' if accepted else 'LIMIT',
    }
