# B. Arquitetura observada em 71f529d

[Árvore versionada](files.txt) · [Inventário por módulo](inventory.tsv). As linhas abaixo referem-se ao commit auditado.

## Ciclo de vida

1. start.sh / Start.bat abrem o painel easy_app/main.py. config.py lê e reescreve .env, plans.py e theme.py controlam apresentação. process.py:81–141 consulta PID, chama Popen e grava status. O painel consome log.txt via stats.py e consulta o runner. O estado do PID não demonstra conexão com o mercado.
2. 5m_bot_runner.py:45–124 supervisiona bot.py e reabre o filho inclusive após saída 0 ou sinal de término do filho. bot.py:3852–3894 interpreta argumentos, com simulação padrão pela CLI e prioridade do modo teste. A função run_integrated_bot tem simulation=False por padrão. Preflight exige quatro variáveis mesmo em prática. Redis recebe o modo inicial e pode substituí-lo durante a sessão.
3. Importar bot.py já lê dotenv, configura logs e aplica patches globais. patch_gamma_markets altera a descoberta, patch_market_orders troca envio e retentativa, patch_polymarket_user_ws, patch_polymarket_ws_subscribe, patch_polymarket_market_ws_malformed e patch_polymarket_trade_report_noise alteram tratamento de WebSockets, relatórios e ruído de erros. Atualizações do SDK precisam de testes de contrato.
4. TradingNode instancia clientes de dados e execução Polymarket inclusive em simulação (3742–3796). IntegratedBTCStrategy recebe ticks, usa cache de instrumentos, inicia tarefas e threads. A cadeia de risco e execução alternativa em execution/ não governa automaticamente esse caminho.

## Mercado, sinal e agendamento

core/updown_assets.py:67–152 prioriza TRADING_ASSETS, TRADING_ASSET, prefixos antigos e BTC. Normaliza e deduplica BTC, ETH, SOL, XRP, DOGE, HYPE, BNB. Chaves contêm timestamp e zero, com ativo adicional no modo múltiplo. O nó constrói uma janela finita de slugs por ativo, filtra ativos abertos via Gamma e limita quantidade por ativo (bot.py:3690–3742). Intervalo padrão 300 s. O sufixo Unix indica a abertura. A estratégia agrupa instrumentos por slug e ordena por início. O primeiro token visto vira YES. O índice de mercado corrente é compartilhado.

**Preditor** habilitado no .env.example. Sem variável, bot.py:502 usa falso. Coinbase por ativo fornece spot e até 80 negócios recentes, filtrados por timestamp. O loop percorre clientes sequencialmente e mantém o último spot. O modelo LightweightPredictor:700–788 combina movimento de ticks (30%), velas (45%), pressão de volume (15%) e desequilíbrio do livro UP (10%). Em empate usa variação absoluta. Sinal não negativo vira UP. Filtros de magnitude, tendência, vela e volume aparecem em 1073–1116. Modo contrarian inverte após filtros. O score não é probabilidade calibrada.

Timer de cerca de 1 s chama avaliação e agendamento (1947). Rodadas ímpares relativas à âncora, janela antes da abertura, caminho adicional imediato depois da avaliação (2819). Trava de armação protege chaves em voo. Threads daemon de envio e avaliação compartilham outro lock e criam event loops privados. O intervalo mínimo padrão de 300 s é global. Pendente e stake são por ativo em modo múltiplo. A avaliação escolhe uma pendência elegível mais antiga por chamada.

**Tendência** quando preditor está desligado, inclusive após falha total de conexão inicial Coinbase. on_quote_tick:2036–2072 usa janela de 240–300 s ou 15–180 em teste. _make_trading_decision exige histórico de 20 pontos, tenta fusão, pode sintetizar sinal pelo preço médio YES acima de 0,60 ou abaixo de 0,40. Stake fixa 1, validação local e guarda superficial de liquidez. Simulação grava paper_trades.json com saída aleatória. O preditor simulado grava diretamente resumo e pendência.

## Execução e avaliação

- UP e DOWN compram tokens distintos. _place_real_order cria IOC com quantidade base de pelo menos cinco tokens, ID BTC com valor arredondado e milissegundo. O patch ignora quantidade na compra, consulta saldo colateral e lê USD do ambiente. O SDK recebe MarketOrderArgsV2. Na versão instalada, _post_signed_order associa orderID da resposta de sucesso ao cache. Resposta de sucesso ainda requer eventos de execução.
- O estado próprio do preditor só conhece submissão, direção, stake nominal, spot, chave, rodada e metadados. Não guarda vínculo com fills. on_order_filled registra quantidade e preço no log e incrementa contador. Ausência de callback específico da estratégia para cancelamento ou expiração deixa a avaliação independente do estado do SDK.
- Após fim mais espera, consulta Gamma e último preço CLOB por até 120 s nominais. Fallback usa vela Coinbase e depois diferença de spot. Registra resultado em log.txt, atualiza progressão e pode acionar resgate. polymarket_auto_redeem.py consulta posições resgatáveis e envia lote ao relayer. Há também loop periódico.
- monitoring/performance_tracker.py e grafana_exporter.py mantêm métricas próprias. grafana/ fornece dashboard, configuração e importador. O gráfico do painel deriva de linhas de log. A estratégia não fecha posições reais no RiskEngine por esses eventos.

## Fronteiras a preservar ou substituir

core/ingestion reúne adaptador, rate limiter, validação e WebSockets. data_sources contém Coinbase, Binance, notícias e Solana. core/nautilus_core fornece wrappers, instrumentos, dispatcher e provider. core/strategy_brain reúne processadores, fusão, dois arquivos divergence_processor e estratégia BTC 15min. feedback/learning_engine calcula pesos e rankings. Nenhum desses mecanismos prova aprendizado ou gestão de posições na rota do preditor.

execution/execution_engine.py:524 cria singleton dry-run e simula fills. execution/polymarket_client.py usa SDK antigo e tem busca incompleta em 149–155. execution/nautilus_polymarket_integration.py expõe outro caminho. redis_control.py altera modo e view_paper_trades.py lê histórico simulado. Manter registro de ativos e cálculos puros após testes. Separar supervisor, decisão, risco, ordens, liquidação e projeção do painel antes de evoluir a interface.
