"""Android/Linux service management. No remote management socket."""

import fcntl
import getpass
from contextlib import ExitStack
import socket
import threading
import secrets
from types import SimpleNamespace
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
from practice import (
    health,
    maintenance,
    shutdown,
    storage,
    readiness,
    supervision,
    lifecycle,
    custody,
)  # noqa: E402 - isolated interpreter path above
from practice.access import Access, _profile, provision, repair_tls  # noqa: E402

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


def terminate(
    child,
    timeout=shutdown.DRAIN + shutdown.MARGIN,
    notice=None,
    publication=None,
    *,
    notify=True,
):
    if child.poll() is not None:
        return
    if notify:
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
                if publication is not None:
                    try:
                        publication.publish(
                            "EXIT_CHECK", child.pid, exit_us=int(deadline * 1e6)
                        )
                    except Exception as exc:
                        publication.journal.note("STATE_FAILED", exc=exc)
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


def probe_for(root):
    # Do not open auth SQLite, create sessions or load a private key in the
    # supervisor/CLI. Check access storage in the authenticated worker instead.
    config, folder = _profile(root)
    return health.Probe(
        root,
        SimpleNamespace(address=config["address"], ca=folder / "practice-ca.crt"),
        8501,
    )


def exit_proof(wire):
    try:
        proof = custody.read(ROOT / lifecycle.RECEIPT)
        if proof["identity"] == wire.identity and proof["result"] in (
            "BEFORE_STORE",
            "VERIFIED",
        ):
            return proof
    except Exception:
        pass
    return {}


def containment(adopted, journal):
    # Release of the kernel lease is mandatory even without /proc or prctl.
    # All post-fork applications retain their copy until process exit.
    end = time.monotonic() + 3
    try:
        if adopted:
            drain_helpers()
        while custody.held(ROOT / custody.FAMILY) or busy(ROOT / "worker.lock"):
            if time.monotonic() >= end:
                return False
            time.sleep(0.05)
    except Exception as exc:
        journal.note("DRAIN_FAILED", exc=exc)
        return False
    return True


