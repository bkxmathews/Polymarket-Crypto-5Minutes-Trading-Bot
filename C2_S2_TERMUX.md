# C2-S2 no Termux · perfil já migrado, em KILL

**Situação autorizada apenas para preparação.** Nenhum destes comandos foi executado no Android pela Cloud. O servidor informado está em KILL. A manutenção descrita aqui requer a presença e a decisão do proprietário. O primeiro bloco pode preparar uma cópia do código enquanto o servidor está ativo. Os blocos seguintes interrompem a supervisão local durante a manutenção. Não fazê-los se a interface precisar continuar disponível.

Não executar `install-kill`, instalação do zero, reparo TLS, alterações de rede, RESET, PAUSE ou RUN no perfil instalado. Não apagar nem renomear auxiliares SQLite. Não abrir o banco ativo para copiar, inspecionar ou forçar checkpoint. Os testes com comandos de operação usam **exclusivamente perfis sintéticos**. O procedimento não substitui nem importa banco algum.

Use **Bash do Termux**, na mesma sessão e na ordem indicada. Pare no primeiro erro. Guarde o caminho impresso de `X` no armazenamento privado. Ele conterá uma cópia completa sensível. Não compartilhar essa pasta nem enviá-la ao GitHub. Conecte energia, deixe o Termux em primeiro plano e observe pressão de memória e swap. Não há necessidade de SSH, root ou instalação de bibliotecas extras.

## 1. Conferir e preparar sem trocar a versão instalada

Para o checkout original `~/poly-practice`. A única revisão aceita antes da atualização é a S1 informada. O roteiro verifica que o commit publicado na ponta da branch é o commit imediatamente posterior ao código testado e que acrescenta apenas a documentação autorizada. Se a branch avançar, não use uma revisão desconhecida por conveniência.

```bash
cd "$HOME/poly-practice" || exit 1
umask 077
X=$(mktemp -d "$HOME/validacao-S2-XXXXXXXX") || exit 1
printf '%s\n' "$X"
P="$HOME/.poly-practice"
BASE=1e5478696275a78496ff766d14cbde77b784e33e
SRC=4663b8af64baf553466a5e6f31590a2add498295
(
 set -euo pipefail
 test "$(git branch --show-current)" = bot-v2-development
 test -z "$(git status --porcelain)"
 test "$(git rev-parse HEAD)" = "$BASE"
 test "$(cat "$P/stream/profile")" = "trade multiplex"
 test -f "$P/stream/enabled"
 test -d "$P/stream/websockets"
 test ! -e "$P/storage.block"
 test ! -e "$P/c2.maintenance"
 python -I -S -B -c 'import os,ssl,sqlite3,sys,fcntl,resource;print(sys.version,ssl.OPENSSL_VERSION,sqlite3.sqlite_version);assert sqlite3.SQLITE_BUSY==5 and sqlite3.SQLITE_BUSY_RECOVERY==261;assert all(hasattr(os,n) for n in ("O_NOFOLLOW","O_DIRECTORY","O_NONBLOCK","getuid","fsync"))'
 openssl version
 df -h "$HOME"
 git fetch --no-tags origin refs/heads/bot-v2-development
 REV=$(git rev-parse FETCH_HEAD)
 test "$(git rev-parse "$REV^")" = "$SRC"
 git merge-base --is-ancestor "$BASE" "$REV"
 test -z "$(git diff --name-only "$SRC" "$REV" | grep -Ev '^(README|C2_S2|C2_S2_TERMUX)[.]md$' || true)"
 git diff --exit-code "$SRC" "$REV" -- practice tools tests service.py server.sh run.py
 printf '%s\n' "$REV" > "$X/revisao"
 mkdir "$X/src"
 git archive "$REV" | tar -xf - -C "$X/src"
 test -s "$X/src/C2_S2.md"
 test -s "$X/src/tests/test_s2.py"
 bash server.sh status > "$X/status-inicial.txt"
 grep -q 'HTTPS confirmado.*modo KILL' "$X/status-inicial.txt"
 echo "Código extraído sem trocar o checkout. Perfil ainda em KILL."
)
```

