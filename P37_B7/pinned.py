"""Read the pinned synthetic code without importing the data pipeline."""
from hashlib import sha1, sha256
import json
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MANIFEST = "edfdd77308675da63ad063ec9bff8a5ef3d4dd0040f2233ab1761a8438a7e195"


def checked():
    manifest = (HERE / "inputs.json").read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("input manifest")
    data = {}
    for item in json.loads(manifest):
        rel = item["local"]
        path = ROOT / rel
        if path.is_file():
            raw = path.read_bytes()
        else:
            raw = subprocess.check_output(
                ["git", "show", item["revision"] + ":" + item["path"]], cwd=ROOT)
        if (sha256(raw).hexdigest() != item["sha256"]
                or sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest() != item["blob"]):
            raise ValueError(rel)
        data[rel] = raw
    if len(data) != 12:
        raise ValueError("missing inputs")
    return data


def load():
    raw = checked()

    def install(name, source=None):
        mod = ModuleType(name)
        mod.__package__ = name.rpartition(".")[0]
        sys.modules[name] = mod
        if source is None:
            mod.__path__ = []
        else:
            mod.__file__ = "../j2code/" + source
            exec(compile(raw[mod.__file__], mod.__file__, "exec"), mod.__dict__)
        return mod

    # Empty names only for imports in functions we never call. No data are read.
    base = "_b7.fixed"
    joint = base + ".joint"
    for package in ("_b7", base, base+".marked_budget_frontier",
                    base+".limit_conditioned_execution", joint, joint+".h2", joint+".j2"):
        install(package)
    install(base+".limit_conditioned_execution.run")
    budget = "research.algorithm_growth.conditional_execution.holding_allocation_group_budget"
    names = [".".join(budget.split(".")[:j]) for j in range(1, 5)] + [budget+".run"]
    try:
        import resource  # noqa: F401
    except ImportError:
        names.append("resource")  # large.main is not used on Windows.
    saved = {k: sys.modules.get(k) for k in names}
    try:
        for name in names:
            install(name)
        sys.modules[budget].run = sys.modules[budget+".run"]
        install(base+".marked_budget_frontier.search", "p27.py")
        selection = install(joint+".selection", "selection.py")
        study = install(joint+".h2.study", "h2/study.py")
        install(joint+".j2.traversal", "j2/traversal.py")
        j2 = install(joint+".j2.selection", "j2/selection.py")
        large = install(joint+".j2.large", "j2/large.py")
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    return SimpleNamespace(base=selection, j2=j2, study=study, large=large)


def peak_bytes():
    if sys.platform != "win32":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
            1 if sys.platform == "darwin" else 1024)
    import ctypes as c
    from ctypes.wintypes import DWORD, HANDLE
    class Counters(c.Structure):
        _fields_ = [("cb", DWORD), ("faults", DWORD), ("peak", c.c_size_t),
                    ("other", c.c_size_t * 7)]
    h = c.windll.kernel32.GetCurrentProcess
    h.restype = HANDLE
    result = Counters()
    result.cb = c.sizeof(result)
    if not c.windll.psapi.GetProcessMemoryInfo(HANDLE(h()), c.byref(result), result.cb):
        raise OSError("GetProcessMemoryInfo")
    return result.peak
