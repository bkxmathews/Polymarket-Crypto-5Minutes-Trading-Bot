"""Android/Linux service management. No remote management socket."""

import fcntl
import getpass
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone

BASE = Path(__file__).resolve().parent
sys.path.append(str(BASE))
from practice import health, maintenance, shutdown  # noqa: E402 - isolated interpreter path above
from practice.access import Access, provision, repair_tls  # noqa: E402

ROOT = Path.home() / ".poly-practice"
STOP = ROOT / "disabled"
LOG = ROOT / "service.log"
LOCK = ROOT / "supervisor.lock"
BOOT = Path.home() / ".termux" / "boot" / "50-poly-practice"
PYTHON = [sys.executable, "-I", "-S"]


def log(message):
    with LOG.open("a") as f:
        print(datetime.now(timezone.utc).isoformat(), message, file=f)


def lock(path):
    file = path.open("a+")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        return None
    return file


def busy(path):
    handle = lock(path)
    if not handle:
        return True
    handle.close()
    return False


def terminate(child, timeout=shutdown.DRAIN + shutdown.MARGIN, notice=None):
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout)
    except subprocess.TimeoutExpired:
        if notice:
            # One bounded extension, only on the current worker's private pipe.
            # Absolute monotonic deadline, never restart the clock on receipt.
            os.set_blocking(notice.fileno(), False)
            try:
                deadline = float(notice.read(64) or b"0")
            except ValueError:
                deadline = 0
            left = deadline - time.monotonic()
            if 0 < left <= shutdown.MAX_CHECK + shutdown.CLEANUP:
                log(f"STOP_CHECK_WAIT pid={child.pid} left={left:.3f}")
                try:
                    child.wait(left + shutdown.MARGIN)
                    return
                except subprocess.TimeoutExpired:
                    pass
        log("STOP_TIMEOUT · SIGKILL")
        child.kill()
        try:
            child.wait(3)
        except subprocess.TimeoutExpired:
            log("REAP_FAILED · reinício bloqueado")
            raise


def monitor(child, probe, stopping):
    watch = health.Watch()
    due = time.monotonic() + health.CHECK
    previous = None
    last_progress = "no_report"
    while child.poll() is None and not stopping():
        if time.monotonic() < due:
            time.sleep(0.25)
            continue
        due = time.monotonic() + health.CHECK
        report = None
        available = health.local_ip(probe.address)
        if available:
            try:
                report = probe.check()
                if report["pid"] != child.pid:
                    raise ValueError("PID divergente")
                beats = report["beats"]
                last_progress = (
                    f"mode={report['mode']} generation={report['generation']} ms={report['ms']} "
                    + " ".join(
                        f"{k}={v['state']}/{v['age']}s"
                        for k, v in sorted(beats.items())
                    )
                )
            except Exception as exc:
                report = None
                log("PROBE_FAILURE " + health.error(exc))
        action = watch.evaluate(time.time(), available, report)
        if action != previous or action in ("STALLED", "RESTART", "REBIND"):
            log(
                f"WATCH_{action} pid={child.pid} failures={watch.failures} stalled={watch.stalled} last={last_progress}"
            )
        previous = action
        if action == "REBIND":
            child.send_signal(signal.SIGUSR1)
        elif action == "RESTART":
            return True
    return False


def adopt_helpers():
    """Linux containers may lack a reaping PID 1. Android has its own init."""
    if (
        sys.platform != "linux"
        or hasattr(sys, "getandroidapilevel")
        or "ANDROID_ROOT" in os.environ
    ):
        return False
    try:
        import ctypes

        return ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
    except (ImportError, OSError, AttributeError):
        return False


def drain_helpers():
    # Called only after waiting on our sole worker, never race Popen.wait.
    deadline = time.monotonic() + 3
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid:
            log(f"HELPER_REAP pid={pid}")
        elif time.monotonic() >= deadline:
            raise RuntimeError("Auxiliar não encerrou. Reinício bloqueado")
        else:
            time.sleep(0.05)


