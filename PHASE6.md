# Fase 6 · Especialistas quantitativos em prática

Base Android informada pelo proprietário em `624088b99092e455a5375804f395374db86049f3`, branch `bot-v2-development`. O hash publicado acompanha a entrega. [Evidências e versões](TEST_REPORT.md).

## Decisão de arquitetura

A F4 combina regressão logística em lote e SGD com pesos iguais e usa, entre outras variáveis, o histórico do contrato. A F5 estima frequências suavizadas por ativo, faixa de consenso e horizonte, com separação temporal e risco adaptativo. Mantivemos F5 como estratégia principal. O laboratório cria uma carteira phase6 independente com os mesmos controles de execução da F5. Não há promoção automática. A coleta, a auditoria, o gestor e o executor são determinísticos. Apenas os três modelos abaixo ajustam parâmetros a partir dos rótulos.

|Especialista|Aprendizado e entradas|
|---|---|
|trend · logit-batch-1|Regressão logística regularizada sobre o logit do consenso. Retornos de 15 e 60 segundos, aceleração, RMS, amplitude média relativa das barras e regime.|
|flow · logit-sgd-1|Logística com atualização por amostra em ordem temporal. Agressão líquida por notional, volume USDT, concentração recente e intensidade pela quantidade de negócios subjacentes.|
|book · residual-stump-1|Árvore de uma divisão aprendida pelo erro residual em relação ao mercado. Pressão nos dois livros, spread, profundidade, momentum do contrato e prazo. Mínimo de 20 exemplos por folha e regularização. Sem divisão útil, devolve o consenso.|

O vetor usa valores limitados a [-1,1] e intercepto. Os modelos são recalculados em janela móvel por ativo e horizonte com cache dentro do contrato. O SGD reaprende sequencialmente do histórico verificado. Não há atualização por preços futuros, ajuste dos limites pelo modelo ou persistência de pesos opacos. Não há medição que justifique bibliotecas nativas de boosting no ARM64.

## Dados, relógio e operação

- `practice/feeds.py` mantém a coleta Binance independente das consultas de decisão. Por padrão usa uma conexão opcional multiplexada aggTrade para os ativos selecionados. Reabre após falhas com espera progressiva até 60 s. Contabiliza IDs agregados e faixas de IDs brutos. O indicador m verdadeiro identifica comprador maker e agressão de venda. A alternativa HTTP usa até 100 agregados por consulta quando desconectado. Essa janela pode perder negócios em alta atividade. Lacunas, troca de fonte, saturação e desconexão invalidam a continuidade.
- O relógio usa a mediana de até nove consultas recentes a /api/v3/time com ponto médio do RTT monotônico, mínimo de três amostras em 150 s, RTT máximo de 3 s. Incerteza estimada pela mediana do desvio absoluto mais meio RTT. É uma estimativa sujeita à assimetria de rede. Sem relógio adequado, incerteza acima de 1 s ou atraso total acima de 8 s, há veto. Saltos acima de 1 s entre relógios local e monotônico reiniciam a sincronização.
- Fila de 1.024 eventos, buffer de 180 barras por ativo, percentis dos últimos 512 eventos aceitos. A latência de chegada ajustada é separada do tempo na fila. Os números excluem descartes, que aparecem nos contadores. Ausência de negócios em socket ativo pode indicar ociosidade. O primeiro intervalo parcial e os últimos 8 s mais incerteza ficam fora das barras fechadas. Exigem-se 12 barras reais consecutivas de 5 s, sem interpolação. Ativos esparsos como HYPE podem ficar sem previsões.
- Coinbase BTC-USD via HTTP é controle auxiliar. Diferença absoluta relativa acima de 2% com BTCUSDT recente bloqueia o vetor. Essa base pode refletir também USDT/USD. Ausência dessa fonte não equivale a confirmação e não veta sozinha. Os outros seis ativos não possuem verificação independente de corretora nesta versão. Nenhuma corretora resolve apostas.
- `practice/stream.py` mantém o canal público CLOB e atualiza as inscrições de tokens na virada. Notificações acionam novas leituras HTTP dos livros para sondagens ou execução pendente. Não há reconstrução por deltas sem sequência. O leitor legado de preços RTDS é mantido para replays. A inscrição obsoleta foi retirada.
- O motor coleta em RUN e PAUSE. STOP e KILL desativam os coletores no ciclo seguinte. O motor continua independente do navegador. Coleta contínua não significa decisão a cada tick. Há no máximo uma nova oportunidade registrada por contrato, horizonte de 100 s e versão após quatro leituras. O monitor de saída pode reavaliar posições nos ciclos seguintes. Sem gravação individual de negócios. O histórico de amostras cresce e requer acompanhamento do espaço no aparelho. Não há garantia de autonomia sob suspensão do Termux.

