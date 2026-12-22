# Fase 6.3.1 · Parada de emergência independente

Escopo exclusivo de C1 / P0 no ramo `bot-v2-development`. Base auditada `4f90efc8fdb9e36ec7253ead0eaec58ee9dd8cfc`. Somente simulação. Validação em Linux Cloud. A validação física da versão nova continua pendente.

## A. Causa reproduzida

Na base, `Handler.do_POST` em `practice/web.py:284–296` autenticava o pedido e chamava `risk.command` (`practice/risk.py:98–131`). Até KILL abria `Ledger.tx`, tentava `BEGIN IMMEDIATE` com espera de 5 s (`practice/ledger.py:139–164`) e dependia da leitura e validação da configuração. Com outro escritor, a exceção virava HTTP 400. O banco continuava em RUN e não existia veto independente. Um heartbeat normal do motor ou uma porta HTTPS acessível nada provavam sobre a capacidade de parar.

A revisão usou o relatório pré-7, índice, roteiro, scripts e evidências com manifesto SHA-256 conferido. O ensaio R2 foi repetido antes das alterações e com o mesmo `controle.py` na revisão final. Os ensaios de mercado e modelos da auditoria serviram para delimitar o escopo. Não houve retreinamento nem nova avaliação de rentabilidade.

## B. Arquitetura

1. O caminho de autenticação permanece HTTPS, Host e Origin locais, sessão em `access.sqlite` e CSRF. KILL ignora época antiga e parâmetros financeiros. O comando autenticado fecha a admissão no processo **antes de abrir o banco da prática**. A falha do motor usa a mesma barreira com origem FAIL_SAFE.
2. Uma instância por caminho resolvido compartilha a trava de memória entre threads. O servidor mantém a exclusão por `worker.lock`. A troca do listener reutiliza o mesmo motor e Ledger.
3. `practice.sqlite.emergency.lock` coordena processos com flock exclusivo e tentativa limitada a 500 ms. Um byte de publicação incompleta é sincronizado antes de gravar o documento. Um arquivo temporário privado no mesmo diretório recebe registro e SHA-256. A publicação usa flush, fsync, os.replace, fsync do diretório, confirmação do byte limpo, fsync e releitura. Arquivos regulares, proprietário local, um vínculo, 0600 e O_NOFOLLOW. Sem os.link. O resumo detecta corrupção acidental. Não autentica um invasor com acesso ao mesmo usuário do Termux.
4. `practice.sqlite.emergency` conserva tipo, origem limitada, instante, identificador do incidente e revisão para desarme. Sem senha ou cookie. A marca suja, erro de leitura, permissão inválida ou perda dos arquivos após migração bloqueiam a admissão. Uma leitura posterior de CLEAR não libera uma trava local. Um KILL autenticado pode republicar após corrigir a falha. Nunca edite esses arquivos para obter CLEAR.
5. A tabela aditiva `emergency_guard` guarda o identificador esperado e o último incidente registrado. A tentativa contábil usa espera de escritor zero. Motor, Runtime e inicialização repetem a reconciliação. Uma transação registra a origem e hora original, atualiza modo e época, cancela RESERVED/ACK e interrompe pendências do laboratório. Só confirma histórico após commit. Repetições pendentes do mesmo episódio preservam a primeira origem e renovam a revisão. Comandos posteriores a um episódio registrado podem constituir novo registro. A repetição da reconciliação não cria outro KILL.
6. A primeira abertura migra KILL antigo para o bloqueio durável, registra a importação e mantém PAUSE ou STOP. O procedimento existente converte RUN interrompido para PAUSE. KILL no arquivo ou no SQLite prevalece diante de divergência. O servidor não atende antes da recuperação. Não há substituição de carteira, certificados, chaves, perfil de streams, modelos ou parâmetros de risco.

## C. Inventário do código afetado

| Arquivo | Responsabilidade verificada |
|---|---|
| `practice/emergency.py` | Novo. shared, Gate.bootstrap, trip, publish, inspect, admit, reset e protect |
| `practice/ledger.py` | SCHEMA, Connection, Ledger.__init__, connect, tx, stop_admissions, reconcile_emergency, reserve, ack, match e recover |
| `practice/risk.py` | control sobrepõe o bloqueio ao modo contábil. command separa KILL, desarme e comandos comuns |
| `practice/engine.py` | cycle confere o arquivo e tenta conciliar. _loop usa a barreira em falha |
| `practice/exits.py` | execute protege venda principal |
| `practice/paper.py` | permitted marca as transações de propose, advance e monitor, inclusive venda |
| `practice/web.py` | snapshot, Handler.do_GET e do_POST, Runtime.tick. Consulta autenticada /emergency sem o banco financeiro |
| `practice/index.html`, `practice/app.js` | Aviso persistente, showEmergency, emergencyState, send, refresh e draw |
| `tests/test_emergency.py`, `tools/phase631_probe.py` | Testes determinísticos e ensaio local descartável de contenção |
| `PHASE631.md`, `validation/phase631.txt` | Relatório e evidências sanitizadas |

