# C2 · Reintegração supervisionada do incidente de dezembro

**Mantenha o serviço parado.** Estes comandos se destinam somente ao incidente com o original em 4f90efc e sem migração anterior para C1. Leia o procedimento inteiro. Não execute comandos de recuperação isolados, não regrave cabeçalhos, não use setup e não remova arquivos auxiliares. Mantenha o telefone na alimentação, privado, sem sincronização do diretório do Termux ou outras sessões manipulando o perfil. Não compartilhe bancos, logs brutos, certificados privados ou chaves. Cada bloco que falhar encerra aquela etapa. Em caso de erro, pare antes do bloco seguinte.

## 1. Verificar a parada e atualizar somente o código

O repositório do guia original fica em `~/poly-practice`. Se a instalação estiver em outro diretório, ajuste somente o primeiro `cd`. Os comandos seguintes partem da raiz do repositório. O hash fixado abaixo identifica a revisão de código testada. O relatório pode estar em um commit documental posterior.

```bash
cd "$HOME/poly-practice"
(
 set -eu
 umask 077
 test "$(git branch --show-current)" = bot-v2-development
 test -z "$(git status --porcelain)"
 test "$(git rev-parse HEAD)" = 4f90efc8fdb9e36ec7253ead0eaec58ee9dd8cfc
 P="$HOME/.poly-practice"
 test -f "$P/disabled"
 python -I -S -B - <<'PY'
from pathlib import Path
import fcntl
root=Path.home()/".poly-practice"
handles=[]
for name in ("supervisor.lock","worker.lock"):
    handles.append((root/name).open("a+b"))
    fcntl.flock(handles[-1],fcntl.LOCK_EX|fcntl.LOCK_NB)
print("Travas livres. Mantenha o boot desativado.")
PY
 H=8d412c96ce99b72af45fd5fdb4831a1b4430a92343b30788d0d04e4737188b0e
 for f in "$P/practice.sqlite" "$HOME/backup-poly-antes-631-1797954073497841311/practice.sqlite"; do
   printf '%s  %s\n' "$H" "$f" | sha256sum -c -
 done
 df -h "$HOME"
 git fetch origin bot-v2-development
 REV=683f34de0f75863e0ab216cf467b6fac7834088e
 git merge-base --is-ancestor "$REV" FETCH_HEAD
 git merge-base --is-ancestor b4853bb9b67133c279e5d45f03e1b6cfa512f896 "$REV"
 git merge --ff-only "$REV"
 test "$(git rev-parse HEAD)" = "$REV"
 command -v openssl
 openssl version
 python -I -S -B - <<'PY'
import sqlite3, ssl, sys, pathlib
p=pathlib.Path.home()/".poly-practice"/"stream"
sys.path.append(str(p))
import websockets
print(sys.version,ssl.OPENSSL_VERSION,sqlite3.sqlite_version,websockets.__version__)
assert websockets.__version__=="15.0.1"
assert (p/"enabled").is_file() and (p/"profile").read_text().strip()=="trade multiplex"
PY
)
```

O aplicativo usa o Python, o pacote Termux `openssl-tool` e o pacote opcional websockets 15.0.1 já instalados. Não instale SDK financeiro. Antes de seguir, confirme também que não há nenhum outro utilitário externo lendo ou escrevendo os bancos. As travas verificam os processos cooperantes do serviço. O Android pode ocultar processos de outros UIDs.

## 2. Ensaios físicos descartáveis antes de qualquer promoção

Rode no Termux com o serviço parado. A pasta temporária recebe só a biblioteca de streaming, sem credenciais e sem arquivo enabled. Os ensaios C2 usam TLS de loopback com CA temporária e perfis novos. Há encerramentos de processos de teste, nunca do servidor instalado. O bloco mantém as evidências na pasta exibida. Se o comando de teste informar erro de importação ou pular transportes, a validação não está completa.

