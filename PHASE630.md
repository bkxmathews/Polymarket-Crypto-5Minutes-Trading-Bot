# Fase 6.3.0 · C2 · proteção do armazenamento

Base obrigatória `b4853bb9b67133c279e5d45f03e1b6cfa512f896`, descendente da versão instalada `4f90efc8fdb9e36ec7253ead0eaec58ee9dd8cfc`. Repositório [bkxmathews/Polymarket-Crypto-5Minutes-Trading-Bot](https://github.com/bkxmathews/Polymarket-Crypto-5Minutes-Trading-Bot), branch `bot-v2-development`. Consulte o [procedimento supervisionado](C2_TERMUX.md) antes de qualquer instalação. **Deixe o aparelho parado até validar a revisão em perfis descartáveis.** A intervenção física não foi executada na Cloud.

## A. Resultado e fronteira

Implementei a separação dos clientes WSS públicos da execução e do SQLite, a disciplina de fechamento dos outros sockets TLS, a quarentena, os backups rotativos e a migração offline específica do incidente. O mecanismo de reutilização de descritor é reproduzível na 6.2. A atribuição histórica no Android permanece sem um rastro daquele processo. Nenhuma eficácia financeira decorre destes ensaios.

O caminho de risco confirmado usava a API síncrona de websockets 15.0.1. Um leitor bloqueado em OpenSSL ainda podia emitir um alerta TLS depois que outra thread fechava o socket. SQLite abria o banco para leitura lógica com um descritor gravável e podia receber o mesmo número. Uma escrita POSIX de 24 bytes com offset inicial zero então atingia o cabeçalho. A correção remove essa coexistência nos dois clientes WSS. **O isolamento não abrange todo TLS.** Os caminhos HTTPS síncronos remanescentes estão discriminados abaixo.

O trabalho preserva o controle C1, perfil trade multiplex, fontes, validação de tempo e continuidade, modelos, critérios científicos, risco, decisões, livros, regras financeiras e autenticação. A execução continua exclusivamente simulada. Nenhuma alteração de banco ou de configuração no telefone. Nenhum serviço pago ou pacote nativo novo. Nada da Fase 7.

## B. Processos, descritores e arquivos modificados

| Processo | Recursos e responsabilidade | Limite |
|---|---|---|
| Supervisor em service.py | supervisor.lock, log, TLS da sonda HMAC, configuração e inicialização de Access | Uma instância. Sem livro financeiro. Não executa KILL remoto por inferência |
| Worker de run.py | worker.lock, motor, decisões, Ledger, controle independente C1, sessões e listener HTTPS, clientes HTTP, uma ponta IPC por WSS | Mantém a exclusão existente. O listener pode mudar de geração sem substituir o motor |
| practice/ws_child.py | Um socketpair local em fd 0, 1 e 2 em /dev/null, laço asyncio, DNS, confiança TLS e uma conexão pública | Normalmente uma conexão Binance multiplex e uma do CLOB se houver assinaturas. Até três com split. Não importa a aplicação, não recebe credenciais, acesso ao controle, bancos ou chave do servidor |
| practice/storage.py | Processo transitório sem sockets de mercado. Leitura SQLite mode=ro, WAL/SHM conforme SQLite, destino específico de backup, lock de rotação e stdout JSON | No máximo um trabalho periódico por worker. Verificação de entrada e saída fora do caminho KILL |
| Ferramentas de teste | Perfil descartável, publicador WSS em outro PID, HTTPS loopback, gerador de eventos conhecidos | Apenas para validação. Não fazem parte do serviço instalado |

Mudanças no marco A em practice/transport.py, ws_child.py, stream.py, feeds.py, diagnostics.py, engine.py, web.py, health.py, tests/test_transport.py e tools/c2_transport.py. Marco B em practice/storage.py, maintenance.py, ledger.py, web.py, app.js, index.html, service.py, tests/test_storage.py, tools/c2_reintegrate.py e tools/c2_soak.py. A revisão cruzada inclui ajustes em engine.py, transport.py, ws_child.py, testes e probes, inclusive tools/phase6_probe.py. A documentação e os resultados acompanham os dois marcos.

## C. Propriedade, cancelamento e comunicação

- **Inicialização.** Broker e Channel lançam Python com `-I -S -B`, close_fds explícito, socketpair AF_UNIX e ambiente reduzido. Sem pickle ou shell. O filho WSS carrega o pacote instalado no diretório stream. A origem de produção é restrita às assinaturas públicas. A exceção de ensaio exige loopback e CA explícita. O perfil de produção não configura esse redirecionamento. A validação TLS estrita continua ativa.
- **IPC.** JSON com origem, geração aleatória, sequência sem saltos, relógio civil e monotônico de recepção, tipo e conteúdo. A mensagem externa conserva seus timestamps. O Hub usa o instante de recepção transmitido e a versão da conexão para evitar consumir dados velhos após reconexão. A fita do mercado ainda verifica o próprio timestamp. Comandos no sentido contrário limitados a PING e assinaturas. Cada conexão nova tem novo socketpair. O Broker recusa sobreposição de rotas enquanto uma geração ainda está sendo drenada.
- **Pressão.** Fila de frames de 32 na Binance e 16 na rota principal do CLOB. Máximo de 65.536 e 1.000.000 bytes respectivamente. IPC delimitado, limite de expansão JSON, envio de comandos até 16 KiB, espera de drain até 1 s. A fila de negócios do Hub permanece em 1.024. Saturação do Hub contabiliza descarte e descontinuidade. Saturação IPC, geração inválida ou atraso superior a 2 s aborta a conexão e invalida a continuidade. Os contadores de abortos distinguem falha de transporte de rejeição de dados. Não há contagem exata de frames que o servidor externo ainda não entregou. Percentis IPC usam os últimos 2.048 frames.
- **Proprietário único.** O loop asyncio de cada filho serializa I/O e encerramento TLS, inclusive pings. O pai cancela a sessão por sinalização interna e fechamento da sua ponta IPC pelo dono. Não usa close em um FD TLS alheio. Heartbeat de 1 s, tolerância de 4 s após abertura e verificação a cada 250 ms durante leitura. Abertura padrão 5 s Binance e 4 s CLOB, com margem de 3 s no pai para criação e limpeza. Ping 15 s, espera de pong 10 s e fechamento 1 s nos dois fluxos ativos. Após EOF do IPC, espera de 1,5 s, depois TERM e KILL com janelas de 0,5 s. Falha de recolhimento impede reutilização daquela rota. Em morte do pai há vigilância por getppid e EOF. Um congelamento de todo o sistema pode postergar esses prazos.
- **DNS, Wi-Fi e suspensão.** O Hub recua de 1 a 60 s, o Router até 30 s. Mantêm os filtros de geração, relógio, expiração, sequência e fallback HTTP identificado. A incerteza de sincronização não é eliminada pelo IPC. Ao retornar de suspensão, salto entre relógios ou timestamp velho invalida a mensagem. O supervisor e o listener mantêm as verificações de disponibilidade do IP. Perda temporária da rede não concede acesso nem relaxa os critérios de entrada.
- **HTTPS local.** SecureServer.process_request_thread é dono de handshake, leitura, resposta e fechamento. Em expire, o registro é protegido por lock e a referência é retirada antes de fechar. A interrupção usa shutdown TCP da classe base, sem destruir o objeto SSL na thread de cancelamento. O listener precisa encerrar antes do fechamento do socket de escuta. Runtime e supervisor mantêm os limites de parada. Os executores aguardam tarefas em curso dentro da janela de encerramento do worker. Se necessário o processo é encerrado como unidade.
- **Outros caminhos.** health.Probe cancela e aguarda o timer antes de sair do contexto TLS. Autenticação usa o handler HTTPS e o SQLite de sessões separado. A verificação de certificados em access._strict_server usa BIOs de memória. Os clientes de mercado, sincronização e fallback passam por market.open_public, com resposta, HTTPError e encerramento na thread proprietária. Não encontrei nesses caminhos um leitor WSS síncrono com fechamento cruzado. Manter o HTTPS junto do worker evita uma nova fila de autenticação e emergência. É risco residual de implementação nativa, especialmente para alterações futuras. Uma exigência posterior de separar todo TLS requer um processo dedicado de autenticação e controle com canal prioritário independente, autorização e confirmação de C1 sob falha.
- **Processos após SIGKILL.** No primeiro controle, o PID 1 da Cloud era tail e deixou um processo já morto como zumbi. O supervisor em Linux tenta assumir a coleta dos netos com PR_SET_CHILD_SUBREAPER e usa waitpid apenas após aguardar o worker. Bloqueia reinício se não conseguir drenar. Android pula a extensão Linux e depende do init do aparelho para a coleta final. O teste posterior confirmou desaparecimento dos dois auxiliares na Cloud. O mesmo UID continua tendo permissões de arquivo do usuário. O isolamento previne a colisão acidental de descritores, sem oferecer uma sandbox contra código hostil.

## D. Reprodução comparativa

Usei o relatório, os scripts, os hashes, os experimentos de controle e os rastros de C2. Repeti as exposições em bases descartáveis com o Hub em PAUSE, cliente de loopback TLS estrito e leituras Ledger.tx(False) junto ao timeout. As colunas abaixo mostram as novas rodadas. A biblioteca foi websockets 15.0.1 com Python 3.12.14, OpenSSL 3.5.8 e SQLite 3.53.1. As contagens de leituras diferem pelo escalonamento. Nenhuma proporção da tabela estima uma probabilidade de dano em uso cotidiano.

| Condição | 4f90efc | Cliente isolado | Leituras antes / depois |
|---|---|---|---|
| Upgrade silencioso, 5 s | 1 dano em 12 | 0 em 12 | 3.180 / 3.192 |
| Abertura acelerada a 100 ms | 7 em 120 | 0 em 120 | 9.517 / 11.461 |
| Keepalive 15 + 10 s, atraso de saída de read de 2 ms via strace | 1 em 2 | 0 em 2 | 341 / 135 |
| Abertura 5 s, mesma injeção | piloto anterior em outra condição | 0 em 6 | — / 303 |
| Keepalive normal sem strace | sem par nesta rodada | 0 em 4 | — / 1.662 |

Nos **144 ensaios com o cliente isolado** houve GET de Upgrade, leituras concorrentes, razão de timeout esperada, verificação do sufixo, integrity_check e coleta do filho. A cobertura amplia as quatro tentativas originais de separação de PID, repete a duração padrão, amplia a janela acelerada e exercita caminhos de keepalive e instrumentação. Os rastros das oito execuções com injeção não mostraram write direto no SQLite principal. No controle anterior com o mesmo atraso, a thread 212219 escreveu 24 bytes em fd 4 já associado a c2-1.sqlite. O controle POSIX repetido com Python 3.13.5 e SQLite 3.46.1 produziu 30/30 danos com close antes do leitor terminar, 17/30 com shutdown e close imediato e 0/30 com shutdown, espera do leitor e close.

### Uma falha encontrada no próprio ensaio

O primeiro protótipo de estresse mantinha o **publicador** sintético websockets.sync.server dentro do processo do Ledger. Um primeiro bloqueio ficou sem código suficiente para atribuição. Uma série posterior registrou SQLITE_NOTADB na sexta repetição e acionou quarentena. Isso invalida o uso daquela série como aprovação. Em uma repetição instrumentada desse desenho, o leitor do publicador tentou escrever 24 bytes após close e obteve EBADF. No controle separado com o mesmo publicador e cliente isolado, sem painel, a thread identificada como leitora da origem de teste, 8628, foi observada em read no TCP 11. A thread 8625 fechou 11 às 15h26min37,238954. A 8245 reutilizou 11 para control-1.sqlite às 15h26min37,240097. A 8628 executou write de 24 bytes às 15h26min37,242748. Prefixo 1703030013 e sufixo após o byte 23 preservado. Esse rastro comprova o defeito do publicador coabitante no controle. Não atribui conclusivamente cada falha sem rastro.

O ensaio de aceitação moveu o publicador para **outro processo**, inclusive sua falha de encerramento abrupto, preservando os clientes reais e a disputa pelo banco no worker. A origem de teste não é instalada no serviço. Não executar o controle negativo junto a nenhum dado pessoal.

## E. Alcance e garantias

O processo WSS possui tabela de descritores própria. O teste verifica inclusive uma trava marcada herdável e um escritor aberto no pai. O teste de congelamento interrompe somente o subprocesso descartável com SIGSTOP, observa a falha de heartbeat e exige recolhimento após escalada. O retorno de uma conexão não republica frames de uma sessão anterior. Expiração IPC, perda de conexão e perda de sincronização continuam podendo causar intervalos sem dados utilizáveis. A proteção não impede corrupção do sistema de arquivos, escrita deliberada por outro aplicativo autorizado, falhas de hardware ou erros lógicos contábeis.

## F. Política do armazenamento

Em `~/.poly-practice/storage.json`, todas as chaves são opcionais. Só se aceitam inteiros nos intervalos de practice/storage.py, LIMITS. Erro de configuração impede a partida. A configuração se aplica na próxima inicialização.

```json
{"header":45,"quick":900,"full":3600,"backup":3600,"generations":6,"budget_mib":2048,"reserve_mib":1024,"timeout":60,"wal_mib":128}
```

- Primeira tentativa de backup cerca de 5 s após a partida. Demais intervalos em segundos. O processo transitório só executa um trabalho por vez. Intervalos são metas, não um limite comprovado de perda de dados. Pressão de disco, suspensão, falta de energia e encerramento prematuro podem atrasar ou impedir a publicação.
- Uma cópia do tamanho do incidente representa 120,17 MiB. Seis gerações iguais ocupam cerca de 721 MiB. A sétima durante rotação eleva a cerca de 841 MiB, além do WAL, metadados e reserva. Configurar a cota para caber pelo menos uma geração adicional. O limite é verificado antes da cópia e não é uma cota de kernel. Se faltar espaço, preservar as gerações atuais e alertar. O tamanho do WAL e o tempo também são verificações de progresso. Uma falha isolada na cópia não condena a origem sem examiná-la.
- Em backups/ há lock exclusivo. A API Connection.backup usa leitura mode=ro, BEGIN com leitura inicial, lotes de 128 páginas e destino novo 0600 sob diretório privado 0700. A leitura é liberada antes da verificação do destino. Só o destino é convertido para journal DELETE. Exigem-se integridade, FKs, esquema, modo, invariantes selecionadas e contagens no corte. Não há immutable em banco ativo. O cabeçalho é examinado pelo auxiliar, sem abrir e fechar o arquivo bruto no processo que mantém os locks SQLite.
- A geração reúne banco e manifesto com corte, época, schema_version de origem e cópia, tabelas, contagens, tamanho, SHA-256 e versão SQLite. Sincronizam-se arquivos e diretórios antes e depois do rename local. O conjunto reaparece inteiro com nome inédito. O selo é relido antes da rotação. Diretórios de staging interrompidos são descartados apenas no próximo backup sob lock. Gerações com selo inconsistente não contam para expurgo. Permanecem para inspeção e podem ocupar a cota. Guarda mínima configurável de três gerações após acumulá-las. Não há sobrescrita da última cópia nem restauração automática.
- **Separação.** Apenas practice.sqlite entra na rotação periódica. access.sqlite, configurações de autenticação e chaves TLS ficam fora. A migração offline preserva o perfil privado completo, incluindo esses arquivos. Não há recuperação automática das sessões por backup antigo. Os controles de emergência não são restaurados da rotação financeira. A ferramenta de reintegração é restrita ao legado conhecido e não aceita controles C1 já existentes. Backups locais não cobrem a perda do telefone. O manifesto detecta dano acidental e não autentica contra alguém com acesso de escrita ao mesmo UID.

## G. Corrupção e recuperação

maintenance.before examina o banco existente antes da criação por Ledger, DDL, WAL ou recuperação. A falta de banco junto com arquivos dessa família ou o diretório de backups impede a criação de um livro novo. Na ausência de todo vestígio é impossível distinguir instalação nova de uma remoção total só por esses arquivos. Na partida com dano, o código lê o marcador C1 antes de sinalizar FAIL_SAFE para preservar um KILL já identificado.

Durante a operação, ledger.tx observa os códigos SQLite e a barreira de armazenamento também antes da confirmação. O monitor executa verificação do cabeçalho e leitura lógica, quick_check e integrity_check conforme agenda. CORRUPT/NOTADB e assinatura danificada indicam corrupção. FKs, esquema ou posições incompatíveis são UNSAFE. IO, FULL e indisponibilidade de escrita bloqueiam a origem por precaução. BUSY, LOCKED e TIMEOUT não são prova de corrupção. Em verificações da origem, três falhas consecutivas também bloqueiam por ausência de confirmação. Quando um backup falha, o auxiliar reexamina a origem se possível e sinaliza falha do destino separadamente.

A barreira de memória, o controle C1 e storage.block impedem novos trabalhos. O worker solicita a parada do motor e mantém o alerta HTTPS autenticado enquanto o serviço de sessões funciona. As consultas dependentes do banco devolvem 503. A rota /emergency permanece independente da contabilidade. O supervisor recusa a retomada em quarentena ou manutenção. Se a partida falhar antes da interface, usar status e log, sem rota anônima de emergência. Não há checkpoint forçado, cirurgia de cabeçalho ou restauração implícita. O encerramento normal registra a saída e exige verificação completa. O supervisor ainda pode interromper tarefas presas. Uma parada forçada exige nova verificação ao retornar.

A bateria inclui dano de cabeçalho real em banco descartável antes da inicialização, após início e em verificação periódica, FK inválida, falta de banco, falta de espaço simulada, geração adulterada, publicação interrompida, trava do escritor, recuperação C1 e interrupção no rename da migração. No cenário sintético de 30.763 páginas, gerado a partir da árvore 6.2, o backup antigo media 35.807.232 bytes e o candidato 126.005.248. Reproduziram-se contagens e formato com dados artificiais, substituindo somente o hash esperado do incidente no processo de teste. O fluxo verify e install-kill concluiu duas recuperações, preservou o hash do banco de autenticação e confirmou KILL com disabled. Os hashes desta simulação não são os do telefone.

## H. Desempenho e disponibilidade

**Vinte séries de 16 s com quedas forçadas.** O publicador já estava em outro PID em todas elas. Foram 61.600 negócios enviados, recebidos e aceitos em sete ativos sintéticos, 80 sessões spot e 80 de mercado, 160 filhos recolhidos, 60 recuperações de listener, 20 encerramentos com cliente HTTPS ativo, 13.931 escritas de carga e 969 períodos de contenção. Pico de fila de 42. Passaram 809 verificações periódicas, 20 verificações finais da ferramenta e 20 backups. Nenhuma corrupção observada. A captura de recursos teve 20 amostragens com algum erro de leitura de processo. Durante as séries com rebind, houve 73.669 respostas válidas e 213 erros de cliente (98 recusas, 60 EOF TLS, 42 desconexões, 8 resets e 5 pipes fechados). O teste evidencia recuperação com interrupções. As 80 quebras de cada fluxo foram provocadas pela origem de teste.

**Ensaio da revisão final, 600,016 segundos.** [Resultados agregados em JSON](C2_CLOUD.json). O perfil acelerou backup para 70 s, quick_check para 150 s e exame completo para 300 s. Houve 239 verificações periódicas adicionais da ferramenta e integridade confirmada depois do encerramento. Vários testes de regressão e de rebind rodaram simultaneamente na mesma Cloud, em perfis separados. Isso afeta latências e impede atribuir as diferenças apenas à cópia.

| Medida | Resultado observado |
|---|---|
| CPU do Runtime / agregada | 70,047 / 93,262 s. Agregado equivalente a 15,54% de um núcleo ao longo do ensaio |
| Picos agregados | RSS 101,60 MiB, 26 threads e 50 descritores. Seis amostragens tiveram algum erro de leitura de processo |
| Fluxo spot simulado | 164.983 enviados na origem até seu encerramento e 164.920 recebidos e aceitos até o corte do Hub. Zero rejeições contabilizadas, fila máxima 21/1.024. Não há conciliação individual dos 63 de diferença |
| Características disponíveis nos sete ativos ao mesmo tempo | 2.624/2.967 amostras (88,44%). Depois de 62 s, 2.624/2.661 (98,61%). Nas amostragens com backup em andamento, 44/46 (95,65%) |
| IPC, considerando os dois fluxos | 188.436 mensagens de dados. p50/p95/p99 da janela final de 0,09/0,44/3,28 ms. Cinco processos iniciados e cinco recolhidos, três timeouts de keepalive e uma invalidação por mensagem inválida, antiga ou cancelamento. O contador agrupado não identifica qual dos três motivos foi esse último |
| HTTPS e SQLite | 6.604 respostas HTTPS válidas, p50/p95/p99 de 4,42/10,25/23,19 ms. Foram 27.471 escritas de carga e 1.841 períodos provocados de contenção |
| Latência de transação p50/p95/p99 | Sem auxiliar em curso no fim da escrita, 2,37/62,96/100,94 ms em 26.984 escritas. Em backup, 2,18/79,68/100,54 ms em 406. O p95 observado cresceu 16,72 ms. Não é uma comparação causal pareada |
| Cópias | Nove publicações OK, 0,3294 a 1,9119 s por tarefa, 7,3013 s de CPU somados nos relatórios dos auxiliares. Os 761.716.736 bytes em arquivos de backup correspondem às seis últimas gerações |
| Base principal | 126.021.632 → 127.479.808 bytes. Crescimento de 1.458.176 bytes. Pico amostrado do WAL de 238.992 bytes |

Os três timeouts ocorreram no canal de livro de teste, com quatro sessões desse canal e uma spot. O publicador sintético de livro só lê a assinatura inicial, sem consumir continuamente o PING textual do Router. A carga não espelha um servidor Polymarket e não permite atribuir esses timeouts ao fornecedor. Não houve erro contabilizado pelo Hub spot nessa janela. O ensaio usou uma conexão HTTPS aberta ao encerrar e não produziu ordens.

**Método.** O publicador sintético faz loopback com TLS real. Em tools/c2_soak.py o Runtime, autenticação, engine em PAUSE, Hub, Router e SQLite usam os caminhos de serviço. Substituí as origens externas e o relógio por entradas conhecidas. O Router tem uma fita sintética separada, o motor recebe indisponibilidade HTTP intencional, não são avaliadas operações. Cada ativo recebe a mesma sequência de preços de teste. Os candles e critérios de disponibilidade passam pelo código normal. São medidas de capacidade e de disponibilidade sintéticas. A razão de amostras utilizáveis inclui aquecimento. A coluna após 62 s é apenas um recorte posterior, não uma promessa de disponibilidade. Emissões na borda exata da parada podem ficar fora do corte.

O processo de medição soma RSS, FDs e threads no /proc do Runtime e filhos WSS e de backup aproximadamente a cada 200 ms. RSS soma páginas compartilhadas mais de uma vez, auxiliares muito breves podem escapar e um PID que terminou entre duas leituras pode provocar erro de amostragem. CPU agrega tempo do processo e de filhos recolhidos, com pequeno desvio nas fronteiras de partida e encerramento. O gerador WSS externo não faz parte dessa soma. O cliente de carga HTTPS e as threads geradoras de pressão SQLite estão no processo de teste. O supervisor real foi medido à parte. Não some os dois totais.

**Teste separado do supervisor.** Em cópia descartável, com um stream BTC, o supervisor, o worker e o transporte somaram 66,02 e 66,31 MiB em dois instantes separados por aproximadamente 8 s, 11 threads e 17 FDs. O incremento observado de CPU foi 0,22 s nos três PIDs. São duas leituras, sem estimar pico do aparelho. Após morte forçada do worker, a sessão HTTPS persistiu. Houve nova queda do transporte, KILL autenticado sob escritor ocupado, reconciliação e nova queda do worker. O modo voltou como KILL, RUN foi recusado e os dois auxiliares originais não existiam mais. O teste não executa nenhum perfil físico.

## I. Preservação de C1 e testes

A rota HTTPS autenticada chama diretamente a barreira existente em risk.command e Ledger.stop_admissions. O bloqueio precede a persistência independente, que precede a tentativa não bloqueante do histórico. Nenhum dos dois subprocessos de infraestrutura transporta o comando KILL. Não há confirmação remota antes da autenticação. Registro contábil pode ficar pendente até a origem voltar a ser considerada segura. RESET exige os controles de C1 e não é autorizado em quarentena. Operações admitidas antes do bloqueio ainda podem precisar de reconciliação.

| Validação Cloud | Resultado |
|---|---|
| Marco A, pytest, CPython 3.12.14, OpenSSL 3.5.8, SQLite 3.53.1 | 182 testes e 3 subtestes em 79,31 s |
| Marco B, suíte completa no mesmo runtime | 201 testes e 3 subtestes em 92,77 s |
| Marco B, unittest leve, CPython 3.13.5 e OpenSSL 3.5.7, SQLite 3.55.0 carregado localmente e websockets 15.0.1 | 181 testes em 70,356 s, sem skips |
| Probe C1 com escritor ocupado, Python 3.13.5 e SQLite 3.46.1 | 100 de 100 confirmações. Bloqueio p99 0,040 ms, HTTPS p99 10,549 ms, 100 registros únicos após liberação, integridade ok |
| Repetição independente no runtime com SQLite 3.55.0 | 100 de 100, uma vez por KILL. Bloqueio p99 0,068 ms e HTTPS p99 101,127 ms. Integridade ok |
| Chromium Linux em 360 px | Login, controles, emergência, recarga, continuidade sem navegador e logout no ensaio móvel |
| Revisão de código | Ruff aplicado aos módulos e ferramentas alterados, git diff --check e comparação contra a base C1 |

Em uma execução intermediária da suíte leve sob carga, test_engine_failure_differs_from_command leu STOP na tabela de controle. A barreira de memória e a gravação histórica têm instantes diferentes. O caminho de falha do motor podia encerrar depois de uma única tentativa de histórico com timeout zero. Reproduzi a pendência deliberadamente com um escritor mantido aberto. O motor agora faz até dez novas tentativas espaçadas em 20 ms **depois** de ativar a parada. Não mudou a admissão, o endpoint KILL, o RESET ou o tempo de espera do comando remoto. O teste novo verifica a barreira ainda sob contenção e o registro depois da liberação. Nenhuma asserção anterior foi relaxada.

O teste de falha do motor e a nova intercalação com escritor bloqueado passaram ainda em 20 repetições cada (40 em 16,078 s com SQLite 3.55.0). Nos testes finais, houve repetição do controle de tempo de conexão, exposição sob carga, restauração do listener, concorrência de comandos, recuperação de posições, ordem de geração, fila sob pressão, falhas de armazenamento e recomposição de histórico. As execuções interrompidas por perda da conexão com a Cloud foram excluídas dos totais. Os resultados do aparelho informados para revisões antigas não contam como validação desta versão.

## J. Reintegração e migração física

Use os [comandos completos do Termux](C2_TERMUX.md). A ordem é parar e confirmar as travas, verificar hashes, atualizar o código, validar em perfis descartáveis, executar verify, autorizar separadamente install-kill pelo hash calculado no aparelho e conferir novamente o estado com o serviço parado. O hash do candidato é desconhecido na Cloud. O SHA-256 esperado do original e da cópia danificada é `8d412c96ce99b72af45fd5fdb4831a1b4430a92343b30788d0d04e4737188b0e`. O procedimento não modifica o candidato, não corrige bytes e não reativa operações.

## K. Critérios de aceitação física

1. Conferir a árvore e as dependências no telefone. Suítes aplicáveis sem erro, testes WSS realmente executados e sem ResourceWarning de recursos esquecidos. Nenhum erro de integridade em qualquer banco saudável usado no ensaio.
2. Comprovar exposição real da sonda local. Exigir Upgrade e leituras contábeis concorrentes em cada tentativa, falha esperada, sufixo idêntico e todos os filhos recolhidos. Um GET ausente ou soma zero de leituras significa cobertura insuficiente.
3. Exigir os três rebinds, desconexão e retorno dos dois fluxos, encerramento com TLS ativo, parada sem repetição de ordens, backup automático consistente com o corte, falhas de destino sem remoção da última geração válida e quarentena para corrupção intencional. Proibir RUN após KILL ou transição incompleta.
4. Ensaio integrado mínimo de 600 s com verificação contínua e pelo menos seis publicações no perfil de ensaio, atividade dos sete ativos sintéticos, disponibilidade após aquecimento e nenhum acúmulo de filhos. Investigar indisponibilidade persistente, crescimento de memória, aumento do swap, latência IPC próxima do vencimento e reinício não solicitado. Repetir com tela desligada e Wi-Fi interrompido em ambiente descartável. Um ensaio em loopback não mede DNS público nem políticas de bateria.
5. Nenhuma promoção física se o perfil real divergir dos quatro arquivos esperados ou se houver controles de emergência ou sidecars inesperados. Conferir KILL com os marcadores após reiniciar, carteira simulada, posições, oito resultados anteriores, configuração, amostras, sessões e certificados. Nunca usar receita de restauração genérica ou rearmar automaticamente.

## L. Reversão

Manter disabled, KILL e as evidências. A primeira opção segura é indisponibilidade deliberada. Não iniciar a árvore antiga sobre os dados recuperados. Uma migração interrompida exige revisão manual da guarda e dos arquivos. Qualquer reversão futura deve preservar a barreira C1 mais recente e os dados posteriores ao corte. Ver a seção 6 do procedimento. Não há botão de restauração automática.

## M. Limitações remanescentes

- Cloud Linux não comprova Android ARM64, Python 3.14.11, OpenSSL 4.1.1, limites de processos, swap, bateria ou qualidade da rede do usuário. A medição de uma biblioteca SQLite da mesma versão não prova identidade de compilação.
- O bloqueio por erro fatal depende do processo estar sendo executado. Entre o dano e a primeira detecção existe uma janela. O último fechamento de uma conexão pelo SQLite ainda pode alterar sidecars. A aplicação evita reparos, restauração silenciosa e checkpoint forçado. Não garante uma imagem forense de cada byte anterior ao dano.
- Indisponibilidade total do armazenamento pode impedir a própria gravação do alerta e dos marcadores. Não há garantia de persistência sob falha física. Autenticação perdida ou processo morto também pode impedir confirmação remota. Nenhuma dessas falhas deve ser interpretada como sucesso.
- A rotação não resolve perda do aparelho. Não se implementou restauração genérica. Uma cópia íntegra não comprova que todos os eventos esperados foram recebidos, nem que todas as previsões sejam utilizáveis.
- A recuperação de IP, limitação de recursos e encerramento dependem do sistema operacional. O risco de coabitação HTTPS descrito na seção C permanece. Zero danos nos ensaios de aceitação é evidência limitada, nunca garantia absoluta.

## N. Inventário das 19 descobertas

| ID | Severidade | Achado | Situação nesta fase |
|---|---|---|---|
| C1 | Crítica | Escritor SQLite impedia emergência | Preservado e retestado em Cloud. Validação física pendente |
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
| C2 | Crítica | Sobrescrita do armazenamento persistente por possível escrita externa | Caminho WSS isolado, proteção implantada e testes Cloud. Atribuição histórica e validação física pendentes |

## O. Identificação dos marcos

- A · `6f0c7de51bc978abf42972fd0b04a4abe0e92cb0` · transporte, ciclo de vida, validação IPC e primeira regressão.
- B · `683f34de0f75863e0ab216cf467b6fac7834088e` · armazenamento, integração final, testes de segurança e ferramentas de migração.
- O commit documental posterior contém o relatório e os comandos fixados na revisão de código. A publicação é verificada separadamente pelo SHA da referência remota.
