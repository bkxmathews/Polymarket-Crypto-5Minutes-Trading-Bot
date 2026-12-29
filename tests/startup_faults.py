"""Faults inserted ONLY into the C2-S3 test runner's disposable copy.

No installed entry point imports this file. No submission of command text, PID
or destination by a remote caller. Real signals here target the injecting
process itself. Use with tests.startup_lab only.
"""

from pathlib import Path

PRELUDE = """
import os as _os, time as _tm, json as _js, sys as _sys, signal as _sig
from pathlib import Path as _Path
_home=_Path(_os.environ["HOME"])
_case=_os.environ["S3_TEST"]
_delay=float(_os.environ["S3_SECONDS"])
def _first():
    return _os.environ.get("S3_INITIAL")=="1"
def _mark(event,**details):
    r=dict(event=event,pid=_os.getpid(),stamp=_tm.monotonic_ns(),**details)
    with (_home/"trace").open("a") as f:
        f.write(_js.dumps(r)+"\\n")
def _signal(sig):
    _mark("signal",signum=int(sig))
    _os.kill(_os.getpid(),sig)
def _block_outside(name,args):
    if name=="socket.connect" and isinstance(args[1],tuple) and args[1][0]!="127.0.0.1":
        _mark("external")
        raise OSError("offline")
_sys.addaudithook(_block_outside)
def _wait(name,seconds=15):
    end=_tm.monotonic()+seconds
    while not (_home/name).exists() and _tm.monotonic()<end:
        _tm.sleep(.01)
def _pace(db,stage,original):
    target=int(_os.environ["S3_STEPS"])
    count=0
    start=_tm.monotonic()
    _mark("sql_begin",stage=stage,target=target)
    def measure():
        nonlocal count
        count+=1
        if count==1 or count==target or count%max(1,target//10)==0:
            _mark("sql_work",stage=stage,count=count)
        _tm.sleep(max(0,start+_delay*min(count,target)/target-_tm.monotonic()))
        return original()
    db.set_progress_handler(measure,1000)
"""


