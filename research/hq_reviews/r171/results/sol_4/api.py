"""Группы последовательных поручений на закрепленном порядке R171"""

from r171 import feed


def _safe_block(stage, begin, end):
    """Проверка вершин блока кроме двух уже проверенных префиксов"""
    block = end ^ begin
    subset = (block - 1) & block
    while subset:
        if not stage.safe(begin | subset):
            return False
        subset = (subset - 1) & block
    return True


def _stage_batches(stage, order):
    """Минимум отправок на этапе при размерах групп 1, 2 и 4"""
    bits = {issue: 1 << pos for pos, issue in enumerate(stage.order)}
    if order is None or len(order) != len(bits) or set(order) != bits.keys():
        raise ValueError("Порядок не покрывает поручения этапа")

    prefixes = [0]
    for issue in order:
        prefixes.append(prefixes[-1] | bits[issue])
    if not all(stage.safe(mask) for mask in prefixes):
        raise ValueError("Недопустимый префикс закрепленного порядка")

    best2, best4 = [0], [0]
    unsafe = False
    for end in range(1, len(prefixes)):
        # Одиночная отправка допустима по уже проверенным префиксам
        count2, count4 = best2[-1] + 1, best4[-1] + 1
        for begin in range(max(0, end - 4), end - 1):
            if _safe_block(stage, prefixes[begin], prefixes[end]):
                count4 = min(count4, best4[begin] + 1)
                if end - begin == 2:
                    count2 = min(count2, best2[begin] + 1)
            else:
                unsafe = True
        best2.append(count2)
        best4.append(count4)

    return len(order), best2[-1], best4[-1], unsafe


def batches(rows):
    """Сводные счетчики групп и состояний по каждой исходной книге"""
    keys = ("active", "base", "route", "stop", "unknown", "tickets", "batches2", "batches4",
            "saved", "improved4", "unsafe_block")
    result = {name: dict.fromkeys(keys, 0) for name in feed.BOOKS}
    for row in rows:
        if not row["ready"]:
            continue
        for name, summary in result.items():
            book = row["books"][name]
            route = book["route"]
            status = route["status"]
            summary["active"] += 1
            summary[status.lower()] += 1
            if status not in ("BASE", "ROUTE"):
                continue

            legs = route["legs"]
            if len(legs) != 2:
                raise ValueError("Число этапов")
            first, second = (
                _stage_batches(feed.Stage(book, row["paths"], j), leg["order"])
                for j, leg in enumerate(legs)
            )
            tickets = first[0] + second[0]
            two = first[1] + second[1]
            four = first[2] + second[2]
            summary["tickets"] += tickets
            summary["batches2"] += two
            summary["batches4"] += four
            summary["saved"] += four < tickets
            summary["improved4"] += four < two
            summary["unsafe_block"] += first[3] or second[3]
    return result
