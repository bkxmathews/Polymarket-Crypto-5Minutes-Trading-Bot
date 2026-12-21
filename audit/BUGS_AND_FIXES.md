# C. Defeitos e riscos confirmados

P0 bloqueia operação financeira. P1 compromete integridade ou disponibilidade. P2 prejudica diagnóstico e evolução. **R** indica reprodução sintética em [observed.txt](observed.txt), **I** inspeção direta e **HTTP** consulta pública. As consequências financeiras são possibilidades. Cada correção abaixo é proposta para a próxima etapa.

## P0 | Isolamento e identidade

**01 · R/I · Prática pode mudar de modo.** bot.py:1412–1432, 3493–3528, 3534–3539, 3783–3796 e redis_control.py:46. Só a string 1 é simulação quando há valor Redis. redis_invalid_simulation retornou False para texto inválido. A prática exige credenciais (practice_requires_keys) e instala cliente real. A chave compartilhada permite interferência entre processos. Construir um nó sem executor financeiro na prática, sem segredos, com modo imutável. Qualquer comando inválido deve suspender operações. Remover padrão real da função interna.

**02 · R · Contrato errado.** bot.py:_load_all_btc_instruments:1655–1671 atribui direção pela ordem do cache. inverted_cache escolheu Down como YES com entrada invertida. _predictor_try_scheduled_submits:1359–1378 e :2850–2875 fabricam alvo com ID corrente. _place_real_order:3227–3244 também aceita NO anterior quando falta o solicitado (fallback). Pode comprar outro lado, horário ou ativo. Exigir correspondência única de condição, slug, intervalo, outcome e token pelos metadados. Rejeitar par incompleto ou ambíguo.

**03 · R · Stake compartilhada.** bot.py:2407,3257–3284 e patch_market_orders.py:71,277–299. O produtor escreve MARKET_BUY_USD em os.environ. O consumidor lê mais tarde ignorando a quantidade da ordem. delayed_read_first_amount e first_adapter_amount demonstram consumo de 8 para intenção de 1 sob interleaving controlado. Sem variável no carregamento, o fallback do patch é 1000, embora o fluxo usual escreva um valor antes. Passar valor imutável e moeda por ordem, validar limites imediatamente antes de assinar e falhar se ausente.

## P0 | Execução, reconciliação e resultados

**04 · R · Registro sem fill.** bot.py:3284–3296 retorna True no despacho local. :2415–2473 já avança agenda, escreve submit e guarda pendência sem ID. :3407–3453 apenas registra eventos ou retorna. before_fill, after_reject, after_denial, partial_unchanged e rejected_loss_pending_next comprovam a desconexão. Um fill de uma unidade a 0,45 não muda o nominal 4. Uma rejeição sem fill seguida de DOWN produz derrota e stake 2. A exceção síncrona, em contraste, devolve False. Introduzir livro de ordens por ID, fills únicos, custo, preço médio, taxas e quantidade restante. Cancelamento parcial preserva exposição preenchida. Zero executado nunca pontua.

**05 · R/I · Reenvio com resultado desconhecido.** patch_market_orders.py:107–122,134–225,324–339. O patch trata timeout como falta de liquidez, troca generate_order_rejected na instância e reassina. timeout_posts registrou first e second após timeout simulado. Padrão até oito tentativas externas, além do mecanismo do cliente. A primeira pode já ter sido aceita. Marcar UNKNOWN, consultar ordens, histórico e fills pela identidade original e bloquear reenvio até evidência conclusiva. Evitar trocar callbacks compartilhados.

**06 · R/I · Resultado prematuro.** bot.py:2480–2588,2649–2729. Gamma com closed=false e 0,96 produziu UP (unclosed). Último negócio 0,04 produziu DOWN (clob_open). inverted interpretou índice zero como UP mesmo com rótulo Down. Em timeout, vela de outra fonte ou spot do envio podem decidir. [Mercado consultado](market.json) especifica TWAP Chainlink de 60 s nas duas pontas e igualdade como Up. A tolerância local pode produzir FLAT. Persistir previsão separada, exigir liquidação oficial verificável por condição e token, incluindo invalidação ou pagamento especial. Ausência de confirmação mantém pendência. Não atualizar stake ou resgate por heurística.

