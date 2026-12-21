# Relatório de implementação · prática local

A linha V2 substitui a arquitetura de execução do commit de auditoria 03fea3a. O histórico anterior e os documentos em audit/ permanecem disponíveis. Não há adaptador real, carteira, resgate ou infraestrutura de negociação nesta versão. Os estados registrados são do simulador. “Coberto” aqui significa que o comportamento especificado foi exercitado na prática dentro do escopo indicado.

## Módulos e decisões

A e B isolam o processo e a suíte legada. run.py aceita apenas o interpretador isolado com site desabilitado. O caminho de produção anterior foi retirado. O registro de ativos, ideias de momentum, pressão no livro, validação de magnitude e identificação por slug foram retomados com testes. O classificador antigo, limiares contrários, pesos arbitrários, paper aleatório e Martingale não controlam novas decisões. Não há fallback para outra estratégia.

C consulta Gamma por slug exato. O prefixo vem da lista permitida e o relógio define o bucket UTC de 300 s. O contrato deve estar aberto para ordens, usar livro e ter dois rótulos compatíveis. São consultados os livros dos dois tokens. A estratégia rejeita defasagem superior a 8 s, adiantamento acima de 1 s, diferença entre livros acima de 4 s, par incoerente, spread excessivo e divergência absoluta Gamma/CLOB acima de 0,20. Gamma pode atualizar com atraso. O sistema prefere perder a oportunidade. A divergência é entre duas interfaces da mesma plataforma. Não há segunda bolsa independente.

D e E usam uma transação SQLite BEGIN IMMEDIATE para validar modo, versão da configuração, identidade, stake, saldo, pior perda e posição simultânea, gravar intenção e reservar o orçamento. Ordens por UUID, unicidade por ativo e janela e também condição. Estado da posição vem de fills, valor reservado vem da ordem aberta. O journal registra os eventos, e não há novo POST a reprocessar. O simulador relê o lado escolhido após 250 ms mais latência HTTP. Um recibo IOC agrega os níveis permitidos. O estado UNKNOWN é injetável em diagnóstico quando há recibo persistido sem aplicação. Uma interrupção sem recibo cancela a reserva na reabertura. Aplicar isso a uma corretora externa seria incorreto.

F exige condição, slug, identidades de ambos os tokens, encerramento e exatamente um winner no CLOB após o fim da janela. Os recibos de execução e a resolução têm chaves únicas. Não se contabiliza prêmio sem quantidade. O custo usou preço vezes quantidade mais taxa estimada de tomador por cota igual a taxa Gamma vezes p vezes (1−p), com expoente 1. Cada parcela é arredondada conservadoramente para microdólares. Quantidade em milionésimos. Só se aceita expoente suportado ou mercado sem taxa. O algoritmo não modela prioridade na fila, impacto de outras ordens, regras mínimas de cada venue, rebates, estornos ou pagamento excepcional. Frações virtuais de US$ 1 não provam que uma ordem real desse valor seria aceita.

G mede movimento do midpoint UP nos últimos 60 s, volatilidade RMS e volume nos três níveis de cada lado, verifica concordância de direção com pressão e emite ABSTER se faltar evidência. A pressão é oferta publicada, não fluxo agressor observado. Exige pelo menos três amostras prévias. Uma segunda verificação recalcula sinal direcional e preço antes de reservar. A política é injetável no replay. A entrada padrão é exploratória, sem probabilidade de lucro presumida.

practice/evaluation.py usa somente rótulos já disponíveis para o mesmo ativo e lado, com preço limite em faixa de ±0,05. Se houver ao menos 80 casos anteriores válidos após expurgo e outros 40 para validação, calcula frequência, intervalo de Wilson e EV por cota ao preço limite. Bloqueia se os intervalos não se sobrepõem ou o menor limite inferior não cobre o custo. Sem amostra, mostra EV indisponível e permite prática exploratória. Não é um modelo calibrado. O histórico de ordens executadas tem viés de seleção e pode reunir parâmetros diferentes. Os sinais futuros ficam fora do treino até resolução. Qualquer estudo econômico precisa de amostra temporal independente e controle de versões.

H substitui Streamlit por servidor local e painel responsivo. A interface consulta projeções do banco. O processo usa um laço de aquisição, até oito threads de I/O, heartbeat e registro de ciclos. Falhas de fonte geram bloqueio e nova leitura no ciclo seguinte. Falhas graves no laço tentam persistir KILL e interrompem o worker. I e J cobrem instalação, validação e entrega.

## Matriz dos 18 achados

Caminhos relativos a practice/ salvo indicação contrária. Métodos test_* identificam a evidência executável em tests/test_market.py, test_ledger.py e test_integrated.py. Ver [relatório de testes](TEST_REPORT.md).

