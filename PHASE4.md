# Fase 4 • laboratório de previsão e capital

Base auditada em 97b726bc7fce25b8a7b7212c58d95ad42f9e0241. A versão implementa um experimento prospectivo. A carteira exibida no painel continua sendo a prática V2 com orçamento fixo de US$ 1. Nenhum modelo pode enviar ordens financeiras, assinar, resgatar, promover a si mesmo, mudar parâmetros de risco ou aumentar a stake da prática.

## Decisões de arquitetura

A auditoria prévia encontrou três componentes reutilizáveis. A V2 já verifica janela, tokens, profundidade e limites e executa compras fictícias. A Fase 3 grava a primeira observação elegível após quatro leituras por condição e período de 100 s, inclusive abstenções, e busca o vencedor oficial do CLOB. A Fase 3.1 protege o servidor HTTPS e mantém travas e recuperação. São preservados. O histórico financeiro antigo permanece com os critérios originais.

A regra de momentum não mede probabilidade. A frequência histórica da Fase 3 não aprende relações entre múltiplas variáveis. O livro mede liquidez anunciada, sem garantir a execução futura. Por isso a nova previsão, a estimativa de capacidade e a contabilidade de pesquisa são independentes. A migração acrescenta tabelas lab_samples, lab_trials, lab_orders e índices, sem alterar o esquema das posições anteriores. O novo motor não reserva saldo em orders nem registra preenchimentos em fills. Os testes verificam essa separação.

## Fluxo operacional

|Responsabilidade|Implementação efetiva|
|---|---|
|1. Scanner|engine.py descobre mercados, valida a condição de cinco minutos e entrega observações ao Lab após o processamento normal da V2|
|2. Aquisição|market.py e stream.py usam snapshots HTTP, eventos opcionais do mercado e preços Chainlink via RTDS. underlying.py valida preço de referência associado ao contrato|
|3. Gráficos|charts.py agrega centros UP observados em candles de 10 e 30 s e calcula EMA, RSI e ATR em cinco períodos|
|4. Microestrutura|quant.features e charts.analyze medem pressão, volatilidade RMS, aceleração, spread, regime, fluxo e VWAP quando há negócios UP observados|
|5. Previsão|learning.py ajusta regressões logísticas em lote e por gradiente incremental, com o consenso do par como ponto de partida|
|6. Oportunidade|lab.py compara os dois lados ao custo no teto, considerando profundidade, incerteza e capacidade posterior|
|7. Capital|capital.py aplica Kelly fracionado, correlação, orçamentos e capacidade. Os limites vêm exclusivamente da configuração do usuário e de tetos de segurança|
|8. Auditoria|paper.propose reconfere a identidade do par, margem, coerência probabilística, validação, orçamento, mínimo, disponibilidade e controle|
|9. Risco|capital.balance, limits e paper.permitted reconstroem caixa, exposição, perda diária, vagas, drawdown e versão da configuração sob a transação de escrita|
|10. Execução|paper.advance simula IOC em livro posterior, usa os mesmos cálculos de níveis e taxas da prática e separa confirmação de intenção|
|11. Posições|paper.monitor testa reversão e deterioração. A saída atravessa bids elegíveis em outra leitura. As cotas restantes aguardam liquidação|
|12. Avaliação|metrics.py pontua o teste prospectivo. A cada novo contrato e horizonte, learning.fit refaz o ajuste cronológico com dados elegíveis|

Essas funções são chamadas conforme existam eventos, observações ou posições. Não há doze serviços permanentes nem atividade gerada para preencher o painel. Apenas as amostras elegíveis produzem novas decisões de entrada. Em PAUSE continuam pesquisa e medição de profundidade, sem compras ou vendas. Em STOP ou KILL não são iniciadas pesquisas de entrada. Comandos, reinício ou falha do motor cancelam propostas de pesquisa não confirmadas. Cotas confirmadas sobrevivem à reinicialização. A contabilização consulta outcomes assim que um vencedor inequívoco é observado. A resolução de mercados de pesquisa pendentes depende do coletor em RUN ou PAUSE.

## Qualidade dos dados