**07 · R/I · Estado volátil.** bot.py:863,954–970,1033–1053,1287–1293,2090–2109,2632–2639,2701–2724,3617–3626. Há uma pendência por ativo. Só a mesma chave é bloqueada. overwritten substituiu uma anterior com intervalo liberado. missing_spot_pending descartou estado. restart_pending encontrou estratégia nova vazia. Reconciliação de início desligada por padrão. Salvar intenção e reserva antes de enviar, manter múltiplas pendências por ID, recuperar de eventos persistidos e reconciliar com venue antes de liberar a fila.

**08 · I/R · Limites fora do caminho principal.** bot.py:2376–2413 não chama validate_new_position. :3612,3781 desabilitam o risco Nautilus por padrão. Apenas a rota de tendência chama o validador em :3088. Não há ciclo de add/update/remove do RiskEngine em bot.py. execution/risk_engine.py:68–85 inicializa saldo sintético 1000, máximo individual 1, total 10, cinco posições, perda diária 5 e drawdown 15%. A consulta de colateral no patch não aplica esses limites. Centralizar reserva transacional por ativo e conta, incluindo ordens desconhecidas e parciais, taxas e pior perda. Bloquear se saldo estiver desatualizado.

**09 · R · Teto pode ser excedido.** bot.py:624–632,2122–2156 e easy_app/main.py:468–475. max(base,min(stake,teto)) produz 22 com teto 16 (cap16). A interface básica permite até 100. ladder após seis perdas e uma vitória foi 2,4,8,16,1,2,1. cap_continues confirmou que a perda de 16 chama o próximo agendamento e não ativa parada, apesar do comentário :2303. Uma sequência padrão perde nominalmente 31 por ciclo completo de cinco perdas. Pode repetir. Validar valores decimais finitos, positivos, base ≤ teto ≤ orçamento, impor parada cumulativa e tornar progressão opcional e desligada por padrão.

**10 · R · Instâncias concorrentes.** easy_app/process.py:81–111 verifica status antes de criar processo e só depois grava PID. parallel_starts obteve dois Popen simulados após barreira de leitura. Uma instância pode ficar fora do controle do painel. Adquirir lock exclusivo por conta antes de iniciar e mantê-lo no supervisor, com identidade de processo e comando idempotente.

**11 · I · Sem limite explícito de preço da estratégia.** bot.py:2411–2413,3254–3284 e patch_market_orders.py:287–304. Preço nominal 0,50 não vira limite vinculante. A ordem IOC usa cálculo do SDK sem orçamento explícito de slippage do bot. Decisões podem sobreviver a mudanças de livro. Exigir cotação recente, profundidade acumulada, preço máximo arredondado ao tick, taxas e prazo de validade em cada tentativa. Recusar se o adaptador não garantir o limite.

## P1 | Disponibilidade, risco e métricas

**12 · R · Fronteiras de risco.** execution/risk_engine.py:114–139. negative_allowed aceita -1. at_daily_limit permite entrada com PnL diário -5 e past_daily_limit bloqueia em -6. A comparação é estrita e não inclui a perda potencial. Rejeitar tamanhos inválidos e simular impacto na reserva antes de admitir. Testar igualdade e ultrapassagem.

**13 · R/I · Painel incoerente.** easy_app/stats.py:14–35,57–119 e bot.py:440–479. Cada submit continua pendente mesmo após resultado. FLAT soma derrota (flat_losses). O registro perde ativo, falta identificação de modo, sessão e execução. Logs de prática e produção podem se misturar. Projetar uma linha por ordem reconciliada com chave completa. Excluir ambíguos da taxa e exibir separadamente sinais, fills, posições e PnL.

