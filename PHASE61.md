# Fase 6.1 · Ingestão e diagnóstico

Base `da3ad355b37c2d22654854c5735a250aff9d2807`. Apenas prática. O serviço do aparelho deve permanecer parado durante a validação. Não há mudanças de estratégia, modelos, SQLite, autenticação, emergência ou supervisor.

## Causa e alcance

Antes da edição, mensagens sintéticas com T=1798000000123 e recebimento em 1798000000,2 s falharam nos dois canais WS e no HTTP. [Saída original](validation/phase61-before.txt). O validador de preços exigia valor menor que 10¹⁰ antes da divisão por mil. Os testes usavam os primeiros minutos da época Unix. Isso explica a rejeição sistemática de timestamps modernos. Não recebemos os pacotes individuais do Android para atribuir cada um dos 6.961 descartes.

- Em practice/feeds.py T e serverTime, além de E quando fornecido no WS, precisam ser inteiros de 13 dígitos em milissegundos. A idade usa T, diferença de relógios, incerteza e espera na fila. Preservados o limite de 8 s e a tolerância futura restrita à incerteza do relógio. Preços e quantidades permanecem positivos, finitos e abaixo de 10¹⁰. IDs têm verificação própria de inteiro não negativo de 63 bits. Os timestamps do CLOB e do roteador em market.py e stream.py já usavam conversão independente. A Coinbase usa data ISO.
- O painel em practice/app.js e tools/phase6_probe.py mostram contadores. Em rejections, timestamp, identity, price, quantity, channel, channel_asset, future, expired, unsynced, duplicate, out_of_order, source_overlap, old_connection e dropped identificam descartes. Falhas de quadro sem ativo identificável aparecem em errors. stats.gaps marca um salto com início de nova série, não uma rejeição adicional. RECEIVING_REJECTED distingue recebimento inválido de ociosidade.
- Duplicatas e eventos antigos não apagam candles. Falha de estrutura na fonte ativa suspende a entrega até conferir a sequência seguinte. Um salto confirmado, perda por saturação, troca de fonte ou desconexão da fonte ativa quebra a continuidade. Cada conexão WS tem geração própria e eventos da anterior são descartados. A fila continua limitada a 1.024 e a série a 180 barras por ativo.
- Com relógio sincronizado, HTTP aggTrades é elegível quando desconectado, sem nenhum evento válido apesar de recebimentos, sem tráfego por 8 s ou vencida a leitura WS. Reavalia a necessidade na fila. A troca só ocorre com negócio válido e posterior, considerando IDs brutos t ou f/l. Uma faixa agregada sobreposta é descartada integralmente. Um WS recuperado pode reassumir com dados novos. O HTTP busca até 100 itens a cada 5 s por ativo. Em movimento intenso isso pode gerar lacunas. Lotes repetidos geram duplicatas legítimas. Há um único coletor HTTP sequencial, sujeito à latência da rede.
- Os pedidos públicos em practice/feeds.py usam cabeçalhos explícitos. practice/market.py fecha HTTPError inclusive quando open falha antes de entrar no contexto. Os contadores distinguem resposta HTTP, túnel de proxy e classe da exceção sem corpo, credencial ou mensagem remota. Coinbase USD só é comparada ao BTCUSDT. A liquidação continua exclusivamente oficial.
- Sem 12 barras consecutivas fechadas de 5 s os especialistas se abstêm. Uma negociação a cada 10 s mantém o ativo inelegível enquanto durar esse padrão. Não se preenchem lacunas. A primeira barra é parcial e há margem adicional de 8 s mais incerteza para fechar. Um ensaio de 90 s pode terminar sem janela completa por sincronização lenta ou reinício de sequência. candles_started conta barras iniciadas, closed_observed as fechadas disponíveis na série durante a avaliação válida e closed_bars o sufixo consecutivo utilizável para análise. usable é o estado no instante final da sonda.

## Evidência