Confirme o hash de `cat "$X/revisao"` com o hash documental da entrega. O ensaio de 241 MiB recusa menos de 3.800 MiB livres após o arquivo privado. Reserve antes espaço para o perfil atual inteiro, mais 3.800 MiB e folga. Se faltar espaço, interrompa o procedimento e preserve todas as gerações existentes.

## 2. Somente na janela de manutenção autorizada

A parada segue o caminho normal de S1. Exija saída zero, os registros da parada atual e `disabled`. Um serviço que já tenha parado inesperadamente merece inspeção independente.

```bash
(
 set -euo pipefail
 test "$(git rev-parse HEAD)" = "$BASE"
 test -s "$X/revisao"
 bash server.sh status > "$X/pre-stop.txt"
 grep -q 'HTTPS confirmado.*modo KILL' "$X/pre-stop.txt"
 N=$(wc -c < "$P/service.log")
 bash server.sh stop
 tail -c "+$((N+1))" "$P/service.log" > "$X/stop-s1.log"
 grep -q ' STORAGE_EXIT OK' "$X/stop-s1.log"
 grep -q ' VOLUNTARY_STOP code=0 ' "$X/stop-s1.log"
 grep -q ' SUPERVISOR_EXIT' "$X/stop-s1.log"
 if grep -Eq 'SHUTDOWN_TIMEOUT|SHUTDOWN_FAILURE|STOP_INCOMPLETE|STOP_TIMEOUT|REAP_FAILED|TECHNICAL_RESTART|STORAGE_BLOCK' "$X/stop-s1.log"; then exit 1; fi
 test -f "$P/disabled"
 touch "$X/parada-ok"
)
```

O marcador histórico foi `FAIL_SAFE` e o modo contábil correspondente é `KILL`. A opção explícita `--expect-fail-safe` exige esse tipo, publicação limpa, digest, associação com `ticket` e `last_stop` e modo KILL. Um marcador administrativo `KILL` é outro tipo. Não mudar a opção para tentar fazer passar um estado inesperado. Os hashes antigos não servem como hash atual de um arquivo que continuou sob manutenção. O hash calculado agora serve de referência de **continuidade desta parada**. Não comprova sozinho a integridade histórica.

```bash
(
 set -euo pipefail
 test -f "$X/parada-ok"
 test -f "$P/disabled"
 test "$(git rev-parse HEAD)" = "$BASE"
 python -I -S -B - "$P" "$X" <<'PY'
from contextlib import ExitStack
from pathlib import Path
import fcntl, hashlib, shutil, stat, sys
p, x = map(Path, sys.argv[1:])
dest = x / "perfil-parado"
def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()
def inventory(root):
    result = {}
    for f in root.rglob("*"):
        st = f.lstat()
        if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
            raise SystemExit("Arquivo especial ou link. Parar e revisar.")
        if f.is_file():
            result[str(f.relative_to(root))] = (st.st_size, digest(f))
    return result
if not __debug__ or p.is_symlink() or dest.exists():
    raise SystemExit("Pré-condição de cópia inválida")
with ExitStack() as locks:
    for n in ("supervisor.lock", "worker.lock", "practice.sqlite.emergency.lock"):
        assert not (p/n).is_symlink()
        f = locks.enter_context((p/n).open("rb"))
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert (p/"disabled").is_file()
    assert not any((p/n).exists() for n in ("storage.block", "c2.maintenance", "practice.sqlite-journal"))
    a = inventory(p)
    assert shutil.disk_usage(x).free > sum(t[0] for t in a.values()) + 3900*1048576
    shutil.copytree(p, dest, symlinks=True)
    assert (p/"disabled").is_file() and inventory(dest) == a == inventory(p)
    (x/"sha-parada").write_text(a["practice.sqlite"][1]+"\n")
    print("Arquivos verificados em cópia privada", len(a))
PY
 python -I -S -B "$X/src/tools/c2_stopped.py" --expect-fail-safe before "$(cat "$X/sha-parada")" "$X/before.json"
 touch "$X/backup-ok"
)
```