def install(work):
    # Refuse to instrument the checkout or any other target than our scratch copy.
    assert work.name == "scratch" and not work.is_symlink()
    assert (work.parent / "test-owned").is_file() and not (work / ".git").exists()
    assert not (Path(__file__).resolve().parents[1] / "practice").samefile(
        work / "practice"
    )
    files = {}

    def inject(name, old, new):
        path = work / (name + ".py")
        if name not in files:
            files[name] = PRELUDE + path.read_text()
        assert files[name].count(old) == 1, (name, old)
        files[name] = files[name].replace(old, new)

    inject(
        "run",
        "    from practice.web import serve",
        """
    try:
        (_home/"first").mkdir()
        _os.environ["S3_INITIAL"]="1"
    except FileExistsError:
        _os.environ["S3_INITIAL"]="0"
    _mark("run",first=_first())
    if _first() and _case in ("before_usr","before_term","cli_pre"):
        if _case!="cli_pre":
            _signal(_sig.SIGTERM if _case=="before_term" else _sig.SIGUSR1)
        _tm.sleep(_delay)
    if _first() and _case=="worker_freeze":
        _signal(_sig.SIGSTOP)
    from practice.web import serve""",
    )
    inject(
        "service",
        '        log("SUPERVISOR_START")',
        """
        _mark("supervisor",adopted=adopted)
        _ip=health.local_ip
        _zero=_tm.monotonic()
        def synthetic(ip):
            t=_tm.monotonic()-_zero
            if _case=="ip_entry" and t<6.5:return False
            if _case=="noip":return False
            if _case in ("ip_after","full_timeout","noprobes") and 1<t<65:return False
            if _case=="ip_churn" and 1<t<65 and int(t//5)%4==3:return False
            if _case=="cycle_stall" and 1<t:return int(t//5)%2==0
            return _ip(ip)
        health.local_ip=synthetic
        if _case in ("sup_term","sup_kill","double_loss"):
            def cut():
                _wait("cut")
                if (_home/"cut").exists():
                    _signal(_sig.SIGTERM if _case=="sup_term" else _sig.SIGKILL)
            threading.Thread(target=cut,daemon=True).start()
        log("SUPERVISOR_START")""",
    )
    inject(
        "practice/web",
        "        cfg = maintenance.before(root)",
        """
        _mark("locked")
        if _case=="orphan_transport":
            from practice.transport import Broker, Channel
            ch=Channel(Broker(_home),"fixture",{"max_size":1})
            _wait("unowned")
            _mark("pre_registration",child=ch.process.pid)
            _signal(_sig.SIGKILL)
        if _case=="budget":
            raise RuntimeError("injected")
        if _first() and _case in ("noprog","ip_after","ip_churn"):
            _mark("precheck")
            _tm.sleep(_delay)
        if _first() and _case=="signal_window":
            _signal(_sig.SIGINT)
        cfg = maintenance.before(root)""",
    )
    inject(
        "practice/web",
        '    lifecycle.step("LISTENER_BOUND")',
        """
    if _first() and _case in ("bound","before_bound"):
        _mark("bound")
        _tm.sleep(_delay)
    lifecycle.step("LISTENER_BOUND")""",
    )
    inject(
        "practice/web",
        "        TCPServer.server_bind(self)",
        """
        if _first() and _case in ("missing_bind_ip","return_bind_ip"):
            start=getattr(self,"test_bind_start",None)
            if start is None:
                self.test_bind_start=start=_tm.monotonic()
                _mark("bind_ip_lost")
            if _case=="missing_bind_ip" or _tm.monotonic()-start < 1.3:
                raise OSError(errno.EADDRNOTAVAIL,"synthetic address loss")
            _mark("bind_ip_return")
        TCPServer.server_bind(self)""",
    )
    inject(
        "practice/web",
        "        self.listener.start()",
        """
        if _first() and _case=="auth_start":
            held=threading.Event()
            def hold_auth():
                db=sqlite3.connect(self.server.access.path)
                try:
                    db.execute("begin immediate")
                    _mark("held_auth")
                    held.set()
                    self.server.done.wait(_delay)
                    db.rollback()
                    _mark("released_auth")
                finally:
                    db.close()
            threading.Thread(target=hold_auth,daemon=True).start()
            assert held.wait(3)
        if _case=="thread_failure" and _first():
            _mark("failed_listener")
            raise RuntimeError("thread admission")
        self.listener.start()""",
    )
    inject(
        "practice/web",
        "        server.server_activate()",
        """
        if _first() and _case=="activation_term":
            _signal(_sig.SIGTERM)
        server.server_activate()""",
    )
    inject(
        "practice/web",
        "        server.worker.start()",
        """
        if _first() and _case=="thread_int":
            _signal(_sig.SIGINT)
        server.worker.start()""",
    )
    inject(
        "practice/web",
        "                        tls.do_handshake()",
        """
                        if _first() and _case=="tls" and self.generation==1:
                            _mark("slow_tls")
                            _tm.sleep(_delay)
                        tls.do_handshake()""",
    )
    inject(
        "practice/web",
        "            return self.send(report)",
        """
            if _first() and _case=="oldnonce":
                report["nonce"]="wrong"
            if _first() and _case=="oldpid":
                report["pid"]+=1000
            if _first() and _case=="bad_auth":
                return self.send({},403)
            if _first() and _case=="fake_engine":
                report["cycles"]+=1
            return self.send(report)""",
    )
    inject(
        "practice/engine",
        "    def loop(self, wake, done):",
        """    def loop(self, wake, done):
        _mark("engine")
        if _first() and _case=="no_first_cycle":
            done.wait(120)
            return
        if _first() and _case=="late_cycle":
            _mark("late_cycle_scheduled")
            if done.wait(_delay):
                _mark("late_cycle_cancelled")
                return
        if _first() and _case=="engine":
            _tm.sleep(_delay)
            _mark("engine_ready")""",
    )
    inject(
        "practice/engine",
        "            self.pulse.cycle(mode)",
        """
            if not (_case=="cycle_stall" and _first() and self.iteration>1):
                self.pulse.cycle(mode)""",
    )
    inject(
        "practice/lifecycle",
        "        self.phase = state",
        """
        if _case=="cancel_"+state:
            _mark("barrier",stage=state)
            _signal(_sig.SIGINT if state in ("ENGINE_ARMED","STORE_OPEN","ACCEPTING") else _sig.SIGTERM)
            self.check()
        if state=="PREFLIGHT" and _first():
            if _case=="bad_wire":
                self.channel.sock.send(b"{bad}\\n")
                _tm.sleep(.4)
            if _case=="stale_wire":
                self.channel.identity[2]+=1
            if _case=="repeat_wire":
                self.channel.send("WORKER_LOCKED")
            if _case=="flood":
                for _j in range(65536):
                    try:self.channel.sock.send(b"xx"*255)
                    except OSError:break
                _mark("flood",frames=_j)
                _tm.sleep(.5)
        self.phase = state""",
    )
    inject(
        "practice/lifecycle",
        "    db.set_progress_handler(progress, 100000)",
        """
    if _first() and _case in ("recover","cli_body"):
        _pace(db,"recovery",progress)
    else:
        db.set_progress_handler(progress,100000)""",
    )
    inject(
        "practice/storage",
        "            db.set_progress_handler(_advance, 100000)",
        """
            if _case=="loop" or (_first() and _case in ("pragma","noprobes")):
                _pace(db,"preflight",_advance)
            else:
                db.set_progress_handler(_advance,100000)""",
    )
    inject(
        "practice/storage",
        '            _phase("inspect_snapshot", level=level)',
        """
            _phase("inspect_snapshot", level=level)
            if scope=="startup":
                _mark("snapshot",first=_first())
                if _first() and _case in ("hold","cli_check","term_check","sup_term","full_timeout","sup_kill"):
                    _tm.sleep(_delay)
                    _mark("released")
                if _first() and _case in ("freeze","freeze_skip"):
                    _signal(_sig.SIGSTOP)
                if _first() and _case=="paced":
                    start=_tm.monotonic()
                    with db.blobopen("padding","data",1,readonly=True) as blob:
                        n=0
                        while n<len(blob):
                            n+=len(blob.read(1048576))
                            if n%16777216==0 or n==len(blob):
                                _mark("read",n=n)
                            _tm.sleep(max(0,start+_delay*n/len(blob)-_tm.monotonic()))""",
    )
    inject(
        "practice/storage",
        "    def watch():",
        """
    if ((_first() and _case in ("orphan","double_loss","orphan_native") and scope=="startup")
            or (_case=="orphan_periodic" and scope=="periodic")):
        _mark("pre_registration")
        (_home/"unowned").touch()
        _wait("release",25)
        _os._exit(72)
    def watch():""",
    )
    inject(
        "practice/storage",
        "        proc.s2_job = dict(job=job, child=proc.pid, kind=kind, scope=scope)",
        """
        if ((_first() and _case in ("orphan","double_loss","orphan_native") and scope=="startup")
                or (_case=="orphan_periodic" and scope=="periodic")):
            _wait("unowned")
            if _case=="double_loss":
                (_home/"cut").touch()
                _tm.sleep(.2)
            _signal(_sig.SIGKILL)
        if _first() and _case=="abrupt" and scope=="startup":
            _tm.sleep(.05)
            _signal(_sig.SIGKILL)
        if _first() and _case=="register" and scope=="startup":
            _mark("register_failed",child=proc.pid)
            raise RuntimeError("test")
        proc.s2_job = dict(job=job, child=proc.pid, kind=kind, scope=scope)""",
    )
    inject(
        "practice/storage",
        '        if kind == "backup":\n            result = publish(root, cfg)',
        """
        if _child and scope=="startup" and _case=="quarantine":
            raise Damage()
        if kind == "backup":
            result = publish(root, cfg)""",
    )
    inject(
        "practice/storage",
        "                owner = lifecycle.current",
        """
                if _case=="term_check" and _first() and (_home/"cut").exists():
                    (_home/"cut").unlink()
                    _signal(_sig.SIGTERM)
                owner = lifecycle.current""",
    )
    for name, code in files.items():
        path = work / (name + ".py")
        compile(code, str(path), "exec")
        path.write_text(code)
