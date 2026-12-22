# Validação integrada V2

## Fase 6.2 · Serviço integrado

[Auditoria e instruções](PHASE62.md). Linux Cloud x86_64. A aprovação física de 122 testes refere-se à F6.1. Não houve teste desta revisão em Android, OpenSSL 4.1.1 ou Python 3.14.11. A consulta externa do relógio Binance foi bloqueada pelo proxy com 403.

|Validação|Resultado|
|---|---|
|`venv/bin/python -W always::ResourceWarning -m pytest -q` · Python 3.12.14, OpenSSL 3.5.8|[154 testes e 3 subtestes em 73,01 s](validation/phase62-full.txt)|
|Comando leve indicado em PHASE62.md com /usr/bin/python3 · Python 3.13.5, OpenSSL 3.5.7|[134 testes em 46,817 s](validation/phase62-light.txt)|
|`/usr/bin/python3 -X tracemalloc=5 -W always::ResourceWarning -m unittest tests.test_integrated tests.test_ingestion`|[16 testes em 1,170 s](validation/phase62-resources.txt), sem ResourceWarning observado|
|tools/mobile_smoke.py, Chromium 360 px|[Agentes, comparação, PAUSE, emergência e continuidade](validation/phase62-mobile.txt)|
|Análise estática|Ruff nos arquivos Python alterados e node --check practice/app.js passaram|

### Comparação controlada

`python -m tests.compare62 120` em duas cópias simultâneas. A primeira usou practice/ extraído de cfc4b53 com o mesmo harness da segunda. A instrumentação de acesso ao navegador foi posteriormente simplificada e conferida em um ensaio curto. Dados externos sintéticos com quatro símbolos ativos, três sem negócios, relógio responsivo e erros de três segundos no HTTP auxiliar. HTTPS, threads e banco temporário reais. Contagens de inicialização incluem sondas, temporizadores e requisições HTTPS. Não representam threads simultâneas.

|Métrica|[Antes](validation/phase62-before.json)|[Depois](validation/phase62-after.json)|
|---|---:|---:|
|Duração|120,74 s|120,85 s|
|Terceira chamada do relógio|9,54 s|6,05 s|
|Maior intervalo entre chamadas|37,53 s|20,03 s|
|Inicializações de threads|858|322|
|Pico amostrado de threads|19|21|
|CPU do processo|1,665 s|1,768 s|
|Leituras com quatro ativos utilizáveis|19/60|21/60|
|Decisões|175|175|
|Vetores válidos / registros|0/14|4/14|

Houve menos criação repetida e menor interferência dos pedidos auxiliares no agendamento do relógio. O pico amostrado de threads e o tempo de CPU subiram. Uma única comparação depende do alinhamento entre o aquecimento e a abertura dos horizontes. Não demonstra superioridade de canal ou melhora sustentada no Android. O ensaio separado test_overlap_filtered_before_queue processou 100 segundos simulados com cinco consultas, 500 linhas conhecidas filtradas e zero inserções na fila, contra 2.000 sobreposições reproduzidas no tratamento original a cada cinco segundos.

### Ensaios em PAUSE

`python -W always::ResourceWarning -m tests.soak62 600` e `python -W always::ResourceWarning -m tests.soak62 180`. Executados com mensagens sintéticas regulares nos sete ativos, indisponibilidade de Coinbase injetada, consultas do painel via TLS, SQLite temporário e sonda a cada dois segundos. O processo de teste inclui gerador e cliente. O teste longo começou durante a integração, com pools reutilizáveis, relógio independente, fallback incremental e sonda já presentes. As melhorias finais de SQLite, leitura de progresso, comparação estatística e telemetria foram verificadas no segundo ensaio e na regressão. Não atribuir o teste de 600 s ao binário final. Supervisor e recuperação de listener foram exercitados pelos testes de regressão, fora desse gerador.

|Métrica|[Intermediária](validation/phase62-soak.json)|[Final](validation/phase62-last.json)|
|---|---:|---:|
|Duração|600,005 s|180,004 s|
|Sondagens HTTPS com sucesso|301/301|91/91|
|HTTPS p50 / p95 / p99 em ms|5 / 6 / 12|4 / 7 / 14|
|Disponibilidade de cada ativo incluindo aquecimento|87,31%|56,56%|
|CPU acumulada|10,90 s|2,80 s|
|RSS inicial / final / pico em KiB|27.628 / 35.216 / 35.216|28.008 / 33.888 / 33.888|
|Threads inicial / final / pico|14 / 22 / 22|14 / 22 / 22|
|Pico da fila|2|1|
|Decisões / registros / vetores|840 / 42 / 35|252 / 21 / 14|
|Ordens principais e experimentais|0|0|
|SQLite integrity_check|ok|ok|

