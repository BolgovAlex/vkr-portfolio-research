"""Повтор одного сигнала с аудитом данных и счетчиком вызовов SLSQP."""

import os
from pathlib import Path
import runpy
import sys
import sysconfig


def main():
    entry, source, out = map(Path, sys.argv[1:])
    allowed = {str((source / name).resolve()) for name in ("state.csv", "holdings.csv", "marks.csv", "forecast.json")}
    numpy_metadata = str((Path(sysconfig.get_path("purelib")) /
                          "numpy-2.3.5.dist-info" / "direct_url.json").resolve())
    reads = set()
    calls = []

    def data_reads(event, args):
        if event != "open" or isinstance(args[0], int) or args[2] & os.O_ACCMODE != os.O_RDONLY:
            return
        path = Path(os.fsdecode(args[0]))
        if path.suffix in (".csv", ".json"):
            path = str(path.resolve())
            if path == numpy_metadata:
                return
            assert path in allowed, ("outside data read", path)
            reads.add(path)

    def searches(frame, event, _):
        if event == "call" and frame.f_code.co_name == "minimize" and frame.f_globals.get("__name__") == "scipy.optimize._minimize":
            calls.append(frame.f_locals.get("method"))

    sys.argv = [str(entry), str(source), str(out)]
    sys.addaudithook(data_reads)
    sys.setprofile(searches)
    try:
        try:
            runpy.run_path(str(entry), run_name="__main__")
        except SystemExit as result:
            assert result.code == 0, ("search process", result.code)
    finally:
        sys.setprofile(None)
    assert reads == allowed, ("input files", reads)
    assert calls == ["SLSQP"] * 4, ("search calls", calls)
    print(f"PASS audit {source.name}: reads 4 input data files, SLSQP calls 4")


if __name__ == "__main__":
    main()
