# Guia de prática

**[Fase 3](PHASE3.md)** · Compras V2 exclusivamente simuladas com orçamento fixo de US$ 1. Previsões em paralelo, saída antecipada experimental desligada por padrão. [Atualização Termux com backup](ANDROID_INSTALL.md#atualizar-para-a-fase-3) · [Métricas locais](http://127.0.0.1:8501/research).

1. Abra o painel local. O estado inicial é Encerrado. O saldo inicial de US$ 100 é fictício. Não use a tela para inserir credenciais.
2. Em Configurações, selecione ativos candidatos. Uma seleção permite consultar um ativo. A cada janela o contrato precisa ser validado. Se a consulta falhar, não há entrada no ativo. O parâmetro por ativo substitui o movimento mínimo global. Use valores decimais. Salve antes de iniciar.
3. Iniciar permite consultar e simular. Pausar mantém leituras. Encerrar interrompe novas leituras de oportunidades. Em todos esses estados o processo acompanha posições anteriores. Fechar a aba não termina o processo. Ctrl+C no terminal termina o servidor. Após interrupção em execução, volta pausado.
4. Parada de emergência bloqueia entradas e cancela intenções locais sem recibo. Não reverte fills existentes. Para voltar, desarme explicitamente e depois inicie. O bloqueio persiste ao reiniciar.
5. Mercados mostra cotações de compra UP e DOWN, tempo restante, volume agregado informado pela Gamma, pressão nos três primeiros níveis e latência. A tela atualiza em cerca de 2,5 s. Cada coleta tem seu próprio prazo. Se faltar preço ou houver divergência, consulte Logs. ABSTER é decisão normal. Nenhum ativo é obrigado a operar.
6. Operações mostra RESERVED (reservada), ACK (aceita no simulador), UNKNOWN (aguarda reconciliação), PARTIAL (parte executada, restante cancelado), FILLED, REJECTED, CANCELLED ou EXPIRED. Apenas cotas preenchidas contam como posição. O valor gasto já inclui custo de taxa estimado. O teto da prática inclui taxas. Um contrato pode impor mínimos diferentes para ordens reais.
7. Desempenho usa resultados oficiais publicados no CLOB. A curva soma apenas PnL realizado. Saldo livre deduz reservas e posições. Drawdown usa capital realizado. Posições sem vencedor ficam abertas e comprometem orçamento. A virada diária é UTC. Não extrapole estatísticas pequenas ou simulações para execução real.

O banco fica no diretório pessoal. Não rode duas cópias com diretórios pessoais distintos esperando limites compartilhados. Para backup encerre o servidor e copie o diretório completo, inclusive arquivos auxiliares SQLite. Não apague o banco para contornar limites. Arquivos paper_trades.json e logs antigos não são importados e permanecem sem verificação.

O indicador EV/cota é experimental. Sem histórico comparável suficiente aparece um traço. O motor registra simulações exploratórias para produzir observações, sem transformar momentum em probabilidade. O painel distingue a frequência de acertos com resultados oficiais dos valores monetários da simulação. Os limites por ordem, ativo e total devem ser crescentes ou iguais. A reserva inclui taxas e a perda potencial das posições abertas é abatida dos limites. Se o limite de perda ou drawdown for menor que a stake, o motor recusará entradas.

Os logs da tela mostram os eventos e decisões mais recentes. Amostras rotineiras de abstenção antigas podem ser descartadas após 50 mil decisões. Os registros financeiros continuam no banco. Se o aparelho apresentar horário incorreto, ative sincronização automática antes de interpretar alarmes de atraso.

### Interpretação dos diagnósticos de cotação

Em Mercados, compare as idades dos dois livros, bid, ask, quantidade de níveis, spread e o preço de referência Gamma. Em Operações, abra o histórico para ver o limite congelado e o preço na execução. Registros antigos podem ter somente o preço inicial. A prática respeita o mínimo de cotas indicado no livro antes da reserva, sem aumentar o orçamento. O intervalo recomendado é 5 s. Veja [detalhes, medições e limites](ANDROID_DIAGNOSTICS.md).
