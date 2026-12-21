# Auditoria técnica independente | Polymarket Crypto 5-Minute Bot

**Parecer — bloquear operação com dinheiro real.** O projeto permite investigação offline. A prática atual também exige isolamento externo. Um valor Redis inesperado consegue desativar a simulação. A interface abrir sem erro não certifica o processo filho.

Base [dearolaf/Polymarket-Crypto-5Minutes-Trading-Bot](https://github.com/dearolaf/Polymarket-Crypto-5Minutes-Trading-Bot/tree/71f529d98d1b94f63076b4b61c88a44292ff0c7d), commit 71f529d98d1b94f63076b4b61c88a44292ff0c7d. Foram inventariados 86 arquivos versionados e analisados por AST os 73 módulos Python (18.480 linhas). A revisão manual concentrou-se nos caminhos financeiros e respectivos consumidores. Configurações privadas ficaram fora dos testes. Nenhum arquivo de produção foi alterado.

## A. Decisão e evidência

O bot pode contabilizar uma aposta sem execução. A estratégia considera suficiente o retorno local de submit_order. Uma rejeição posterior deixou o registro pendente. Diante de uma direção contrária simulada, a avaliação produziu uma derrota, o painel ainda contou uma pendência e o stake seguinte dobrou. A mesma separação permite uma vitória fictícia. O caminho de vitória pode solicitar resgate quando em modo real.

|Dimensão|Evidência decisiva|Consequência|
|---|---|---|
|Identidade|Cache invertido selecionou Down como YES. Alvo sem NO usou o instrumento anterior.|O resultado registrado pode descrever outro contrato.|
|Execução|Timeout gerou segunda assinatura simulada. O consumidor atrasado leu 8 para uma ordem originalmente de 1.|Não há garantia de quantidade ou unicidade ponta a ponta.|
|Resultado|Mercado aberto a 0,96 virou UP. Último negócio a 0,04 virou DOWN.|Uma previsão de alta confiança pode virar resultado contábil.|
|Risco|Base 22 ultrapassou teto 16. Perda no teto reiniciou a progressão.|O teto por entrada não limita prejuízo acumulado.|
|Estado|Nova estratégia nasceu sem pendência. Duas chamadas concorrentes iniciaram dois processos simulados.|Reinício e múltiplas instâncias impedem confiar na exclusão local.|

Não há evidência de preenchimentos, saldos, prejuízos, lucros ou incidentes reais de qualquer usuário. Estes são resultados de laboratório e propriedades do código. O histórico de acertos não deve fundamentar avaliação econômica. Sem conciliação por execução, classificar históricos como **não verificados** e preservá-los para investigação.

## B a I. Dossiê

- [Arquitetura e fluxos](ARCHITECTURE.md) cobre os dois motores, dados, processos e pontos de acoplamento.
- [Defeitos e riscos](BUGS_AND_FIXES.md) separa reproduções, inspeção e hipóteses, com local, impacto e correção.
- [Testes](TEST_RESULTS.md) contém comandos, evidências e limites. A suíte geral terminou com 13 falhas, 7 aprovações e 1 erro de coleta.
- [Plano de correção e evolução](ROADMAP.md) define dependências e critérios de aceite.
- [Instruções para Claude Code](CLAUDE_HANDOFF.md) orienta a continuação.

## F. Condições mínimas de segurança financeira

Manter ordem, assinatura e resgate indisponíveis por padrão. Exigir separação física entre adaptadores de simulação e produção, autorização explícita por sessão, limites indivisíveis por conta e ativo, saldo disponível validado e prova de identidade do mercado. Bloquear entradas diante de estado desconhecido, atraso de dados, perda de persistência ou falha de reconciliação. Uma parada deve impedir novos envios inclusive no runner e preservar acompanhamento de ordens abertas. Resgates precisam de confirmação própria.

Para uma compra binária simples mantida até resolução, contabilizar quantidade liquidada multiplicada pelo pagamento unitário oficial, menos custo dos fills e despesas aplicáveis. Separar direito a receber, crédito efetivo e resgate. Por exemplo, antes de taxas, gastar 2 a preço 0,80 compra 2,5 unidades. Acertar gera apenas 0,50 líquido dessa entrada, insuficiente para recuperar uma perda anterior de 1. Duplicar stake não garante recuperação. Não houve teste de rentabilidade.