O aquecimento consumiu cerca de 76–78 s em cada execução. A espera de escrita p95 na revisão final foi 8,53 ms e a retenção p95 foi 2,25 ms. Não há evidência suficiente para excluir vazamento lento. A taxa sintética não deve ser extrapolada para o aparelho. Os vetores desse ensaio não têm rótulos reais. O teste test_pause_fit_restart_label_and_compare utiliza 230 exemplos artificiais, força a segunda confirmação em PAUSE, verifica ajuste, reinício, oito previsões pareadas e liberação dos escores somente após o horário do rótulo simulado. Nenhum resultado financeiro de fixture é reportado como desempenho.

### Arquivos da revisão

- practice/engine.py, feeds.py, market.py, traffic.py, stream.py e lab.py implementam coleta e coordenação.
- practice/ledger.py e experts.py trazem índices, tempos SQLite, elegibilidade e comparação de modelos.
- practice/health.py, web.py, diagnostics.py e app.js implementam diagnóstico, segurança de acesso e painel.
- tools/phase62_integrated.py, phase62_learning.py, phase62_profile.py e mobile_smoke.py cobrem operação e inspeção.
- tests/test_phase62.py, test_phase6.py, test_ingestion.py, test_integrated.py, test_server.py, soak62.py e compare62.py cobrem regressões e ensaios.
- README.md, ANDROID_INSTALL.md, PHASE62.md, TEST_REPORT.md e validation/phase62-* contêm instruções e evidências.

## Fase 6.1 · Ingestão

[Relatório e reprodução no Termux](PHASE61.md). Linux Cloud x86_64. Os 111 testes no Android se referem ao commit anterior, conforme o proprietário.

|Validação final|Resultado|
|---|---|
|venv/bin/python -W always::ResourceWarning -m pytest -q · Python 3.12.14, OpenSSL 3.5.8|[142 testes e 3 subtestes, 64,66 s](validation/phase61-full.txt)|
|Comando leve do relatório com /usr/bin/python3 · Python 3.13.5, OpenSSL 3.5.7|[122 testes, 39,603 s](validation/phase61-light.txt)|
|python -W error::ResourceWarning -m unittest tests.test_ingestion tests.test_phase6|25 testes aprovados, incluídos nas suítes|
|tools/mobile_smoke.py|[Chromium 360 px, HTTPS, PAUSE, emergência e continuidade](validation/phase61-mobile.txt)|
|Ruff e node --check practice/app.js|Sem erros|

Não houve ResourceWarning nas saídas finais. O tráfego público e o Android físico continuam pendentes. Os replays não demonstram desempenho econômico.

## Fase 6 · Validação final em Linux Cloud

[Arquitetura, escopo e procedimentos no Termux](PHASE6.md). Todos os testes físicos relatados pelo proprietário se referem a versões anteriores. Não testamos a F6 em ARM64, Python 3.14.11 ou OpenSSL 4.1.1.

|Execução|Resultado|
|---|---|
|`venv/bin/python -W always::ResourceWarning -m pytest -q` · Python 3.12.14 · OpenSSL 3.5.8|[131 testes e 3 subtestes em 64,01 s](validation/phase6-full.txt)|
|Suíte leve com /usr/bin/python3 · Python 3.13.5 · OpenSSL 3.5.7|[111 testes em 38,273 s](validation/phase6-light.txt)|
|`python -W always::ResourceWarning tools/mobile_smoke.py IP_PRIVADO` · Chromium, 360 px|[Aba Agentes autenticada em PAUSE, controles, emergência e duas decisões após fechamento do navegador](validation/phase6-mobile.txt). IP omitido.|
|`python -m unittest tests.test_phase6`|14 testes sintéticos aprovados, incluídos nas duas suítes|
|`node --check practice/app.js` e Ruff nos arquivos Python alterados|Sem erros|

Comando leve executado

```sh
/usr/bin/python3 -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6
```

