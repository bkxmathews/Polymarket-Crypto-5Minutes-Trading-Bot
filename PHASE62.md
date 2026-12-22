# Fase 6.2 · Auditoria operacional e quantitativa

Base auditada em `cfc4b53b2f21395e211c394546b0a3a4888dc28a`. Branch `bot-v2-development`. [Ensaios e evidências](TEST_REPORT.md). A versão continua exclusivamente simulada. Não há mudança nas probabilidades que autorizam compras, nos limites de risco, na stake, nas carteiras nem nas condições de venda. Sem promoção de modelo, serviços novos, bibliotecas obrigatórias adicionais ou administrador da Fase 7.

## Diagnóstico independente

O aparelho recebeu negócios em todos os ensaios isolados. Os quatro ativos disponíveis ao final de trade multiplex, contra dois em aggTrade multiplex e três em aggTrade split, foram medidos em instantes distintos. Agregados representam uma quantidade variável de negócios. Uma leitura no segundo 90 não mede disponibilidade ao longo dos 90 segundos. Os picos de fila relatados foram de aproximadamente 10% da capacidade. Uma amostra de CPU, RSS e swap do aparelho não permite atribuir a instabilidade à saturação.

|Constatação verificável|Efeito e mudança|
|---|---|
|O relógio, Coinbase e até sete consultas de agregados dividiam um laço síncrono. O tempo das chamadas se acumulava antes da próxima leitura do relógio.|O relógio tem thread própria, relógio monotônico, RTT e dispersão dos offsets. Amostra acima de 3 s é descartada. A mediana usa 3 a 9 observações com até 150 s e exige incerteza até 1 s para aceitar negócios. Falhas não invalidam imediatamente observações ainda válidas. Saltos detectados entre relógios continuam invalidando a continuidade.|
|Era solicitado o mesmo lote de até 100 eventos a cada 5 s em ativos ociosos. Um replay do filtro antigo com 20 lotes conhecidos produziu 2.000 source_overlap. Isso reproduz um mecanismo plausível para HYPE e XRP.|A sonda usa fromId inclusivo do último agregado + 1, apenas com ID agregado recente. Para trade bruto não há conversão arbitrária entre IDs. Descarta negócios já vistos pelo limite bruto antes da fila, contabiliza http_known e http_stale e espaça lotes inúteis até 30 s. Páginas totalmente antigas voltam à consulta recente. Uma lacuna continua exigindo recomeçar a série.|
|O motor recriava até 12 trabalhadores por ciclo e até dois adicionais por par de livros, inclusive na confirmação. Para sete scans simultâneos seriam até 14 adicionais. Isso não prova que todos estiveram vivos ao mesmo tempo.|No servidor, dois pools reutilizados de seis trabalhadores cada separam ciclos e livros. Os scans podem esperar pelos livros sem disputar a mesma fila. O número total do processo inclui TLS, threads internas de WebSocket, atualização CLOB e coletores. A confirmação ainda precisa de livros novos.|
|O caminho de PAUSE exigia confirmação em caso de Gamma antigo e divergente, mas só RUN solicitava a segunda leitura na entrada.|Agora uma observação registrada em PAUSE faz a mesma confirmação. Falhas ou atraso mantêm o veto. Nenhuma entrada ou saída nova é executada em PAUSE. O motor ainda pode liquidar posições anteriores, reconciliar e encerrar pendências conforme as regras existentes.|
|Leituras já registradas entravam no escritor. O painel agrupava todas as decisões para obter a mais recente.|O motor consulta a chave antes da tentativa de gravação, preserva INSERT OR IGNORE e unicidade. O laboratório evita o escritor ocioso quando não há amostra, sondagem ou ordem. O painel faz buscas indexadas por ativo, evita sobrepor polls periódicos e não faz polling periódico em aba oculta.|
|O gerador de HTTPError 429 com texto private fica em tests/test_ingestion.py. O teste de origem cruzada em tests/test_integrated.py aguardava HTTPError 403 local sem fechar explicitamente a resposta.|A captura do teste usa fechamento explícito. O Hub também fecha a exceção injetada pela fixture. O caminho público conserva o fechamento em open_public. Sem traceback de alocação do aparelho não é possível atribuir todo aviso 403 ao teste. Um 429 real é identificado por provedor.|