O verificador só abre SQLite em uma segunda cópia descartável. A comparação inclui as seis tabelas financeiras, `specialist_samples`, `control` e `emergency_guard`, mais o digest do marcador. Verifique as contagens contra os registros do proprietário, inclusive as 7.087 amostras se o perfil não recebeu outras amostras. Se houver diferença, manter parado e investigar. Não substituir o perfil pela cópia.

## 3. Primeira validação em perfis descartáveis

Não executar `server.sh start` no checkout instalado durante esses testes. As portas de teste são de loopback e os perfis são temporários. A primeira etapa exercita falhas deliberadas, inclusive reinício técnico, KILL e comandos de prática apenas nos perfis novos. Não interpretar seus eventos como comandos ao aparelho instalado.

```bash
(
 set -euo pipefail
 test -f "$P/disabled"
 test -f "$X/backup-ok"
 test -s "$X/before.json"
 test "$(git rev-parse HEAD)" = "$BASE"
 mkdir -p "$X/home/.poly-practice/stream" "$X/tmp"
 cp -R "$P/stream/websockets" "$X/home/.poly-practice/stream/"
 export HOME="$X/home" TMPDIR="$X/tmp" PYTHONDONTWRITEBYTECODE=1
 unset PYTHONHOME PYTHONPATH
 cd "$X/src"
 python -I -B -S - <<'PY'
import sys, shutil, sqlite3
from pathlib import Path
sys.path.insert(0, str(Path.home()/".poly-practice/stream"))
import websockets
print(sys.version, sqlite3.sqlite_version, websockets.__version__)
assert websockets.__version__ == "15.0.1"
assert shutil.disk_usage(Path.home()).free > 3800*1048576
PY
 python -W always::ResourceWarning -m unittest -v tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6 tests.test_ingestion tests.test_phase62 tests.test_emergency tests.test_transport tests.test_storage tests.test_shutdown tests.test_s2 > "$X/unit.log" 2>&1
 tail -5 "$X/unit.log"
 if grep -Eq 'ResourceWarning|^Exception in thread|skipped|^FAILED' "$X/unit.log"; then exit 1; fi
 grep -q '^Ran 231 tests ' "$X/unit.log"
 python -I -S -B tools/phase631_probe.py > "$X/c1.json"
 python -I -S -B tools/c2_s2.py --repeat 2 > "$X/s2.json"
 python -I -S -B tools/c2_s2.py --repeat 7 > "$X/rotation.json"
 python -I -S -B tools/c2_transport.py 12 original > "$X/original.jsonl"
 python -I -S -B tools/c2_transport.py 120 accelerated > "$X/fast.jsonl"
 python -I -S -B tools/c2_transport.py 4 ping > "$X/ping.jsonl"
 python -I -S -B tools/c2_soak.py race 16 > "$X/race.json"
 python -I -S -B tools/c2_shutdown.py long slow overrun cli_wait freeze drain writer backup checking disconnect wsfreeze stop dns > "$X/s1.jsonl"
 python -I -S -B tools/c2_soak.py backup 600 > "$X/soak.json"
 touch "$X/ensaios-concluidos"
)
```

Examinar também stderr e o log completo. Qualquer teste ignorado, erro de thread ou aviso de recurso exige revisão. Ausência de campos de `/proc` significa medição indisponível. Não inferir consumo zero. Não tentar rastrear locks de um processo do dispositivo com os injetores nativos da Cloud.

