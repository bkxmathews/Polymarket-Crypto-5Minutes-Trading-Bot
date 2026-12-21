# Cotações e rejeições no Android · revisão após o primeiro teste físico

Base 9ac2da6. O usuário confirmou funcionamento do painel, servidor e persistência no Termux com Python 3.14.11. A nova revisão foi testada no Linux Cloud. O celular não foi acessado. Nenhuma credencial, envio financeiro ou resgate foi usado.

## 1–2. Gamma, tempo e preço

A Gamma identifica o contrato e seus tokens, janela, habilitação e taxa. O campo updatedAt é de metadados. Ele não prova a idade exata do outcomePrices. A cotação de compra vem das ofertas de venda do token no CLOB. O midpoint é só uma referência. No código anterior, a diferença absoluta entre o centro UP e outcomePrices UP acima de 0,20 sempre eliminava a leitura e o histórico.

Duas coletas públicas de BTC, ETH e SOL, dez rodadas cada, geraram [amostra perto do fechamento](validation/android/quotes.jsonl) e [amostra seguinte](validation/android/quotes-second.jsonl). Entre 60 pares, a idade mediana dos metadados foi 171,46 s e a dos 120 livros foi 0,087 s. Em 36 pares com centro UP calculável, quatro diferenças passaram de 0,20. Exemplo ETH no slug 1797838200 com Gamma 0,415 e preços CLOB 0,03 / 0,04. A diferença era 0,380. O horário do aparelho pode contribuir para defasagem. Manter data e hora automáticas. Nenhuma idade é corrigida artificialmente.

Na revisão, divergência acima de 0,20 com referência de até 8 s ou sem hora verificável continua bloqueada. Com metadados mais antigos, o motor aceita observações válidas do livro para análise e exige reconfirmação antes de reservar. Ambos os snapshots precisam avançar em tempo, preservar identificação, tick e mínimo, passar novamente pelos filtros do par e mover o centro no máximo um tick por lado. Mantêm-se janela, spread, preço, teto e slippage. Essa é uma mudança de critério para referências assíncronas, não uma ampliação de tolerância de preço. Duas leituras da mesma fonte não provam independência. A terceira consulta do lado escolhido após a latência continua obrigatória. Em caso de falha não há reenvio.

## 3–5. Coleta, expiração e livro

Antes, oito segundos de espera depois de 0,8–1,2 s de processamento implicavam 8,8–9,2 s de período. A validade era só 8 s. A interface ainda usava a mesma mensagem de expiração para mudanças de sessão ou configuração. Agora o período é entre inícios de ciclo, com relógio monotônico, sem sobreposição e descanso mínimo de 0,5 s. Leituras lentas ainda podem atrasar a próxima. O painel consulta o estado local a cada 1,5 s. O navegador não consulta a corretora diretamente.

O novo padrão é 5 s. Configurações explicitamente salvas, inclusive 8 s, são preservadas. Caso ainda esteja em 8 s, pause, selecione 5 s em Configurações, salve e reinicie a prática. Intervalos acima de 20 s não comportam três amostras anteriores em 60 s. Nunca se amplia a validade para acomodar um intervalo maior.

Os 120 livros retornaram bids em ordem crescente e asks em ordem decrescente ou vazios. O normalizador já ordenava corretamente. Em 48 livros faltava ao menos um lado, todos na primeira coleta. Não foi observado cruzamento real nesses dados. O painel distingue lado vazio, travado ou cruzado, futuro acima de 1 s, anterior à abertura, janela encerrada, idade acima de 8 s e diferença entre os lados superior a 4 s. Não se infere cotação pelo token oposto. Cotações históricas aparecem como referência com a idade. A decisão original permanece acessível.

## 6–7. Quantidade e caso BTC DOWN

O simulador de 9ac2da6 retornava REJECTED apenas se a simulação IOC gerasse zero fills. Com orçamento de US$ 1, livro válido e quantidades positivas de pelo menos um milionésimo, isso aponta para a melhor oferta de venda acima do teto na releitura. Spread excessivo na releitura produzia cancelamento, e o prazo vencido produzia expiração. Nenhum pedido foi enviado à Polymarket. O mínimo do livro não era lido naquela versão. O saldo preservado é coerente com liberação da reserva sem execução.

