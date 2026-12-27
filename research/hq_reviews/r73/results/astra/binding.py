"""Связь с точными уравнениями двух изолированных копий R66"""

from contextlib import contextmanager
from fractions import Fraction as Q
import hashlib
import importlib
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile

RATES = (3, 10)
START_USD = 100_000
LABEL = "SYNTHETIC_ONLY"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@contextmanager
def isolated(name, source):
    """Уникальное имя пакета сохраняет локальные относительные импорты"""
    def belongs(key):
        return key == name or key.startswith(name+".")

    require(not any(map(belongs, sys.modules)), "конфликт имени модуля")
    spec = importlib.util.spec_from_file_location(name, source)
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    saved = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        sys.modules[name] = module
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.dont_write_bytecode = saved
        for key in list(sys.modules):
            if belongs(key):
                del sys.modules[key]


def inspect_point(bp, common, geometry, proof):
    """Одна заданная точка и одно направление. Условия оптимума не проверяются"""
    f = Q(bp, 10_000)
    require(f == common.FEE == geometry.F == proof.FEE, "FEE_MISMATCH")
    require(geometry.N == 16 and common.U == geometry.U == Q(1, 10)
            and common.V == geometry.V == Q(4, 5), "CAP_MISMATCH")
    c = (Q(4, 100), Q(6, 100)) + (Q(2, 100),)*14
    x = (Q(7, 100), Q(4, 100)) + c[2:]
    e = Q(0)
    labels = ["buy", "sell"] + ["hold"]*14
    buy = sum(max(v-u, 0) for u, v in zip(c, x))
    sell = sum(max(u-v, 0) for u, v in zip(c, x))
    turnover = buy + sell + e
    capital = 1 - common.FEE*turnover
    point = (capital, *x)
    require(0 < min(x) and max(x) < common.U*capital and sum(x) < common.V*capital,
            "недопустимая точка")
    key = ("SYNTHETIC-R73", bp)
    face, space = geometry.build(key, labels, False, c, e)
    equations = geometry.equations(c, e, face)
    center = space.coordinates(point)
    actual, _, turns = proof.affine_ranges(key, space, center, face, c, e)
    require(actual == point and turns == turnover and sum(c) + buy - sell == sum(x),
            "оборот или бюджет")
    dx = (Q(1), Q(-1)) + (Q(0),)*14
    dturn = geometry.dot(face.sign, dx)
    direction = (-2*f, *dx)
    require(dturn == 2 and space.lift(space.coordinates(direction, True), True) == direction,
            "направление вне касательного пространства")
    for _, row, rhs in equations:
        require(geometry.dot(row, point) == rhs and geometry.dot(row, direction) == 0,
                "невязка аффинного ограничения")
    # Один заданный шаг внутри той же грани дает независимую проверку наклона
    step = Q(1, 1000)
    shifted = tuple(v+step*d for v, d in zip(x, dx))
    next_a = 1 - common.FEE*(e+sum(abs(v-u) for u, v in zip(c, shifted)))
    require(next_a-capital == step*direction[0] and max(shifted) < common.U*next_a
            and sum(shifted) < common.V*next_a and shifted[0] > c[0] and 0 < shifted[1] < c[1],
            "контрольный сдвиг")
    return dict(source=LABEL, status="OK", bp=bp, common_fee=common.FEE, geometry_fee=geometry.F,
                proof_fee=proof.FEE, dimensions=len(c), buys=1, sells=1, holds=14,
                start_usd=START_USD, buy=buy, sell=sell, required_exit=e, turnover=turnover,
                turnover_usd=turnover*START_USD, fee_share=1-capital,
                fee_usd=(1-capital)*START_USD, after_share=capital, after_usd=capital*START_USD,
                issue_slack=common.U*capital-max(x), total_slack=common.V*capital-sum(x),
                affine_rows=len(equations), free=space.dimension, d_turnover=dturn,
                d_capital=direction[0], tangent_residual=direction[0]+common.FEE*dturn,
                point_residual=capital+common.FEE*turns-1, step=step, shifted_after=next_a)


def check_copy(assembly, root, bp):
    count = assembly.verify(root, bp)
    package = root / assembly.K / "kelly"
    name = f"_astra_r73_{bp}"
    with isolated(name, package/"__init__.py"):
        modules = []
        for part in ("common", "geometry", "proof"):
            module = importlib.import_module(f"{name}.{part}")
            require(module.__file__ is not None and
                    Path(module.__file__).resolve() == (package/(part+".py")).resolve(), "FOREIGN_IMPORT")
            modules.append(module)
        row = inspect_point(bp, *modules)
    require(assembly.verify(root, bp) == count, "измененная сборка")
    manifest = "".join(f"{digest(p)}  {p.relative_to(root).as_posix()}\n"
                       for p in sorted(root.rglob("*")) if p.is_file())
    row.update(files=count, program_sha256=digest(root / assembly.PROGRAM),
               files_sha256=hashlib.sha256(manifest.encode("ascii")).hexdigest())
    return row, manifest


def mismatch(assembly, tmp, paths, records, bp, other) -> dict:
    """Проверка порчи файла отдельно от экономических невязок по двум чистым копиям"""
    mixed = shutil.copytree(paths[bp], tmp/f"mixed_{bp}")
    filename = assembly.K+"kelly/geometry.py"
    shutil.copyfile(paths[other]/filename, mixed/filename)
    try:
        assembly.verify(mixed, bp)
    except ValueError as exc:
        require(str(exc) == filename, "ошибка вне проверяемой подмены")
    else:
        raise ValueError("изменение геометрии не выявлено")
    # Поврежденный код не импортируем
    expected, foreign = records[bp], records[other]
    budget = expected["after_share"] + foreign["geometry_fee"]*expected["turnover"] - 1
    tangent = expected["d_capital"] + foreign["geometry_fee"]*expected["d_turnover"]
    require(budget != 0 and tangent != 0, "пропущен конфликт тарифов")
    return dict(source=LABEL, bp=bp, geometry_bp=other, status="STOP", reason="FEE_MISMATCH",
                rejected_file=filename, budget_residual=budget, budget_residual_usd=budget*START_USD,
                tangent_residual=tangent)


def check_versions(src):
    with isolated("_astra_r73_assembly", src/"assemble.py") as assembly, tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        paths = {bp: assembly.build(tmp/str(bp), bp) for bp in RATES}
        points, manifests = {}, {}
        for bp in RATES:
            points[bp], manifests[bp] = check_copy(assembly, paths[bp], bp)
        rejected = [mismatch(assembly, tmp, paths, points, bp, other)
                    for bp, other in ((3, 10), (10, 3))]
        for bp in RATES:
            assembly.verify(paths[bp], bp)
    return list(points.values()), rejected, manifests
