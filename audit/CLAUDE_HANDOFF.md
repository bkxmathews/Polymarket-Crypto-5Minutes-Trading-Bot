# I. Passagem para Claude Code

Use o commit 71f529d98d1b94f63076b4b61c88a44292ff0c7d como referência. A auditoria preservou a árvore. Os diagnósticos ficam fora do checkout. Se o HEAD mudou, compare o diff antes de usar números de linha. Não carregue .env do usuário. Não ligue execução, resgate ou Redis externo para reproduzir.

## Primeira sessão

1. Leia [parecer](AUDIT_REPORT.md), [defeitos 01–11](BUGS_AND_FIXES.md), [arquitetura](ARCHITECTURE.md) e [testes](TEST_RESULTS.md). Compare [observações](observed.txt) com [sondas](probe.py).
2. No commit original e venv restaurado, rode `bash /workspace/audit/replay.sh` na raiz. Se o dossiê foi movido, use o caminho correspondente. O replay deixa a cópia temporária identificada na saída. Não confie apenas no exit code. A repetição em cópia nova produziu 42 linhas OBS, 13 falhas, 7 aprovações e 1 erro no pytest geral e 7 aprovações na pasta tests.
3. Siga bot.py de main até run_integrated_bot, check_simulation_mode e _predictor_loop. Depois leia _make_predictor_trade, _place_real_order, patch_market_orders.py, on_order_* e _evaluate_last_submitted_bet_for_martingale. Compare com easy_app/stats.py. A rota de execution/execution_engine.py é separada. Alterar somente esse arquivo não protege o preditor.
4. Abra uma branch de correções quando autorizado. Primeiro impeça qualquer elevação de prática para real. Remova o executor financeiro e a necessidade de chaves do nó simulado. Bloqueie segundo supervisor. Em seguida restaure o baseline de CI e avance pelo [plano](ROADMAP.md).

## Converter reproduções em regressões

O script atual afirma os valores defeituosos para preservar evidência. Mantenha-o congelado. Para o código corrigido, extraia fixtures independentes em testes com expectativas seguras. Substitua o mock de cliente antigo por contrato explícito. Não altere o teto para satisfazer o teste antigo de 50.

|Cenário|Critério obrigatório|
|---|---|
|Redis inválido em prática, API indisponível, segundo start|Nenhum cliente real, nenhuma mudança implícita de estratégia, no máximo um worker.|
|Cache Down primeiro, par ausente, slug vencido|Resolver pelo rótulo e condição ou recusar. Nunca herdar instrumento corrente.|
|Compra 1 atrasada, compra 8 posterior|Cada comando conserva valor, ativo, preço máximo e validade próprios.|
|Timeout seguido de ACK tardio|Uma intenção, nenhuma reassinatura cega, reserva mantida até conciliação.|
|Rejeição sem fill, parcial cancelada, fill duplicado|Zero resultado financeiro para rejeição. Parcial contabiliza só quantidade executada uma vez.|
|Gamma aberto 0,96, último preço 0,04, vela sem dados|Manter pendente, sem ajuste de stake. Usar desfecho oficial e token correto.|
|Queda antes e depois do POST, reinício com posições|Reconstruir reservas e pendências, conciliar antes da primeira nova entrada.|
|Base 22 e teto 16, perda diária igual ao limite, dois ativos|Configuração inválida recusada. Reservas concorrentes respeitam limite conjunto.|
|Resgate 410, envelope inesperado, wait inconclusivo|Erro visível ou pendente, sem declarar crédito nem repetir lote automaticamente.|

## Entrega de cada mudança

Escrever teste que falha primeiro, corrigir uma fronteira por vez, executar suíte unitária e integração simulada, anexar resultados e registrar alterações de configuração. Verificar git diff e ausência de segredos. Não apagar histórico nem reconstruir posições a partir de log.txt sozinho. Preservar versão de eventos e migração reversível. A versão final deve passar pelos critérios do roadmap e por revisão independente. Operação financeira permanece fora desta autorização.