O registro histórico de 21/12/2026 às 04:10:58 não contém o segundo livro. Sem forçar fuso ou inventar preço, a nova tela recupera o ask inicial quando há uma decisão INTENT com o mesmo horário de criação, ativo e identificador completo. Para novos recibos, a tabela aditiva diagnostics guarda os valores de comparação. O teste test_reject_down_and_upgrade usa exemplo sintético DOWN de 0,16, teto 0,18, releitura 0,19, zero cotas e saldo de US$ 100. Isso não reconstrói os preços do aparelho.

O mínimo publicado em todos os livros observados foi 5 cotas. O simulador agora usa esse campo como regra conservadora de quantidade planejada antes da reserva, calculada nos níveis elegíveis após a taxa e arredondamento. Isso não estabelece a regra real de toda modalidade de compra em dólares. A US$ 0,50, por exemplo, US$ 1 não compra cinco cotas. A stake não sobe automaticamente. O filtro anterior de liquidez mínima de 25% da stake também continua. Depois de uma intenção válida, ainda pode haver execução parcial ou rejeição por mudança no preço. O saldo só debita cotas efetivamente simuladas e taxas.

## 8–9. Latência e histórico

Os dois livros são consultados em paralelo depois da Gamma. O ensaio com [sete ativos](validation/android/cadence.jsonl) durou 105 s em Linux, com 147 avaliações e 140 intervalos mensuráveis. Período mediano 5,000 s, faixa 4,986–5,014 s. Processamento mediano por ativo 582 ms, Gamma 360 ms, par 217 ms. São medianas independentes. Nenhuma ordem nesse ensaio. SQLite íntegro. Não é uma medição de bateria ou rede móvel.

Uma decisão exige três amostras anteriores válidas e a atual, no mesmo contrato e configuração. A 5 s são aproximadamente 15 s depois da primeira amostra elegível. A janela permite entradas de 10 s até antes de 280 s. O motor não computa a mesma atualização UP duas vezes. Uma leitura inválida bloqueia aquele ciclo, sem apagar de imediato dados válidos. O histórico é descartado em nova sessão, contrato, mudança de controle ou lacuna maior que o máximo entre 20 s e duas vezes o intervalo. Cada ponto expira em 60 s. No ensaio houve 21 ciclos de aquecimento somados entre sete ativos.

## 10. WebSocket

O canal público de mercado em wss://ws-subscriptions-clob.polymarket.com/ws/market permitiria receber eventos por token. O host não integra a lista de rede permitida desta sessão. Não houve conexão nem medição WebSocket. O Python padrão não oferece cliente WebSocket de alto nível. A instalação atual usa -I -S e não carrega pacotes externos. Uma futura opção Termux exigiria um cliente isolado compatível com Python 3.14 e ARM64, assinatura somente do canal público, heartbeat, reconexão, troca dos IDs a cada janela e nova captura REST em caso de lacuna ou divergência. O stream não deve estender a validade pelo simples recebimento de ping. Permanecem GET públicos para esta versão.

## Reprodução

- python -I -S tools/quote_probe.py para observar tempos, mínimos e ordenação em dados atuais.
- python -I -S tools/cadence.py 105 para medir o laço com SQLite temporário.
- python -m unittest tests.test_android_quotes para simular erros e a atualização do banco.
- python -m pytest -q com dependências de desenvolvimento para a suíte completa.
- python tools/mobile_smoke.py com Chromium e Playwright para o painel, incluindo rejeições novas e antigas.

Os ensaios públicos precedem os últimos ajustes de exibição do histórico antigo e mensagens de risco. A suíte e o teste de navegador incluem esses ajustes. A instalação do interpretador 3.14.11 não estava disponível no catálogo local. Os downloads de Python 3.14 foram bloqueados por HTTP 403. Não foram introduzidas dependências novas no runtime. O reteste no Termux é pendente.