Os testes em tests/test_phase6.py foram atualizados para datas modernas. tests/test_ingestion.py cruza despacho JSON, consumidor, relógio, candles, snapshot e experts.features, inclusive fallback com WS inválido. Testa também gerações, sobreposição, baixa frequência, fonte BTC isolada, erros HTTP e fechamento de fluxos. [Resultados das suítes](TEST_REPORT.md).

`python -I -S tools/phase61_replay.py` reproduz apenas as contagens em distribuição sintética regular, com tempo acelerado, relógio sincronizado e preços de teste. [Resultado](validation/phase61-replay.json) com 1.415 e 5.546 mensagens válidas aceitas, 15 barras consecutivas por ativo nos dois ensaios. Não mede a vazão do Android nem reproduz o tráfego original.

[Três sondagens Cloud](validation/phase61-cloud.json) de seis segundos cada com websockets 15.0.1, inclusive fora do sandbox, confirmaram bloqueio 403 no proxy. Nenhum pacote de mercado foi recebido. A causa dos 15 erros da Coinbase no Android permanece em aberto. Verifique coinbase_HTTP_403, coinbase_HTTP_429, coinbase_proxy_tunnel_403 ou outra classe no próprio aparelho. Não há comprovação de tráfego público funcional nesta versão.

## Termux

No servidor em bot-v2-development, use a cópia SQLite privada e execute os testes antes de iniciar qualquer serviço.

```sh
cd ~/poly-practice && (
  set -e
  umask 077
  bash server.sh stop
  test -z "$(git status --porcelain)"
  test "$(git branch --show-current)" = bot-v2-development
  python -I -S - <<'PY'
import sqlite3, pathlib, time
from contextlib import closing
p = pathlib.Path.home()/".poly-practice"/"practice.sqlite"
if not p.is_file():
    raise SystemExit("Banco esperado ausente. Confira o diretório antes de atualizar.")
b = p.with_name("backup-" + str(time.time_ns()) + ".sqlite")
with closing(sqlite3.connect(p.as_uri()+"?mode=ro", uri=True)) as src, closing(sqlite3.connect(b)) as dst:
    src.backup(dst)
    if dst.execute("pragma integrity_check").fetchone()[0] != "ok":
        raise SystemExit("Backup inválido")
print(b)
PY
  git pull --ff-only origin bot-v2-development
  git rev-parse HEAD
  bash install.sh
  python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6 tests.test_ingestion
)
```

Após aprovação, verifique o pacote isolado existente. Os três ensaios são independentes do SQLite e salvam JSON na pasta privada. Inspecione cada arquivo com cat.

```sh
cd ~/poly-practice && (
  set -e
  umask 077
  python -I -S -c 'import sys,pathlib; sys.path.append(str(pathlib.Path.home()/".poly-practice"/"stream")); import websockets; from websockets.sync.client import connect; print(websockets.__version__)'
  touch "$HOME/.poly-practice/stream/enabled"
  d=$(mktemp -d "$HOME/ensaio61.XXXXXX")
  echo "$d"
  python -I -S tools/phase6_probe.py 90 aggTrade multiplex > "$d/agg.json"
  cat "$d/agg.json"
  python -I -S tools/phase6_probe.py 90 trade multiplex > "$d/trade.json"
  cat "$d/trade.json"
  python -I -S tools/phase6_probe.py 90 aggTrade split > "$d/split.json"
  cat "$d/split.json"
)
```

Confirme websocket=true, stats.ws positivo nos ativos com tráfego, ausência de rejeições sistemáticas de timestamp e relógio sincronizado. Separe HTTP de WS. Busque quality=OK, closed_bars ≥ 12 e usable=true nos ativos líquidos. Verifique queue_peak, dropped, gaps, p95, p99 e cpu_s. Se houver ingestão sem barras suficientes, repita por 180 s antes de concluir. Em caso de falha mantenha o servidor parado.

Após a verificação, se desejar observar o painel, execute `cd ~/poly-practice && bash server.sh start && sleep 7 && bash server.sh status`. Mantenha PAUSE e confirme na aba Agentes a chegada de entradas reais dos especialistas. Respeite KILL. Não é preciso recriar certificados ou restaurar backups.
