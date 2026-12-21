# Fase 3.1 • servidor privado para Android

Base de desenvolvimento f4153def5ae5d2889718c7ddc3247e7dcd24d0e5. [Instalação, backup, certificados e teste no aparelho](ANDROID_INSTALL.md). [Resultados](TEST_REPORT.md).

## O que mudou

O serviço do aparelho 1 atende diretamente o navegador do aparelho 2 em HTTPS. Só o servidor precisa de Termux e Python. A configuração local padrão seleciona 127.0.0.1. O modo Wi-Fi exige selecionar explicitamente um IPv4 privado existente. A porta continua 8501. O endereço configurado e os segredos residem no diretório privado do Termux. A inicialização falha se o perfil, a chave ou a configuração TLS não estiver disponível. Não existe alternativa por HTTP.

A interface mantém as abas e diagnósticos. Foram acrescentados formulário de autenticação, saída da sessão e tratamento de sessão expirada. Os agentes, as consultas públicas, as regras financeiras e o processamento separado do navegador foram preservados. A entrada segue fixa em US$ 1, sem Martingale, carteira, envio, assinatura ou resgate.

## Investigação de KILL às 15:40:36

Na base examinada, o botão de emergência em practice/app.js chama send('KILL'). O POST local para /control encaminhava action a practice/risk.py. A função command usava event(db, action, "Controle de prática") para qualquer comando aceito. Já a exceção do loop em practice/engine.py grava FAIL_SAFE e muda o modo para KILL. A recuperação da base não gera o texto relatado.

O registro informado é compatível com um comando aceito. Ele não identifica um toque, uma pessoa, o aparelho, um cliente local ou outro chamador de command. O banco físico não estava disponível. Não se pode atribuir o evento a uma falha de estratégia ou identificar retrospectivamente o autor.

A versão atual registra ação, horário Unix, modo anterior, versão do controle, IP da conexão HTTPS e uma etiqueta aleatória de auditoria por sessão. A etiqueta não autentica. O servidor ignora X-Forwarded-For para atribuição. Chamadas internas usam Processo local. O IP e a etiqueta permitem correlacionar comandos, sem comprovar identidade pessoal. A emergência continua imediata. O logout não cancela operações nem apaga uma emergência.

## Limites de confiança e autenticação

- practice/access.py usa OpenSSL na configuração local para emitir um certificado de servidor de 365 dias com SAN do IP escolhido. A CA por instalação usa caminho zero e chave temporária removida após emissão normal. Só o certificado público da CA é exportado. A instalação manual da CA no cliente é uma decisão de confiança. Nunca instale uma CA recebida de terceiros. Uma troca de IP ou nova configuração exige reinstalação da confiança e novo login.
- A senha não passa por linha de comando ou logs. PBKDF2-HMAC-SHA256 usa salt aleatório de 16 bytes e 600 mil iterações. Verificação com comparação de tempo constante. Falhas persistem no SQLite do perfil. Cinco erros por IP ou vinte no total em 15 minutos causam HTTP 429. Isso também pode bloquear temporariamente um usuário legítimo.
- Cookie __Host-practice aleatório de 256 bits, Secure, HttpOnly, SameSite=Strict e Path=/, sem Domain. Duração absoluta de sete dias. O servidor mantém apenas o hash da sessão, criação, expiração e etiqueta de auditoria. Logout revoga a sessão no servidor. Trocar o perfil invalida todas as sessões anteriores na instância ativa.
- practice/web.py aceita TLS 1.2 ou superior, Host exato e pares IPv4 privados no modo LAN. Não escuta 0.0.0.0, endereços públicos nem IPv6. Origem HTTPS exata nos POST, nonce de login ligado a cookie, cabeçalho X-CSRF-Token vinculado à sessão para controle e logout, formato e tamanho de corpo limitados, cache desativado e CSP. Apenas o formulário de login e sua submissão são públicos. Painel, script, /state, configurações, logs, /control, emergência e /research exigem sessão válida.
- O filtro RFC 1918 permite também redes privadas roteadas. Não é prova de que o cliente está no mesmo Wi-Fi. Use uma rede confiável sem encaminhamento de portas. Uma invasão do aparelho servidor, de um navegador autenticado ou do roteador está fora da garantia. Este é um servidor privado de usuário único baseado na biblioteca padrão Python, inadequado para publicação na internet.

## Operação e recuperação

server.sh chama service.py em Python isolado. A supervisão usa sessão de processo separada, entrada padrão fechada, log privado e travas flock para supervisor e motor. Termux:Boot é opcional. enable-boot cria um script dedicado em ~/.termux/boot. O script invoca a mesma rotina de partida e respeita a parada explícita. O serviço não requisita senha ao reiniciar. Uma falha de bind enquanto o Wi-Fi retorna provoca novas tentativas com espera crescente até 60 s.

|Evento|Efeito|
|---|---|
|Navegador fechado ou logout|Motor independente continua no estado atual|
|Encerrar no painel|STOP bloqueia novas entradas e mantém painel acessível|
|server.sh stop|Desliga serviço e mantém marcador de parada até start|
|Processo filho morre com erro ou sinal fatal|Supervisor vivo recria o servidor após espera. RUN retorna em PAUSE|
|Motor lança exceção no ciclo|FAIL_SAFE grava KILL. O servidor detecta o fim da thread e sai com erro para recuperação|
|KILL manual|Continua bloqueado após reinício. RESET deixa STOP e requer RUN separado|
|Android termina o supervisor ou todo o Termux|Sem garantia de recuperação até nova inicialização ou partida manual|

O banco practice.sqlite mantém o esquema financeiro existente. A retomada conserva verificações de integridade e referências, reconcilia recibos pendentes e vendas e cancela reservas sem recibo. O evento RECOVERY registra modo anterior e posterior. Os eventos SERVER_START, SERVER_EXIT, FAIL_SAFE e comandos ficam no SQLite. Os eventos do supervisor, PID, código de saída, atraso e paradas ficam em ~/.poly-practice/service.log, com hora UTC. Após SIGKILL não há como garantir um registro final escrito pelo processo morto. O monitor detecta saída e morte do motor, mas não todos os travamentos ou suspensões. O log local exige acompanhamento de espaço.

## Evidência e limitações

A execução ocorreu em Linux Cloud x86_64, Python 3.12.14 e OpenSSL 3.5.7. A implementação usa Python padrão, OpenSSL do Termux e recursos POSIX. Não exige pacote Python nativo externo. A revisão precisa de confirmação em Android ARM64 com Python 3.14.11. Os testes físicos comunicados para versões anteriores não validam esta atualização.

A consulta ao [repositório do Termux:Boot](https://github.com/termux/termux-boot) e ao README oficial retornou 403 no ambiente, inclusive após repetir a tentativa. A integração segue a convenção ~/.termux/boot e foi exercitada em ambiente temporário, sem observar o Android iniciar o complemento. A confiabilidade depende de desbloqueio, políticas do fabricante, bateria e rede.

Os testes de navegador usaram um endereço IPv4 privado do Cloud, Chromium separado do servidor e CA instalada em perfil temporário. Não houve teste entre aparelhos físicos independentes. O procedimento final no [guia Android](ANDROID_INSTALL.md#teste-físico-de-aceitação) inclui validação do segundo telefone, persistência da emergência e boot real.
