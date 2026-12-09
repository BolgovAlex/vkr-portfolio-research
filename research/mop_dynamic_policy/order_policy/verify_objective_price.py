"""Проверка влияния расчетной цены только на целевую функцию."""

from decimal import Decimal as D

from .policy import choose_order_package


INPUT = {
    'names': ('A', 'B'),
    'scenario_returns': ((D('-0.10'), D('-0.05')), (0, 0)),
    'probabilities': (D('0.10'), D('0.90')),
    'held': (1, 0),
    'marks': (100, 100),
    'nav': 250,
    'cash': 150,
    'fee': D('0.01'),
    'base_orders': (('A', -1, 90), ('B', 1, 110)),
}


def decision(**updates):
    return choose_order_package(**(INPUT | updates))


def main():
    limits = decision()
    slippage = decision(objective_slippage_bps=10)
    assert limits.rejected == slippage.rejected == ()
    for left, right in zip(limits.packages, slippage.packages, strict=True):
        assert left.name == right.name
        assert left.orders == right.orders
        assert left.submitted_notional == right.submitted_notional
        assert left.worst_terminal_nav == right.worst_terminal_nav
        assert left.upper_loss_probability == right.upper_loss_probability
        assert left.passes_risk_limit == right.passes_risk_limit

    limit_base, objective_base = limits.packages[0], slippage.packages[0]
    assert limit_base.name == objective_base.name == 'base'
    assert objective_base.worst_terminal_nav == limit_base.full_fill_terminal_nav == (D('223'), D('228'))
    assert objective_base.full_fill_terminal_nav == (D('242.800'), D('247.800'))
    assert objective_base.upper_loss_probability == D('0.10')
    assert objective_base.expected_log_gross > limit_base.expected_log_gross

    assert decision(cash=105).rejected == decision(cash=105, objective_slippage_bps=10).rejected == (
        ('base', 'insufficient_cash'),
    )
    binding_orders = (('A', -1, 100), ('B', 1, 100))
    assert decision(base_orders=binding_orders) == decision(base_orders=binding_orders, objective_slippage_bps=10)
    print('Цена целевой функции проверена, риск и обеспечение сохраняют цены лимитов')


if __name__ == '__main__':
    main()