|ID|Correção e arquivos|Evidência|Estado e limite restante|
|---|---|---|---|
|01|run.py, web.py, risk.py, remoção de Redis, clientes reais e execução por flags|test_isolation, test_bad_config, mobile_smoke com LIVE=1|Isolado no executável V2. Não é sandbox contra código local malicioso.|
|02|market.py e strategy.py validam rótulo, token, condição e janela sem fallback|test_mapping, test_stale_or_crossed, test_independent_gate|Coberto. Depende de metadados públicos consistentes.|
|03|ledger.Intent congelado com orçamento inteiro e cap por ordem|test_identity_and_budget, test_race|Coberto. Nenhuma variável de ambiente transporta valor.|
|04|ledger.py e settlement.py separam ACK, fill, parcial, cancelamento e resultado|test_reject, test_duplicate_partial, test_engine|Coberto localmente. Sem WS privado.|
|05|Removido patch_market_orders. Recibo único antes da reconciliação em ledger.py|test_timeout, test_out_of_order|Reenvio financeiro eliminado. Timeout externo não simulado como aceitação real.|
|06|market.winner e settlement.settle exigem vencedor oficial|test_no_price_resolution, test_official_only, consultas BTC e HYPE|Coberto para desfecho binário simples. Indeterminado continua pendente.|
|07|ledger.recover, banco persistente e posições por ID|test_timeout, test_cancel_uncommitted_after_restart, test_corrupt_cost_stops_recovery|Coberto com reabertura real do arquivo. Sem réplica remota.|
|08|risk.py centraliza reservas, orçamento e limites em transação|test_race, test_per_asset_and_max_slots|Coberto por arquivo SQLite local. Não agrega aparelhos independentes.|
|09|risk.config impede base acima do teto. Escalada retirada|test_bad_config, test_identity_and_budget|Eliminado na V2. Não há Martingale experimental.|
|10|web.start_server adquire trava no diretório de dados antes da recuperação|test_lock_server_and_cross_origin|Coberto no Linux. Android e Windows não exercitados fisicamente.|
|11|strategy.py, ledger.levels e engine.py limitam preço e fazem nova consulta|test_mixed_levels_price_cap, test_reject, test_expiry|Coberto no simulador por snapshots. Não reproduz fila.|
|12|risk.money e validate recusam não finitos, negativos e perdas potenciais acima do limite|test_bad_config, test_official_only, test_per_asset_and_max_slots|Coberto. Perdas brutas diárias em UTC.|
|13|settlement.stats e web.snapshot exibem PnL de fills liquidados, sem logs legados|test_engine, test_official_only|Coberto. Curva realizada sem marcação a mercado.|
|14|replay.py e strategy.py usam livros observados ou fixtures determinísticas|test_determinism, test_temporal_validation|Coberto em replay por contrato. Não há backtest de rentabilidade.|
|15|engine.py faz leitura por ativo sem intervalo global de envio. Locks só no banco|test_race e ensaios públicos de sete ativos|Contenção reduzida. Um ciclo ainda espera a leitura mais lenta.|
|16|Removidos auto-redeem e cliente v1. Liquidação usa apenas CLOB público|test_isolation, test_official_only e inspeção da árvore|Caminho incompatível retirado. Não implementado resgate Data API v2.|
|17|engine.scan recusa fonte falha e descarta amostras inválidas. Reconsulta no próximo ciclo|test_failure e test_engine|Coberto. Pode haver períodos sem operação.|
|18|conftest.py, requirements-dev.txt, core/*/test_*.py e execution/test_execution.py adaptados|pytest geral e ambiente limpo|Coleta corrigida. Testes de rede legados usam mocks. Cliente autenticado retirado.|

## Seis hipóteses investigadas

1. Troca de callback em voo eliminada com a remoção dos patches. Os callbacks financeiros inexistem. test_timeout exercita reentrada sem efeito duplicado.
2. IDs por milissegundo substituídos por UUID e restrições no banco. test_race usa o mesmo instante para ativos diferentes. test_duplicate_partial repete a chave.
3. Gatilhos de resgate concorrentes removidos. test_official_only chama duas vezes a liquidação e observa uma gravação. Não foi acionado relayer.
4. Removido supervisor com reinício automático. O painel altera estado durável. test_kill e tools/mobile_smoke.py verificam parada. Reinício após SIGKILL em aparelhos físicos permanece aberto.
5. .env deixou de ser rastreado na branch. Não há editor de credenciais. As referências e o histórico Git antigos permanecem intactos. Não foi inspecionado conteúdo privado.
6. Filtros de relatórios privados retirados. Logs de falhas e decisões vão para SQLite. test_engine injeta timeout, observa desconexão e posterior recuperação. Não há validação de WebSocket privado.
