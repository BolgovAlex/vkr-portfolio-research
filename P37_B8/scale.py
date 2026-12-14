"""Frozen synthetic post-filter streams. Never opens market inputs."""
import hashlib
import json
from pathlib import Path
import sys
from time import perf_counter

from stream import encode, run, need

N = 472_804
UNIT = 2**21
HALF = 2**18


def contract(level, n=N):
    need(level in (2, 4) and 4 <= n <= 2**19+3, "design")
    weights = [1 << i for i in reversed(range(19))]
    s = UNIT
    h = [32*s, 5*s, *weights, 5*s, 23*s//4, level*s, 0, 0, 0]
    j = [32*s, 5*s, *(-v for v in weights), 3*s, 19*s//4, (level-1)*s, 0, 0, 0]
    reserve = [105031500]*27
    reserve[2] = reserve[26] = 106031800
    return dict(format="P37-B8-v1", complete=True, order="worst-first",
                stage="variance_pass", count=n, unit=10**9*s, e=s, threshold="decimal",
                ids=[f"i{i:02}" for i in range(27)], marks=[100]*27, reserve_unit=10**8,
                reserves=reserve, caps=[1]*24+[102, 102, 1], S=[0]*25+[102, 0],
                H=h, J=j, J_rank=1+min(HALF, n-3), F_rank=0,
                source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())


def pair(tag, index=0):
    q = [0]*27
    q[0] = q[tag] = 1
    count = 102 if tag == 21 else 100 if tag == 22 else 101
    if tag == 23:
        q[2:21] = map(int, f"{index:019b}")
    q[24] = count-sum(q)
    m = [0]*25 + [count-q[2], q[2]]
    return q, m


def records(n=N):
    yield pair(22)
    for i in range(n-4, HALF-1, -1):
        yield pair(23, i)
    yield pair(1)
    for i in reversed(range(min(n-3, HALF))):
        yield pair(23, i)
    yield pair(21)


def build(directory, n=N):
    directory.mkdir(exist_ok=False)
    start = perf_counter()
    h, size = hashlib.sha256(), 0
    with (directory/"rows").open("xb") as file:
        for record in records(n):
            line = encode(record)+b"\n"
            h.update(line)
            size += file.write(line)
    anchors = {}
    for level in (2, 4):
        data = contract(level, n)
        data.update(rows_sha256=h.hexdigest(), bytes=size)
        raw = encode(data)
        (directory/f"case{level}.json").write_bytes(raw)
        anchors[str(level)] = hashlib.sha256(raw).hexdigest()
    print(json.dumps(anchors, sort_keys=True))
    print("build", n, size, h.hexdigest(), round(perf_counter()-start, 6))


def peak():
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
    counter = Counters()
    counter.cb = c.sizeof(counter)
    if not c.windll.psapi.GetProcessMemoryInfo(HANDLE(h()), c.byref(counter), counter.cb):
        raise OSError("GetProcessMemoryInfo")
    return counter.peak


def measure(directory, level):
    anchors = json.loads(Path(__file__).with_name("anchors.json").read_bytes())
    keep = directory/f"keep{level}"
    start = perf_counter()
    answer = run(directory/f"case{level}.json", directory/"rows", anchors[str(level)], keep)
    elapsed = perf_counter()-start
    need(answer.get("status") == "VERIFIED", str(answer))
    need(answer["winner"] == HALF+1 and not answer["fallback"], "wrong endpoint")
    need(answer["a"] == "0" and answer["left"] == "1/4" and not answer["closed"],
         "wrong component")
    need(answer["lower"] == ["0", True] and answer["upper"] == ["1/2", True], "bounds")
    need(answer["retained"] == (3 if level == 2 else N), "wrong kept")
    need(answer["kept_bytes"] == keep.stat().st_size, "length")
    print(json.dumps(answer, sort_keys=True))
    print("resources", round(elapsed, 6), peak())


if __name__ == "__main__":
    directory = Path(sys.argv[2])
    if sys.argv[1] == "build":
        build(directory)
    else:
        measure(directory, int(sys.argv[1]))