Os candles são amostras do preço do contrato. Não são candles completos do ativo subjacente. O cálculo ignora candles em formação e interrompe a série em lacunas. Não interpola dados. A série reinicia na nova condição, nova configuração ou após lacuna longa. Com menos de seis candles fechados, os indicadores ficam ausentes. O RSI usa a soma dos ganhos e perdas nas últimas cinco variações. O ATR usa a média das amplitudes verdadeiras. O regime é uma classificação descritiva. A pressão do livro não substitui negócios.

O campo volume_gamma guarda a leitura acumulada informada pela Gamma. Volume, VWAP e fluxo em chart usam apenas mensagens válidas de negócios do token UP nos últimos 60 s, até 2048 observações. Eventos idênticos são deduplicados e podem subestimar negócios indistinguíveis. A distância relativa usa preço Chainlink atual dividido pelo priceToBeat específico da janela, menos um. A falta de qualquer componente deixa o campo nulo. Nem o preço externo nem uma estimativa do modelo resolvem contratos.

## Treinamento e comparação

O vetor de 20 entradas inclui intercepto, consenso, movimento, desequilíbrio, RMS, aceleração, tempo restante, spread, indicadores por período, fluxo, distância e indicadores de disponibilidade. As escalas são fixas e limitadas. O modelo residual soma uma correção linear aos log-odds do consenso e usa a função logística. São ajustados pesos com regularização L2 por 16 passagens em lote e por uma passagem SGD cronológica. O ajuste incremental é reconstruído a cada novo contrato e horizonte, sem mutação contínua de pesos durante a execução. Os vetores gravados permitem repetir o ajuste. O código usa a média simples das duas probabilidades.

- Um conjunto por ativo, versão e horizonte de 100 segundos. Até 540 contratos anteriores com vencedor já observado. Não reaproveita dados antigos sem o vetor da Fase 4.
- Últimos 60 exemplos para validação e pelo menos 120 de treino anteriores. Removem-se do treino rótulos que ainda não estavam disponíveis no início da validação. Portanto 180 exemplos brutos podem ser insuficientes.
- Sem amostra suficiente, a previsão treinada fica ausente. Com treino, exige Brier inferior ao consenso na validação e pelo menos 15 exemplos na mesma faixa de 20 pontos percentuais da previsão. A probabilidade deve ser compatível com o intervalo de Wilson de 95% nessa faixa. Esses testes são filtros experimentais e não garantem calibração.
- O contrato corrente constitui teste prospectivo. Só se pontua depois da resolução. A avaliação emparelha os mesmos exemplos para consenso, Fase 3, lote, SGD e média. A V2 não oferece probabilidade calibrada, portanto sua comparação é direcional e econômica. Os horizontes de um contrato são dependentes. Não some seus tamanhos como mercados independentes.

## Capital e execução

Cada estratégia de pesquisa começa com US$ 100 simulados independentes. v2_signal usa a direção inicial de analyze antes dos filtros finais específicos da carteira principal. phase3_signal usa a decisão de pesquisa anterior. Ambas propõem US$ 1. adaptive usa a previsão nova. Todos passam por execução atrasada comum e limites separados. Esses controles comparam sinais na mesma amostragem, não reproduzem o histórico integral da V2.

O custo conservador por cota é teto + taxa × teto × (1 − teto). O teto parte do ask com slippage configurado, arredondado ao tick e limitado pelo preço máximo. O spread está no preço cruzado. Para uma cota binária mantida até a resolução, a fração de Kelly é max(0, (probabilidade inferior − custo)/(1 − custo)). A política usa um quarto dessa fração, limitada a 2,5% do caixa antes dos descontos de incerteza, volatilidade e concentração. Não há multiplicador por perda.

A dependência entre ativos considera até 240 janelas coincidentes já resolvidas. Usa a correlação phi dos indicadores de alta com pelo menos 60 pares não degenerados. O peso é (1 + |phi|)/2, conservador mesmo com correlação negativa. Sem amostra ou no mesmo ativo presume dependência total. Uma posição adicional não é tratada como proteção garantida.

