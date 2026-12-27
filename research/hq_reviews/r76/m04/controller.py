"""Владелец однократной попытки М04. Только после решения на точной ревизии"""
from hashlib import sha256
import subprocess as sp
import sys
from frames_common import HQ, require, g
from trajectory import run as path
from permission import start_once
sys.path.insert(0,str(HQ/"r75/m04_runtime"))
from sequence import Ledger, groups, CALENDAR, key
from timing import Expired


class Owner:
    def __init__(self, root):
        self.ledger = Ledger()
        self.root = root
        self.stop = None
        self.unchecked = True
        self.start, self.clock = start_once(root)
        self.root.mkdir()

    def deadline(self):
        return self.clock.seconds()

    def check_path(self, identity, group):
        self.deadline()
        require(self.start and not self.ledger.closed and self.ledger.pending is None, "NO_START")
        pos=len(self.ledger.entries)
        require(not self.stop and identity not in self.ledger.lost
                and self.ledger.rows[pos:pos+len(group)]==group and all(key(r)==identity for r in group),
                "UNEXPECTED_PATH")

    def abandon(self, identity, reason):
        self.ledger.abandon_path(identity,reason)

    def check_exit(self):
        if self.stop=="TIME_STOP":
            raise Expired("TIME_STOP")
        require(not self.stop and not self.unchecked and self.ledger.pending is None,"COMMAND_ERROR")
        self.unchecked = True
        self.deadline()

    def command(self,row,ticket,home,number):
        try:
            return self._command(row,ticket,home,number)
        except Expired:
            # R60 сохраняет исключения обратного вызова как отказ. Причину сохраняем до возврата
            self.stop = "TIME_STOP"
            g.persist(home/"exit.json",dict(code="CLOCK",phase="before_command",launched=False,
                                            reserved=self.ledger.pending==row))
            raise

    def _command(self,row,ticket,home,number):
        require(not self.stop and self.unchecked and self.start and not self.ledger.closed,"NO_PERMISSION")
        expected = dict(path="nominal",slot=number,model=row["model"],signal=row["signal"])
        work = g.check_ticket(ticket,expected,home)
        require(work==home/"decision" and self.root in home.parents, "WORKSPACE")
        self.deadline()
        ordinal = self.ledger.reserve(row)
        before = {k:v for k,v in ticket.items() if k!="cwd"}
        remaining = self.clock.seconds()
        g.persist(home/"before.json",dict(slot=ordinal,source=row,ticket=before,seconds_left=remaining,
                                         upper_bound_searches=4,started=self.start))
        logs = {}
        timeout = None
        try:
            timeout = self.clock.command_timeout()
            result = sp.run([sys.executable,*ticket["argv"]],cwd=work,env={k:"1" for k in g.probe.THREADS},
                            stdin=sp.DEVNULL,capture_output=True,timeout=timeout)
            code = result.returncode
            logs = dict(stdout=sha256(result.stdout).hexdigest(),stderr=sha256(result.stderr).hexdigest())
            state = "VERIFIED" if code==0 else "GLOBAL_STOP"
            if code==0:
                self.deadline()
        except Expired:
            code,state = "CLOCK","TIME_STOP"
        except sp.TimeoutExpired:
            code,state = "TIMEOUT","TIME_STOP" if timeout is not None and timeout<120 else "GLOBAL_STOP"
        except OSError as error:
            code,state = type(error).__name__,"GLOBAL_STOP"
        g.persist(home/"exit.json",dict(code=code,seconds_limit=timeout,**logs))
        if state!="VERIFIED":
            self.ledger.finish(row,state)
            self.stop = state
        self.unchecked = False
        return g.receipt(ticket,code)

    def attest(self,row):
        require(not self.stop and not self.unchecked and self.ledger.pending==row,"NO_COMMAND")
        self.ledger.finish(row,"VERIFIED")


def launch(root):
    owner = Owner(root)
    ledger = owner.ledger
    terminal = {model:[None,None,None] for model in "HBM"}
    reason, detail = "GLOBAL_STOP","INCOMPLETE"
    try:
        for identity, rows in groups(CALENDAR.read_bytes()):
            owner.deadline()
            ledger.skip()
            if identity in ledger.lost:
                continue
            regime, stage, model = identity
            end = path(owner,identity,rows,root/("_".join(identity)))
            owner.deadline()
            if stage=="year":
                terminal[model][int(regime)] = end
        require(not ledger.closed and len(ledger.entries)==len(ledger.rows), "INCOMPLETE_GRID")
        reason,detail = "DONE",None
    except Expired as exc:
        reason,detail = "TIME_STOP",str(exc)
    except Exception as exc:
        detail = type(exc).__name__+":"+str(exc)
    finally:
        if ledger.pending is not None:
            ledger.finish(ledger.pending,reason if reason!="DONE" else "GLOBAL_STOP")
        if not ledger.closed:
            ledger.close(reason)
        if reason=="GLOBAL_STOP":
            terminal = {model:[None]*3 for model in "HBM"}
        g.persist(root/"totals.json",dict(reason=reason,detail=detail,usage=ledger.totals(),
                                         entries=ledger.entries,terminal_micro=terminal))
    return reason
