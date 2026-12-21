# Correção Android • TLS estrito e SQLite

Base 1c510c37724bae1ab7456a9555d706ae1a8acacf em bot-v2-development. Escopo restrito à compatibilidade da Fase 4. [Atualização e reparo no Termux](ANDROID_INSTALL.md#correção-tls-para-instalações-da-fase-4).

## Diagnóstico reproduzido

A versão anterior deixava a inclusão de SKI e AKI a cargo dos padrões do OpenSSL. O verify da geração não exigia X.509 estrito. Em Linux, o executável local adicionava os identificadores por padrão. O erro do telefone não surgiu nessa condição. A reprodução controlada no commit anterior utilizou uma pasta temporária no PATH com um wrapper do executável local. O wrapper acrescentou `authorityKeyIdentifier=none` ao arquivo de extensões apenas na emissão do certificado final de teste. Não houve alteração da verificação do cliente.

No Python 3.13.5, os 62 testes retornaram 57 aprovações, quatro erros Missing Authority Key Identifier e uma falha em 18,438 s. Os quatro erros foram test_lock_server_and_cross_origin, test_expiry_and_restart, test_rate_persists e test_routes. test_real_child_restarts falhou aguardando 401 mesmo depois de WORKER_START e do anúncio de HTTPS.

A verificação do certificado ocorre antes de o cliente receber um status HTTP. O teste tratava SSLCertVerificationError como OSError transitório durante a espera. A omissão de AKI foi suficiente para reproduzir todo o conjunto de falhas. O teste agora propaga erros TLS imediatamente e repete apenas erros transitórios de conexão. A recuperação do processo foi testada separadamente e passou. Não há evidência de outro defeito do supervisor nesse cenário. A causa no aparelho não foi confirmada por inspeção direta do certificado físico.

## Cadeia e reparo

practice/access.py usa configuração de requisição própria e solicita explicitamente as extensões em vez de depender dos padrões da distribuição.

|Campo|CA local|Servidor|
|---|---|---|
|Basic Constraints|Crítico, CA verdadeira, pathlen 0|Crítico, CA falsa|
|Key Usage|Crítico, assinatura de certificados e CRLs|Crítico, assinatura digital|
|SKI|hash da chave pública da CA|hash da chave pública do servidor|
|AKI|identificador da própria CA|identificador da chave da CA emissora|
|Extended Key Usage|Sem restrição adicional na CA|serverAuth|
|SAN|Não se aplica à CA|IP configurado, inclusive loopback|

A emissão usa `openssl verify -x509_strict -purpose sslserver -CAfile practice-ca.crt -verify_ip IP server.crt`. Antes de publicar o perfil e ao carregar o servidor, uma conexão TLS em memória verifica chave privada, cadeia, período de validade e IP com a biblioteca ssl do próprio interpretador. O cliente exige VERIFY_X509_STRICT e confia somente na CA do perfil. A verificação de hostname continua habilitada. O formulário, controle de origem, CSRF e proteção das sessões permanecem ativos.

O comando `bash server.sh repair-tls` exige as travas do supervisor e do motor. Se a cadeia passar no teste local, não modifica nada. A chave emissora original era temporária. Se a cadeia falhar, a recuperação emite nova CA e certificado em diretório separado e só troca a referência em access.json por substituição atômica após as verificações. O perfil de autenticação permanece o mesmo, com senha, sessões e limitação de tentativas. export-ca usa o novo perfil TLS. Não transfira chaves privadas. Em caso de suspeita de comprometimento ou perda do cliente, use setup para trocar senha e invalidar sessões.

Uma reprodução adicional criou o perfil antigo sem AKI, com banco em KILL. A revisão nova recusou a cadeia, identificou a falta do AKI, reparou o perfil e preservou o certificado na segunda execução. O modo permaneceu KILL e integrity_check retornou ok. A regressão automatizada também exercita emissor incompatível, falha durante a troca, preservação do arquivo original, sessão e senha, recusa de IP incorreto, exportação da nova CA e impossibilidade de reparar enquanto o supervisor está ativo.

## SQLite

Na suíte anterior sem injeção de erro TLS, 62 testes passaram com três ResourceWarning de SQLite no Python 3.13. O gerenciador de contexto de sqlite3.Connection confirma ou reverte a transação, mas não fecha a conexão. Havia um uso em tests/test_phase3.py e dois em tests/test_server.py. As duas conexões de tools/mobile_smoke.py e o exemplo de backup também receberam fechamento explícito. A origem da mensagem pode aparecer em unittest.mock quando ocorre coleta de lixo.

Os caminhos normais de Ledger.tx e Access.tx já usavam closing. practice/ledger.py agora também fecha a conexão se falhar a configuração inicial antes do retorno ao gerenciador de contexto. Os testes forçam exceções durante a configuração e durante as duas modalidades de transação e verificam o fechamento. Não foram aplicados filtros para esconder o aviso.

## Testes realizados em Linux x86_64

|Execução|Biblioteca TLS do Python|Resultado|
|---|---|---|
|Suíte leve, Python 3.13.5|OpenSSL 3.5.7 de 9 jun 2026|65 aprovados em 14,662 s|
|Suíte leve, Python 3.12.14|OpenSSL 3.5.8 de 25 ago 2026|65 aprovados em 14,716 s|
|Suíte completa, Python 3.12.14 no venv|OpenSSL 3.5.8|90 testes e três subtestes em 41,66 s|
|Chromium 360 px em IP privado com CA confiável|Servidor Python 3.12.14|Login, abas, emergência, encerramento, reabertura e logout passaram. Duas decisões durante o fechamento do navegador|

O executável de emissão e verificação foi OpenSSL 3.5.7 de 9 jun 2026 em todas essas execuções. Os testes foram executados com avisos de recursos habilitados. Nenhum ResourceWarning de SQLite apareceu após a correção.

```sh
python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4
venv/bin/python -W always::ResourceWarning -m pytest -q
python -W always::ResourceWarning tools/mobile_smoke.py IP_PRIVADO
```

O último teste é opcional de desenvolvimento em Linux, com Chromium, Playwright e certutil. Não instale essas ferramentas no telefone para executar a suíte leve. No Termux o pacote openssl-tool é obrigatório. bash install.sh informa separadamente as versões do Python, da biblioteca ssl e do executável.

O catálogo local não oferecia Python 3.14.11. Os downloads de Python 3.14 e das fontes oficiais solicitadas retornaram 403. Não foi possível executar no Android ARM64, no Python 3.14.11 nem no OpenSSL 4.1.1. O reteste no aparelho é a confirmação restante. O banco real do usuário não foi acessado e não houve alteração de estratégia, risco financeiro, modelos ou capacidade de execução.