def supervise():
    guard = lock(LOCK)
    if not guard:
        raise SystemExit("Supervisor já ativo")
    guard.truncate(0)
    guard.write(str(os.getpid()))
    guard.flush()

    adopted = adopt_helpers()
    stopping_signal = None

    def stop(signum, frame):
        nonlocal stopping_signal
        stopping_signal = signum

    def stopping():
        return stopping_signal is not None or STOP.exists()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    backoff = 1
    probe = health.Probe(ROOT, Access(ROOT), 8501)
    budget = health.Window(4, 600)
    offline = False
    log("SUPERVISOR_START")
    while not stopping():
        if maintenance.blocked(ROOT):
            log("STORAGE_BLOCK · manutenção ou quarentena")
            break
        if busy(ROOT / "worker.lock"):
            log("WORKER_PRESENT · aguardando liberação do banco")
            time.sleep(2)
            continue
        if not health.local_ip(probe.address):
            if not offline:
                log("WAIT_CONFIGURED_IP")
            offline = True
            time.sleep(2)
            continue
        if offline:
            log("CONFIGURED_IP_RETURNED")
        offline = False
        started = time.monotonic()
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb", buffering=0) as notice:
            with os.fdopen(writer, "wb", buffering=0):
                child = subprocess.Popen(
                    PYTHON + [str(BASE / "run.py")],
                    close_fds=True,
                    pass_fds=(writer,),
                    env=dict(os.environ, PRACTICE_EXIT_PIPE=str(writer)),
                )
            log(f"WORKER_START pid={child.pid}")
            try:
                restart = monitor(child, probe, stopping)
            except Exception as exc:
                log("MONITOR_ERROR " + health.error(exc))
                restart = True
            finally:
                terminate(child, notice=notice)
                if adopted:
                    drain_helpers()
        if (child.returncode == 0 and not restart) or stopping():
            reason = "VOLUNTARY_STOP" if STOP.exists() else "PROCESS_EXIT"
            if STOP.exists() and child.returncode != 0:
                reason = "STOP_INCOMPLETE"
            log(f"{reason} code={child.returncode} signal={stopping_signal}")
            break
        if not budget.take(time.monotonic()):
            log("RESTART_LIMIT · 4 em 600s · verifique antes de iniciar")
            break
        if time.monotonic() - started > 60:
            backoff = 1
        log(f"TECHNICAL_RESTART code={child.returncode} wait={backoff}s")
        for _ in range(backoff * 4):
            if stopping():
                break
            time.sleep(0.25)
        backoff = min(60, backoff * 2)
    log("SUPERVISOR_EXIT")
    guard.close()