`service.py`, `run.py`, `practice/access.py` e `practice/lab.py` foram examinados. O supervisor não envia ordens. A recuperação do processo chega a Ledger pelo mesmo start_server. As chamadas do laboratório, inclusive refresh fora do ciclo central, passam pelo executor paper. Não foi necessário alterar esses arquivos.

## D. Linearização e garantias

- **KILL local** se lineariza quando Gate.trip instala o incidente e muda a geração sob mutex. A contagem de tempo começa ao entrar em trip. A escrita SQLite, o handshake e a fila de atendimento ficam fora dessa medida. A trava de memória não envolve rede, fsync ou espera por SQLite.
- **Outros processos** conferem o arquivo sob flock. Desde o indicador sujo, uma publicação interrompida não autoriza execução. A conclusão durável só é informada após sincronização e verificação. Memória privada não se propaga instantaneamente a outro processo. O desenho depende de um único worker, com as barreiras em todos os caminhos suportados.
- **Admissão financeira** tem duas verificações. A primeira captura permissão e geração. A final ocorre no retorno de Ledger.tx, sob flock e mutex em Gate.admit, imediatamente antes da chamada a commit. Qualquer KILL anterior à admissão final impede o commit, inclusive após INSERT de ordem, recibo, preenchimento ou venda. O fechamento da conexão reverte a transação. A análise sozinha não concede permissão. RUN e PAUSE também passam pela barreira. A época impede que um RUN atrasado reative após RESET. Clientes antigos sem época só podem iniciar na época zero.
- **Fronteira importante**. Após a última admissão a confirmação já está em voo. O SQLite ainda pode confirmar ou falhar. Não se segura a trava da emergência durante o commit. Portanto uma gravação admitida antes de KILL pode ficar visível depois. O compromisso contábil irrevogável é o commit bem-sucedido. Uma reserva já gravada não autoriza ACK ou compra posterior. Um recibo UNKNOWN já gravado pode produzir o preenchimento correspondente na recuperação. Liquidação, reconciliação e histórico continuam possíveis. KILL não vende posições nem desfaz compras.
- **Desarme** exige sessão, CSRF, ação RESET, revisão atual, persistência e histórico confirmados, sem publicação concorrente. Primeiro grava STOP e nova permissão no banco. Só depois publica CLEAR verificando a revisão antes e depois. Se houver falha ou KILL concorrente, permanece bloqueado e volta a conciliar. EMERGENCY_RESTORE distingue a restauração do mesmo episódio. Um novo RUN é uma ação distinta.
- **Confirmações**. O JSON e o painel separam blocked, persisted, recorded, publishing e fault. HTTP 200 de KILL exige bloqueio e persistência. recorded pode continuar falso. Falha de publicação retorna 503 mesmo com bloqueio em memória. Em perda da resposta consulte o painel novamente. Sem resposta autenticada, o estado é desconhecido. O aviso sobre reconciliação é preventivo, não afirma que exista uma posição pendente.

## E. Experimento controlado

Mesmo script R2, perfil e certificados descartáveis, HTTPS estrito em 127.0.0.1, motor de mercado substituído por espera e escritor deliberadamente mantido aberto durante a requisição.

| Condição | HTTP | Tempo da requisição | Estado antes da repetição |
|---|---:|---:|---|
| 6.2, 1 tentativa | 400 | 5,010 s | RUN |
| 6.3.1, 1 tentativa | 200 | 0,003 s | KILL efetivo, persistido, histórico pendente |

Na repetição original, o segundo KILL após liberar o escritor registrou o histórico. No ensaio adicional a reconciliação ocorreu por tick **sem segundo comando**. Cem ciclos RUN, KILL com escritor ocupado, dois ticks e RESET em banco descartável. Histórico com 100 emergências, integridade ok e nenhuma ordem, execução ou venda. Percentis por posto superior em milissegundos.