Os replays testam os sete símbolos, reconexão, troca de contrato sem abrir novo socket, fila cheia, HTTP, relógio, ociosidade, falha externa, divergência, fluxo, candles e ordenação. O teste de ponta a ponta usa 230 mercados sintéticos com rótulos artificiais no formato oficial em banco descartável. Treina a partir do SQLite, combina, valida o intervalo, propõe, aguarda livro posterior, executa e repete o evento sem duplicar. Confere isolamento da carteira principal, pareamento após resolução, KILL e integridade SQLite. Outros testes verificam abstenção, purga temporal e passagem pelo motor. Essas frequências artificiais não medem vantagem em mercado. A regressão cobre recuperação, concorrência, ausência de os.link, HTTPS, watchdog, limites, contabilidade e vendas. Não houve ordem enviada ou migração do banco pessoal.

[Metadados de sete mercados](validation/phase6-public.json) obtidos por GET no ambiente. [Três sondagens](validation/phase6-probes.json) de dez segundos cada em venv com websockets 15.0.1 e marcador temporário. Resumo dos campos de estado e contadores de `tools/phase6_probe.py`. Houve bloqueio do proxy, inclusive nos testes diretos com HTTP 403. Nenhum negócio recebido. Custos de CPU registrados nessas tentativas não medem a carga de ingestão ativa. Não há ensaio de duração prolongada em rede funcional ou histórico F6 rotulado real.

Arquivos desta entrega

- Dados e modelos em practice/feeds.py, practice/stream.py e practice/experts.py.
- Motor e pesquisa em practice/engine.py, practice/lab.py, practice/adaptive.py, practice/paper.py, practice/ledger.py, practice/metrics.py e practice/research.py.
- Interface em practice/web.py e practice/app.js.
- Diagnóstico e testes em tests/test_phase6.py, tests/test_server.py, tools/phase6_probe.py e tools/mobile_smoke.py.
- Documentação em README.md, ANDROID_INSTALL.md, PHASE6.md, TEST_REPORT.md e os cinco artefatos validation/phase6-* acima.

## Fase 5 • Política de limite com EV conservador

[Auditoria, fontes e restrições](PHASE5.md). Validação em Linux Cloud x86_64. Não houve execução desta fase no Android físico. A aprovação anterior de 82 testes no aparelho foi informada pelo proprietário para o commit 1221583.

|Comando|Resultado final|
|---|---|
|venv/bin/python -W always::ResourceWarning -m pytest -q, CPython 3.12.14|[117 testes e 3 subtestes passaram em 63,79 s](validation/phase5-full.txt)|
|Suíte leve abaixo, CPython 3.13.5|[97 testes em 38,796 s](validation/phase5-light.txt)|
|python -W always::ResourceWarning tools/mobile_smoke.py IP_PRIVADO, Chromium Linux a 360 px|[Login, abas, laboratório, controles, emergência, sessão e novas decisões após fechar navegador](validation/phase5-mobile.txt)|
|python -I -S tools/phase5_public.py|[Metadados de sete mercados, 14 livros em uma janela](validation/phase5-books.json)|

```sh
python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes
```

A suíte leve inclui os 82 testes anteriores, cinco testes de cotações e dez testes novos. A suíte completa contém a leve. Sem ResourceWarning nas execuções finais. Os testes de subprocesso continuam simulando a ausência de os.link. Nenhuma ordem externa foi enviada.

O antigo teste de integração esperava uma compra após quatro cotações sem previsão validada. Agora exige o sinal legado UP, abstenção principal e zero ordens. O novo teste integrado F5 usa histórico sintético explicitamente separado, valida reserva e preenchimento, carteira independente, venda parcial, recuperação e consistência do histórico. O teste de Kelly conserva a verificação do teto US$ 1 quando configurado e cobre também o novo perfil. A primeira execução completa revelou uma etapa de risco desnecessária no modo PAUSE. A correção preservou o teste de telemetria original. O diagnóstico de aquecimento do histórico também foi restaurado.

Os testes novos incluem identificador de janela, mínimos variáveis e monetário local, grade, arredondamento de taxas, preço superior a 0,65, lado DOWN, informação futura, falta de amostra, reversão e veto sem vantagem. Não comprovam lucro nem mínimas da bolsa em modalidades sem documentação confirmada.

## Fase 4.1.1 • Publicação da chave no Termux

[Resultados registrados](validation/phase411.txt) · [Atualização do servidor](ANDROID_INSTALL.md)