O SDK oficial [binance-sdk-spot 15.1.0](https://pypi.org/project/binance-sdk-spot/15.1.0/) foi inspecionado sem instalação no bot. O método agg_trades em rest_api/api/market_api.py confirma o limite inclusivo de [fromId](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints#compressedaggregate-trades-list). O acesso direto à documentação e ao relógio público na Cloud foi bloqueado pelo proxy com 403. O comportamento ao vivo no aparelho segue pendente.

### Rede, concorrência e isolamento

- Limites simultâneos por processo em practice/traffic.py são seis para CLOB, três para Gamma, dois para Binance e um para Coinbase. São decisões locais de engenharia. A trava cobre abertura, leitura e fechamento. Não há espera de rede sob a trava do Hub ou sob a transação de reserva. O semáforo aguarda no máximo 1 s e uma requisição adiada não fornece preço. 418, 429 e 503 respeitam Retry-After numérico ou data HTTP, com 30 s na ausência de valor válido. Erros de transporte recorrentes introduzem recuo exponencial. Chamadas já em andamento podem terminar.
- O orçamento é compartilhado por host. Um bloqueio Binance por 429 também suspende o relógio. O fallback não deve contornar bloqueios. O relógio consulta a cada 20 s quando estabilizado, 3 s durante aquisição e 2 a 20 s após falhas. O websocket continua com ping a cada 15 s e timeout de 10 s. A reconexão só retorna à espera mínima após tráfego em sessão sustentada. Os sockets persistem nas viradas. Mantido urllib com verificação TLS e sem redirecionamentos. Não foi introduzido pool de conexões HTTP persistentes. DNS, proxy, handshake, leitura e a espera pelo scan mais lento ainda podem alongar o ciclo.
- No websockets 15.0.1, sync/connection.py pode emitir 1011 localmente quando o pong não chega no prazo. Isso não identifica a causa da demora. Binance aparece em errors.WS_keepalive_timeout e CLOB em market_ws. O TLS_OR_CLIENT_ERROR é emitido pelo servidor HTTPS local na conexão de entrada. Registramos a classe, errno e o motivo TLS disponível sem dados da requisição. Não se pode atribuir SSLError:1 a um certificado específico pelo código isolado. O supervisor em service.py mantém as verificações de processo, TLS, heartbeat e orçamento de reinícios. Não reinicia por falta de trades nem rearma KILL.
- O laboratório continua ajustando modelos por ativo fora da transação de escrita no trabalhador de scan. Pode haver disputa pelo GIL. Não se criou processo nativo adicional. A fila de 1.024, os buffers de preço e as medições permanecem limitados. O encerramento cancela futuros enfileirados na saída do loop. Threads em operações já iniciadas dependem do retorno do sistema e dos limites de encerramento do supervisor.
- O SQLite mantém o histórico. Dois índices aditivos em specialist_samples atendem à consulta prospectiva e às linhas com vetor. Nenhum backfill. A primeira abertura pode levar mais tempo em históricos grandes. As últimas 256 escritas concluídas informam espera por BEGIN IMMEDIATE e tempo até commit. O custo total do relatório histórico /research ainda cresce com a base e o cálculo é sob demanda.

## Auditoria matemática

1. A referência é a média de mid UP e 1 − mid DOWN. Não é preço executável. O vetor de cada especialista inclui intercepto e campos limitados a [−1,1]. A saturação pode comprimir retornos extremos e profundidade. Um minuto de dados não identifica por si só todos os regimes. O atraso deliberado de fechamento é de pelo menos oito segundos mais incerteza. Não há referência Chainlink contínua validada.
2. trend usa logit do consenso mais correção linear. Ajusta 16 passos por lote, taxa 0,55 e penalização L2 de 0,02, inclusive no intercepto. Usa retorno, aceleração, RMS e amplitude relativa, que não equivale ao ATR clássico com gaps. flow usa a mesma referência e SGD cronológico em uma passagem, passo 0,12 dividido por raiz de (1+i/50) e a mesma penalização. Agressão por maker, volume USDT, intensidade e concentração recente têm informação diferente dos retornos, mas dependem da mesma fita. A complementaridade não foi demonstrada.
3. book ajusta uma divisão sobre resíduos y−prior, com mínimo de 20 por folha e contração pela divisão da soma por n+10. Sem ganho, replica o prior. É uma árvore rasa, sem interações. Todos os especialistas ficam sem vetor quando o subjacente é inválido, inclusive book. Não se atribui uma probabilidade fictícia ao componente isolado.
4. specialists-6.0 normaliza ganhos positivos em Brier no bloco de seleção apenas se a log loss não piorar. Os pesos podem concentrar-se por ruído e não corrigem correlações entre especialistas. A combinação precisa superar o consenso nas duas perdas na validação, ter 15 exemplos locais no mesmo quinto de probabilidade e estar dentro do intervalo de Wilson de 95%. Esse filtro não calibra probabilidades. Wilson resume uma frequência binomial local e não cobre toda a incerteza em observações dependentes. A validação participa do veto e não deve ser divulgada como teste final.
5. A comparação prospectiva matched62 em /research utiliza apenas linhas que registraram antes do resultado os dois novos controles, o consenso, F5, os três especialistas e o ensemble. trend_sign e flow_sign aprendem no treino a frequência UP por sinal de ret60 ou pressão, com suavização (vitórias+1)/(n+2), usando o prior se a classe não apareceu. São controles interpretáveis sem peso de execução. O registro anterior não é reescrito. Os últimos 5.000 registros rotulados são separados por ativo, horizonte e regime. Há Brier, log loss natural e calibração por decis. delta_brier negativo favorece o modelo. O intervalo normal aproximado da diferença usa resíduos agrupados por hora UTC e só aparece a partir de 20 grupos. Dependência entre horas, múltiplas comparações e viés da subamostra com ensemble ainda limitam inferências.
6. Para expectativa na compra preenchida, custos efetivos, PnL e drawdown consulte phase4.f6_comparison de /research. Esperança de manutenção usa probabilidade da direção vezes cotas menos gasto com taxa, sem antecipar saída. Execução usa preços e profundidade observados, latência, slippage, risco e confirmação em nova leitura. Os controles de sinal não têm carteiras e não recebem PnL fabricado. Não há dados financeiros prospectivos do telefone nesta Cloud. Não há demonstração de vantagem, calibração ou generalização.

## Viabilidade

Há uma previsão por condição e horizonte de 100 s após quatro leituras do contrato. A previsão consome a oportunidade daquele horizonte mesmo se o vetor não estiver disponível. A coleta contínua não substitui retroativamente uma amostra perdida. PAUSE preserva essa mesma disciplina. Não se deve somar três horizontes do mesmo contrato como observações independentes.

São até 12 contratos/h por ativo e horizonte, no máximo 36 vetores/h por ativo. O ajuste só é iniciado quando todos os blocos estão completos. Cada rótulo precisa ter sido observado antes do próximo corte. O banco guarda vetores, previsões e rótulos oficiais. Os coeficientes são recalculados ordenadamente quando há vetor no próximo horizonte. O teste de reinício confere a probabilidade recalculada. Não existem pesos recuperados por um serviço externo.

|Fração dos contratos com vetor e resolução aproveitável|Taxa por hora|Tempo ideal para 220|
|---|---:|---:|
|100%|12|18 h 20 min|
|75%|9|24 h 27 min|
|50%|6|36 h 40 min|
|25%|3|73 h 20 min|
|0%|0|sem previsão|

São cenários, não medições do Android. O treino de 120 exemplos isolados poderia ser acumulado em 10 h ideais, mas o código exige também 60 para seleção e 40 para validação antes do primeiro ajuste e da primeira validação. Como a resolução do contrato imediatamente anterior só pode ocorrer a partir da abertura seguinte, a purga estrita normalmente elimina pelo menos uma observação em cada fronteira. Portanto são ao menos 222 contratos com janelas consecutivas, aproximadamente 18 h 30 min mais aquecimento, defasagem de resolução, instante da próxima decisão e perdas operacionais. A consulta usa até 460 rótulos elegíveis. Interrupções e vetos podem tornar o prazo indeterminado. A ferramenta phase62_learning mede vetores nas últimas 1, 6 e 24 horas de relógio, incluindo inatividade. Janelas anteriores à instalação não representam operação contínua.

São reutilizados vetores compatíveis de specialists-6.0 associados a CLOB.closed.tokens.winner e tempo de observação anterior ao corte. Preços de exchange, resultados isolados e vetores de outras fases não reconstituem profundidade contemporânea, latência ou estado do contrato. Nenhum histórico foi inventado. Dados históricos futuros só devem entrar como versão separada, com identidade, instante de disponibilidade, taxas e snapshots verificáveis.

Em ativos esparsos, uma negociação a cada 10 s produz no máximo uma barra consecutiva de 5 s. A probabilidade teórica de 12 intervalos ocupados em um processo de Poisson homogêneo de taxa λ/s seria (1−exp(−5λ))¹². Com λ=0,1/s resulta cerca de 0,0014%. Trata-se de ilustração, a intensidade real varia. Barras de 15 s, janelas pelos últimos N eventos e uma máscara explícita de intervalos sem negócios são alternativas com horizonte e distribuição diferentes. Não se alteraram features, cortes ou preços para forçar previsões. O requisito para adoção é teste pareado cronológico com custo e cobertura, sem misturar versões.

## Termux

O serviço pode estar em PAUSE. Pare antes de atualizar. Não reinicialize TLS, não desarme uma emergência e não substitua o banco. No servidor execute o bloco inteiro.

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
  python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6 tests.test_ingestion tests.test_phase62
)
```

Com os testes aprovados, confira o conector existente. O perfil padrão segue aggTrade multiplex. O exemplo escolhe trade multiplex deliberadamente para ensaio, sem alterar ativos ou limites. O comando de perfil é local, atômico e entra em vigor no próximo início.

```sh
cd ~/poly-practice &&
python -I -S -c 'import sys,pathlib; sys.path.append(str(pathlib.Path.home()/".poly-practice"/"stream")); import websockets; from websockets.sync.client import connect; print(websockets.__version__)' &&
python -I -S tools/phase62_profile.py trade multiplex &&
bash server.sh start && sleep 7 && bash server.sh status
```

No telefone cliente confira o endereço HTTPS configurado. Se não houver emergência, selecione Pausar, confira os ativos escolhidos e abra Agentes. Confira o perfil efetivo e WS habilitado. A proporção do painel usa até 300 observações espaçadas em cerca de 2 s. Cada leitura contribui por até 3 s. Ausência de medição não conta como sucesso. Os contadores de treinamento consultam o banco com cache de 30 s.

No servidor, use o diagnóstico integrado. Não inicie outro motor. O comando usa a CA local e a chave privada de diagnóstico HMAC existente sem transmiti-la. O caminho /health/ingestion só permite cliente local autenticado. O relatório não contém senha, cookie, saldo ou ordens.

```sh
cd ~/poly-practice && (
  set -e
  umask 077
  d=$(mktemp -d "$HOME/fase62.XXXXXX")
  echo "$d"
  python -I -S tools/phase62_integrated.py 600 > "$d/integrado.json"
  cat "$d/integrado.json"
  python -I -S tools/phase62_learning.py > "$d/treino.json"
  cat "$d/treino.json"
  bash server.sh status
)
```

A sonda HTTPS registra aproximadamente uma leitura a cada 5 s, separa intervalos desconhecidos e limita a contribuição de cada leitura a 7,5 s. fraction considera tempo observado, fraction_total usa toda a janela. O tempo monotônico pode excluir suspensão profunda do aparelho. Compare os horários reais. O relatório inclui pids, erros, percentis de resposta, RSS quando permitido, CPU acumulada em segundos, threads, pico da fila, contadores por fonte, estimativa temporal, SQLite e progresso. Um PID diferente invalida a comparação de CPU. O relatório de treino usa SQLite em modo somente leitura. Consulte após uma hora e após 24 horas.

Para comparar perfis, encerre o serviço e repita o ensaio com cada combinação, mantendo ativos e condições equivalentes. Por exemplo

```sh
cd ~/poly-practice && bash server.sh stop &&
python -I -S tools/phase62_profile.py aggTrade split &&
bash server.sh start && sleep 7 && bash server.sh status
```

Volte ao padrão com o mesmo bloco usando `aggTrade multiplex`. Para o controle isolado, pare o servidor e rode `python -I -S tools/phase6_probe.py 600 trade multiplex` no mesmo perfil. Não misture os dados de duas execuções simultâneas.

### Critérios operacionais propostos para o aparelho

- Aprovação da suíte leve sem vazamentos reproduzíveis, HTTPS autenticado, PAUSE preservado, um PID, sem reinício técnico e sem erro da sonda. Nenhuma ordem nova em PAUSE.
- Para um ensaio comparável, ao menos 95% do tempo observado por ativo, sem descartes por fila saturada e sem relógio indefinido persistente. Para ativos líquidos, buscar pelo menos 75% do período total em OK incluindo aquecimento e pelo menos um vetor em cada horizonte após estabilização em uma hora. São referências de aceitação de engenharia para investigação. Não modificam o bot e não garantem rentabilidade.
- Diferenciar baixa frequência, expiração, indisponibilidade de rede, divergência, lacunas e ausência de resultado oficial. Para ativos esparsos, documentar a cobertura real e manter abstenção se não houver sequência. Verificar que RSS e threads estabilizam após aquecimento em ensaios sucessivos. Um ensaio de 10 minutos não exclui vazamento lento.
- Se surgir aviso, rastrear a alocação com `python -X tracemalloc=5 -W always::ResourceWarning -m unittest tests.test_integrated tests.test_ingestion`. Não desative avisos nem valide um perfil só pelos totais de negócios.

Nenhuma promoção ou operação real foi autorizada. Para reverter, com servidor parado, árvore limpa e cópia verificada, use `git switch --detach cfc4b53b2f21395e211c394546b0a3a4888dc28a && bash install.sh`. O perfil de coleta adicional é ignorado pela versão anterior. Mantenha o histórico e os índices. Para retornar, use `git switch bot-v2-development` com o serviço parado.