| Medida Cloud | p50 | p95 | p99 | Máximo |
|---|---:|---:|---:|---:|
| Ativação local | 0,008262 | 0,010446 | 0,011417 | 0,038468 |
| HTTPS de ida e volta | 3,574666 | 6,5198 | 9,88187 | 13,498484 |

Metas de regressão no ensaio local com aparelho acordado, p99 de memória abaixo de 50 ms e p99 HTTPS abaixo de 1 s. A primeira permite folga para escalonamento e é 1% do antigo timeout. A segunda detecta regressão clara à espera pelo escritor, incluindo TLS e sincronização do arquivo. Qualquer admissão indevida reprova, mesmo com boa latência. Cem ensaios não estabelecem limite de pior caso nem SLA Android.

## F. Testes e regressões

| Ensaio final em Linux Cloud | Resultado |
|---|---|
| pytest, Python 3.12.14, OpenSSL 3.5.8, SQLite 3.53.1 | 179 testes e 3 subtestes aprovados em 77,06 s |
| unittest leve, Python 3.13.5, OpenSSL 3.5.7, SQLite 3.46.1 | 159 testes aprovados em 50,254 s |
| unittest específico, incluído nas duas suítes | 25 testes aprovados em 3,271 s na execução isolada |
| Chromium móvel 360 px no Linux | Login, emergência, recarga, RESET, RUN, PAUSE, coleta com navegador fechado e logout passaram |
| Migração de dois bancos sintéticos criados com a árvore 6.2 original | PAUSE e KILL preservados após duas recuperações. Integridade ok. Em cada perfil, todas as 16 tabelas anteriores mantiveram suas linhas, com eventos novos apenas anexados. Havia uma compra simulada preenchida por perfil |

As suítes se sobrepõem. Não somar seus totais. Nenhum ResourceWarning foi observado nas rodadas finais. Os hashes das fontes, teste e probe foram verificados antes e depois da regressão. Evidência em [validation/phase631.txt](validation/phase631.txt).

Os 25 testes específicos cobrem análise, validação, intenção, ACK, recibo antes e depois da admissão, venda principal e quatro etapas do laboratório. Exercitam RUN/PAUSE concorrentes, 12 KILL sob contenção, memória anterior à publicação, modo e permissões, arquivo ausente ou corrompido, restauração indevida de CLEAR, erro de gravação, banco indisponível, corte de subprocessos antes da troca e depois da publicação, reconciliação, migração dos quatro modos, RESET interrompido, troca de listener com sessão válida e recusa por CSRF. As regressões existentes cobrem reinício de worker e supervisor, HTTPS estrito, isolamento, emergência, coleta, posições, laboratório e ambiente sem os.link. Não se executaram ordens reais.

Durante o desenvolvimento, uma execução leve misturou o pai carregado antes de adicionar last_stop e subprocessos com o esquema novo. Três reproduções falharam por coluna ausente em bancos temporários. A rodada foi descartada e repetida integralmente com os hashes de fontes congelados. Apenas a versão final deve ser instalada. A base 6.2 não tinha emergency_guard.

## G. Limites

A proteção começa com um pedido autenticado recebido. Wi-Fi, HTTPS, sessão e o banco separado de autenticação continuam necessários. Não existe autorização de emergência anônima. A perda de CPU por suspensão, encerramento do Termux ou falha do dispositivo pode impedir a chegada do comando. Espera zero pelo escritor não limita a latência física de disco. O ensaio não simula corte elétrico real, firmware defeituoso ou sistema de arquivos que descumpra fsync.

Se o processo morrer **antes de qualquer escrita durável** e nenhum meio aceitar gravação, a memória se perde. Não há como atestar persistência nesse cenário. Se o marcador sujo chegou ao disco, a recuperação fica fechada. O bloqueio de RAM continua em falhas locais enquanto o worker vive. Em falha sem confirmação não reinicie para tentar liberar o sistema. Preserve os arquivos e corrija o armazenamento. O teste de falha dupla interrompeu a troca **após** a marca suja. Não cobre o desaparecimento simultâneo de todo o perfil.

Não existe proteção contra um operador com acesso de escrita ao perfil que substitua banco e marcadores juntos ou rode uma versão antiga. Persistência entre processos pressupõe armazenamento privado local, flock e fsync funcionais. Não houve teste físico ARM64, Termux, Python 3.14.11 ou OpenSSL 4.1.1 nesta entrega.

## H. Migração segura no Termux