Na Cloud Linux x86_64, uma cópia descartável de 2dcfd53 com os.link removido durante a importação de practice.health reproduziu os 14 erros e uma falha em 75 testes. A injeção também atingiu processos isolados. Treze erros vieram da chamada indisponível, outro foi o boot que terminou com código 1. O supervisor também encerrou em Probe antes de criar o worker. A espera por LISTENER_RECOVERED expirou sem sequer começar o ensaio de recuperação. Após a correção não apareceu falha independente nos dois testes, executados separadamente e dentro das suítes. Os limites operacionais do watchdog permanecem intactos.

### Protocolo e compatibilidade

Todos os chamadores de health.key usam flock exclusivo no mesmo health.key.lock permanente, com limite de 5 s. O descritor fecha ao sair ou com a morte do processo. Nenhuma rotina remove a trava. O arquivo publicado tem 32 bytes e modo 0600. O leitor rejeita links, arquivos especiais e tamanhos inválidos. Permissões excessivas são corrigidas sem trocar os bytes. Só a ausência da chave autoriza criar uma nova.

Sob a trava, a rotina descarta apenas o temporário reservado .health.key.tmp abandonado. Escreve em arquivo exclusivo no mesmo diretório, sincroniza os dados, verifica novamente o destino, publica por os.replace e sincroniza o diretório. Uma queda antes da publicação deixa no máximo o temporário. Após a troca, os próximos leitores usam a chave já publicada. A garantia de exclusão depende de todos os escritores usarem a trava e do armazenamento privado local. Não manipule o perfil durante a execução.

A revisão das chamadas nativas da Fase 4.1 em health, web, engine, lab, service e testes não encontrou outra dependência obrigatória de hard links. Foram revisados sinais, espera e encerramento de filhos, flock, relógios, sockets, TLS e operações de arquivo. O instalador valida sinais, SO_ACCEPTCONN, SHUT_RDWR e VERIFY_X509_STRICT e exercita o protocolo real em perfil temporário. os.symlink é opcional para montar um teste de recusa de link simbólico. O código de produção não depende dele. Não há alteração de banco, certificados, sessões, modelos ou parâmetros financeiros. A compatibilidade da compilação Android concreta depende do reteste no aparelho.

### Execuções finais

|Ensaio Cloud|Resultado|
|---|---|
|Boot, queda, retorno e emergência isolados sem os.link nos filhos|1 passou em 7,745 s|
|HTTPS bloqueado seguido de motor travado, isolado sem os.link nos filhos|1 passou em 17,575 s|
|Suíte leve CPython 3.13.5, OpenSSL 3.5.7|82 passaram em 38,074 s|
|Mesma suíte sem os.link também no processo principal|82 passaram em 38,401 s|
|venv/bin/python -W always::ResourceWarning -m pytest -q, CPython 3.12.14, OpenSSL 3.5.8|107 testes e 3 subtestes passaram em 64,84 s|

As execuções se sobrepõem. Não houve ResourceWarning nos resultados finais. Uma primeira chamada paralela das duas suítes leves partiu do diretório pai e não importou tests. As duas foram executadas novamente na raiz do repositório. Os testes de supervisor usam cópias locais do pacote com a remoção de os.link antes do carregamento de health, inclusive em filhos -I -S. A suíte final verifica também três status simultâneos. Os sete novos testes cobrem seis processos concorrentes, 30 consultas em threads, interrupções reais por os._exit de ambos os lados da troca atômica, permissões, recusa de arquivos inválidos e falha de fsync.

Para repetir na Cloud a simulação com a função ausente no processo principal, execute na raiz com um Python que possua os.link.

```sh
python -W always::ResourceWarning -c 'import os,unittest; del os.link; unittest.main(module=None)' tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key
```

Android ARM64, Python 3.14.11 e OpenSSL 4.1.1 são o ambiente informado do incidente. Não houve validação física desta correção.

## Fase 4.1 • Resiliência operacional

[Diagnóstico, tempos e limites](PHASE41.md). Ensaios em Linux x86_64 na Cloud, com perfis temporários e sem uso de fundos. Nenhum teste desta fase foi realizado nos celulares.

