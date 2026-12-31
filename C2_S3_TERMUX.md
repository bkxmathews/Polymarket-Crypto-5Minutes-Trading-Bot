# C2-S3 no Termux • somente perfil já migrado e desativado

O perfil instalado deve permanecer **desativado, em KILL com o marcador FAIL_SAFE vinculado**. Estes blocos destinam-se ao proprietário. Não iniciam o serviço instalado. Os processos iniciados pelos testes têm perfis sintéticos e endereços de loopback. As medições desta entrega foram feitas na Cloud. A aprovação física da S2 não certifica a S3.

## Antes de começar

Use Bash no Termux, com alimentação estável, Wi-Fi para o fetch e armazenamento privado. Deixe o Termux em primeiro plano. O aparelho já apresentou pressão de swap. Aguarde cada bloco terminar e pare ao primeiro erro. Guarde o caminho `X` e use a mesma sessão. Não compartilhe a pasta privada, o banco, os JSON de controle, os certificados nem os registros brutos. Não use reinstalação, `install-kill`, `repair-tls`, `ack-failure`, RESET, PAUSE, RUN, limpeza de WAL/SHM, inicialização ou restauração. Não altere a otimização de bateria para concluir um teste.

O roteiro pressupõe que o telefone já possui Git, Bash, tar, Python 3.14.11, SQLite 3.55.0, OpenSSL 4.1.1 com o executável do pacote `openssl-tool` e websockets 15.0.1 já instalado no perfil. Não é necessário instalar módulos novos. Confira as versões impressas. Divergência pede avaliação independente. Não copie programas de teste de rastreamento nativo da Cloud para o telefone.

## 1. Baixar e verificar sem trocar a instalação

O roteiro pressupõe o checkout original em `~/poly-practice`. Exige a S2 exata, Git limpo, a revisão executável auditada e um único commit posterior com apenas os três documentos desta entrega. Compare a ponta impressa com o hash de publicação confirmado. Se a branch avançou, pare. Nenhum `checkout` ou `merge` ocorre neste bloco.

```bash
cd "$HOME/poly-practice" || exit 1
umask 077
X=$(mktemp -d "$HOME/validacao-S3-XXXXXXXX") || exit 1
printf 'Diretório privado %s\n' "$X"
P="$HOME/.poly-practice"
BASE=465f83c5a8cb3d7e4a4ffce382cd054352a1c880
SRC=fc19c161d12ac6ae5453834582557c886dc34370
(
 set -euo pipefail
 test "$(git branch --show-current)" = bot-v2-development
 test "$(git rev-parse HEAD)" = "$BASE"
 test -z "$(git status --porcelain)"
 test -f "$P/disabled"
 test -f "$P/practice.sqlite.emergency"
 test ! -e "$P/storage.block"
 test ! -e "$P/c2.maintenance"
 test "$(cat "$P/stream/profile")" = "trade multiplex"
 test -f "$P/stream/enabled"
 test -d "$P/stream/websockets"
 python -I -S -B - <<'PY'
import fcntl,os,signal,socket,sqlite3,ssl,sys,time
print(sys.version, sqlite3.sqlite_version, ssl.OPENSSL_VERSION)
assert __debug__ and sqlite3.SQLITE_BUSY_RECOVERY==261
assert all(hasattr(os,n) for n in ("O_NOFOLLOW","O_DIRECTORY","O_NONBLOCK","getuid","getppid","set_inheritable","set_blocking","fsync"))
assert hasattr(signal,"set_wakeup_fd") and hasattr(fcntl,"flock")
a,b=socket.socketpair()
with a,b:
    a.sendall(b"s3")
    assert b.recv(2)==b"s3"
print("CLOCK_BOOTTIME exposto",hasattr(time,"CLOCK_BOOTTIME"))
PY
 openssl version
 df -h "$HOME"
 git fetch --no-tags origin refs/heads/bot-v2-development
 REV=$(git rev-parse FETCH_HEAD)
 test "$(git rev-list --parents -n1 "$REV")" = "$REV $SRC"
 git merge-base --is-ancestor "$BASE" "$SRC"
 test "$(git diff --name-only "$SRC" "$REV" | LC_ALL=C sort)" = "$(printf '%s\n' C2_S3.md C2_S3_MATRIZ.csv C2_S3_TERMUX.md)"
 git diff --exit-code "$SRC" "$REV" -- practice tools tests service.py server.sh run.py
 mkdir "$X/src"
 git archive "$REV" | tar -xf - -C "$X/src"
 test -s "$X/src/C2_S3.md"
 test -s "$X/src/tools/c2_s3.py"
 printf '%s\n' "$REV" | tee "$X/revisao"
)
```