```bash
(
 set -euo pipefail
 test -f "$P/disabled"
 test -f "$X/ensaios-concluidos"
 python -I -S -B - "$X" <<'PY'
from pathlib import Path
import json,sys
if not __debug__:
    raise SystemExit("Asserções obrigatórias")
x=Path(sys.argv[1])
def read(name):
    return json.loads((x/(name+".json")).read_text())
def lines(name):
    return [json.loads(l) for l in (x/(name+".jsonl")).read_text().splitlines()]
c=read("c1")
assert c["n"]==c["recorded_once"]==100 and c["integrity"]=="ok"
assert c["memory_ms"]["p99"]<50 and c["https_ms"]["p99"]<1000
print("C1 p99 ms",c["memory_ms"]["p99"],c["https_ms"]["p99"])
for name,n in (("s2",2),("rotation",7)):
    r=read(name)
    assert r["phase"]=="S2" and r["synthetic"] and r["assets"]==7 and r["anchor"]
    assert abs(r["initial_bytes"]-252817408)<1048576
    assert r["integrity"]==r["foreign_keys"]=="ok" and r["financial_tables_identical"]==6
    assert r["writer"]["result"]=="ok" and r["writer"]["seconds"]<5
    assert r["generations"]==min(n,6) and len(r["checks"])==r["children_reaped"]==3*n
    assert all(a["status"]=="OK" for a in r["checks"]) and not r["vetoes"]
    assert all(r["overlap_cycles"].get(k,0)>0 for k in ("backup","full"))
    assert not any(r["journal"][k] for k in ("failed","fragments","dropped","queued","active"))
    print(name,r["writer"],r["aggregate_peaks"],r["timings"],r["journal"])
for name,n in (("original",12),("fast",120),("ping",4)):
    a=lines(name)
    assert len(a)==n and all(v["upgrade_request"] and v["suffix_equal"] and v["integrity"]=="ok" and v["ops"]["reads"]>0 and not v["ipc"]["children"] and v["ipc"]["counts"]["reaped"]==1 for v in a)
rows=[v[0] for v in lines("s1")]
expected="long slow overrun cli_wait freeze drain writer backup checking disconnect wsfreeze stop dns".split()
assert [r["case"] for r in rows]==expected
for r in rows:
    assert r["integrity"]=="ok" and r["cli"]==int(r["case"] in ("freeze","drain"))
    print(r["case"],r["elapsed"],r["cli"])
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
 python -I -S -B "$X/src/tools/c2_stopped.py" --expect-fail-safe after "$X/before.json"
 touch "$X/descartaveis-ok"
)
```

`freeze` e `drain` são falhas injetadas com saída 1 esperada. Em serviço instalado qualquer encerramento incompleto reprova o ensaio. Exigir integridade e vínculo do marcador, todos os processos previstos recolhidos e nenhuma duplicidade. Revisar as perdas declaradas de acesso HTTPS durante falhas provocadas. Interromper se houver deterioração persistente, exaustão de memória ou interrupção pelo sistema. Não mascarar essas ocorrências aumentando prazos.

## 4. Atualizar somente o checkout, ainda parado

Depois de conferir os resultados, no mesmo Termux e com `X`, `P`, `BASE` e `SRC` da etapa 1. Não usar `git pull` sem fixar a revisão, `reset --hard` ou restauração de dados. Nenhuma migração de esquema é necessária.

```bash
(
 set -euo pipefail
 test -f "$X/descartaveis-ok"
 test -f "$P/disabled"
 test -z "$(git status --porcelain)"
 test "$(git branch --show-current)" = bot-v2-development
 test "$(git rev-parse HEAD)" = "$BASE"
 REV=$(cat "$X/revisao")
 test "$(git rev-parse "$REV^")" = "$SRC"
 test "$REV" = "$(git rev-parse FETCH_HEAD)"
 python -I -S -B "$X/src/tools/c2_stopped.py" --expect-fail-safe after "$X/before.json"
 git merge --ff-only "$REV"
 test "$(git rev-parse HEAD)" = "$REV"
 test -z "$(git status --porcelain)"
 test "$(cat "$P/stream/profile")" = "trade multiplex"
 test -f "$P/stream/enabled"
 python -I -S -B tools/c2_stopped.py --expect-fail-safe after "$X/before.json"
 touch "$X/instalado-parado"
 echo "Checkout atualizado. Serviço parado em KILL."
)
```

