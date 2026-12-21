"""Датированный вход одной книги, без вызова поиска"""
import csv
from dataclasses import dataclass
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
R21, R22, R25, R26 = (HQ/s for s in ("r21","r22","r25","r26"))
ASTRA = R25/"results/astra"
PILOT = R25/"pilot/nominal"
KIT = R26/"inputs/kit.csv"
SHORT = ("2019-12-31","2020-01-31")
METHOD = {"H":"history", "B":"boosted_market", "M":"history"}
MODES = ("separate","once")
MARKS = "signal security_id active signal_at_utc next_session mark_usd".split()
STATE = "model signal nav_usd settled_usd unsettled_usd rights_usd".split()
HELD = "model signal security_id held_shares mark_usd".split()


class Refusal(ValueError):
    def __init__(self, reason, status="STOP"):
        self.status = status
        super().__init__(reason)


def require(ok, reason, status="STOP"):
    if not ok:
        raise Refusal(reason, status)


def digest(raw):
    return sha256(raw).hexdigest()


def encode(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                       separators=(",",":"))+"\n").encode()


def table(rows, fields):
    buf = io.StringIO(newline="")
    out = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    return buf.getvalue().encode()


def unique(rows, key):
    rows = list(rows)
    require(rows, "missing "+key, "UNKNOWN")
    require(len(rows) == 1, "duplicate "+key)
    return rows[0]


@dataclass(frozen=True)
class Packet:
    model: str
    signal: str
    lock: bytes
    files: dict
    matrices: dict


