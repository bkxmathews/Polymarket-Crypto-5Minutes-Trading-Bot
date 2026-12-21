# G. Plano de correção por dependência

|Etapa|Trabalho|Critério para avançar|
|---|---|---|
|0 · Contenção|01, 10, 16. Remover cliente real e resgate da prática. Desabilitar ativação por Redis. Lock por conta, modo explícito e kill switch persistente.|Prática sem segredos e sem capacidade de assinatura. Segundo processo recusado. Reinício respeita parada.|
|1 · Baseline|18. Fixar dependências por versão e hash, separar Typer de pytest, adotar executor async e testes de contrato.|Instalação limpa reproduzível e coleta completa. Integrações externas identificadas e separadas.|
|2 · Identidade|02, 03, 11, 17. Validar pares, horário, validade do livro e valor em objeto imutável.|Cache invertido não troca direção. Mercado ausente, livro velho ou parâmetro ausente impedem envio.|
|3 · Estado|04, 05, 07. Criar diário transacional, consumidor idempotente de eventos e reconciliador.|Replay após crash converge sem duplicar custo ou quantidade. Timeout não causa reenvio automático.|
|4 · Orçamento|08, 09, 12, 15. Integrar as duas estratégias ao mesmo motor de reservas. Desligar martingale até haver política aprovada.|Duas solicitações concorrentes não ultrapassam saldo, exposição ou perda autorizada.|
|5 · Liquidação|06, 13, 14, 16. Confirmar desfecho oficial e recalcular projeções. Manter resgate isolado.|Nenhuma rejeição sem fill altera estatísticas ou progressão. PnL coincide com extrato sintético centavo a centavo.|
|6 · Operação|Monitoramento, falhas de rede, atualização de catálogo, supervisor e painel.|Ensaio offline prolongado com falhas, reinícios e reconciliação. Revisão independente antes de considerar conexão financeira.|

As etapas podem ser entregues em pequenas mudanças. Manter produção bloqueada durante todo o plano. A conclusão técnica não autoriza negociação.

## H. Arquitetura alvo

**Motor** recebe MarketSnapshot com ativo, condition_id, slug, limites UTC, outcomes, tokens, tick, profundidade e instante de observação. Strategy gera Signal com versão, fontes e validade. RiskPolicy transforma intenção em reserva ou recusa. BrokerPort separa ReplayBroker do adaptador Polymarket. O painel só envia comandos autenticados e lê projeções. Um supervisor controla ciclo de vida e expiração de autorização.

**Persistência** em SQLite com WAL para processo único local ou PostgreSQL para múltiplos workers. Transação de reserva grava intent, evento e outbox. Chave única por conta, estratégia, ativo, condição e sequência autorizada. Não reutilizar IDs após crash. Guardar orders com IDs interno e externo, fills com ID único de negócio, positions por token, resolutions por condição, redemptions por lote e journal imutável. Decimal com escala explícita ou unidades inteiras. Datas UTC e relógio monotônico para prazos. Versionar esquema, testar restauração e preservar logs históricos sem importá-los como fills.

**Transições e recuperação**

- Intenção reservada → enviada → aceita → parcial → preenchida. Rejeitada, expirada e cancelada encerram só o restante. Aceitar fill recebido antes do ACK e deduplicar por negócio. Tratar falha posterior de confirmação de trade conforme contrato da versão instalada.
- Timeout → desconhecida. Manter reserva, consultar ordens abertas, trades e posições paginadas. Ausência de ordem aberta não exclui execução. Antes de retomar após reinício, comparar snapshots, reprocessar eventos desde cursor com sobreposição e bloquear divergências sem explicação.
- Posição confirmada → aguardando resolução → direito calculado → resgate pendente → crédito confirmado. Diferenciar venda antecipada, pagamento parcial, invalidação e estorno. Não promover preço negociado a pagamento final.
- Não há transação atômica entre banco e venue. Registrar incerteza no intervalo entre POST e persistência. Só reenviar com prova de não execução e política explícita de idempotência.

**Risco** controla saldo livre líquido de reservas, perda realizada mais pior perda aberta, exposição agregada e por ativo, número de ordens, limite por entrada, drawdown e orçamento diário com fuso definido. Rejeitar NaN, infinitos, negativos e arredondamento que exceda teto. Usar travas no banco e testar dois workers. Parada cancela o que puder ser cancelado e continua acompanhando execuções tardias.

**Operação** usar configuração validada e versionada sem segredos em logs ou Git. Eventos estruturados com run_id, modo, IDs de correlação, motivo, latências e versão. Alertar sobre idade da cotação, lacunas WS, ordens desconhecidas, taxa de rejeição, falhas de conciliação e diferença de saldo. Painel distingue solicitado, executado, resolvido e creditado. Mostrar modo real de cada worker, heartbeat e causa de bloqueio. Recuperação manual exige trilha de auditoria.

**Qualidade** CI offline por padrão. Testes de propriedades para somas de fills, reservas e duplicatas. Fixtures públicas sanitizadas por versão do SDK. Replay determinístico com relógio virtual, livro parcial, timeout depois do aceite, WS antes do ACK, 429, 5xx, reinício e indisponibilidade de disco. Testar migração e rollback em cópia. Manter estratégia e avaliação econômica em trilha separada para evitar otimização sobre dados fictícios.
