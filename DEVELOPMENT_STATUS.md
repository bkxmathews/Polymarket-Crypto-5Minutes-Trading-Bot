# Estado de desenvolvimento • V2

**[Fase 5 · Estratégia adaptativa simulada](PHASE5.md)** · [Atualização no Termux](ANDROID_INSTALL.md) · [Resultados](TEST_REPORT.md). Sem entradas exploratórias na carteira principal. Perfis anteriores mantêm seus limites. Confira Configurações e Desempenho → Comparar estratégias. Validação física da F5 pendente.

**[Fase 4.1 · Resiliência do HTTPS](PHASE41.md)** · [Atualização Termux](ANDROID_INSTALL.md) · [Testes na Cloud](TEST_REPORT.md). O proprietário confirmou a Fase 4.1.1 no aparelho.

**[Fase 4 · Pesquisa de previsão e capital](PHASE4.md)** · Referência histórica do laboratório anterior à F5. [Atualizar pelo Termux](ANDROID_INSTALL.md#fase-4) · [Evidências](TEST_REPORT.md). Pendente de coleta prospectiva suficiente para treino e validação, teste de WebSocket público e confirmação em Android 3.14.11. Sem promoção automática.

**[Fase 3.1 · Servidor Android](PHASE31.md)** · [Instalação e atualização com backup](ANDROID_INSTALL.md) · [Pesquisa quantitativa](PHASE3.md). HTTPS obrigatório, acesso privado por navegador e prática exclusiva.

**Prática integrada, validação local inicial concluída. Produção indisponível.** Base audit-complete em 03fea3a7a656b78abbae23590d7aee9f2b90dab3. Branch bot-v2-development. Sem merge. A auditoria pertence ao commit anterior. Implementação e testes estão registrados em [IMPLEMENTATION_REPORT.md](IMPLEMENTATION_REPORT.md) e [TEST_REPORT.md](TEST_REPORT.md).

|Fase|Estado verificável|
|---|---|
|A • contenção|Executável isolado, sem capacidade de negociação real. Legado financeiro retirado da branch.|
|B • baseline|Suíte compatível com ambiente restaurado e instalação nova. Dependências de desenvolvimento opcionais, versões diretas fixadas.|
|C • mercado|Sete ativos observados, habilitação dinâmica e falha fechada.|
|D • execução e persistência|SQLite com recibos, transações, deduplicação, parciais e recuperação local.|
|E • risco|Stake 1, controles persistentes, reserva indivisível por arquivo.|
|F • liquidação|Duas posições simuladas reabertas com consulta dos vencedores oficiais. HYPE DOWN acertou e ETH UP errou. Duas observações não sustentam inferência estatística.|
|G • estratégia|Replay testado. Operações exploratórias. Probabilidade e EV não validados para uso econômico.|
|H • painel|Teste de navegador em largura de celular. Sem instalação ou serviço público.|
|I • compatibilidade|Guia Termux e alternativa SSH. Falta execução em Android ARM64 real.|
|J • validação|44 testes e 3 subtestes, dois ensaios de minutos. Não é certificação operacional.|

## Próximo trabalho, em ordem

1. Executar [ANDROID_INSTALL.md](ANDROID_INSTALL.md) em aparelho ARM64. Registrar versão do sistema e do Python, integridade SQLite, trava de processo, memória, consumo de bateria, TLS e efeito de suspender e retomar. Repetir controles nos dois aparelhos por túnel privado se necessário.
2. Exercitar interrupção forçada durante reserva, ACK e commit em banco descartável. Confirmar que o histórico recuperado bate com as invariantes de tests/test_ledger.py. Medir degradação em 24 horas com perda de rede e crescimento do banco. Acrescentar política de backup e rotação após medir. Não afrouxar barreiras para produzir entradas.
3. Coletar snapshots públicos com horário de origem. Medir atraso Gamma frente ao CLOB e revisar qualidade da referência. A interface mostra as últimas decisões, não captura todos os níveis históricos. Replay atual recebe frames preparados pelo chamador. Comparar estratégias por janela temporal fora da amostra, separando versões e incluindo abstinências. Verificar taxas e mínimos contra a documentação vigente por tipo de ordem.
4. Manter assinatura, resgate e produção ausentes. Qualquer mudança desse escopo exige revisão e autorização novas.

## Retorno do primeiro teste físico

A versão 9ac2da6 funcionou em Termux com Python 3.14.11 segundo o usuário. A revisão seguinte está documentada em [ANDROID_DIAGNOSTICS.md](ANDROID_DIAGNOSTICS.md). O próximo teste físico deve comparar a cadência entre inícios e as idades por token e conferir a leitura de uma rejeição anterior sem recriar o banco. WebSocket continua em avaliação. O modo financeiro continua indisponível.