class Catalog:
    """Читает только использованные компоненты описи, потребителю передает один срез"""
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.pins = json.loads((HERE/"inputs.json").read_bytes())["sha256"]
        self.cache, self.fixed, self.admitted = {}, {}, set()
        self.kit = {r["path"]:r["sha256"] for r in self.csv(KIT)}
        dates = self.csv(R25/"inputs/windows.csv")
        self.calendar = {r["signal"]:r["execution"] for r in dates}
        require(len(self.calendar) == len(dates) == 12 and tuple(self.calendar)[:2] == SHORT
                and dates[-1]["end"] == "2020-12-30", "calendar")
        sessions = self.csv(R25/"inputs/sessions.csv")
        windows = self.csv(R26/"inputs/windows.csv")
        for t, execution in self.calendar.items():
            first = min(r["date"] for r in sessions if r["signal"] == t)
            w = unique((r for r in windows if r["signal"] == t), t)
            require(t < first == execution == w["execution"] and w["active"] == "16", t+" session")

    def read(self, path, expected=None):
        file = self.root/path
        require(file.is_file(), str(path), "UNKNOWN")
        require(not file.is_symlink(), str(path)+" symlink")
        raw = file.read_bytes()
        sha = self.pins[str(path)] if expected is None else expected
        require(digest(raw) == sha, str(path)+" SHA-256")
        return raw

    def csv(self, path):
        if path not in self.cache:
            if path != KIT and not path.is_relative_to(PILOT):
                require(self.kit.get(str(path)) == self.pins[str(path)], str(path)+" kit")
            self.cache[path] = list(csv.DictReader(io.StringIO(self.read(path).decode()), strict=True))
        return self.cache[path]

    def forecast(self, model, signal):
        require(model in METHOD and signal in self.calendar, "book or signal")
        method = METHOD[model]
        def cut(file):
            return [r for r in self.csv(file) if r["signal"] == signal]
        universe = sorted((r for r in cut(R25/"inputs/universe.csv") if r["active"] == "1"),
                          key=lambda r:int(r["ordinal"]))
        ids = [r["security_id"] for r in universe]
        names = [str(i) for i in range(1,17)]
        require([r["ordinal"] for r in universe] == names and len(set(ids)) == 16, "active order")
        fc = [r for r in cut(ASTRA/"forecasts.csv") if r["method"] == method]
        spans = cut(ASTRA/"intervals.csv")
        require([r["ordinal"] for r in fc] == names and [r["security_id"] for r in fc] == ids,
                "forecast order")
        train = ("training_rows","training_start","training_end","last_train_exit")
        require(len({tuple(r[k] for k in train) for r in fc}) == 1 and int(fc[0]["training_rows"]) > 0
                and all(r["status"] == "PASS" and model in r["books"] for r in fc), "training")
        require([int(r["scenario"]) for r in spans] == list(range(1,61)) and
                all(r["weight"] == "1/60" and r["complete"] == "1" and r["status"] == "PASS"
                    for r in spans), "interval order or weight")
        doc = dict(signal=signal, ids=ids, weight="1/60",
                   training_dates=[fc[0]["training_start"],fc[0]["training_end"]],
                   last_train_exit=fc[0]["last_train_exit"],
                   forecasts={method:[[float(r[k]) for k in ("q05","q50","q95")] for r in fc]},
                   intervals=[[r["origin"],r["entry"],r["exit"]] for r in spans],
                   ranks=[[(int(r[f"rank_{j:02}"])-.5)/60 for j in range(1,17)] for r in spans])
        raw = encode(doc)
        matrix_files, hashes = {}, {}
        selection = [r for r in cut(ASTRA/"matrices.csv") if r["method"] == method]
        for mode in MODES:
            r = unique((r for r in selection if r["interp"] == mode), mode)
            require(r["status"] == "PASS" and model in r["books"] and
                    (r["rows"],r["columns"],r["weight"]) == ("60","16","1/60"), mode+" shape")
            matrix_files[mode] = self.read(ASTRA/r["file"], r["file_sha256"])
            hashes[mode] = dict(file_sha256=r["file_sha256"], matrix_sha256=r["matrix_sha256"])
        lock = dict(model=model, signal=signal, execution=self.calendar[signal], ids=ids,
                    hashes={"forecast.json":digest(raw)}, matrices=hashes)
        self.fixed[model,signal,False] = encode(lock)
        return Packet(model, signal, encode(lock), {"forecast.json":raw}, matrix_files)

    def nominal(self, packet):
        """Собственные остатки до 31.01 включительно, без результата следующего закрытия"""
        m, t = packet.model, packet.signal
        require(t in SHORT, "no nominal inventory", "UNKNOWN")
        label = f"{m}_{t}"
        events = [json.loads(s) for s in self.read(PILOT/"journal.jsonl").splitlines()]
        records = [r for r in events if r["label"] == label]
        require([r["event"] for r in records] == ["begin","verified"] and
                records[0]["inputs"] == records[1]["inputs"], label+" journal")
        names = ("forecast.json","state.csv","holdings.csv","marks.csv")
        expected = records[0]["inputs"]
        require(set(expected) == {label+"/"+n for n in names}, label+" manifest")
        pins = {n:expected[label+"/"+n] for n in names}
        ref = unique((r for r in self.csv(ASTRA/"balances.csv") if (r["model"],r["signal"]) == (m,t)), label)
        require(ref["status"] == "PASS" and ref["forecast_sha256"] == pins["forecast.json"]
                and ref["own_state_sha256"] == pins["state.csv"]
                and ref["own_holdings_sha256"] == pins["holdings.csv"], label+" own inputs")
        def own(name):
            return [r for r in self.csv(PILOT/"prefix"/name) if (r["model"],r["signal"]) == (m,t)]
        marks = [r for r in self.csv(R25/"results/sol_1/output/marks.csv") if r["signal"] == t]
        fields = [k for k in MARKS if k != "next_session" or m != "M"]
        require(all(r["next_session"] == self.calendar[t] and r["admission"] == "CONDITIONAL"
                    for r in marks), "nominal marks")
        files = {"state.csv":table(own("state.csv"),STATE), "holdings.csv":table(own("holdings.csv"),HELD),
                 "marks.csv":table([{k:r[k] for k in fields} for r in marks],fields)}
        return self.bind(packet, files, dict(model=m, signal=t, hashes=pins, complete=True))

    def bind(self, packet, files, inventory):
        """Опись поступает от проверенного учета отдельно от проверяемых байтов"""
        m, t = packet.model, packet.signal
        lock = json.loads(packet.lock)
        require(packet.lock == self.fixed.get((m,t,False)), "forecast manifest")
        require(inventory.get("complete") is True, "incomplete inventory", "UNKNOWN")
        require((inventory["model"],inventory["signal"]) == (m,t), "foreign inventory")
        require(set(files) == {"state.csv","holdings.csv","marks.csv"}, "state file set")
        pins = inventory["hashes"]
        require(set(pins) == set(files) | {"forecast.json"} and
                pins["forecast.json"] == lock["hashes"]["forecast.json"], "fixed forecast")
        if t in SHORT:
            ref = unique((r for r in self.csv(ASTRA/"balances.csv") if (r["model"],r["signal"]) == (m,t)), m+t)
            require(pins["state.csv"] == ref["own_state_sha256"] and
                    pins["holdings.csv"] == ref["own_holdings_sha256"], "nominal state replaced")
        if t not in SHORT:
            # После короткого примера обязателен общий формат R21 с датой следующей сессии
            marks = csv.DictReader(io.StringIO(files["marks.csv"].decode()),strict=True)
            require(marks.fieldnames == MARKS, "marks header")
            approved = {r["security_id"]:r for r in self.csv(R25/"results/sol_1/output/marks.csv")
                        if r["signal"] == t and r["admission"] == "CONDITIONAL"}
            for row in marks:
                sid = row["security_id"]
                require(sid in approved, "missing admitted mark "+sid, "UNKNOWN")
                require(all(row[k] == approved[sid][k] for k in MARKS), "foreign mark "+sid)
        lock["hashes"] = pins
        self.fixed[m,t,True] = encode(lock)
        return Packet(m,t,encode(lock),dict(packet.files, **files),packet.matrices)

    def _code(self, work, m):
        if m == "M":
            paths = [R22/"results/sol_1"/f for f in ("proof.py","verify.py")]
            paths.extend([R21/"results/sol_1/run.py", R21/"results/sol_1/scenarios.py",
                          Path("research/mop_dynamic_policy/markowitz_kkt_n3/certificate.py")])
        else:
            paths = [R22/"results/astra"/f for f in ("common.py","scenarios.py","proof.py","verify.py")]
        for p in paths:
            (work/p).parent.mkdir(parents=True,exist_ok=True)
            (work/p).write_bytes(self.read(p))

    def consume(self, packet, verify=False):
        """Прием матриц или состояния. Доказательства разрешены только для короткого опыта"""
        m, t = packet.model, packet.signal
        lock = json.loads(packet.lock)
        require(m in METHOD and t in self.calendar and (lock["model"],lock["signal"],lock["execution"])
                == (m,t,self.calendar[t]), "dated manifest")
        state = "state.csv" in lock["hashes"]
        require(packet.lock == self.fixed.get((m,t,state)), "manifest replaced")
        require(not verify or (state and t in SHORT and packet.lock in self.admitted), "no archived proof", "UNKNOWN")
        require(set(packet.files) == set(lock["hashes"]) and
                set(packet.files) == ({"state.csv","holdings.csv","marks.csv","forecast.json"}
                                      if state else {"forecast.json"}), "unexpected input file")
        require(set(packet.matrices) == set(MODES), "two matrices required")
        with tempfile.TemporaryDirectory() as workdir:
            work = Path(workdir)
            self._code(work, m)
            (work/"consumer.py").write_bytes((HERE/"consumer.py").read_bytes())
            source = work/"input"
            source.mkdir()
            for name, raw in packet.files.items():
                (source/name).write_bytes(raw)
            for mode in MODES:
                (work/(mode+".csv")).write_bytes(packet.matrices[mode])
            if verify:
                refs = ("certificates.json",) if m == "M" else ("proof.json","source.json","candidate.json","status.json")
                (work/"evidence").mkdir()
                for name in (*refs,"targets.csv"):
                    path = PILOT/"decisions"/f"{m}_{t}"/name
                    (work/"evidence"/name).write_bytes(self.read(path))
            cmd = [sys.executable,"-I","-S","-B","consumer.py"]
            proc = subprocess.run(cmd, cwd=work, input=packet.lock, capture_output=True)
            if proc.returncode:
                raise Refusal(proc.stdout.decode().strip() or proc.stderr.decode().strip(),
                              "UNKNOWN" if proc.returncode == 3 else "STOP")
            result = json.loads(proc.stdout)
            if state and not verify:
                self.admitted.add(packet.lock)
            return result