|Execução|Resultado final|
|---|---|
|CPython 3.12.14, ssl OpenSSL 3.5.8, `venv/bin/python -W always::ResourceWarning -m pytest -q`|[100 testes e 3 subtestes passaram em 64,11 s](validation/phase41-pytest.txt)|
|CPython 3.13.5, ssl OpenSSL 3.5.7, suíte padrão Termux pelo comando abaixo|[75 testes passaram em 37,532 s](validation/phase41-light.txt)|
|Chromium Linux, perfil de 360 × 780, IPv4 privado e CA temporária, `python -W always::ResourceWarning tools/mobile_smoke.py IP_PRIVADO`|Login, controles, emergência, recarga, pausa, retorno da sessão e logout passaram. Três novas decisões registradas após fechar o navegador.|
|Supervisor real com perfil descartável no IP privado da Cloud e porta 8501|Start, WATCH_OK, status autenticado com HTTPS em 3 ms em uma leitura, motor em STOP, stop voluntário confirmado. A latência é local e não caracteriza o Android.|
|Ruff check nos seis arquivos Python da alteração, git diff --check|Sem erros.|

```sh
python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience
```

As duas suítes se sobrepõem. Nenhum ResourceWarning foi emitido nas execuções finais. A mensagem sobre run.py sem argumentos vem do teste de recusa de --live. A execução anterior passou em 64,36 s e 37,243 s. O download adicional de CPython 3.14.10 via uv retornou HTTP 403. Python 3.14.11, OpenSSL 4.1.1, Termux ARM64, suspensão física, DHCP real, consumo de bateria e acesso entre aparelhos permanecem para validação.

### Reproduções em tests/test_resilience.py

- `test_closed_port_live_run_and_wifi_return` fecha o socket em RUN, observa falha de conexão e avanço do motor, simula ausência do IP e verifica recuperação com mesma thread, sessão web, sessão do motor e exclusão mútua.
- `test_private_probe`, `test_tls_handshake_deadline` e `test_saturation_slow_tls_and_drain` verificam assinatura, recusa sem chave, TLS estrito, prazo de handshake, 16 conexões lentas e liberação de recursos.
- `test_pending_fill_and_kill` preserva UNKNOWN na troca de interface e verifica um único fill, integridade do SQLite, PAUSE e emergência após dois reinícios.
- `test_lab_and_market_progress` e `test_outage_not_an_engine_stall` usam dados controlados, mercado fechado e timeouts externos. Confirmam progresso por componente e ausência de reinício por falta de cotação.
- `test_limits_suspend_and_recovery` testa os contadores, limite temporal, salto de relógio e retorno de rede. `test_unresponsive_subprocess` suspende um filho de teste e verifica escalada para SIGKILL.
- `test_live_supervisor_hung_http_then_engine` usa processos reais com código de falha apenas na cópia temporária. Na primeira tentativa, sondas de 2 s iniciadas com intervalo de 1 s mantiveram uma requisição de 2,3 s presa durante a drenagem. O processo escalou a recuperação e falhou a expectativa de troca isolada. O ensaio final mantém a proporção dos prazos de produção com intervalo de 1 s, timeout de 0,4 s e bloqueio de 0,6 s. Verifica recuperação do HTTPS sem outro motor. Depois bloqueia o ciclo por 60 s, reduz o limiar de detecção para 3 s, observa HTTPS disponível, falha no encerramento, novo PID, confirmação de serviço e parada voluntária. Os prazos de produção são 5, 2 e 90 s, respectivamente para intervalo, timeout e motor.
- Os testes anteriores de supervisor também exercitam quedas do filho, KILL persistente, rejeição de RUN, boot bloqueado após stop e integridade das sessões. Nenhum ensaio identifica retrospectivamente a origem física do erro 111.

## Correção de compatibilidade TLS e SQLite da Fase 4

[Reprodução, ambiente, correção e instruções](ANDROID_TLS_FIX.md). A suíte leve original de 62 testes reproduziu quatro erros e uma falha com um certificado sem AKI. Após a correção, 65 testes leves passaram em cada um dos dois interpretadores Linux, sem avisos de conexão SQLite. A suíte completa passou com 90 testes e três subtestes. A combinação física Python 3.14.11 e OpenSSL 4.1.1 aguarda reteste no aparelho. As seções seguintes são históricas.

## Fase 4 • pesquisa prospectiva

Base 97b726b, Linux x86_64 e CPython 3.12.14. A suíte de referência antes das edições passou com 70 testes e 3 subtestes em 40,22 s. O [relatório técnico](PHASE4.md) detalha os filtros e a separação das carteiras.

