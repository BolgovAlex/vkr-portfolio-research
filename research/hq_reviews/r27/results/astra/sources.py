"""Доверенные входы R27. Опись потребителя не служит источником остатка"""
import csv
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
R22 = HQ/"r22/results/astra"
R25, R26, R27 = (HQ/s for s in ("r25","r26","r27"))
A26 = R26/"results/astra"
ROLE = R27/"results/astra"
NOMINAL = R25/"pilot/nominal"
PINS = "4489fdd9e3707d6ea23985bd0f49df1273f0d17e55b214ddafafa5b6e0f6c6ed"
MODES = ("separate", "once")
METHOD = {"H":"history","B":"boosted_market"}


class Refusal(ValueError):
    def __init__(self, key, action, reason, status="STOP"):
        self.key, self.action, self.reason, self.status = key, action, reason, status
        super().__init__(f"{status} {key} {action} {reason}")


def require(ok, key, action, reason, status="STOP"):
    if not ok:
        raise Refusal(key, action, reason, status)


def digest(raw):
    return sha256(raw).hexdigest()


def records(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8")),strict=True))


def select(rows, model, t):
    subset = [r for r in rows if (r["model"],r["signal"]) == (model,t)]
    require(len(subset) == 1, (model,t), "source", "expected one dated record",
            "STOP" if subset else "UNKNOWN")
    return subset[0]


class Sources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        raw = (HERE/"inputs.json").read_bytes()
        require(digest(raw) == PINS, "inputs.json", "source", "changed pins")
        manifest = json.loads(raw)
        self.pins = manifest["sha256"]
        self.authority = {}
        for line in self.read(R27/"inputs/handoff.sha256").decode().splitlines():
            sha, name = line.split()
            self.authority[name] = sha
        for path in (R27/"inputs/kit.csv", R26/"inputs/kit.csv"):
            for row in self.csv(path):
                name, sha = row["path"], row["sha256"]
                require(self.authority.setdefault(name,sha) == sha or name not in self.pins,
                        name, "source", "conflicting kits")
        require(json.loads(self.read(R27/"inputs.json"))["roles"]["astra"] == manifest["astra"],
                "astra", "source", "R26 tree")
        self.module = self._module(A26/"intake.py")
        self.read(A26/"inputs.json")
        self.catalog = self.module.Catalog(self.root)
        self.initial = next(iter(self.catalog.calendar))

    def read(self, path):
        name = path.as_posix()
        file = self.root/path
        require(file.is_file(),name,"source","missing file","UNKNOWN")
        require(not file.is_symlink() and name in self.pins, name,"source","unbound path")
        raw = file.read_bytes()
        expected = self.pins[name]
        require(digest(raw) == expected == self.authority.get(name,expected),name,"source","SHA-256")
        return raw

    def csv(self, path):
        return records(self.read(path))

    def _module(self, path):
        # Импорт только после проверки байтов на стартовой ревизии
        raw = self.read(path)
        name = "_r27_astra_"+path.stem+"_"+digest(raw)[:16]
        spec = importlib.util.spec_from_file_location(name,self.root/path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        exec(compile(raw,str(self.root/path),"exec"),module.__dict__)
        return module

    def _empty(self, forecast):
        m, t = forecast.model, forecast.signal
        origin = select(self.csv(ROLE/"synthetic.csv"),m,t)
        require(origin["complete"] == "1", (m,t),"inventory","incomplete inventory","UNKNOWN")
        require(all(origin[k] == "0" for k in ("positions","pending_sales","open_rights",
                    "rights_usd","unsettled_usd")) and origin["settled_usd"] == origin["nav_usd"] == "100000",
                (m,t),"inventory","not an isolated cash example")
        api = self.module
        decision = self._module(R26/"results/sol_1/decision.py")
        def dated(path):
            return [r for r in self.csv(path) if r["signal"] == t]
        account = decision.prepare({k:origin[k] for k in api.STATE}, [], inventory_complete=True,
                                   inventory_as_of_utc=origin["as_of_utc"],
                                   window=dated(R25/"inputs/windows.csv")[0],
                                   universe=dated(R25/"inputs/universe.csv"),
                                   marks=dated(R25/"results/sol_1/output/marks.csv"))
        files = {"state.csv":api.table([account.state],api.STATE),
                 "holdings.csv":api.table(account.holdings,api.HELD),
                 "marks.csv":api.table(account.marks,api.MARKS)}
        pins = {k:digest(v) for k,v in {**forecast.files,**files}.items()}
        return self.catalog.bind(forecast,files,dict(model=m,signal=t,complete=True,hashes=pins))

    def packet(self, model, signal):
        key = model,signal
        require(model in METHOD and signal in self.catalog.calendar,key,"source","book or signal")
        c = self.catalog
        forecast = c.forecast(model, signal)
        prior = select(self.csv(A26/"output/intake.csv"),model,signal)
        lock = json.loads(forecast.lock)
        require(prior["forecast_status"] == "PASS" and prior["method"] == METHOD[model]
                and prior["execution"] == lock["execution"]
                and prior["order_sha256"] == digest(self.module.encode(lock["ids"]))
                and prior["forecast_sha256"] == digest(forecast.files["forecast.json"])
                and all(prior[mode+"_sha256"] == lock["matrices"][mode]["matrix_sha256"] for mode in MODES),
                key,"forecast","R26 intake")
        if signal not in self.module.SHORT:
            return self._empty(forecast)
        packet = c.nominal(forecast)
        state = select(self.csv(A26/"output/states.csv"),model,signal)
        require(state["status"] == "PASS" and digest(packet.lock) == state["inventory_sha256"],
                key,"inventory","nominal R26 binding")
        return packet

    def authenticate(self, packet):
        # Сначала пересобираем эталон из закрепленного снимка, без полей переданной описи
        key = packet.model, packet.signal
        expected = self.packet(*key)
        require(packet.lock == expected.lock,key,"inventory","independent manifest mismatch")
        for actual, trusted in ((packet.files,expected.files),(packet.matrices,expected.matrices)):
            require(set(actual) == set(trusted),key,"inventory","file set mismatch")
            for name, value in trusted.items():
                require(actual[name] == value,key,"inventory",name+" mismatch")
        return expected