```bash
(
 set -eu
 umask 077
 test -f "$HOME/.poly-practice/disabled"
 X=$(mktemp -d "$HOME/validacao-C2-XXXXXXXX")
 echo "$X"
 mkdir -p "$X/home/.poly-practice/stream" "$X/tmp"
 cp -R "$HOME/.poly-practice/stream/websockets" "$X/home/.poly-practice/stream/"
 export HOME="$X/home" TMPDIR="$X/tmp"
 python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6 tests.test_ingestion tests.test_phase62 tests.test_emergency tests.test_transport tests.test_storage
 python -I -S -B tools/phase631_probe.py
 python -I -S -B tools/c2_transport.py 12 original >"$X/original.jsonl"
 python -I -S -B tools/c2_transport.py 120 accelerated >"$X/fast.jsonl"
 python -I -S -B tools/c2_transport.py 4 ping >"$X/ping.jsonl"
 python -I -S -B tools/c2_soak.py race 16 >"$X/race.json"
 python -I -S -B tools/c2_soak.py backup 600 >"$X/soak.json"
 python -I -S -B - "$X" <<'PY'
from pathlib import Path
import json,sys
x=Path(sys.argv[1])
for label,n in (("original",12),("fast",120),("ping",4)):
    a=list(map(json.loads,(x/(label+".jsonl")).read_text().splitlines()))
    assert len(a)==n and all(r["upgrade_request"] and r["integrity"]=="ok" and r["suffix_equal"] and r["ops"]["reads"]>0 and r["ipc"]["counts"]["reaped"]==1 for r in a)
    print(label,len(a))
for label in ("race","soak"):
    r=json.loads((x/(label+".json")).read_text())
    c=r["counts"]
    print(label,c,r["ipc"],r["rss_max_mib"],r["aggregate_cpu"],r["writer_ms"])
    assert r["final"]=="ok" and not r["ipc"]["children"] and c["checks"]>0
    assert c["assets_seen"]==7 and c["book_seen"] and c["accepted"]>0 and c["active_on_stop"]
    assert r["storage"]["full"]["status"]=="OK"
    assert all(b["status"]=="OK" for b in r["backups"])
    if label=="race":
        assert c["rebind"]==3 and c["market_sessions"]>1 and c["spot_sessions"]>1
    else:
        assert r["elapsed"]>=600 and len(r["backups"])>=6 and c["mature_all"]>0
PY
)
```

Exigir zero dano e nenhum erro de thread. Um timeout acelerado sem Upgrade ou sem carga SQLite é inconclusivo. Não o conte como sucesso. Examinar também os erros em stderr. Se o Android restringir /proc, recursos agregados podem ficar incompletos. Verifique pressão de memória, swap e encerramentos pelo sistema. Não prosseguir se faltar espaço para a cópia privada, staging, backup verificado e pelo menos 1 GiB de reserva. Os ensaios de dez minutos usam da ordem de 1 GiB temporário. Não execute os antigos reprodutores destrutivos na árvore instalada.

## 3. Conferir o candidato sem instalá-lo

```bash
python -I -S -B tools/c2_reintegrate.py verify
```

A ferramenta verifica a parada com disabled e dois flock exclusivos. Exige ausência de sinais de migração C1, bloqueios de armazenamento e sidecars. Valida o hash do original e da cópia integral e os tamanhos de 126.005.248 e 35.807.232 bytes. Exige a assinatura externa esperada no original, os 24 bytes iniciais do candidato iguais aos do backup antigo e igualdade integral do candidato com o original a partir do byte 24. Confere tamanho de página, contador, versão válida, página 1 e total de páginas. Anote o SHA-256 do candidato mostrado **no próprio aparelho**. Nenhum hash das simulações Cloud serve para esse passo.

A inspeção SQLite usa cópias privadas. Confere integridade, FKs, PAUSE, espaço livre interno, evolução de esquema pelos dois índices, as 16 contagens informadas, vetores associados, referências, JSON dos campos selecionados, rótulos e os recibos. Compara o conteúdo das seis tabelas financeiras por hashes de todas as linhas ordenadas por rowid, incluindo multiplicidade e representação de tipos. Uma diferença conservadora de ordenação suspende o procedimento. Verifica ainda o access.sqlite copiado e a cadeia local sem abrir portas. Não conclui ausência de toda perda histórica.

## 4. Promoção deliberada em KILL

Somente se todas as verificações anteriores passarem e você autorizar a mudança de PAUSE para **KILL administrativo**, execute o próximo comando. Informe o hash do passo 3 quando solicitado. Para preservar PAUSE sem essa mudança, interrompa aqui e mantenha o serviço parado. A ferramenta não promove automaticamente em PAUSE.

```bash
python -I -S -B tools/c2_reintegrate.py install-kill
```