|Verificação|Resultado observado|
|---|---|
|python -m unittest tests.test_phase4|17 testes novos passaram|
|python -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4|62 testes leves passaram em 13,390 s|
|venv/bin/python -m pytest -q|87 testes e 3 subtestes passaram em 40,70 s e em nova execução em 41,57 s|
|venv/bin/python tools/ws_replay.py|WebSocket em loopback com websockets 15.0.1. Desconexão forçada, reconexão, nova assinatura, evento e expiração passaram|
|python tools/mobile_smoke.py com IP privado da máquina|Chromium 360 px com HTTPS. Abas, controles, emergência, reabertura e logout passaram. Três decisões novas durante o fechamento do navegador|
|python -I -S tools/phase4_probe.py 74|[365,724 s, revisão intermediária](evidence/phase4/http-74.json). 28 amostras em sete ativos, 41 sondagens concluídas, média de processamento do ciclo 0,794 s e máximo 2,959 s|
|python -I -S tools/phase4_probe.py 22|[105,607 s, integração final](evidence/phase4/http-22.json). 6 amostras em seis ativos, 11 sondagens concluídas, média de processamento do ciclo 0,762 s e máximo 1,399 s|

Os ensaios HTTP usaram bancos novos independentes e consultas aos sete ativos. O ciclo tinha alvo de cinco segundos. As durações incluem as esperas, as médias de processamento as excluem. Nenhuma ordem de prática ou pesquisa foi enviada ao simulador nos dois ensaios. Integridade ok em ambos. Não houve evento LAB_VETO por erro interno. Os vetos normais dos livros e do mercado continuam registrados nos arquivos. A execução longa começou antes da integração do relatório comparativo, da correlação empírica e das verificações adicionais de controle. A segunda inclui phase4 em metrics e registrou zero previsões treinadas. Os tempos não medem a capacidade de um telefone. As execuções se sobrepuseram parcialmente.

Os testes reproduzíveis usam dados sintéticos separados dos bancos de uso. Cobrem candles causais, ausência de dados, trades duplicados, rejeição de token e tempo incorretos, treino real de dois algoritmos em fixtures, expurgo temporal, margens, tamanho mínimo, exposição, correlação, trava de emergência, quatro tentativas concorrentes, expiração, retomada, compras e vendas parciais, veto de saída, liquidação, métricas, atualização por evento e reconexão. Um cenário treinou com 190 linhas sintéticas e confirmou uma reserva acima de US$ 1 apenas em lab_orders. Isso verifica funcionamento do código, sem demonstrar rentabilidade.

Não foram testados em hardware Android o custo térmico, a autonomia ou o pacote opcional. Os hosts externos de streaming estavam bloqueados pelo proxy. A amostra pública não permite avaliar lucro, vantagem, calibração, qualidade dos preenchimentos ou desempenho de alta frequência.

## Fase 3.1 • servidor Android

Linux Cloud x86_64 com Python 3.12.14, OpenSSL 3.5.7 e diretórios pessoais temporários. O banco físico do usuário não foi acessado. [Relatório e limites](PHASE31.md).

|Verificação|Resultado|
|---|---|
|venv/bin/python -m pytest -q|70 testes e três subtestes passaram em 40,23 s|
|python -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server|45 testes passaram em 13,158 s|
|python tools/mobile_smoke.py com IP privado da máquina|Chromium 360 × 780, CA confiável em perfil temporário, login HTTPS, abas, configuração, pesquisa, emergência após recarga, pausa, encerramento e logout aprovados|
|Fechamento do navegador|Três novas decisões registradas e heartbeat avançou com Chromium fechado em PAUSE. Mesmo perfil reabriu autenticado|
|Certificados|openssl verify -x509_strict aprovado. CA desconhecida e HTTP simples recusados|
|Resiliência|SIGKILL no filho com estado RUN resultou em PAUSE. Segundo SIGKILL preservou KILL. SIGTERM no supervisor seguido de novo boot conservou KILL. Stop voluntário bloqueou boot. PRAGMA integrity_check retornou ok|

tests/test_server.py cobre falta de login, Host, origem, CSRF, revogação, expiração forçada pelo registro de teste, persistência real do cookie após reinício do processo, limite de tentativas, falso cabeçalho de encaminhamento, distinção de FAIL_SAFE, bloqueio de segunda instância, exportação somente da CA e geração do script de boot. O ensaio de supervisão usa uma cópia descartável com porta livre em vez de 8501. O teste do navegador usa 8501. O teste de origem existente passou a usar uma sessão e token válidos para isolar o motivo da recusa.

