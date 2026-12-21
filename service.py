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
from practice.access import Access, provision, repair_tls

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


def supervise():
    guard = lock(LOCK)
    if not guard:
        raise SystemExit("Supervisor já ativo")
    guard.truncate(0)
    guard.write(str(os.getpid()))
    guard.flush()

    stopping_signal = None

    def stop(signum, frame):
        nonlocal stopping_signal
        stopping_signal = signum

    def stopping():
        return stopping_signal is not None or STOP.exists()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    backoff = 1
    log("SUPERVISOR_START")
    while not stopping():
        if busy(ROOT / "worker.lock"):
            log("WORKER_PRESENT · aguardando liberação do banco")
            time.sleep(2)
            continue
        started = time.monotonic()
        child = subprocess.Popen(PYTHON + [str(BASE / "run.py")])
        log(f"WORKER_START pid={child.pid}")
        while child.poll() is None and not stopping():
            time.sleep(0.3)
        if stopping() and child.poll() is None:
            child.terminate()
            try:
                child.wait(25)
            except subprocess.TimeoutExpired:
                log("STOP_TIMEOUT")
                child.kill()
                child.wait()
        if child.returncode == 0 or stopping():
            reason = "VOLUNTARY_STOP" if STOP.exists() else "PROCESS_EXIT"
            log(f"{reason} code={child.returncode} signal={stopping_signal}")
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
        print("Supervisor", busy(LOCK), "· processo", busy(ROOT / "worker.lock"))
        if (ROOT / "access.json").exists():
            print("https://" + Access(ROOT).address + ":8501")
        if LOG.exists():
            with LOG.open("rb") as f:
                f.seek(max(0, LOG.stat().st_size - 2048))
                print("\n".join(f.read().decode(errors="replace").splitlines()[-6:]))
        return
    if action == "stop":
        STOP.touch()
        log("STOP_REQUEST · terminal")
        for _ in range(120):
            if not busy(LOCK):
                break
            time.sleep(0.25)
        if busy(LOCK) or busy(ROOT / "worker.lock"):
            raise SystemExit(
                "Processo ainda ativo. Confira o status ou encerre o modo manual com Ctrl+C."
            )
        print("Serviço parado")
        return
    if action in ("start", "boot"):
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