Guarde o caminho privado `~/C2-offline-…` informado. A ferramenta revalida os arquivos e arquiva uma cópia integral do perfil parado em `original/`, com comparação de hashes. Conserva a cópia danificada em `~/backup-poly-antes-631-1797954073497841311`, o candidato em `~/recuperacao-631-wlerld8d` e o backup antigo. A promoção substitui o arquivo no caminho ativo depois de preservar seus bytes. Não preserva o inode naquele caminho. O original nunca é aberto por Ledger.

A cópia de trabalho recebe a migração aditiva, KILL explícito e duas recuperações em interpretadores separados. A configuração e as linhas históricas são reconferidas, com exceção da mudança de controle e dos eventos anexados. Há um backup completo novo fora da rotação em `C2-offline-…/backups` e um manifesto de transição. A guarda c2.maintenance antecede a publicação dos dois arquivos C1 por criação exclusiva e a troca atômica do banco no mesmo sistema de arquivos. O conjunto de três arquivos não é uma única operação atômica. Qualquer interrupção nessa janela deve manter manutenção e disabled. A ferramenta verifica hashes e integridade antes de retirar a guarda. Não substitui nenhuma emergência existente nem instala sobre um perfil já migrado.

## 5. Verificação de saída e primeira apresentação

Após mensagem explícita de sucesso, ainda parado, confira o saldo e preservação dos controles sem entrar em RUN.

```bash
(
 set -eu
 python -I -S -B - <<'PY'
import sys,time
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path.cwd()))
from practice import emergency,storage,maintenance
p=Path.home()/".poly-practice"
db=p/storage.DB
assert (p/"disabled").is_file() and not maintenance.blocked(p)
assert storage.check(p,"full",storage.policy(p))["status"]=="OK"
g=emergency.shared(db).inspect()
assert g["blocked"] and g["persisted"] and not g["fault"]
with closing(storage.read_db(db)) as c:
    assert c.execute("select mode,ticket from control,emergency_guard").fetchone()==("KILL",g["incident"])
    assert c.execute("select count(*) from results").fetchone()==(8,)
    assert c.execute("select count(*) from specialist_samples").fetchone()==(1231,)
    print("KILL vinculado, resultados e amostras preservados")
    print("PnL agregado em microdólares simulados",c.execute("select sum(pnl) from results").fetchone()[0])
PY
)
```

O histórico contábil do KILL foi conferido na migração. O estado de memória de um interpretador de inspeção recém-criado não confirma por si só a reconciliação histórica. Apenas se desejar iniciar o servidor em KILL depois dessa conferência, execute separadamente.

```bash
bash server.sh start
sleep 12
bash server.sh status
```

Verifique HTTPS com o certificado existente, modo KILL, emergência persistida, histórico registrado e último backup OK. Se a cópia ainda estiver em curso, repetir o status ao fim do prazo. Conferir no segundo telefone o histórico, carteira e alertas. Não emitir RESET, RUN ou alteração financeira nesta validação. Para terminar, use `bash server.sh stop` e `bash server.sh status`. Exigir STORAGE_EXIT OK no log. Qualquer retomada posterior em PAUSE depende de autorização distinta, desarme autenticado que leve a STOP e escolha explícita de PAUSE.

## 6. Falha e reversão

Se falhar antes de publicar, conservar os arquivos e conferir disabled. Se houver c2.maintenance, storage.block, sidecars inesperados, controle C1 parcial ou divergência, não apagar o marcador nem repetir a instalação. Preservar o perfil inteiro com todos os controles mais recentes, o diretório C2-offline e os backups originais. Em caso de serviço ativo, solicitar primeiro KILL autenticado, conferir a confirmação independente e executar `bash server.sh stop`. Se HTTPS estiver indisponível, o comando de parada local não comprova que um KILL foi recebido. Confirmar os dois locks livres.

A reversão segura imediata é ficar parado. Para análise, extrair somente código em diretório separado. Não iniciar 4f90efc ou b4853bb com o perfil recuperado. A primeira versão ignora C1 e ambas mantêm o caminho WSS vulnerável. Se a revisão C2 precisar ser retirada, preparar revisão corretiva descendente de C1 e com a barreira C2, validar em cópia isolada, conservar marcadores e exigir KILL explícito e nova aprovação. Nunca sobrepor um perfil antigo ao atual, nunca trazer um CLEAR de backup e nunca promover uma cópia mais velha descartando o histórico intermediário. Não há restauração geral automática.