Durante a implementação o Chromium devolveu origem nula no formulário com política no-referrer. A política passou a same-origin sem aceitar origem nula. A recusa antes da leitura do corpo também podia encerrar a conexão sem entregar a resposta. A versão final lê até 4096 bytes antes da decisão. Os testes foram repetidos.

Acesso de um segundo aparelho físico, instalação da CA no Android e execução pelo Termux:Boot após reiniciar o aparelho permanecem sem confirmação. Os resultados abaixo são históricos.

## Versões anteriores

Ambiente Linux Cloud, CPython 3.12.14. Nenhum teste com conta, assinatura, transação, POST financeiro ou fundo real. O POST da interface só envia controles para o servidor HTTP local.

## Suíte automatizada executada

|Executor|Resultado observado|
|---|---|
|venv restaurado, python -m pytest -q|[44 aprovados e 3 subtestes em 28,22 s](validation/pytest-restored.txt)|
|venv novo com requirements-dev.txt, python -m pytest -q|[44 aprovados, 3 subtestes e 4 avisos em 28,15 s](validation/pytest-clean.txt)|
|python -m unittest tests.test_market tests.test_ledger tests.test_integrated|24 testes V2 aprovados em 1,133 s, apenas biblioteca padrão|
|python tools/mobile_smoke.py|Chromium headless 360×780. Navegação pelas seis abas, ausência de overflow horizontal da página, validação de teto, seleção ETH, emergência após reload, reset, início, pausa e encerramento. Sem erro JS detectado.|

Os três subtestes pertencem a um dos 44 testes. Os dois ambientes executam a mesma coleção. Avisos do ambiente novo vieram de Typer/Click e Nautilus/NumPy. Os 7 testes originais em tests/test_release.py foram preservados. A suíte inclui 13 diagnósticos assíncronos legados e 24 testes da V2. O hook exige True para os antigos diagnósticos. Fixtures em conftest.py substituem I/O de rede em dois testes antigos de ingestão e WebSocket. O teste do cliente autenticado removido passou a verificar contrato público em fixture. O teste de risco usa entrada 1 e mantém rejeição de valor excessivo. Entry points Typer deixaram de ser coletados como testes. O teste de divergência lê o campo disponível spot_momentum.

Os scripts exploratórios test.py e data_sources/test.py continuam fora do padrão de coleta do pytest. Não foram usados como prova de acesso a Coinbase, Binance, fontes de notícias ou Solana. A V2 não depende deles. O replay de audit/ exige o commit antigo. Não executar no checkout V2.

## Reprodução em Linux

```sh
bash install.sh
python3 -m unittest tests.test_market tests.test_ledger tests.test_integrated
uv venv --python 3.12 /tmp/poly-dev
uv pip install --python /tmp/poly-dev/bin/python -r requirements-dev.txt
/tmp/poly-dev/bin/python -m pytest -q
python3 -I -S tools/soak.py 24
```

Para o diagnóstico opcional do navegador usar Python com Playwright instalado, Chromium em /usr/bin/chromium e a porta 8501 livre. O teste usa HOME temporário. O código de desenvolvimento não exige Playwright para o pytest. O ensaio soak cria SQLite em pasta temporária e informa o caminho no stderr. Duração varia com a rede. Ler os resultados em vez de assumir que uma janela deve gerar operação.

## Ensaios públicos

Gamma retornou contratos aceitando ordens para BTC, ETH, SOL, XRP, DOGE, HYPE e BNB. A janela 1797834300 teve consultas bem-sucedidas de ambos os livros para todos. Foram observados coeficientes Gamma distintos, incluindo 0,05 e 0,01. Não garantir disponibilidade futura. O endpoint CLOB retornou closed e um token UP vencedor no contrato histórico btc-updown-5m-1797830700.

1. [36 ciclos, 318,46 s](validation/public-soak.txt), sete ativos, pausa de 8 s entre ciclos. Duas compras simuladas preenchidas, HYPE e ETH. Zero resultados oficiais no encerramento desse processo. SQLite integrity_check ok. Reabertura do mesmo arquivo em STOP permitiu consultar vencedores sem abrir nova posição. [Conferência posterior](validation/recovery.txt) mostra quantidades em milionésimos e valores em microdólares. O preenchimento é simulado. O rótulo de vencedor vem do endpoint público oficial.
2. [24 ciclos, 210,29 s](validation/public-final.txt), sete ativos, sem ordens. Predominaram divergência Gamma/CLOB, spread alto, falta de livro válido e abstenção por falta de confirmação. SQLite integrity_check ok. O primeiro ensaio antecede a validação independente adicional e o estimador temporal. O segundo inclui ambos e antecede os ajustes finais de retenção da telemetria e verificação de consistência na recuperação. A suíte final foi executada após esses ajustes.