def one_worker(probe, stopping, publication, circuit, adopted, timeout):
    journal = publication.journal
    journal.attempt += 1
    child = wire = watch = None
    result, why = {}, "SPAWN_ERROR"
    clear = False
    # Reserve *before* creating the process. A crash in Popen or before
    # WORKER_START cannot remove the fence or refund an unverified attempt.
    with ExitStack() as stack:
        parent, peer = socket.socketpair()
        stack.enter_context(parent)
        stack.enter_context(peer)
        reader, writer = os.pipe()
        notice = stack.enter_context(os.fdopen(reader, "rb", buffering=0))
        send_end = stack.enter_context(os.fdopen(writer, "wb", buffering=0))
        signals, wakeup = os.pipe()
        stack.enter_context(os.fdopen(signals, "rb", buffering=0))
        wake_end = stack.enter_context(os.fdopen(wakeup, "wb", buffering=0))
        os.set_blocking(signals, False)
        os.set_blocking(wakeup, False)
        lease = stack.enter_context(custody.acquire(ROOT / custody.FAMILY))
        if stopping():
            return "STOP", 0, {}
        circuit.reserve()
        start = readiness.now()
        args = ".".join(
            map(
                str,
                (
                    journal.instance,
                    journal.attempt,
                    os.getpid(),
                    lease.fileno(),
                    peer.fileno(),
                    int(start * 1e6),
                ),
            )
        )
        try:
            child = subprocess.Popen(
                PYTHON + [str(BASE / "run.py")],
                close_fds=True,
                pass_fds=(writer, lease.fileno(), peer.fileno(), wakeup),
                env=dict(
                    os.environ,
                    PRACTICE_EXIT_PIPE=str(writer),
                    PRACTICE_STARTUP=args,
                    PRACTICE_WAKE=str(wakeup),
                ),
            )
            lease.close()
            peer.close()
            send_end.close()
            wake_end.close()
            wire = readiness.Channel(
                parent, journal.instance, journal.attempt, child.pid, start
            )
            log(f"WORKER_START pid={child.pid}")
            watch = supervision.Monitor(
                child, wire, start, timeout, probe, publication, circuit, log, signals
            )
            why = watch.run(stopping)
        except Exception as exc:
            journal.note("MONITOR_ERROR", exc=exc)
            why = "MONITOR_ERROR"
        finally:
            lease.close()
            peer.close()
            send_end.close()
            if child is not None:
                if why == "EOF":
                    try:
                        child.wait(0.3)
                    except subprocess.TimeoutExpired:
                        pass
                if child.poll() is None:
                    try:
                        publication.publish("CANCELLING", child.pid, reason=why)
                    except Exception as exc:
                        journal.note("STATE_FAILED", exc=exc)
                    # Direct signal or worker-initiated S1 drainage: a second
                    # TERM can kill an interpreter after its handlers have
                    # gone away, even after a valid BEFORE_STORE receipt.
                    draining = why == "DRAIN"
                    if wire and not draining:
                        try:
                            wire.send("CANCEL")
                        except readiness.ProtocolError:
                            journal.note("CANCEL_CHANNEL_FAILED")
                    # Do not send a default-action signal in the interpreter's
                    # handler installation gap. The private cancel stays queued.
                    if watch is None or watch.watch.state == "SPAWNED":
                        try:
                            child.wait(0.5)
                        except subprocess.TimeoutExpired:
                            pass
                    journal.note("DRAINING", worker=child.pid, reason=why)
                    terminate(
                        child,
                        notice=notice,
                        publication=publication,
                        notify=not (draining or (wire and exit_proof(wire))),
                    )
                if wire and child.returncode == 0:
                    result = exit_proof(wire)
                journal.note(
                    "REAP",
                    child=child.pid,
                    rc=child.returncode,
                    phase=watch.watch.state if watch else "SPAWNED",
                    cause=why,
                    receipt=result.get("result"),
                )
            clear = containment(adopted, journal)
    if not clear:
        circuit.finish(True, "BLOCKED_HELPER", unsafe=True)
        publication.publish("BLOCKED_HELPER")
        log("BLOCKED_HELPER · reinício bloqueado")
        raise RuntimeError("helper")
    code = child.returncode if child else 1
    clean = code == 0 and bool(result)
    if clean and result.get("reason") == "IP_GONE" and not stopping():
        circuit.finish(False, "NO_BIND_IP")
        return "NETWORK", code, result
    # Classify a *confirmed* direct INT/TERM separately from parent recovery.
    early_signal = (
        code in (-signal.SIGINT, -signal.SIGTERM, 130)
        and why in ("EOF", "EXIT")
        and (not watch or not watch.watch.ready)
    )
    if (
        stopping()
        or early_signal
        or why == "DRAIN"
        or (
            clean
            and why in ("EOF", "EXIT", "STOP")
            and result.get("reason") in ("SIGTERM", "SIGINT", "DISABLED")
        )
    ):
        circuit.finish(not clean, "STOP" if clean else "STOP_INCOMPLETE")
        return "STOP" if clean else "STOP_INCOMPLETE", code, result
    phase = watch.watch.state if watch else "SPAWNED"
    if why in ("EOF", "EXIT"):
        why = "EXIT_" + phase
    if why == "DEADLINE_ACCEPTING" and watch.problem:
        why = "PROOF_" + watch.problem
    if maintenance.blocked(ROOT):
        why = "QUARANTINE"
    if why == "NETWORK" and not clean:
        why = "NETWORK_DRAIN_FAILURE"
    circuit.finish(why != "NETWORK", why)
    if why not in ("NETWORK", "QUARANTINE"):
        log(f"WATCH_RESTART reason={why} phase={phase}")
    return why, code, result