## 2. Cópia fria privada e continuidade

É uma cópia de perfil **já parado sob travas**. O procedimento recusa um perfil ativo, vínculos simbólicos e artefatos especiais. Confere todos os bytes e permissões dos arquivos da cópia. Não usa a cópia como banco ativo. A leitura SQLite do verificador é sobre outra cópia descartável. São exigidos mais de 3.800 MiB além do espaço do perfil. Se faltar espaço, pare e preserve os arquivos e as gerações existentes.

```bash
(
 set -euo pipefail
 test -s "$X/revisao"
 test -f "$P/disabled"
 test "$(git rev-parse HEAD)" = "$BASE"
 cat > "$X/conferir.py" <<'PY'
import hashlib,fcntl,os,shutil,stat,sys
from contextlib import ExitStack
from pathlib import Path
root,x=map(Path,sys.argv[1:3])
target=x/"perfil-privado"
save=sys.argv[3]=="copiar"
assert __debug__ and root.is_dir() and not root.is_symlink()
def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()
def data(p):
    r={}
    for f in p.rglob("*"):
        mode=f.lstat().st_mode
        assert stat.S_ISREG(mode) or stat.S_ISDIR(mode)
        if stat.S_ISREG(mode):
            r[str(f.relative_to(p))]=(stat.S_IMODE(mode),f.stat().st_size,digest(f))
    return r
def sync(d):
    fd=os.open(d,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
with ExitStack() as stack:
    for name in ("supervisor.lock","s3.family.lock","worker.lock","practice.sqlite.emergency.lock"):
        q=root/name
        if name=="s3.family.lock" and not os.path.lexists(q):
            continue
        assert q.is_file() and not q.is_symlink()
        f=stack.enter_context(q.open("rb"))
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert (root/"disabled").is_file()
    assert not any(os.path.lexists(root/n) for n in ("storage.block","c2.maintenance","practice.sqlite-journal"))
    before=data(root)
    if save:
        assert not target.exists()
        assert shutil.disk_usage(x).free>sum(v[1] for v in before.values())+3800*1048576
        shutil.copytree(root,target,symlinks=True)
        for k in before:
            with (target/k).open("rb") as f:
                os.fsync(f.fileno())
        for d in sorted(target.rglob("*"),reverse=True):
            if d.is_dir():
                sync(d)
        sync(target)
        sync(x)
    assert data(target)==before==data(root)
    sha=before["practice.sqlite"][2]
    if save:
        (x/"sha-parada").write_text(sha+"\n")
    assert (x/"sha-parada").read_text().strip()==sha and (root/"disabled").is_file()
    print("Perfil e cópia idênticos",len(before),"arquivos")
PY
 python -I -S -B "$X/conferir.py" "$P" "$X" copiar
 python -I -S -B "$X/src/tools/c2_stopped.py" --expect-fail-safe before "$(cat "$X/sha-parada")" "$X/before.json"
 touch "$X/backup-ok"
)
```

## 3. Isolar os testes físicos

Os blocos seguintes usam um HOME novo. Só o pacote público websockets é copiado para lá. Os testes criam os próprios perfis. Não aponte HOME, TMPDIR ou os argumentos para os dados em uso. Os serviços deste ensaio vinculam portas locais descartáveis. A alocação da trava familiar e o recolhimento sem `prctl` precisam ser confirmados no sistema real. Use Python sem `-O`. O roteiro não baixa bibliotecas.