## 5. Partida de ensaio antes de considerar o perfil instalado

Este bloco opcional usa outro HOME, endereço de loopback, certificados efêmeros e preenchimento artificial de aproximadamente 241 MiB. Executar apenas se o perfil instalado **estiver parado**, em janela autorizada. Não copia a identidade HTTPS real. Não simula reinicialização do sistema, pressão de memória ou transação de mercado. Se a porta 8501 estiver ocupada, não prosseguir. Manter a pasta de ensaio privada, sem confundi-la com a instalada.

```bash
(
 set -euo pipefail
 test -f "$X/instalado-parado"
 test -f "$P/disabled"
 test "$(git rev-parse HEAD)" = "$(cat "$X/revisao")"
 test -z "$(git status --porcelain)"
 T=$(mktemp -d "$X/partida-teste-XXXXXXXX")
 (
   export HOME="$T" TMPDIR="$X/tmp" PYTHONDONTWRITEBYTECODE=1
   unset PYTHONPATH PYTHONHOME
   python -I -S -B - "$T" <<'PY'
from pathlib import Path
import secrets, sys, socket, shutil
assert __debug__ and Path.home()==Path(sys.argv[1])
root=Path.home()/".poly-practice"
assert not root.exists() and shutil.disk_usage(Path.home()).free > 3800*1048576
with socket.socket() as p:
    p.bind(("127.0.0.1",8501))
sys.path.insert(0,str(Path.cwd()))
from practice import ledger, access, storage
from tests.test_shutdown import seed
access.provision(root,secrets.token_urlsafe(24))
db=seed(root,"STOP",False)
s=ledger.Ledger(db)
with s.tx() as c:
    c.execute("create table padding(data blob)")
    size=c.execute("pragma page_size").fetchone()[0]
    n=252817408//size-c.execute("pragma page_count").fetchone()[0]
    c.execute("insert into padding values(zeroblob(?))",((n-1)*(size-4),))
r=s.stop_admissions("Teste offline","FAIL_SAFE")
assert r["blocked"] and r["persisted"] and r["recorded"]
assert abs(db.stat().st_size-252817408)<1048576
for name in ("supervisor.lock","worker.lock","disabled"):
    (root/name).touch()
(Path.home()/"sha").write_text(storage.digest(db))
PY
   python -I -S -B tools/c2_stopped.py --expect-fail-safe before "$(cat "$T/sha")" "$T/antes.json"
   trap 'bash server.sh stop' EXIT
   trap 'exit 1' INT TERM HUP
   bash server.sh start
   for n in $(seq 1 9); do
     sleep 5
     bash server.sh status > "$T/status-$n.txt"
   done
   grep -q 'HTTPS confirmado.*modo KILL' "$T/status-9.txt"
   trap - EXIT
   bash server.sh stop
   L="$T/.poly-practice/service.log"
   test "$(grep -c ' WORKER_START ' "$L")" -eq 1
   grep -q ' STORAGE_BACKUP OK' "$L"
   grep -q ' STORAGE_EXIT OK' "$L"
   grep -q ' VOLUNTARY_STOP code=0 ' "$L"
   if grep -Eq 'WATCH_REBIND|WATCH_RESTART|STOP_TIMEOUT|TECHNICAL_RESTART|STORAGE_BLOCK|S2_DEGRADED|SHUTDOWN_FAILURE|SHUTDOWN_TIMEOUT' "$L"; then exit 1; fi
   python -I -S -B tools/c2_stopped.py --expect-fail-safe after "$T/antes.json"
 )
 python -I -S -B tools/c2_stopped.py --expect-fail-safe after "$X/before.json"
 touch "$X/partida-teste-ok"
)
```

## 6. Ensaio opcional e supervisionado do perfil instalado em KILL