def main(args):
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    action = args[0] if args else "status"
    if action == "supervise":
        return supervise()
    if action in ("setup", "repair-tls"):
        if len(args) > 2:
            raise SystemExit("setup [IPv4 privado]")
        guard = lock(LOCK)
        worker = lock(ROOT / "worker.lock")
        if not guard or not worker:
            raise SystemExit("Pare o serviço antes de configurar")
        if action == "repair-tls":
            if len(args) != 1:
                raise SystemExit("Use bash server.sh repair-tls")
            ca = repair_tls(ROOT)
            if ca is None:
                print("TLS estrito válido. Certificado preservado.")
            else:
                log(
                    "TLS_REPAIR · substituição da cadeia local sem alterar autenticação"
                )
                print(
                    "Nova CA. Execute bash server.sh export-ca e instale o novo certificado público antes de acessar o painel."
                )
            return
        if not sys.stdin.isatty():
            raise SystemExit("Configure no terminal privado do servidor")
        pw = getpass.getpass("Nova senha do painel (14 a 128 caracteres): ")
        if pw != getpass.getpass("Repetir senha: "):
            raise SystemExit("Senhas diferentes")
        ca = provision(ROOT, pw, *args[1:])
        print("Transfira apenas o certificado público", ca)
        subprocess.run(
            [
                "openssl",
                "x509",
                "-in",
                str(ca),
                "-noout",
                "-fingerprint",
                "-sha256",
                "-enddate",
            ],
            check=True,
        )
        log("SETUP · novo certificado e sessões invalidadas")
        return
    if action == "export-ca":
        access = Access(ROOT)
        folder = Path.home() / "storage" / "downloads"
        if not folder.is_dir():
            raise SystemExit("Execute termux-setup-storage e autorize o acesso")
        cert = access.ca
        public = folder / ("Practice-" + cert.parent.name + ".crt")
        if not public.exists():
            with public.open("xb") as dst:
                dst.write(cert.read_bytes())
        if public.read_bytes() != cert.read_bytes():
            raise SystemExit("Cópia pública divergente")
        print(public)
        subprocess.run(
            ["openssl", "x509", "-in", str(cert), "-noout", "-fingerprint", "-sha256"],
            check=True,
        )
        return
    if action == "status":
        if maintenance.blocked(ROOT):
            print("C2 · manutenção ou quarentena. Não iniciar.")
        print("Supervisor", busy(LOCK), "· processo", busy(ROOT / "worker.lock"))
        if (ROOT / "access.json").exists():
            try:
                access = Access(ROOT)
                print("https://" + access.address + ":8501")
                if not health.local_ip(access.address):
                    print("IP configurado ausente · aguardando rede")
                elif busy(ROOT / "worker.lock"):
                    report = health.Probe(ROOT, access, 8501).check()
                    print(
                        "Armazenamento",
                        report.get("storage"),
                        "HTTPS confirmado",
                        report["ms"],
                        "ms · PID",
                        report["pid"],
                        "· geração",
                        report["generation"],
                        "· modo",
                        report["mode"],
                    )
                    for name, beat in sorted(report["beats"].items()):
                        print(name, beat["state"], beat["age"], "s")
                    if report["beats"]["engine"]["age"] > health.STALL:
                        print("ALERTA · motor sem progresso")
                    if not any(k.startswith("lab:") for k in report["beats"]):
                        print("Laboratório sem amostra nesta execução")
                else:
                    print("HTTPS sem processo local")
            except Exception as exc:
                print("HTTPS não confirmado", health.error(exc))
        if LOG.exists():
            with LOG.open("rb") as f:
                f.seek(max(0, LOG.stat().st_size - 2048))
                print("\n".join(f.read().decode(errors="replace").splitlines()[-6:]))
        return
    if action == "stop":
        offset = LOG.stat().st_size if LOG.exists() else 0
        active = busy(ROOT / "worker.lock")
        STOP.touch()
        log("STOP_REQUEST · terminal")

        # Include supervisor probe, signal delivery, kill/reap and helper drain.
        def since_request():
            with LOG.open("rb") as f:
                f.seek(offset)
                return f.read().decode(errors="replace")

        start = time.monotonic()
        deadline = start + 30
        while busy(LOCK):
            if time.monotonic() >= deadline:
                if deadline > start + 30 or " STOP_CHECK_WAIT " not in since_request():
                    break
                deadline = start + 30 + shutdown.MAX_CHECK
            time.sleep(0.25)
        if busy(LOCK) or busy(ROOT / "worker.lock"):
            raise SystemExit(
                "Processo ainda ativo. Confira o status ou encerre o modo manual com Ctrl+C."
            )
        report = since_request()
        if (
            " STOP_INCOMPLETE " in report
            or " STOP_TIMEOUT " in report
            or (
                active
                and (
                    " STORAGE_EXIT OK\n" not in report
                    or " VOLUNTARY_STOP code=0 " not in report
                )
            )
        ):
            raise SystemExit(
                "Parada incompleta · sem confirmação normal. Preserve o perfil e consulte service.log."
            )
        if active:
            print("Serviço parado · STORAGE_EXIT OK")
        else:
            print("Serviço parado · sem worker inicial para confirmar")
        return
    if action in ("start", "boot"):
        if maintenance.blocked(ROOT):
            raise SystemExit("C2 · manutenção ou quarentena")
        if action == "boot" and STOP.exists():
            return
        access = Access(ROOT)
        if busy(LOCK) or busy(ROOT / "worker.lock"):
            raise SystemExit("Instância já ativa")
        if action == "start":
            STOP.unlink(missing_ok=True)
        with LOG.open("a") as out:
            child = subprocess.Popen(
                PYTHON + [str(BASE / "service.py"), "supervise"],
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                start_new_session=True,
            )
        for _ in range(30):
            if child.poll() is not None:
                raise SystemExit("Falha ao iniciar. Consulte bash server.sh status")
            if busy(ROOT / "worker.lock"):
                break
            time.sleep(0.1)
        print(
            "Supervisor iniciado. Confira bash server.sh status e abra https://"
            + access.address
            + ":8501"
        )
        return
    if action == "enable-boot":
        BOOT.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        body = (
            "#!"
            + str(Path(sys.executable).parent / "sh")
            + "\n# poly-practice service\nexec bash "
            + shlex.quote(str(BASE / "server.sh"))
            + " boot\n"
        )
        if BOOT.exists() and "# poly-practice service" not in BOOT.read_text():
            raise SystemExit("Arquivo de boot já existe")
        BOOT.write_text(body)
        BOOT.chmod(0o700)
        print(BOOT)
        return
    if action == "disable-boot":
        if BOOT.exists() and "# poly-practice service" in BOOT.read_text():
            BOOT.unlink()
        return
    raise SystemExit(
        "setup [IP] | repair-tls | export-ca | start | status | stop | enable-boot | disable-boot"
    )


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except ValueError as exc:
        raise SystemExit(str(exc))
