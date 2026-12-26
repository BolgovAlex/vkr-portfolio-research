"""Чувствительность расхода первого пакета к ухудшению цен"""

from collections import defaultdict
from fractions import Fraction
from typing import NamedTuple

from .inputs import ARCHIVE, FIRST_SIGNAL, MODELS, Stop, exact, usd_text


FIRST_EXECUTION = '2020-01-02'
WITH_FEE = 1 + Fraction(3, 10_000)
ROOM_FIELDS = ('model', 'security_id', 'quantity', 'archive_debit_usd', 'limit_debit_usd', 'room_usd', 'scope')
RANK_FIELDS = ('model', 'rank', 'security_id', 'room_usd', 'cumulative_room_usd', 'cumulative_fraction', 'scope')
CONCENTRATION_FIELDS = ('model', 'issues', 'positive_room_issues', 'total_room_usd', 'min_issues_50', 'min_issues_90', 'scope')
CURVE_FIELDS = ('model', 'archive_debit_usd', 'slope_usd', 'limit_debit_usd', 'scope')
SCENARIO_FIELDS = ('step', 'security_id', 'archive_price_usd', 'limit_price_usd', 'issue_room_usd',
                   'cumulative_fraction', 'h_debit_usd', 'b_debit_usd', 'm_debit_usd', 'h_minus_b_usd',
                   'h_minus_m_usd', 'b_minus_m_usd', 'scope')


class Purchase(NamedTuple):
    model: str
    security_id: str
    quantity: int
    archive_debit: Fraction
    limit_debit: Fraction

    @property
    def room(self):
        return self.limit_debit - self.archive_debit


def first_packet(rows, table):
    """Отобрать закрепленный первый пакет и проверить уникальность ключей"""
    result = {}
    for row in rows:
        if row['signal'] != FIRST_SIGNAL:
            continue
        model, security = row['model'], row['security_id']
        key = {'table': table, 'model': model, 'security_id': security}
        if row['execution'] != FIRST_EXECUTION or model not in MODELS or not security:
            raise Stop('Некорректный ключ первого пакета', key)
        if (model, security) in result:
            raise Stop('Дубль ключа первого пакета', key)
        result[model, security] = row
    return result


def first_purchases(order_rows, fill_rows):
    orders = first_packet(order_rows, 'archive_orders')
    fills = first_packet(fill_rows, 'fills')
    missing = orders.keys() ^ fills.keys()
    if missing:
        model, security = min(missing)
        raise Stop('Ключ покупки и исполнения расходятся', {'model': model, 'security_id': security})
    if {model for model, _ in orders} != set(MODELS):
        raise Stop('Нет первого пакета по одной из книг')
    purchases = []
    prices = {}
    for model, security in sorted(orders, key=lambda key: (MODELS.index(key[0]), key[1])):
        key = {'model': model, 'security_id': security}
        order = orders[model, security]
        fill = fills[model, security]
        try:
            qty = int(order['signed_order'])
            filled = int(fill['archived_fill'])
        except ValueError as error:
            raise Stop('Недопустимое количество покупки', key) from error
        archive_price = exact(fill['fill_price_usd'], key)
        limit = exact(order['order_limit_usd'], key)
        if qty <= 0 or filled != qty or not 0 < archive_price <= limit:
            raise Stop('Нет полного исполнения первого пакета в пределах лимита', key)
        if prices.setdefault(security, (archive_price, limit)) != (archive_price, limit):
            raise Stop('Цена или лимит общего выпуска различается между книгами', key)
        purchases.append(Purchase(model, security, qty, qty * archive_price * WITH_FEE, qty * limit * WITH_FEE))
    return purchases, prices


def ranked_rooms(rooms):
    return sorted(rooms, key=lambda security: (-rooms[security], security))