**O incidente de 26/12 continua aberto.** Um início lento pode cruzar o limiar de rebind e até de reinício técnico. A S2 não corrige esse comportamento. A opção mais conservadora é encerrar o roteiro na seção 4 e aguardar investigação separada. Para realizar esta seção, exija também um ensaio prévio de partida no aparelho em ambiente descartável, com o mesmo tamanho de banco, em KILL, sem rebind de partida nem reinício. Não desligue a alimentação para provocar falhas.

Executar somente se o proprietário decidir autorizar essa janela **depois** de todas as conferências. O objetivo é observar um ciclo horário real de manutenção de armazenamento em KILL, com folga para auxiliares em série, sem coleta de mercado. Não é uma prova de PAUSE ou de 24 horas. O roteiro encerra o serviço no fim. Mantenha a sessão aberta, o celular alimentado e a Wi-Fi estável. No navegador do segundo aparelho observar somente, sem tocar nos controles. Se o Android matar o Termux, a armadilha do shell pode não executar. Verifique o estado pelo terminal local assim que possível. Não emitir novos comandos se houver dúvida sobre o perfil ou o marcador, exceto a parada normal do serviço identificado.

```bash
(
 set -euo pipefail
 test -f "$X/instalado-parado"
 test -f "$X/partida-teste-ok"
 test "$(git rev-parse HEAD)" = "$(cat "$X/revisao")"
 test -z "$(git status --porcelain)"
 test -f "$P/disabled"
 python -I -S -B tools/c2_stopped.py --expect-fail-safe after "$X/before.json"
 N=$(wc -c < "$P/service.log")
 if compgen -G "$P/s2-*.jsonl*" > /dev/null; then exit 1; fi
 trap 'bash server.sh stop' EXIT
 trap 'exit 1' INT TERM HUP
 bash server.sh start
 # start confirma o lançamento. Conferir a resposta autenticada em separado.
 ready=0
 for n in $(seq 1 6); do
   sleep 5
   bash server.sh status > "$X/partida-$n.txt"
   if grep -q 'HTTPS confirmado.*modo KILL' "$X/partida-$n.txt"; then ready=1; break; fi
   if grep -q 'HTTPS confirmado' "$X/partida-$n.txt"; then exit 1; fi
 done
 test "$ready" = 1
 tail -c "+$((N+1))" "$P/service.log" > "$X/partida.log"
 if grep -Eq 'WATCH_REBIND|WATCH_RESTART|STOP_TIMEOUT|TECHNICAL_RESTART|STORAGE_BLOCK' "$X/partida.log"; then exit 1; fi
 for n in $(seq 1 65); do
   bash server.sh status > "$X/status-$n.txt"
   grep -q 'HTTPS confirmado.*modo KILL' "$X/status-$n.txt"
   if grep -q 'ALERTA' "$X/status-$n.txt"; then exit 1; fi
   sleep 60
 done
 trap - EXIT
 bash server.sh stop
 test -f "$P/disabled"
 tail -c "+$((N+1))" "$P/service.log" > "$X/ciclo.log"
 grep -q ' STORAGE_EXIT OK' "$X/ciclo.log"
 grep -q ' VOLUNTARY_STOP code=0 ' "$X/ciclo.log"
 grep -q ' SUPERVISOR_EXIT' "$X/ciclo.log"
 test "$(grep -c ' STORAGE_BACKUP OK' "$X/ciclo.log")" -ge 2
 test "$(grep -c ' WORKER_START ' "$X/ciclo.log")" -eq 1
 if grep -Eq 'S2_DEGRADED|STOP_INCOMPLETE|STOP_TIMEOUT|SHUTDOWN_FAILURE|SHUTDOWN_TIMEOUT|STORAGE_BLOCK|REAP_FAILED|TECHNICAL_RESTART|RUNTIME_FAILURE|STORAGE_CANCEL|WATCH_REBIND|WATCH_RESTART' "$X/ciclo.log"; then exit 1; fi
 python -I -S -B tools/c2_stopped.py --expect-fail-safe after "$X/before.json"
 python -I -S -B - "$P" <<'PY'
from pathlib import Path
from collections import Counter
import json, stat, sys
if not __debug__:
    raise SystemExit("Asserções obrigatórias")
p=Path(sys.argv[1])
assert (p/"disabled").is_file()
rows=[]
for name in ("worker","helper","critical"):
    for f in p.glob("s2-"+name+".jsonl*"):
        assert not f.is_symlink() and f.is_file() and stat.S_IMODE(f.stat().st_mode)==0o600
        with f.open("rb") as source:
            for line in source:
                assert len(line)<=8192 and line.endswith(b"\n")
                rows.append(json.loads(line))
assert sum(r["event"]=="runtime_start" for r in rows)==1
assert sum(r["event"]=="runtime_stop" for r in rows)==1
assert any(r["event"]=="anchor_ready" for r in rows)
assert not any(r["event"] in ("engine_error","task_error","tx_error","cleanup_error","runtime_failure","shutdown_error","anchor_error","admission_retry","engine_exit") for r in rows)
assert not any(r.get("last_mode") not in (None,"KILL") for r in rows)
done=[r for r in rows if r["event"]=="collected"]
assert done and all(r["status"]=="OK" and r["rc"]==0 and not r.get("helper_failures") and not r.get("helper_fragments") for r in done)
jobs=Counter((r["aux"]["scope"],r["aux"]["kind"]) for r in done)
assert jobs["exit","full"]==1 and jobs["periodic","full"]>=1
assert jobs["periodic","backup"]>=2 and jobs["periodic","quick"]>=1
for r in done:
    assert any(a.get("aux")==r["aux"] and a.get("phase")=="finished" and a.get("status")=="OK" for a in rows)
print("Auxiliares verificados",dict(jobs))
PY
 echo "Ensaio KILL conferido. Manter parado em KILL."
)
```