## Validação e risco

`practice/experts.py` usa somente resultados com origem CLOB.closed.tokens.winner escritos pelo motor para o contrato encerrado, disponíveis antes do instante da avaliação. `specialist_samples` e índice são aditivos. Uma linha guarda contexto, vetor disponível, previsão, motivos e preços antes de conhecer o resultado. Linhas sem vetor não treinam. As previsões antigas não são reconstruídas. `practice/engine.py` e `practice/lab.py` integram amostragem e decisão. O treino exclui o próprio contrato e purga resultados conhecidos tarde demais nas duas fronteiras temporais.

1. Treino de 120 a 360 amostras, 60 posteriores para seleção e 40 seguintes para validação por ativo e horizonte. São necessárias ao menos 220 observações válidas, possivelmente mais por atraso nos rótulos.
2. Peso proporcional à redução positiva de Brier frente ao consenso na seleção, zerado se a log loss piorar. Sem ganho, abstenção. O consenso é a média de mid UP e 1 menos mid DOWN.
3. A combinação precisa superar o consenso nas duas métricas na validação. Exige no mínimo 15 casos locais no mesmo quinto de probabilidade e estimativa contida no intervalo de Wilson de 95% da frequência observada. Esse intervalo descreve a amostra, sem garantir a probabilidade individual. A validação é usada para veto. Só previsões posteriores com rótulo oficial fornecem acompanhamento prospectivo. Dependência temporal e seleção podem introduzir viés.
4. `practice/adaptive.py` e `practice/paper.py` aplicam limite negociável por cotas. O custo inclui preço máximo e taxa conservadora arredondada por lote. A vantagem usa a ponta pessimista do intervalo. Kelly fracionado é limitado pela fração de risco F5, saldo, profundidade, exposição correlacionada, volatilidade, perdas, drawdown, latência e histórico de capacidade. Não há progressão após perdas. Os limites salvos, inclusive perfis antigos restritivos, permanecem. A fração de laboratório da F4 não substitui a configuração da F5.
5. Em RUN, reserva simulada em transação com nova auditoria. A intenção PENDING exige livro posterior, atraso mínimo de 250 ms e prazo máximo de 12 s. Preço, token, época, tick, mínimo e taxa são rechecados. Permite execução parcial. Saída quando habilitada exige deterioração, pressão adversa e bids líquidos suficientes, com confirmação posterior. A carteira nova nunca envia ordens à plataforma. Não há garantia de prioridade de fila ou preenchimento remoto.
6. `practice/metrics.py` e `practice/research.py` expõem em /research a comparação financeira desde a primeira amostra F6 em phase4.f6_comparison e o desempenho preditivo em phase6.paired por ativo, horizonte e regime, últimas 5.000 linhas rotuladas. individual inclui especialistas avaliados mesmo quando a combinação se abstém. Calibração em decis de probabilidade. Compare tamanhos das amostras, custos, drawdown e exposição. O início comum não garante operações idênticas.

`practice/web.py` e `practice/app.js` oferecem Agentes, gráficos separados dos fechamentos USDT e do centro UP, entradas, duração, contribuição, pesos e última avaliação datada. /agents exige sessão HTTPS e entrega o esquema agents-1 com modo, heartbeats, filas, erros, latências, barras, histórico recente do contrato e última decisão em memória. Após reinício, aguarde nova coleta. /research mantém o histórico. Esses recursos são de leitura para um futuro administrador, sem execução de código ou credenciais financeiras.

## Referências e limites da verificação

