# Validação integrada V2

Ambiente Linux Cloud, CPython 3.12.14. Nenhum teste com conta, assinatura, transação, POST financeiro ou fundo real. O POST da interface só envia controles para o servidor HTTP local.

## Suíte automatizada executada

|Executor|Resultado observado|
|---|---|
|venv restaurado, python -m pytest -q|[44 aprovados e 3 subtestes em 28,22 s](validation/pytest-restored.txt)|
|venv novo com requirements-dev.txt, python -m pytest -q|[44 aprovados, 3 subtestes e 4 avisos em 28,15 s](validation/pytest-clean.txt)|
|python -m unittest tests.test_market tests.test_ledger tests.test_integrated|24 testes V2 aprovados em 1,133 s, apenas biblioteca padrão|
|python tools/mobile_smoke.py|Chromium headless 360×780. Navegação pelas seis abas, ausência de overflow horizontal da página, validação de teto, seleção ETH, emergência após reload, reset, início, pausa e encerramento. Sem erro JS detectado.|

Os três subtestes pertencem a um dos 44 testes. Os dois ambientes executam a mesma coleção. Avisos do ambiente novo vieram de Typer/Click e Nautilus/NumPy. Os 7 testes originais em tests/test_release.py foram preservados. A suíte inclui 13 diagnósticos assíncronos legados e 24 testes da V2. O hook exige True para os antigos diagnósticos. Fixtures em conftest.py substituem I/O de rede em dois testes antigos de ingestão e WebSocket. O teste do cliente autenticado removido passou a verificar contrato público em fixture. O teste de risco usa entrada 1 e mantém rejeição de valor excessivo. Entry points Typer deixaram de ser coletados como testes. O teste de divergência lê o campo disponível spot_momentum.

Os scripts exploratórios test.py e data_sources/test.py continuam fora do padrão de coleta do pytest. Não foram usados como prova de acesso a Coinbase, Binance, fontes de notícias ou Solana. A V2 não depende deles. O replay de audit/ exige o commit antigo. Não executar no checkout V2.

## Reprodução em Linux

```sh
bash install.sh
python3 -m unittest tests.test_market tests.test_ledger tests.test_integrated
uv venv --python 3.12 /tmp/poly-dev
uv pip install --python /tmp/poly-dev/bin/python -r requirements-dev.txt
/tmp/poly-dev/bin/python -m pytest -q
python3 -I -S tools/soak.py 24
```

Para o diagnóstico opcional do navegador usar Python com Playwright instalado, Chromium em /usr/bin/chromium e a porta 8501 livre. O teste usa HOME temporário. O código de desenvolvimento não exige Playwright para o pytest. O ensaio soak cria SQLite em pasta temporária e informa o caminho no stderr. Duração varia com a rede. Ler os resultados em vez de assumir que uma janela deve gerar operação.

## Ensaios públicos

Gamma retornou contratos aceitando ordens para BTC, ETH, SOL, XRP, DOGE, HYPE e BNB. A janela 1797834300 teve consultas bem-sucedidas de ambos os livros para todos. Foram observados coeficientes Gamma distintos, incluindo 0,05 e 0,01. Não garantir disponibilidade futura. O endpoint CLOB retornou closed e um token UP vencedor no contrato histórico btc-updown-5m-1797830700.

1. [36 ciclos, 318,46 s](validation/public-soak.txt), sete ativos, pausa de 8 s entre ciclos. Duas compras simuladas preenchidas, HYPE e ETH. Zero resultados oficiais no encerramento desse processo. SQLite integrity_check ok. Reabertura do mesmo arquivo em STOP permitiu consultar vencedores sem abrir nova posição. [Conferência posterior](validation/recovery.txt) mostra quantidades em milionésimos e valores em microdólares. O preenchimento é simulado. O rótulo de vencedor vem do endpoint público oficial.
2. [24 ciclos, 210,29 s](validation/public-final.txt), sete ativos, sem ordens. Predominaram divergência Gamma/CLOB, spread alto, falta de livro válido e abstenção por falta de confirmação. SQLite integrity_check ok. O primeiro ensaio antecede a validação independente adicional e o estimador temporal. O segundo inclui ambos e antecede os ajustes finais de retenção da telemetria e verificação de consistência na recuperação. A suíte final foi executada após esses ajustes.

Os intervalos acima medem tempo monotônico entre o início do primeiro ciclo e a saída do último em processos distintos. Um ensaio preliminar foi interrompido durante correções do replay e não entra nessas durações. O laboratório detectou e corrigiu divisão inicial em float, uso incorreto do token do livro como função, import legado da configuração da interface e coleta acidental do script opcional Playwright. Os resultados não constituem ensaio de 24 horas nem amostra estatística de retorno.

## Cobertura e pendências

[Mapa por achado](IMPLEMENTATION_REPORT.md). A cobertura inclui leitor de resultados, cancelamento antes do ACK, parcial com cancelamento do saldo, duplicidade, reabertura de banco, custo adulterado, limite de preço em vários níveis, lock, reserva concorrente, falha de API, indisponibilidade de probabilidade e isolamento temporal. Testes sintéticos de timeout exercitam recibo durável e aplicação idempotente. Sem prova de crash em todos os pontos, falha física de disco, sincronismo entre aparelhos, instalações Windows/ARM64 ou equivalência a uma corretora. O motor não usa serviços privados.

## Revisão após teste físico no Android

No ambiente restaurado, a suíte geral passou com 49 testes e 3 subtestes em 27,97 s. Chromium em 360×780 também verificou a visualização de rejeição atual e histórica em banco descartável. A [investigação](ANDROID_DIAGNOSTICS.md) contém critérios, dados públicos e limites de reprodução em Linux. O feedback sobre Python 3.14.11 no aparelho corresponde à versão anterior.