O valor final respeita caixa, limites por ordem, ativo e global, perda diária UTC, drawdown, vagas, 25% da profundidade elegível e o mínimo de cotas informado. Arredonda para baixo a centavos. Abaixo de US$ 1, abstém-se. O máximo por ordem padrão da configuração continua em US$ 1. Para observar valores variáveis no laboratório, pode-se pausar e definir o máximo por ordem em 2 mantendo a stake em 1 e os limites superiores coerentes. A reserva da V2 continua fixa. O teste público usa uma base temporária com esse teto de pesquisa.

A proposta exige margem inferior superior a US$ 0,01 por cota, latência de decisão até 2 s, mais de 32 s restantes e evidência de liquidez. Em cada amostra sob o teto há sondagem da capacidade no próximo livro até 12 s. Ausência de confirmação conta como capacidade zero. Entre até 200 sondagens anteriores no mesmo ativo, lado e decil, exige pelo menos 20 e limite inferior de Wilson de 50% para disponibilidade do valor. É uma aproximação de persistência de profundidade, sem modelar fila, seleção adversa ou garantia de execução.

O preenchimento exige timestamp posterior à proposta em pelo menos 250 ms. Consome apenas asks até o teto, limita custo com taxas ao orçamento e admite parcial. Uma intenção por estratégia e condição. Na saída experimental da carteira adaptativa exige ao menos 10 s de posse, previsão validada, deterioração de 0,02, reversão e desequilíbrio contrário. O crédito líquido vendável deve superar o limite superior de manter em mais de 0,01 por cota. A venda é reavaliada em bids novos e respeita o piso. No máximo uma venda, sem recompra. A opção de saída da V2 permanece independente.

A soma dos custos das duas pernas é monitorada. A estratégia de arbitragem nunca executa porque o simulador não garante aquisição atômica dos dois lados. Não foram implementadas operações de criação ou fusão de tokens.

## Leitura e reprodução

Use a mesma sessão HTTPS e abra /research. O campo phase4 contém latest por ativo, motivos de veto, tempos, previsões treinadas e paired_scores por horizonte. shadow contém resultados por estratégia e ativo. Valores micro representam milionésimos de dólar. mean_net_micro estima expectativa realizada em posições encerradas. hold_ev_at_fill_micro mede expectativa de manter a posição adaptativa no preço preenchido. profit_factor divide ganhos por perdas absolutas. net_over_std é média líquida por operação dividida pelo desvio padrão amostral, sem anualização, somente a partir de 30 encerramentos. O drawdown é realizado. Latência de preenchimento mede tempo até confirmação no simulador. Divisões indefinidas e ausência de dados retornam null.

Consulte [instalação e teste no Android](ANDROID_INSTALL.md#fase-4). Os dados ficam no SQLite privado. Observe o crescimento de lab_samples e a duração de /research, que percorre o histórico sob demanda. Não apague o banco para reiniciar métricas.

## Transporte e limites de validação

O modo padrão mantém as leituras HTTP. O conector opcional usa os canais públicos wss://ws-subscriptions-clob.polymarket.com/ws/market e wss://ws-live-data.polymarket.com. Confere condição, token ou símbolo, horário, regressão de timestamp e idade. As mensagens de negócios alimentam a microestrutura. Notificações de mercado são agrupadas para atualizar sondagens e propostas pendentes por novas leituras HTTP dos dois lados. Não se aplicam deltas sem sequência verificável. O monitor de cinco segundos continua como fallback e é responsável pela amostragem principal. O conector envia heartbeat e refaz a assinatura com espera progressiva de até 30 s. Dados antigos deixam de entrar nos indicadores. Não há execução de alta frequência.

Os hosts WebSocket, Binance e Coinbase retornaram CONNECT 403 no Cloud, inclusive após nova tentativa. A consulta experimental de negócios via data-api retornou 410. Não foi usada para decisões. O teste de transporte via tools/ws_replay.py usou um servidor WebSocket local, interrupção de conexão e mensagens de teste. A disponibilidade de preços Chainlink, do campo priceToBeat ativo e do fluxo de negócios no Android ainda precisa ser medida. A compatibilidade física do pacote opcional também está pendente.

Não há validação de rentabilidade. Antes de promover o modelo, acompanhar amostra prospectiva por ativo, custo e horizonte, registrar perdas e períodos de indisponibilidade, comparar com o consenso e os controles e revisar a política de risco em uma etapa separada. Não ajustar os limiares com base nos mesmos dados de teste.