**14 · R/I · Prática fabrica resultado.** bot.py:3126–3199. A tendência sorteia imediatamente variação com distribuição dependente do sinal, calcula retorno direcional e sobrescreve JSON da lista em memória. trend_paper com +5% forçado produziu WIN e paper_restart encontrou lista vazia. Não representa payoff binário. Usar replay com livro, taxas, liquidez e liquidação, persistir por evento e isolar simulação ilustrativa.

**15 · R/I · Ativos competem por uma janela.** bot.py:593–596,1200–1222,1329–1378,2073–2119,2418–2420. O intervalo global impede segundo ativo na mesma janela (multi_pending só BTC), embora stakes sejam separadas (separate). Avaliação mantém o lock de envio durante I/O, podendo atrasar outras decisões. O caminho :2819–2875 arma sem repetir a janela normal. Definir política explícita por ativo e global, mover I/O para fora do lock e revalidar tempo antes do envio.

**16 · HTTP/R · Resgate incompatível.** polymarket_auto_redeem.py:56,194–207,334–350. GET /positions devolveu 410. A função exige lista e só busca primeira página. wrapped_positions transformou envelope sintético com dados em lista vazia. O retorno True após wait inconclusivo indica submissão, sem provar crédito. Desativar resgate até validar esquema e paginação v2, guardar ID do lote e reconciliar estado terminal e saldo. Não assumir o formato do teste como contrato da API.

**17 · I · Troca implícita de estratégia.** bot.py:1819–1885,2045–2070. Sem clientes Coinbase o loop desliga o preditor e libera a rota de tendência nos ticks. Falhas posteriores podem deixar o último spot sem validade. Suspender o ativo, medir idade dos dados, reconectar com backoff e exigir autorização para trocar de estratégia.

**18 · R · Suíte geral quebrada.** execution/polymarket_client.py:12–14 importa py_clob_client antigo. execution/test_execution.py:30 bloqueia coleta. Arquivos core/*/test_*.py misturam Typer, corrotinas e pytest. core/strategy_brain/test_strategy.py:91 exige divergence_pct ausente. execution/test_execution.py:37–58 espera aprovação de 50 contra teto 1. Ver [testes](TEST_RESULTS.md). Separar CLI e testes, migrar ou remover cliente legado, adaptar contratos e fixtures sem afrouxar risco.

## D. Hipóteses ainda abertas

|Prioridade|Local e mecanismo|Como decidir e mitigar|
|---|---|---|
|P0|patch_market_orders.py:165–223 troca callback entre awaits. Duas ordens sobrepostas podem trocar destino da rejeição.|Intercalar duas corrotinas com barreiras e IDs distintos. Usar callbacks por ordem.|
|P0|bot.py:3272–3279 ID sem ativo e com tempo em ms. Colisão possível entre processos.|Congelar relógio e comparar duas instâncias. Usar chave durável e restrição única.|
|P1|bot.py:1224 e 3636, polymarket_auto_redeem.py:355. Resgate periódico e por vitória podem consultar as mesmas posições.|Simular relayer lento e dois gatilhos. Serializar por condição e conta.|
|P1|5m_bot_runner.py:93–105 reinicia filho após saída normal. easy_app/process.py:114–141 limpa status sem esperar confirmação.|Testar encerramento do grupo em Linux e Windows com filhos inofensivos, distinguir parada manual e crash.|
|P1|.env está versionado e easy_app/config.py:112–135 reescreve o arquivo.|Risco de inclusão futura de segredos. Não se verificou conteúdo financeiro. Remover do rastreamento em mudança autorizada, usar cofre e varredura com saída redigida.|
|P2|patch_polymarket_trade_report_noise.py:68–109 reduz erros de venue ID e instrumento. Falhas de conciliação podem passar despercebidas.|Emitir métricas por causa e testar alertas com WS atrasado, duplicado e fora de ordem.|

Não foi demonstrada duplicação efetiva na corretora, inversão em um cache real, execução fora de limite no livro real ou perda monetária. Os mecanismos reproduzidos justificam bloquear esses caminhos até correção.