def manage(publication, stopping, signal_number, adopted):
    journal = publication.journal
    start = readiness.now()
    circuit = custody.Circuit(ROOT, journal)
    if circuit.block:
        publication.publish("BLOCKED_" + circuit.block)
        log("RESTART_LIMIT · " + circuit.block)
        return 1
    if custody.held(ROOT / custody.FAMILY) or busy(ROOT / "worker.lock"):
        publication.publish("BLOCKED_FAMILY")
        return 1
    circuit.save("SUPERVISOR_START")
    publication.publish("PREPARING")
    if maintenance.blocked(ROOT):
        publication.publish("QUARANTINE")
        log("STORAGE_BLOCK · manutenção ou quarentena")
        return 1

    # A blocked CA, configuration read or key lock cannot exempt the parent
    # forever. There are no workers yet. Join this timer *before* any fork.
    def expire():
        os._exit(71)

    timer = threading.Timer(supervision.BOOTSTRAP, expire)
    timer.daemon = True
    timer.start()
    try:
        timeout = storage.policy(ROOT)["timeout"]
        probe = probe_for(ROOT)
    finally:
        timer.cancel()
        timer.join()
    if readiness.now() - start >= supervision.BOOTSTRAP:
        publication.publish("BOOTSTRAP_TIMEOUT")
        return 1
    wait = None
    while not stopping():
        if maintenance.blocked(ROOT):
            publication.publish("QUARANTINE")
            return 1
        if not health.local_ip(probe.address):
            if wait is None:
                log("WAIT_CONFIGURED_IP")
                wait = readiness.now() + supervision.WAIT_IP
                publication.publish("WAIT_IP", deadline=int(wait * 1e6))
            if readiness.now() >= wait:
                publication.publish("IP_UNAVAILABLE")
                return 1
            time.sleep(0.2)
            continue
        if wait is not None:
            if readiness.now() >= wait:
                publication.publish("IP_UNAVAILABLE")
                return 1
            log("CONFIGURED_IP_RETURNED")
            wait = None
        why, code, receipt = one_worker(
            probe, stopping, publication, circuit, adopted, timeout
        )
        if why in ("STOP", "STOP_INCOMPLETE"):
            reason = "VOLUNTARY_STOP" if STOP.exists() else "PROCESS_EXIT"
            if why == "STOP_INCOMPLETE":
                reason = why
            log(f"{reason} code={code} signal={signal_number()}")
            publication.publish(
                "STOPPED" if why == "STOP" else why,
                reason=receipt.get("result", "NO_WORKER"),
            )
            return int(why != "STOP")
        if circuit.block or why == "QUARANTINE":
            phase = "RESTART_LIMIT" if circuit.block else why
            publication.publish(phase, reason=why)
            log(phase + " · verifique antes de iniciar")
            return 1
        if why == "NETWORK":
            # No restart storm when interface availability oscillates.
            publication.publish("IP_UNAVAILABLE")
            return 1
        delay = 2 ** min(3, max(0, len(circuit.marks) - 1))
        publication.publish("RESTART_PENDING", reason=why)
        log(f"TECHNICAL_RESTART code={code} wait={delay}s")
        for _ in range(delay * 10):
            if stopping():
                break
            time.sleep(0.1)
    publication.publish("STOPPED", reason="NO_WORKER")
    return 0


def supervise():
    guard = lock(LOCK)
    if not guard:
        raise SystemExit("Supervisor já ativo")
    with guard:
        stopping_signal = None

        def stop(signum, frame):
            nonlocal stopping_signal
            stopping_signal = signum

        def stopping():
            return stopping_signal is not None or STOP.exists()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        if hasattr(signal, "SIGUSR1"):
            signal.signal(signal.SIGUSR1, signal.SIG_IGN)
        guard.truncate(0)
        guard.write(str(os.getpid()))
        guard.flush()
        instance = os.environ.pop("PRACTICE_INSTANCE", None) or secrets.token_hex(16)
        journal = custody.Journal(ROOT, "supervisor", instance)
        publication = supervision.Status(ROOT, journal)
        adopted = adopt_helpers()
        log("SUPERVISOR_START")
        journal.note(
            "SUPERVISOR_START",
            adopted=adopted,
            boottime=readiness.BOOT_CLOCK is not None,
        )
        try:
            code = manage(publication, stopping, lambda: stopping_signal, adopted)
        except Exception as exc:
            journal.note("FATAL", exc=exc)
            try:
                if publication.last.get("phase") != "BLOCKED_HELPER":
                    publication.publish("FAILED", reason=health.error(exc))
            except Exception as secondary:
                journal.note("STATE_FAILED", exc=secondary)
            log("SUPERVISOR_FAILURE " + health.error(exc))
            code = 1
        finally:
            log("SUPERVISOR_EXIT")
        raise SystemExit(code)