Use o aparelho servidor e o armazenamento privado do Termux. Mantenha o celular acordado durante o ensaio. Anote o modo atual. Se já houver KILL, **não desarme**. Se estiver em RUN e não houver emergência, pause e confirme PAUSE antes de atualizar. O comando stop desabilita o boot automático até start. Reserve espaço para uma cópia completa do perfil, que inclui material privado. Não envie o backup a terceiros.

Execute no Termux. O primeiro bloco só aceita a base original informada, com diretório Git limpo. Se falhar, mantenha o serviço parado e examine a mensagem. O backup preserva banco, WAL se existir, autenticação, perfil trade multiplex e certificados. Não faça setup nem gere outra CA.

```bash
cd ~/poly-practice && (
  set -eu
  umask 077
  test "$(git branch --show-current)" = bot-v2-development
  test "$(git rev-parse HEAD)" = 4f90efc8fdb9e36ec7253ead0eaec58ee9dd8cfc
  test -z "$(git status --porcelain)"
  bash server.sh stop
  python -I -S - <<'PY'
import pathlib, shutil, sqlite3, time
from contextlib import closing
home = pathlib.Path.home()
src = home / ".poly-practice"
dst = home / ("backup-poly-antes-631-" + str(time.time_ns()))
assert (src / "practice.sqlite").is_file() and (src / "disabled").exists()
shutil.copytree(src, dst, symlinks=True)
dst.chmod(0o700)
with closing(sqlite3.connect((dst/"practice.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
    assert db.execute("pragma integrity_check").fetchall()==[("ok",)]
    print("Backup íntegro",dst,"modo",db.execute("select mode from control").fetchone()[0])
PY
)
```

Após a conferência, atualize somente até o commit desta entrega. Use o hash completo do item L na variável se estiver lendo a cópia versionada. Confira o resultado com o hash do relatório entregue. A atualização não executa o serviço.

```bash
cd ~/poly-practice && (
  set -eu
  test -f "$HOME/.poly-practice/disabled"
  test -z "$(git status --porcelain)"
  test "$(git branch --show-current)" = bot-v2-development
  git fetch origin bot-v2-development
  alvo=$(git log -1 --format=%H --fixed-strings --grep='Fase 6.3.1 - barreira independente de emergencia P0' FETCH_HEAD)
  test -n "$alvo"
  test "$(git rev-parse "$alvo^")" = 4f90efc8fdb9e36ec7253ead0eaec58ee9dd8cfc
  git merge --ff-only "$alvo"
  git rev-parse HEAD
  bash install.sh
)
```

## I. Reversão segura

1. Antes de qualquer tentativa, use `bash server.sh stop` e preserve o perfil **atual** completo. Nunca restaure um backup antigo sobre um perfil mais recente. O banco e seus controles independentes pertencem ao mesmo conjunto.
2. Em KILL, histórico pendente, erro de publicação, desarme interrompido ou dúvida, mantenha o servidor parado e a revisão nova instalada. A 6.2 ignora o marcador. Não inicie a versão antiga para tentar confirmar ou desarmar. Se a falha for de espaço ou permissões, corrija o armazenamento e use o caminho autenticado da versão corrigida para republicar KILL. Não exclua a trava. Falta da trava após migração exige diagnóstico e recuperação assistida do conjunto coerente.
3. Somente para ambiente previamente confirmado em PAUSE ou STOP, sem emergência, o bloco abaixo permite reverter **apenas o código** com o serviço parado. A verificação usa o leitor da versão nova, recusa estado desconhecido e não desarma. O código antigo reintroduz C1. Mantenha o serviço parado até voltar a uma versão segura. Não alterne versões com um worker ativo.

```bash
cd ~/poly-practice && (
  set -eu
  umask 077
  bash server.sh stop
  test -z "$(git status --porcelain)"
  python -I -S - <<'PY'
import pathlib, shutil, sqlite3, sys, time
from contextlib import closing
sys.path.append(str(pathlib.Path.cwd()))
from practice.emergency import shared
home=pathlib.Path.home()
root=home/".poly-practice"
dest=home/("backup-poly-631-"+str(time.time_ns()))
shutil.copytree(root,dest,symlinks=True)
dest.chmod(0o700)
print("Backup privado",dest)
dbpath=root/"practice.sqlite"
gate=shared(dbpath)
with gate.exclusive() as fd:
    rec=gate.read(fd)
with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as db:
    mode,ticket=db.execute("select mode,ticket from control,emergency_guard").fetchone()
    if mode not in ("STOP","PAUSE") or rec["kind"]!="CLEAR" or rec["id"]!=ticket:
        raise SystemExit("Reversão bloqueada. Mantenha o serviço parado.")
PY
  git switch --detach 4f90efc8fdb9e36ec7253ead0eaec58ee9dd8cfc
)
```