```bash
(
 set -euo pipefail
 test -f "$X/backup-ok"
 test -f "$P/disabled"
 test "$(git rev-parse HEAD)" = "$BASE"
 mkdir -p "$X/home/.poly-practice/stream" "$X/tmp"
 cp -R "$P/stream/websockets" "$X/home/.poly-practice/stream/"
 export HOME="$X/home" TMPDIR="$X/tmp" PYTHONDONTWRITEBYTECODE=1
 unset PYTHONPATH PYTHONHOME PYTHONOPTIMIZE
 cd "$X/src"
 python -I -S -B - <<'PY'
import sys,shutil
from pathlib import Path
sys.path.insert(0,str(Path.home()/".poly-practice/stream"))
import websockets
assert __debug__ and websockets.__version__=="15.0.1"
assert shutil.disk_usage(Path.home()).free>3800*1048576
print("Websockets",websockets.__version__)
PY
 python -W always::ResourceWarning -m unittest -v tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6 tests.test_ingestion tests.test_phase62 tests.test_emergency tests.test_transport tests.test_storage tests.test_shutdown tests.test_s2 tests.test_startup > "$X/unit.log" 2>&1
 tail -5 "$X/unit.log"
 if grep -Eq 'ResourceWarning|^Exception in thread|skipped|^FAILED' "$X/unit.log"; then exit 1; fi
 grep -q '^Ran 268 tests ' "$X/unit.log"
 grep -qx 'OK' "$X/unit.log"
 touch "$X/regressao-ok"
)
```

## 4. Matriz física e regressões prolongadas

Execute em série para manter a reserva de disco. A etapa demora, em especial o primeiro ciclo, a manutenção e as esperas reais. Conserve alimentação e mantenha o processo em primeiro plano, sem acelerar o relógio. O grupo `portable` contém 48 casos da auditoria. `extra` acrescenta 43 casos. Os dois pares com sinalização por pidfd e inspeção de `/proc` pertencem apenas ao ensaio Cloud Linux. **Não substitua pidfd por kill de PID salvo**. A ausência de suporte a determinado recurso pede registro e revisão. Não use `inspect.unwrap`, não ignore asserções e não suprima falhas.

```bash
(
 set -euo pipefail
 test -f "$X/regressao-ok"
 test -f "$P/disabled"
 test "$(git rev-parse HEAD)" = "$BASE"
 export HOME="$X/home" TMPDIR="$X/tmp" PYTHONDONTWRITEBYTECODE=1
 unset PYTHONPATH PYTHONHOME PYTHONOPTIMIZE
 cd "$X/src"
 executar() {
   local destino="$1"
   shift
   test ! -e "$X/$destino"
   printf 'Executando %s\n' "$destino"
   python -W always::ResourceWarning -I -S -B "$@" > "$X/$destino" 2> "$X/$destino.err"
   if grep -Eq 'ResourceWarning|^Exception in thread|Traceback' "$X/$destino.err"; then exit 1; fi
 }
 executar s3.jsonl tools/c2_s3.py portable extra
 executar c1.json tools/phase631_probe.py
 executar s2.json tools/c2_s2.py --repeat 2
 executar rotation.json tools/c2_s2.py --repeat 7
 executar original.jsonl tools/c2_transport.py 12 original
 executar fast.jsonl tools/c2_transport.py 120 accelerated
 executar ping.jsonl tools/c2_transport.py 4 ping
 executar race.json tools/c2_soak.py race 16
 executar s1.jsonl tools/c2_shutdown.py long slow overrun cli_wait freeze drain writer backup checking disconnect wsfreeze stop dns
 executar soak.json tools/c2_soak.py backup 600
 touch "$X/ensaios-concluidos"
)
```

Depois de erro, preserve a pasta. Não complete o conjunto juntando saídas de revisões diferentes. Para acompanhar o andamento, o último evento do ensaio S3 está no arquivo `s3.jsonl.err`. As interrupções HTTPS deliberadas nos ensaios de recuperação não devem ser confundidas com falhas em uma execução estável.

## 5. Conferência de resultados sem acessar o serviço instalado