def confirmed(snapshot):
    # A file or PID alone never proves readiness. Challenge the live process,
    # then make sure neither owner nor generation changed during that probe.
    if (
        not snapshot["phase"].startswith("READY_")
        or STOP.exists()
        or maintenance.blocked(ROOT)
    ):
        return None
    if not (
        busy(LOCK)
        and busy(ROOT / "worker.lock")
        and custody.held(ROOT / custody.FAMILY)
    ):
        return None
    identity = [1, snapshot["instance"], snapshot["attempt"], snapshot["pid"]]
    report = probe_for(ROOT).check()
    if readiness.proof(report, identity, snapshot["generation"], health.STALL) != "OK":
        return None
    current = custody.read(ROOT / custody.STATE)
    for key in ("instance", "supervisor", "attempt", "pid", "generation", "phase"):
        if snapshot[key] != current[key]:
            return None
    if (
        not readiness.consistent_cycle(snapshot, report, readiness.now())
        or not readiness.consistent_cycle(current, report, readiness.now())
        or not (0 <= readiness.now() - current["at"] / 1e6 <= 3 * health.CHECK)
        or current["phase"] != "READY_" + report["mode"]
        or not custody.held(ROOT / custody.FAMILY)
        or not busy(LOCK)
        or not busy(ROOT / "worker.lock")
        or STOP.exists()
        or maintenance.blocked(ROOT)
    ):
        return None
    return report


def status():
    if maintenance.blocked(ROOT):
        print("C2 · manutenção ou quarentena. Não iniciar.")
    active, worker = busy(LOCK), busy(ROOT / "worker.lock")
    print("Supervisor", active, "· processo", worker)
    if not active and not worker and not custody.held(ROOT / custody.FAMILY):
        print("HTTPS sem processo local")
        try:
            previous = custody.read(ROOT / custody.STATE)
        except FileNotFoundError:
            return not maintenance.blocked(ROOT)
        print("Último supervisor", previous["phase"])
        return previous["phase"] == "STOPPED" and not maintenance.blocked(ROOT)
    try:
        current = custody.read(ROOT / custody.STATE)
        print("Estado do supervisor", current["phase"], current["reason"])
        report = confirmed(current)
        if report:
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
            if not any(k.startswith("lab:") for k in report["beats"]):
                print("Laboratório sem amostra nesta execução")
            return True
    except Exception as exc:
        print("HTTPS não confirmado", health.error(exc))
    print("Prontidão não confirmada. Consulte os registros S3.")
    return False


def launch(action, journal):
    if maintenance.blocked(ROOT):
        raise SystemExit("C2 · manutenção ou quarentena")
    started = readiness.now()
    within = (
        supervision.BOOTSTRAP
        + supervision.WAIT_IP
        + readiness.ceiling(storage.policy(ROOT)["timeout"])
        + 3
    )
    with custody.serialize(ROOT):
        if custody.held(ROOT / "s3.stopping.lock"):
            raise SystemExit("Parada administrativa em andamento")
        if action == "boot" and STOP.exists():
            print("Inicialização desativada. Nenhum serviço iniciado.")
            return
        if (
            busy(LOCK)
            or busy(ROOT / "worker.lock")
            or custody.held(ROOT / custody.FAMILY)
        ):
            raise SystemExit("Instância ou auxiliar já ativo")
        with custody.acquire(LOCK):
            circuit = custody.Circuit(ROOT, journal)
            if circuit.block:
                raise SystemExit(
                    "Circuito bloqueado. Inspecione antes de reconhecer a falha."
                )
            if action == "start" and STOP.exists():
                STOP.unlink()
                custody.sync(ROOT)
        with LOG.open("a") as out:
            child = subprocess.Popen(
                PYTHON + [str(BASE / "service.py"), "supervise"],
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                env=dict(os.environ, PRACTICE_INSTANCE=journal.instance),
                close_fds=True,
                start_new_session=True,
            )
    journal.note("LAUNCHED", supervisor=child.pid)
    print("Lançamento solicitado. Aguardando prontidão autenticada.", flush=True)
    while child.poll() is None and readiness.now() - started < within:
        if STOP.exists():
            break
        try:
            state = custody.read(ROOT / custody.STATE)
            if (
                state["instance"] == journal.instance
                and state["supervisor"] == child.pid
                and state["phase"].startswith("READY_")
            ):
                report = confirmed(state)
                if report and child.poll() is None:
                    journal.note(
                        "CONFIRMED",
                        worker=report["pid"],
                        generation=report["generation"],
                    )
                    print(
                        "Prontidão confirmada",
                        report["mode"],
                        "· https://" + _profile(ROOT)[0]["address"] + ":8501",
                    )
                    return
        except FileNotFoundError:
            pass
        except Exception as exc:
            journal.note("UNCONFIRMED", exc=exc)
        time.sleep(0.2)
    if child.poll() is not None or STOP.exists():
        raise SystemExit("Inicialização interrompida. Consulte bash server.sh status")
    print("Sem confirmação no prazo da CLI. O supervisor pode continuar ativo.")
    raise SystemExit(2)