Para voltar ao código corrigido, execute `cd ~/poly-practice && git switch bot-v2-development`, confirme o hash, repita os testes e só então decida sobre iniciar o servidor. Nenhum comando de reversão usa RESET.

## J. Validação física

Primeiro, com o serviço parado, execute os testes em perfis temporários. Os scripts não recebem o caminho do banco instalado. O probe usa certificados descartáveis, autenticação e HTTPS locais. Não precisa de pytest no telefone.

```bash
cd ~/poly-practice && (
  set -eu
  test -f "$HOME/.poly-practice/disabled"
  python -I -S -c 'import sys,ssl,sqlite3; print(sys.version,ssl.OPENSSL_VERSION,sqlite3.sqlite_version)'
  python -I -S -c 'import sys,pathlib; p=pathlib.Path.home()/".poly-practice"/"stream"; sys.path.append(str(p)); import websockets; print(websockets.__version__, (p/"profile").read_text().strip())'
  python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6 tests.test_ingestion tests.test_phase62 tests.test_emergency
  python -I -S tools/phase631_probe.py
)
```

Critérios de aceitação no celular incluem perfil trade multiplex preservado, suíte leve integral sem falhas, sem novos ResourceWarnings, 100 incidentes persistidos, nenhum preenchimento, verificação de integridade ok e as duas metas de p99 atendidas. Se houver erro, mantenha o serviço parado. Só depois de passar, inicie o servidor no perfil instalado.

```bash
cd ~/poly-practice && bash server.sh start && sleep 7 && bash server.sh status
```

No segundo Android recarregue a página HTTPS no endereço privado existente. Confira o modo, a sessão, os saldos, as posições, o histórico e a aba Agentes. Uma emergência anterior deve aparecer bloqueada, com persistência e registro confirmados. Não clique em Desarmar para conferir. Se PAUSE era o modo anterior, confirme que não houve entrada nem venda nova. A validação do botão durante contenção e o RESET automático do probe acontecem exclusivamente nos perfis descartáveis. Não crie bloqueio artificial do banco principal.

## K. Inventário das 18 descobertas pré-7

| ID | Severidade | Achado | Situação nesta fase |
|---|---|---|---|
| C1 | Crítica | Escritor SQLite impedia emergência | Corrigido na revisão testada em Cloud. Falta validação física |
| A1 | Alta | Reconciliação contábil incompleta | Aberto |
| A2 | Alta | Exclusão de evidência de intenção | Aberto |
| A3 | Alta | Saldo histórico com informação posterior | Aberto |
| A4 | Alta | Diferenças de rótulos, confirmação e veto | Aberto |
| A5 | Alta | Validação aparente sem informação incremental | Aberto |
| A6 | Alta | Alvo sem versão e vínculo com abertura oficial | Aberto |
| A7 | Alta | Seleção por disponibilidade na comparação | Aberto |
| M1 | Média | Intervalo incompatível com observações mínimas | Aberto |
| M2 | Média | Últimos dados exibidos após troca de geração | Aberto |
| M3 | Média | Watchdog não detecta toda falta de progresso parcial | Aberto |
| M4 | Média | Saída F4 ignora a opção em certas condições | Aberto |
| M5 | Média | Hipóteses de execução distintas entre carteiras | Aberto |
| M6 | Média | Escala das consultas históricas | Aberto |
| M7 | Média | Época ausente e repetição de comandos | Aberto. Proteção parcial apenas contra reativação indevida e RESET antigo |
| M8 | Média | Atraso por encadeamento síncrono | Aberto |
| B1 | Baixa | Contrato de ask_volume e sell_depth | Aberto |
| B2 | Baixa | Laço antigo e replay V2 | Aberto |

## L. Identificação

Repositório `bkxmathews/Polymarket-Crypto-5Minutes-Trading-Bot`, ramo `bot-v2-development`. A revisão que contém este arquivo é identificada por `git log -1 --format=%H -- PHASE631.md` na instalação desta entrega. O hash publicado e a comparação com a referência remota constam da cópia externa do relatório para evitar autorreferência no commit.
