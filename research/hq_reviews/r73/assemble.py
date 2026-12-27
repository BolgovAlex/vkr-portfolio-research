"""Собирает два варианта модулей для искусственных примеров, без импорта и вызова"""
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
K = "r66/results/astra/"
M = "r59/results/sol_1/"
CASH = ("r58/results/sol_1/adapter.py", "r58/results/sol_2/adapter.py",
        "r58/results/sol_4/adapter.py", "r59/results/sol_2/adapter.py")
CHANGES = {
    **{p: (b"FEE_BP = 3", b"FEE_BP = 10") for p in CASH},
    M+"solver/certificate.py": (b"FEE = F(3, 10_000)", b"FEE = F(10, 10_000)"),
    K+"kelly/common.py": (b"FEE, V, U = Q(3, 10000)", b"FEE, V, U = Q(10, 10000)"),
    K+"kelly/geometry.py": (b"F, U, V = Q(3, 10000)", b"F, U, V = Q(10, 10000)"),
}
PROGRAM = K+"program.sha256"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(content):
    return sha256(content).hexdigest()


def sources():
    content = {}
    manifest = (HERE / "sources.sha256").read_bytes()
    require(digest(manifest) == "571a8d27e9768483700386b4309eccc36a4320c85482b25effca7117f6786e23", "sources.sha256")
    for line in manifest.decode("ascii").splitlines():
        expected, name = line.split()
        path = HQ / name
        require(path.resolve() == path and name not in content, name)
        data = path.read_bytes()
        require(digest(data) == expected, name)
        content[name] = data
    require(CHANGES.keys() <= content.keys(), "scope")
    return content


def variant(bp):
    require(type(bp) is int and bp in (3, 10), "fee_bp")
    data = sources()
    if bp == 10:
        for name, (old, new) in CHANGES.items():
            require(data[name].count(old) == 1, name)
            data[name] = data[name].replace(old, new)
    names = [line.split()[1] for line in data[PROGRAM].decode("ascii").splitlines()]
    require(len(names) == len(set(names)) and {K+n for n in names} ==
            {p for p in data if p.startswith(K) and p != PROGRAM}, PROGRAM)
    pins = "".join(f"{digest(data[K+n])}  {n}\n" for n in names).encode("ascii")
    if bp == 3:
        require(pins == data[PROGRAM], PROGRAM)
    data[PROGRAM] = pins
    return data


def verify(dest, bp):
    expected = variant(bp)
    files = set()
    for path in Path(dest).rglob("*"):
        require(not path.is_symlink(), str(path))
        if path.is_file():
            name = path.relative_to(dest).as_posix()
            require(name in expected and path.read_bytes() == expected[name], name)
            files.add(name)
    require(files == expected.keys(), "incomplete")
    return len(files)


def build(dest, bp):
    data = variant(bp)
    dest = Path(dest)
    dest.mkdir()
    for name, raw in data.items():
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    verify(dest, bp)
    return dest


if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir()
    for rate in (3, 10):
        target = build(root / str(rate), rate)
        print(rate, verify(target, rate))
    left, right = variant(3), variant(10)
    require({k for k in left if left[k] != right[k]} == set(CHANGES) | {PROGRAM}, "diff")
    print("MATCH 7 fee definitions, 1 program inventory, 0 portfolio calls")
