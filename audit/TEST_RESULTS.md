# E. Protocolo, resultados e evidência

Baseline 71f529d. Python 3.12.14 do venv restaurado. Streamlit 1.68.0. Sem instalação nova. pip check informou No broken requirements found. O ambiente usa py-clob-client-v2 1.2.3 via instalador externo. requirements.txt:58 aponta para Git sem commit. A verificação de metadados instalados não detecta import de outro pacote no código legado.

## Reprodução offline

Na raiz do checkout auditado, com venv já disponível, executar:

```bash
bash /workspace/audit/replay.sh
```

[replay.sh](replay.sh) fixa o commit, cria cópia temporária via git archive sem arquivos .env, usa HOME temporário e ambiente vazio exceto PATH e HOME. [offline.py](offline.py) bloqueia conexões, DNS e subprocessos via audit hook Python. É defesa adicional, sem garantia de isolamento de código nativo. Nenhum TradingNode autenticado foi iniciado. Os testes usam simuladores em memória e o preflight para antes da rede. Executar só na cópia. O painel pode criar .env local vazio ou com defaults e o paper altera o JSON da cópia. O replay mantém o diretório temporário para inspeção.

Comandos da investigação, com P apontando para o Python do venv e A para o dossiê. Os comandos run_offline usam a função de replay.sh.

```bash
git status -sb
git rev-parse HEAD
git ls-files
"$P" -m pip check
# Na cópia isolada
"$P" -m compileall -q .
run_offline pytest -q
run_offline pytest -q --continue-on-collection-errors
run_offline pytest tests/ -q
run_offline core/*/test*.py execution/test_execution.py data_sources/test.py test.py
run_offline probe
```

|Ensaio|Resultado|Interpretação|
|---|---|---|
|Compilação e AST|73 módulos analisados, sem erro de sintaxe|[Inventário](inventory.tsv). A busca estática por strategy_brain no teste depende de sys.path. O teste carregou no executor manual.|
|[Pytest padrão](pytest.txt)|Interrompido na coleta|ModuleNotFoundError de py_clob_client no cliente legado.|
|[Pytest continuando](summary.txt)|13 falhas, 7 aprovados, 1 erro, 1 aviso|10 corrotinas sem suporte assíncrono no executor atual e 3 entradas Typer coletadas como testes, além do erro de import.|
|[tests/](release.txt)|7 aprovados em 1,26 s|Parser, estatísticas básicas, tabela, configuração base, defaults de plano e ativos. Aviso websockets.legacy. São os mesmos sete da linha anterior.|
|[Corrotinas chamadas individualmente](manual.txt)|7 True, 7 False, 1 ConnectError, 1 módulo bloqueado|15 funções chamadas com asyncio.run e limite de 15 s. True é retorno do script.|
|[Sondas](observed.txt)|39 verificações de caracterização e 3 retornos de scripts com substituição do cliente|As 39 asserções verificam o comportamento observado, inclusive falhas de segurança. Não medem conformidade.|
|Streamlit AppTest|0 exceções e 0 erros no carregamento|Sem clicar em comandos financeiros. Preflight separado em simulação sem chaves falhou como esperado.|

### Investigação das falhas

- Ingestão e WebSocket retornaram False sem rede, enquanto validador e rate limiter retornaram True. Os três testes nautilus_core retornaram True. Estratégia e fusão retornaram True. Processadores capturaram KeyError de divergence_pct. Coinbase, Binance, notícias e Solana retornaram False em isolamento. A indisponibilidade nesses ensaios foi provocada pelo harness.
- Após o erro de coleta, substituí **somente em memória** execution.polymarket_client por módulo cujo connect assíncrono retorna False. Chamei os três testes de execution/test_execution.py. Risco retornou False ao esperar aceitação de 50 com máximo 1. Execução dry-run retornou True. Cliente retornou False por construção. Não houve teste válido de conexão autenticada.
- test.py falhou offline e também sem as variáveis de rede da sessão. Repeti com a rede gerenciada na cópia sem .env, após conferir os GET públicos. [Saída Gamma](gamma.txt) mostra 1 mercado pelo slug, 50 por tempo com 3 BTC, 0 por tag e 0 por tag mais tempo. É diagnóstico sem asserção.
- AppTest inicialmente resolveu o caminho relativo a partir da pasta do diagnóstico. Corrigi o caminho em probe.py para absoluto. Nada foi alterado na aplicação.

### O que foi simulado

[probe.py](probe.py) usa estratégia real com spot, sinal e chamadas de rede controlados. Testa o caminho de avaliação depois de rejeição, negação, fill parcial e falta de spot. Uma nova estratégia mede o estado no reinício. A ordem local usa fábrica e cache falsos. O teste do patch chama o método instalado com cliente HTTP fictício, substitui temporariamente a função original no fechamento Python e restaura em finally. timeout_posts conta chamadas locais, sem assinar ou enviar transações. first_adapter_amount força consumo tardio. A barreira em get_status força duas leituras livres e Popen é um mock.

Oito chamadas concorrentes da mesma chave chegaram uma vez ao contexto de vela. A tentativa seguinte de outra chave, liberado o relógio mínimo, substituiu a pendência. Dois ativos simultâneos ficaram reduzidos ao primeiro. Sinais crescentes e decrescentes produziram UP e DOWN. A sequência de stake, perda no teto, limite diário, teto inválido e estado separado por ativo estão registrados. Foram usados timestamps sintéticos e variáveis de módulo, sem edição da configuração original.

### Rede pública

GET via curl com timeout de 8 s, sem parâmetros de conta. [Recorte Gamma](market.json) preserva o contrato observado. O arquivo contém somente campos públicos selecionados.

|Host e caminho|HTTP|
|---|---|
|gamma-api.polymarket.com/markets?slug=btc-updown-5m-1797830700|200|
|clob.polymarket.com/time|200|
|data-api.polymarket.com/v2/trades?limit=1|200|
|data-api.polymarket.com/positions|410|

Os resultados refletem a sessão e não asseguram disponibilidade futura. Não houve WebSocket privado, assinatura, saldo, envio, cancelamento real, relayer, teste de longa duração ou conciliação contra extrato. Cancelamento e expiração foram inspecionados no código. Queda de processo entre envio e aceite, fills fora de ordem e reversão de liquidação ainda precisam de injeção de falhas. O replay é offline e seu exit code não representa aprovação da suíte geral.