def rank_output(rooms, ranked):
    rank_rows, summary = [], []
    for model, weights in rooms.items():
        total = sum(weights.values(), Fraction(0))
        targets = {50: total / 2, 90: total * Fraction(9, 10)}
        required = {} if total else dict.fromkeys(targets, 0)
        cumulative = Fraction(0)
        for rank, security in enumerate(ranked[model], 1):
            room = weights[security]
            cumulative += room
            rank_rows.append(dict(model=model, rank=rank, security_id=security, room_usd=usd_text(room),
                                  cumulative_room_usd=usd_text(cumulative),
                                  cumulative_fraction=str(cumulative / total) if total else 'UNDEFINED', scope=ARCHIVE))
            for percent, target in targets.items():
                if cumulative >= target:
                    required.setdefault(percent, rank)
        summary.append(dict(model=model, issues=len(weights), positive_room_issues=sum(value > 0 for value in weights.values()),
                            total_room_usd=usd_text(total), min_issues_50=required[50],
                            min_issues_90=required[90], scope=ARCHIVE))
    return rank_rows, summary


def scenario_row(step, security, prices, cost, issue_room, fraction):
    archive, limit = prices[security] if security else (None, None)
    h, b, m = (cost[model] for model in MODELS)
    return dict(step=step, security_id=security, archive_price_usd=usd_text(archive) if archive is not None else '',
                limit_price_usd=usd_text(limit) if limit is not None else '', issue_room_usd=usd_text(issue_room),
                cumulative_fraction=fraction, h_debit_usd=usd_text(h), b_debit_usd=usd_text(b), m_debit_usd=usd_text(m),
                h_minus_b_usd=usd_text(h - b), h_minus_m_usd=usd_text(h - m), b_minus_m_usd=usd_text(b - m), scope=ARCHIVE)


def sequential_scenario(archive_costs, prices, rooms, ranked_joint):
    """Поднимать общую цену выпуска до лимита по одному выпуску за шаг"""
    costs = archive_costs.copy()
    total = sum(rooms['JOINT'].values(), Fraction(0))
    cumulative = Fraction(0)
    fraction = '0' if total else 'UNDEFINED'
    result = [scenario_row(0, '', prices, costs, Fraction(0), fraction)]
    for step, security in enumerate(ranked_joint, 1):
        contribution = rooms['JOINT'][security]
        cumulative += contribution
        for model in MODELS:
            costs[model] += rooms[model].get(security, Fraction(0))
        fraction = str(cumulative / total) if total else 'UNDEFINED'
        result.append(scenario_row(step, security, prices, costs, contribution, fraction))
    return result


def analyze_prices(order_rows, fill_rows):
    """Вернуть точные выходные таблицы Sol 4 для закрепленных заявок"""
    purchases, prices = first_purchases(order_rows, fill_rows)
    rooms = {model: {} for model in MODELS}
    joint_room = defaultdict(Fraction)
    archive_costs = dict.fromkeys(MODELS, Fraction(0))
    room_rows = []
    for row in purchases:
        rooms[row.model][row.security_id] = row.room
        joint_room[row.security_id] += row.room
        archive_costs[row.model] += row.archive_debit
        room_rows.append(dict(model=row.model, security_id=row.security_id, quantity=row.quantity,
                              archive_debit_usd=usd_text(row.archive_debit), limit_debit_usd=usd_text(row.limit_debit),
                              room_usd=usd_text(row.room), scope=ARCHIVE))
    rooms['JOINT'] = joint_room
    ranked = {model: ranked_rooms(weights) for model, weights in rooms.items()}
    rankings, concentration = rank_output(rooms, ranked)
    curve = []
    for model in MODELS:
        archive = archive_costs[model]
        slope = sum(rooms[model].values(), Fraction(0))
        curve.append(dict(model=model, archive_debit_usd=usd_text(archive), slope_usd=usd_text(slope),
                          limit_debit_usd=usd_text(archive + slope), scope=ARCHIVE))
    return {
        'price_room.csv': (ROOM_FIELDS, room_rows),
        'price_ranking.csv': (RANK_FIELDS, rankings),
        'price_concentration.csv': (CONCENTRATION_FIELDS, concentration),
        'price_curve.csv': (CURVE_FIELDS, curve),
        'price_scenario.csv': (SCENARIO_FIELDS, sequential_scenario(archive_costs, prices, rooms, ranked['JOINT'])),
    }