O bloco exige diários S2 inicialmente ausentes porque verifica uma primeira instalação. **Nunca removê-los para repetir o roteiro.** Se já existirem, separar a análise por instância, PID e trabalho do auxiliar. Um aviso de contenção recuperada ou um evento ausente torna necessária a revisão antes de aprovar essa primeira prova. Não concluir automaticamente que ocorreu corrupção.

## Reversão e contingência

- Falha antes de atualizar o checkout. Conservar `disabled`, cópia privada, arquivo original e KILL. Se a falha ocorreu durante os preparativos iniciais sem pedir parada, não mudar o estado do serviço.
- Falha após atualizar. Se estiver em execução, apenas `bash server.sh stop` e verificar a saída. Não reiniciar em loop. Guardar os diários e a pasta privada. Se `storage.block`, `c2.maintenance`, marcação divergente ou saída incompleta estiverem presentes, não remover arquivos nem executar a versão anterior.
- Apenas se a parada foi limpa e a verificação `after` passou, pode-se deixar um checkout local de contingência da S1 **parado**. A S1 ainda tem a lacuna de observabilidade e contenção. O comando não reescreve a branch de desenvolvimento, não faz push e não muda o perfil. Não retomar o serviço sem uma decisão separada.

```bash
(
 set -euo pipefail
 test -f "$P/disabled"
 test "$(git rev-parse HEAD)" = "$(cat "$X/revisao")"
 test -z "$(git status --porcelain)"
 python -I -S -B "$X/src/tools/c2_stopped.py" --expect-fail-safe after "$X/before.json"
 git switch --detach "$BASE"
 python -I -S -B "$X/src/tools/c2_stopped.py" --expect-fail-safe after "$X/before.json"
)
```

Para retornar à revisão S2 já validada, somente com serviço parado, checkout limpo e estado conferido, use `git switch bot-v2-development`, valide de novo `HEAD` contra `"$X/revisao"` e repita a conferência `after` pela cópia privada do código. Não reverter o banco com o código. A validação prolongada em modo de coleta é uma etapa distinta, condicionada a autorização posterior.
