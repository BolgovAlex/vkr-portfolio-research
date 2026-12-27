"""Вымышленные исходы и аналитическая чувствительность к полной вариации"""

from fractions import Fraction as Q
from itertools import product

from adapter import START, LIMIT, WEIGHTS, TAIL, process

CUT = START - LIMIT
SYNTHETIC = "SYNTHETIC_ONLY"
CATEGORIES = {"L": CUT-1, "T": CUT, "S": CUT+1, "U": None}
ALL = frozenset(range(3))
GROUPS = tuple(frozenset(i for i in ALL if bits & (1 << i)) for bits in range(8))


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def request(values):
    return {"op": "loss_limit", "terminal_micro": list(values)}


def label(group):
    return "{" + ",".join(str(i) for i in sorted(group)) + "}"


def mass(group, weights=WEIGHTS):
    return sum((weights[i] for i in group), Q(0))


def threshold_distance(group):
    """Расстояние до q(group) <= 1/20. None означает пустое множество таких мер"""
    check(group <= ALL, "неизвестный режим")
    if group == ALL:
        return None, None
    p = mass(group)
    if p <= TAIL:
        return Q(0), WEIGHTS
    # Сохраняем пропорции внутри группы и вне нее
    q = tuple(w*TAIL/p if i in group else w*(1-TAIL)/(1-p) for i, w in enumerate(WEIGHTS))
    return p-TAIL, q


def distance_cell(group):
    distance, _ = threshold_distance(group)
    return "INF" if distance is None else str(distance)


def variation():
    rows = []
    for group in GROUPS[1:]:
        p = mass(group)
        distance, q = threshold_distance(group)
        row = dict(scope="ANALYTICAL_ONLY", bad_set=label(group), base_mass=p, max_allowed=TAIL,
                   tv_min=distance_cell(group), status="UNREACHABLE" if q is None else "ATTAINED",
                   q0=None, q1=None, q2=None, new_mass=None, tv_half_l1=None, tv_max_event=None)
        if q is None:
            check(group == ALL and p == 1, "не доказана недостижимость")
        else:
            check(sum(q) == 1 and min(q) >= 0 and mass(group, q) == TAIL,
                  "граница массы не достигнута")
            half = sum((abs(v-w) for v, w in zip(q, WEIGHTS)), Q(0))/2
            # Равенство двух формул TV на фиксированной мере из трех атомов
            event = max(abs(mass(s)-mass(s, q)) for s in GROUPS)
            check(distance == half == event == p-TAIL, "расстояние не совпало с нижней границей")
            row.update(q0=q[0], q1=q[1], q2=q[2], new_mass=mass(group, q),
                       tv_half_l1=half, tv_max_event=event)
        rows.append(row)
    return rows


def classify(values):
    result = process(request(values))
    check(result["status"] == "OK", "пример нарушает контракт")
    known = frozenset(i for i, x in enumerate(values) if x is not None and x < CUT)
    possible = known | frozenset(i for i, x in enumerate(values) if x is None)
    check(Q(result["bad_mass"]) == mass(known) and Q(result["upper_mass"]) == mass(possible),
          "несогласованная масса")
    return dict(bad_set=label(known), possible_set=label(possible),
                bad_mass=result["bad_mass"], missing_mass=result["missing_mass"],
                upper_mass=result["upper_mass"], verdict=result["verdict"],
                point_status="UNKNOWN" if result["var95_micro"] is None else "OK",
                tv_remove_proof=distance_cell(known), tv_exclude_all=distance_cell(possible))


def classification():
    rows = []
    for letters in product(CATEGORIES, repeat=3):
        values = [CATEGORIES[k] for k in letters]
        rows.append(dict(source=SYNTHETIC, pattern="".join(letters), c0_micro=values[0],
                         c1_micro=values[1], c2_micro=values[2], **classify(values)))
    return rows


def boundaries():
    rows = []
    for value in (CUT-1, CUT, CUT+1, 0, None):
        for last in (CUT, None):
            values = [value, CUT, last]
            rows.append(dict(source=SYNTHETIC, c0_micro=value, c1_micro=CUT, c2_micro=last,
                             loss0_micro=None if value is None else START-value, **classify(values)))
    return rows


# Это отдельные искусственные исходы без дат или ключей ценных бумаг
SAMPLE = {
    "H": (CUT, 80_000_000_000, START),
    "B": (CUT-1, CUT, 95_000_000_000),
    "M": (90_000_000_000, 74_000_000_000, CUT),
}


def stops():
    """Показывает последствия заданного статуса для доказательства, не управляет запуском"""
    rows = []
    for case in ("COMPLETE", "LOCAL_B2", "LOCAL_B0", "CLOCK_AFTER_0", "GLOBAL_CONFLICT"):
        for model, original in SAMPLE.items():
            row: dict = dict(source=SYNTHETIC, case=case, model=model, called=False,
                       c0_micro=None, c1_micro=None, c2_micro=None, status="STOP",
                       reason="недостоверен общий источник", bad_mass=None, missing_mass=None,
                       upper_mass=None, verdict=None, point_status=None)
            if case != "GLOBAL_CONFLICT":
                values: list[int | None] = list(original)
                if case == "CLOCK_AFTER_0":
                    values[1:] = [None, None]
                elif model == "B" and case in ("LOCAL_B0", "LOCAL_B2"):
                    values[0 if case == "LOCAL_B0" else 2] = None
                r = classify(values)
                row.update(called=True, c0_micro=values[0], c1_micro=values[1], c2_micro=values[2],
                           status="OK", reason="")
                for key in ("bad_mass", "missing_mass", "upper_mass", "verdict", "point_status"):
                    row[key] = r[key]
            rows.append(row)
    return rows


def calls():
    requests = [request([CUT-1, CUT, None]), request([None, None, None]),
                {"op": "loss_limit"}, request([CUT, -1, None])]
    return [dict(source=SYNTHETIC, request=q, response=process(q)) for q in requests]