- [Migração RTDS](https://docs.polymarket.com/migrate/rtds-to-polybolt) e [criação de ordens](https://docs.polymarket.com/trading/orders/create) retornaram 403 no proxy. [SDK oficial 0.24.0](https://pypi.org/project/polymarket-client/0.24.0/) consultado como código, fora das dependências. Em environments.py e _internal/streams/realtime/socket.py e protocol.py, PolyBolt usa wss://ws-live-v2.polymarket.com/ws, auth com credenciais da API, confirmação authed e subscribe com rid, canal price.* e filtro de símbolo/provedor. Há parâmetro opcional adicional para Chainlink. Não foi possível confirmar preços, franquias ou acesso anônimo. Não ativamos PolyBolt nem solicitamos chaves.
- No SDK, _internal/actions/orders/{market,limit,context}.py distingue compra a mercado por valor e venda por cotas, FOK integral ou FAK com cancelamento do restante, e limites por preço e quantidade GTC/GTD. [Amostra Cloud](validation/phase6-public.json) obtida com `python -I -S tools/phase5_public.py`. Os sete pares de tokens concordaram nos metadados devolvidos, mínimo de 5 cotas nessa amostra. O ambiente pode intermediar ou reproduzir respostas. Não comprova regras universais ou aceitação de ordens. O simulador usa mínimo do livro, lote local 0,01 e piso prudencial de US$ 1 de notional para o limite de compra. Não foi estabelecido o menor valor real de todas as modalidades. Mantida a política [F5](PHASE5.md).
- [Binance Streams](https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams) e [HTTP](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints) são referências para operação. [Sondagens na Cloud](validation/phase6-probes.json) não receberam negócios. Não há evidência de superioridade de canal, lucro, velocidade no telefone ou aprendizado em operação real.

## Termux

No servidor, com a branch indicada e serviço encerrado, execute o bloco completo. A cópia SQLite fica no diretório privado. Se houver erro, interrompa antes de iniciar o serviço. Não refaça o setup de HTTPS.

```sh
cd ~/poly-practice && (
  set -e
  umask 077
  bash server.sh stop
  test -z "$(git status --porcelain)"
  test "$(git branch --show-current)" = bot-v2-development
  python - <<'PY'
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
  pkg install -y openssl-tool
  bash install.sh
  python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6
)
```
O pacote opcional já instalado pode ser reutilizado. Confirme a versão e habilite o marcador apenas após a importação. Caso falte, siga [instalação opcional](ANDROID_INSTALL.md#websocket-opcional-e-experimental) sem iniciar o serviço até terminar as sondagens.

```sh
cd ~/poly-practice &&
python -I -S -c 'import sys,pathlib; sys.path.append(str(pathlib.Path.home()/".poly-practice"/"stream")); import websockets; from websockets.sync.client import connect; print(websockets.__version__)' &&
touch ~/.poly-practice/stream/enabled &&
python -I -S tools/phase6_probe.py 90 aggTrade multiplex &&
python -I -S tools/phase6_probe.py 90 trade multiplex &&
python -I -S tools/phase6_probe.py 90 aggTrade split
```

Compare ws e http, p95 e p99, queue_peak, lacunas, descartes, qualidade e cpu_s sob cargas similares. As sondagens são independentes do banco e não mudam o perfil do servidor. Repita em horários diferentes. O padrão no serviço com o marcador é aggTrade multiplexado. Sem o marcador, apenas HTTP.

```sh
cd ~/poly-practice && git rev-parse HEAD && bash server.sh start && sleep 7 && bash server.sh status
```

No segundo aparelho, abra o endereço HTTPS já configurado, recarregue, confira o histórico, selecione Pausar e abra Agentes. Observe o relógio e as barras por alguns minutos. Em emergência mantenha KILL até revisão manual. Não altere tetos para induzir entradas. Os testes físicos da F6 ainda estão pendentes.

### Reversão

Encerre a prática após verificar as posições. A versão anterior não monitora saídas F6. Preserve o arquivo atual para não perder dados novos. Não copie um backup antigo sobre o banco. A tabela adicional pode permanecer. Para voltar temporariamente ao código anterior em HEAD destacado, com árvore limpa, execute

```sh
cd ~/poly-practice && bash server.sh stop &&
git switch --detach 624088b99092e455a5375804f395374db86049f3 &&
bash install.sh && bash server.sh start && sleep 7 && bash server.sh status
```

Para retornar à F6, pare o servidor, execute `git switch bot-v2-development` e repita a atualização e os testes.