```bash
(
 set -euo pipefail
 test -f "$P/disabled"
 test -f "$X/ensaios-concluidos"
 cd "$X/src"
 python -I -S -B - "$X" <<'PY'
from pathlib import Path
import sys,json
assert __debug__
sys.path.insert(0,str(Path.cwd()))
from tests.startup_lab import CASES,PAIR
x=Path(sys.argv[1])
def read(name):
    return json.loads((x/(name+".json")).read_text())
def lines(name):
    return [json.loads(l) for l in (x/(name+".jsonl")).read_text().splitlines()]
a=lines("s3")
expected={k for k,v in CASES.items() if v[0] not in PAIR}
assert len(a)==len(expected)==91 and {v["label"] for v in a}==expected
assert all(all(r[k] is True for k in ("verified","marker_lock_free","full_fk_bound_kill","all_nine_equal","marker_equal","config_equal")) for r in a)
assert all(len(r["counts"])==9 and r["counts"]["specialist_samples"]==7087 for r in a)
rows={r["label"]:r for r in a}
for name in ("hold31","hold42","first_21","first_89","listener_9","auth_15_5","body61"):
    r=rows[name]
    assert r["workers"]==r["listeners"]==1 and r["start_rc"]==0
    assert not (r["rebind"] or r["restarts"] or r["forced"])
p=rows["pressure5"]
assert p["workers"]==p["full"]==5 and p["restarts"]==p["forced"]==0
for name in ("hold61","first_91","no_first_cycle","cycle_stall","worker_freeze","auth_18","listener_11"):
    r=rows[name]
    assert r["workers"]==2 and r["restarts"]==1
for name in ("orphan","double_loss","orphan_transport","orphan_periodic","orphan_native"):
    assert rows[name]["workers"]==1 and rows[name]["stop"]!=0
print("Matriz portátil verificada",len(rows))
c=read("c1")
assert c["n"]==c["recorded_once"]==100 and c["integrity"]=="ok"
print("C1",c["memory_ms"],c["https_ms"])
for name,n in (("s2",2),("rotation",7)):
    r=read(name)
    assert abs(r["initial_bytes"]-252817408)<1048576
    assert r["integrity"]==r["foreign_keys"]=="ok" and r["financial_tables_identical"]==6
    assert r["writer"]["result"]=="ok" and r["writer"]["seconds"]<5
    assert r["generations"]==min(n,6) and len(r["checks"])==r["children_reaped"]==3*n
    assert all(q["status"]=="OK" for q in r["checks"]) and not r["vetoes"]
    assert all(r["overlap_cycles"].get(k,0)>0 for k in ("backup","full"))
    assert not any(r["journal"][k] for k in ("failed","fragments","dropped","queued","active"))
    print(name,r["generations"],r["writer"])
for name,n in (("original",12),("fast",120),("ping",4)):
    a=lines(name)
    assert len(a)==n and all(v["upgrade_request"] and v["suffix_equal"] and v["integrity"]=="ok" and v["ops"]["reads"]>0 and not v["ipc"]["children"] and v["ipc"]["counts"]["reaped"]==1 for v in a)
cases=[v[0] for v in lines("s1")]
assert [r["case"] for r in cases]=="long slow overrun cli_wait freeze drain writer backup checking disconnect wsfreeze stop dns".split()
for r in cases:
    assert r["integrity"]=="ok" and r["cli"]==int(r["case"] in ("freeze","drain"))
for name in ("race","soak"):
    r=read(name)
    c=r["counts"]
    assert r["final"]=="ok" and not r["ipc"]["children"] and c["checks"]>0
    assert c["assets_seen"]==7 and c["book_seen"] and c["accepted"]>0 and c["active_on_stop"]
    assert r["storage"]["full"]["status"]=="OK"
    assert r["backups"] and all(b["status"]=="OK" for b in r["backups"])
    if name=="race":
        assert c["rebind"]==3 and c["market_sessions"]>1 and c["spot_sessions"]>1
    else:
        assert r["elapsed"]>=600 and len(r["backups"])>=6 and c["mature_all"]>0
    print(name,c,r["rss_max_mib"],r["aggregate_cpu"],r["ipc"])
PY
 python -I -S -B "$X/conferir.py" "$P" "$X" conferir
 python -I -S -B tools/c2_stopped.py --expect-fail-safe after "$X/before.json"
 touch "$X/gates-ok"
)
```