Os intervalos acima medem tempo monotônico entre o início do primeiro ciclo e a saída do último em processos distintos. Um ensaio preliminar foi interrompido durante correções do replay e não entra nessas durações. O laboratório detectou e corrigiu divisão inicial em float, uso incorreto do token do livro como função, import legado da configuração da interface e coleta acidental do script opcional Playwright. Os resultados não constituem ensaio de 24 horas nem amostra estatística de retorno.

## Cobertura e pendências

[Mapa por achado](IMPLEMENTATION_REPORT.md). A cobertura inclui leitor de resultados, cancelamento antes do ACK, parcial com cancelamento do saldo, duplicidade, reabertura de banco, custo adulterado, limite de preço em vários níveis, lock, reserva concorrente, falha de API, indisponibilidade de probabilidade e isolamento temporal. Testes sintéticos de timeout exercitam recibo durável e aplicação idempotente. Sem prova de crash em todos os pontos, falha física de disco, sincronismo entre aparelhos, instalações Windows/ARM64 ou equivalência a uma corretora. O motor não usa serviços privados.

## Revisão após teste físico no Android

No ambiente restaurado, a suíte geral passou com 49 testes e 3 subtestes em 27,97 s. Chromium em 360×780 também verificou a visualização de rejeição atual e histórica em banco descartável. A [investigação](ANDROID_DIAGNOSTICS.md) contém critérios, dados públicos e limites de reprodução em Linux. O feedback sobre Python 3.14.11 no aparelho corresponde à versão anterior.

## Fase 3 • 21/12/2026 UTC

Base f1a8172 antes das edições, 49 testes e 3 subtestes em 28,89 s. Linux Cloud x86_64, Python 3.12.14. Todos os bancos de teste foram descartáveis.

|Execução|Evidência desta revisão|
|---|---|
|venv/bin/python -m pytest -q|64 testes e 3 subtestes passaram em 28,49 s|
|python -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3|39 passaram em 1,666 s|
|python tools/mobile_smoke.py|Chromium 360 px, abas, controles, nova opção persistida, /research, rejeições e emergência após recarregar passaram|
|python tools/soak.py 15|127,65 s na revisão intermediária, sete ativos, pausa explícita de 8 s entre ciclos, nenhuma intenção, integridade ok|
|python -I -S tools/phase3_probe.py 30|[145,77 s e 210 leituras](evidence/phase3/http-30.json), média 640,24 ms por ativo, uma compra simulada ETH com preenchimento ainda sem resolução. Nove mercados amostrados, um rótulo oficial, oito pendentes. Revisão anterior ao ajuste de manutenção e reconciliação.|
|python -I -S tools/phase3_probe.py 12|[55,65 s e 84 leituras](evidence/phase3/http-12.json), média 564,23 ms por ativo, cinco mercados pendentes, zero ordens. Código final.|

As últimas duas execuções usaram ciclo alvo de 5 s, sete ativos, HTTP público, integridade ok e bases separadas. Houve vetos por spread, tempo, lado vazio e confirmação de preço. As leituras incluem tentativas vetadas. A duração inclui os intervalos entre ciclos. Estatísticas calculadas em amostra mínima não estimam desempenho futuro. Nenhuma venda antecipada ocorreu nesses ensaios. As vendas foram reproduzidas em testes controlados com previsões e profundidade sintéticas.

Os 15 casos novos em tests/test_phase3.py cobrem as duas observações do telefone, mínimo, custo e veto, cronologia, rótulos sem compra, aceleração, fontes históricas, migração, stake, execução pelo motor, saídas total e parcial, quatro concorrentes, bloqueios, reinício e corrupção de recibo. Durante o desenvolvimento os testes detectaram sintaxe SQL inválida em relatório e depois na manutenção, que acionou KILL. Ambos foram corrigidos e os testes repetidos. Uma fixture de reversão tinha pressão compradora e foi vetada corretamente. O teste foi ajustado para apresentar a pressão vendedora pretendida.

Limites de acesso, regras de amostragem e fontes em [PHASE3.md](PHASE3.md). Sem ensaio local desta atualização em Termux 3.14.11, sem acesso ao banco físico, sem teste de WebSocket e sem execução financeira.