def request_stop():
    active = (
        busy(LOCK) or busy(ROOT / "worker.lock") or custody.held(ROOT / custody.FAMILY)
    )
    try:
        with custody.serialize(ROOT):
            custody.disable(ROOT)
    except TimeoutError:
        custody.disable(ROOT)
    log("STOP_REQUEST · terminal")
    try:
        instance = custody.read(ROOT / custody.STATE)["instance"]
    except Exception:
        instance = None
    # Includes the probe, termination, S1 exit check, SIGKILL and reaping.
    # The extension is conditional on a notice from this same supervisor.
    start = time.monotonic()
    deadline = start + 30
    while (
        busy(LOCK) or busy(ROOT / "worker.lock") or custody.held(ROOT / custody.FAMILY)
    ):
        if time.monotonic() >= deadline:
            if deadline > start + 30:
                raise SystemExit("Processo ainda ativo. Parada incompleta.")
            try:
                state = custody.read(ROOT / custody.STATE)
            except FileNotFoundError:
                state = {}
            if (
                not instance
                or state.get("instance") != instance
                or state.get("phase") != "EXIT_CHECK"
                or not readiness.integer(state.get("exit_us"), 1)
            ):
                raise SystemExit("Parada não confirmada. Preserve o perfil.")
            # Same absolute end supplied on S1's private pipe, plus margins
            # for the interpreter, kill/wait and post-worker family drain.
            deadline = min(
                start + 30 + shutdown.MAX_CHECK,
                state["exit_us"] / 1e6 + shutdown.MARGIN + 7,
            )
        time.sleep(0.15)
    try:
        state = custody.read(ROOT / custody.STATE)
    except FileNotFoundError:
        state = {}
    if (active or state) and state.get("phase") != "STOPPED":
        raise SystemExit(
            "Parada incompleta · sem confirmação normal. Preserve o perfil e consulte service.log."
        )
    if active and state.get("reason") == "VERIFIED":
        print("Serviço parado · STORAGE_EXIT OK")
    elif active and state.get("reason") == "BEFORE_STORE":
        print("Cancelado antes da abertura do armazenamento.")
    else:
        print("Serviço desativado · sem nova comprovação do armazenamento.")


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
        if not guard or not worker or custody.held(ROOT / custody.FAMILY):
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
    if action in ("status", "stop", "boot", "start", "ack-failure"):
        journal = custody.Journal(ROOT, "cli", secrets.token_hex(16))
        journal.note("REQUEST", action=action)
        try:
            if action == "status":
                if not status():
                    raise SystemExit(2)
            elif action == "stop":
                with custody.acquire(ROOT / "s3.stopping.lock"):
                    request_stop()
            elif action == "ack-failure":
                with (
                    custody.serialize(ROOT),
                    custody.acquire(LOCK),
                    custody.acquire(ROOT / "worker.lock"),
                    custody.acquire(ROOT / custody.FAMILY),
                ):
                    custody.acknowledge(ROOT)
                print(
                    "Apenas circuito de reinícios reconhecido. Serviço desativado. C1 preservada."
                )
            else:
                with custody.acquire(ROOT / "s3.launch.lock"):
                    launch(action, journal)
        except BaseException as exc:
            journal.note("CLI_FAILURE", action=action, exc=exc)
            raise
        journal.note("CLI_DONE", action=action)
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
        "setup [IP] | repair-tls | export-ca | start | status | stop | ack-failure | enable-boot | disable-boot"
    )


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as exc:
        raise SystemExit(
            "Falha local " + health.error(exc) + ". Consulte os registros S3."
        )