Verifique os logs antes de prosseguir. A aprovação exige os retornos e as comparações do bloco, ausência de filhos ativos ao final e nenhuma divergência no perfil. O ensaio race injeta falhas deliberadas. Registre também perdas de eventos, timeouts, erros de amostragem, durações e memória que o sistema permitir observar. Se o Android não permitir medir um campo, anote a limitação. Não interprete ausência de medição como zero. Rejeite travamento, troca de worker por mera lentidão admissível, confirmação falsa ou impossibilidade de comprovar contenção. Em caso de dúvida, mantenha a S2 parada e preserve a pasta.

## 6. Atualizar somente o código, após revisão física

Execute somente se tiver revisado os resultados e a revisão impressa no bloco 1. O bloco confere novamente o perfil, avança por fast-forward local e repete a comparação. Caso a verificação posterior falhe, preserve ambos os estados e não ligue o serviço.

```bash
(
 set -euo pipefail
 REV=$(cat "$X/revisao")
 test -f "$X/gates-ok"
 test -f "$P/disabled"
 test "$(git branch --show-current)" = bot-v2-development
 test "$(git rev-parse HEAD)" = "$BASE"
 test -z "$(git status --porcelain)"
 test "$(git rev-list --parents -n1 "$REV")" = "$REV $SRC"
 python -I -S -B "$X/conferir.py" "$P" "$X" conferir
 python -I -S -B "$X/src/tools/c2_stopped.py" --expect-fail-safe after "$X/before.json"
 git merge --ff-only "$REV"
 test "$(git rev-parse HEAD)" = "$REV"
 test -z "$(git status --porcelain)"
 python -I -S -B "$X/conferir.py" "$P" "$X" conferir
 python -I -S -B tools/c2_stopped.py --expect-fail-safe after "$X/before.json"
 test -f "$P/disabled"
 touch "$X/instalado-parado"
 printf 'Código verificado e serviço desativado em FAIL_SAFE. Revisão %s\n' "$REV"
)
```

**Pare aqui.** Esta entrega não autoriza inicializar o perfil instalado. Não execute o bloco seguinte como parte da atualização normal. O teste de 24 horas anterior não foi aprovado.

## 7. Reversão eventual, sem tocar nos dados

Para uma instalação já verificada, ainda desativada e sem alterações locais, use somente se for necessário recuar o executável. A reversão deixa a branch local S3 preservada e seleciona a base S2 em HEAD destacado. Não usar a S2 para contornar um incidente ou retirar a trava da S3. Se o serviço tiver sido iniciado, se houver novos dados, um circuito bloqueado ou registros divergentes, não use esse roteiro. Preserve tudo e solicite avaliação independente. Nenhum retorno de versão pode reativar automaticamente o serviço.

```bash
(
 set -euo pipefail
 test -f "$X/instalado-parado"
 test -f "$P/disabled"
 test "$(git branch --show-current)" = bot-v2-development
 test "$(git rev-parse HEAD)" = "$(cat "$X/revisao")"
 test -z "$(git status --porcelain)"
 python -I -S -B "$X/conferir.py" "$P" "$X" conferir
 python -I -S -B "$X/src/tools/c2_stopped.py" --expect-fail-safe after "$X/before.json"
 git switch --detach "$BASE"
 test "$(git rev-parse HEAD)" = "$BASE"
 test "$(git rev-parse bot-v2-development)" = "$(cat "$X/revisao")"
 python -I -S -B "$X/conferir.py" "$P" "$X" conferir
 python -I -S -B "$X/src/tools/c2_stopped.py" --expect-fail-safe after "$X/before.json"
 test -f "$P/disabled"
)
```

O backup frio e os ensaios pertencem ao usuário. Não envie a pasta privada. Para revisão, compartilhe apenas contagens, versões, tempos, códigos de saída e nomes de etapas sanitizados, sem sessões, chaves ou conteúdo do banco.
