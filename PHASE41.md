# Fase 4.1 • Resiliência do servidor de prática

Base auditada em `df185595a9f46fac746c1e8e6335f31fd59b8d23`. Mesma interface, autenticação, CA, banco e estratégias. Sem migração financeira, execução real ou alteração de dimensionamento. [Atualização no Termux](ANDROID_INSTALL.md) e [resultados](TEST_REPORT.md).

## O que explica o incidente

Na versão instalada, `run.py` carrega o servidor isolado. `practice/access.py` valida a cadeia estrita em memória e carrega endereço único e perfil de autenticação. `practice/web.py` abre o socket nesse IP, inicia o motor em outra thread e serve HTTPS. `service.py` verificava apenas a saída do processo. Um processo existente com motor ativo e porta fechada satisfazia esse teste indefinidamente.

- O erro 111 no IP configurado é compatível com ausência de escuta ou rejeição TCP local. O erro no loopback é esperado quando se escuta apenas no IP Wi-Fi. Falhas de senha e de validação TLS ocorrem em outra etapa, após estabelecer TCP.
- No caminho antigo de encerramento, a sinalização de parada e o fechamento da porta precediam o join sem prazo. Um ciclo em curso poderia terminar ou bloquear. Vários ciclos novos e continuados exigem outra explicação. Não há rastreamento suficiente para atribuir o incidente ao join.
- O tratamento padrão de socketserver pode absorver OSError em accept. Falta de descritores, fila saturada, alterações do endereço ou perda do listener são hipóteses. Saturar os handlers nos testes gerou falha na conexão TLS, sem provar o motivo do erro 111 original. O código antigo não registrava a saúde do listener nem o estado da rede nesse instante.
- Reproduzimos o sintoma fechando deliberadamente um socket ativo, com novas conclusões do motor, e separadamente bloqueando respostas HTTPS. A causa inicial no telefone permanece indeterminada.

## Como funciona

1. `bash server.sh start` mantém um supervisor independente. A cada 5 s, ele testa por bind temporário se o IPv4 configurado ainda é local, sem netlink, e consulta apenas esse IP. O teste fecha o socket temporário sem escutar. A conexão HTTPS tem prazo de 2 s, CA do perfil, verificação do IP e X.509 estrito. O modo manual `bash start.sh` não conta com a sondagem externa e reinício pelo supervisor.
2. `GET /health` exige origem no próprio endereço local, Host exato e assinatura HMAC-SHA256, com nonce aleatório e tolerância de 15 s. O desafio é somente de leitura. A chave de 32 bytes em `~/.poly-practice/health.key` tem permissão 0600, não é a senha e não autoriza comandos. Não compartilhe esse arquivo. O cliente verifica o nonce devolvido e o supervisor compara o PID do filho. O handler lê as bases de sessão e de controle. A sonda não exercita renderização, login completo ou a rota do segundo celular.
3. `practice/health.py` mede idades com relógio monotônico. `engine` avança após o commit do ciclo, inclusive STOP e KILL. `market:ativo` mede a coleta e o registro da decisão. `lab:ativo` mede chamadas de processamento e `refresh:ativo` as notificações do fluxo opcional. COMPLETED indica retorno do método, sem implicar nova amostra ou negociação. `interface` indica o laço de aceitação e `https` a consulta autenticada. Sem amostra não se produz batimento artificial. Idades podem crescer para ativos desativados.
4. A cada 250 ms o processo verifica o motor, a thread de escuta e SO_ACCEPTCONN. Se perder a escuta ou receber SIGUSR1 após três falhas de sondagem, descarta só a geração antiga do HTTPS. Limita a 16 atendimentos, 3 s de handshake, 5 s de inatividade e cerca de 12 s por conexão enquanto o laço responde. Interrompe os sockets, aguarda até 1 s pelo listener mais 1 s pelos atendimentos. Se não drenarem, escala a recuperação. O novo listener reutiliza perfil, sessão, motor, eventos, banco e trava. Não executa recover nem reapresenta ordens. Há até três tentativas em 300 s, com espera crescente em erro de bind.
5. Seis falhas seguidas de HTTPS ou três observações consecutivas de motor sem progresso há mais de 90 s levam à substituição do processo. O intervalo de coleta configurável alcança 60 s. Falhas de API que deixam o ciclo concluir não justificam reinício. Um bloqueio prolongado de E/S que paralise o ciclo inteiro pode ser classificado como travamento. O monitor não diagnostica o motor via HTTPS enquanto o IP está ausente.
6. Na saída, o motor recebe sinal e até 5 s para terminar. Há limite interno de 10 s e limite externo de 12 s após SIGTERM, seguido de SIGKILL e até 3 s para recolher o filho. Sem confirmação de saída não se inicia outro. A trava de processo protege o banco também contra partida manual concorrente. O supervisor espera 1, 2, 4 s e assim por diante até 60 s, voltando a 1 s após execução superior a 60 s. Após quatro reinícios em 600 s interrompe as tentativas e registra RESTART_LIMIT. Corrija a causa antes de iniciar de novo.
7. O reinício completo mantém a reconciliação transacional de Ledger.recover. Verifica integridade, aplica recibos UNKNOWN uma vez, cancela reservas e aceitações sem recibo, reconcilia saídas e interrompe intenções pendentes do laboratório. Preserva posições preenchidas, resultados, amostras e sessões de autenticação válidas. RUN volta em PAUSE. KILL permanece até o comando explícito de rearme. STOP do painel encerra a prática e mantém o painel. `bash server.sh stop` cria o marcador disabled que também bloqueia boot.

## Diagnóstico no aparelho

Use `bash server.sh status` e `tail -n 60 ~/.poly-practice/service.log`. Os horários de log são UTC. Eventos de transição incluem último progresso observado, idades em segundos, PID, geração e latência quando disponíveis. Erros de rede registram classe e código. Não publique cookies, banco, perfil, chaves nem logs brutos.

|Indicação|Interpretação e ação|
|---|---|
|Supervisor True e processo True|Travas ocupadas. Confira também HTTPS confirmado, modo e idade do motor.|
|WATCH_OK|Última verificação bem-sucedida na transição de estado. Use status para uma leitura atual.|
|NO_MARKET, INVALID_DATA, VETO, EXTERNAL_ERROR|Mercado fechado ou 404, dados inválidos, veto ou erro de comunicação. Verifique os motivos no painel. Não altere proteções.|
|INTERNAL_ERROR, ERROR, WATCH_STALLED|Examine eventos e o último componente em processamento. A idade do motor decide a escalada.|
|ACCEPT_ERROR, HTTPS_BUSY, PROBE_FAILURE|Verifique código, carga e rede. LISTENER_LOST e LISTENER_RECOVERED permitem comparar gerações sem mudança de PID.|
|WATCH_OFFLINE, WAIT_CONFIGURED_IP|Restaure o Wi-Fi e o endereço cadastrado. Não há abertura em outro IP ou em todas as interfaces.|
|WATCH_RESUME|Retorno da rede, relógio recuou ou intervalo entre verificações superior a 15 s. Contadores reiniciados e tolerância de 25 s para o motor.|
|WATCH_RESTART, TECHNICAL_RESTART|Confira o modo e a reconciliação antes de voltar a RUN.|
|SHUTDOWN_FAILURE, STOP_TIMEOUT, REAP_FAILED|Encerramento incompleto. Verifique status antes de qualquer ação. Não exclua travas ou arquivos SQLite.|

O IP pode continuar atribuído mesmo com o ponto de acesso inacessível. Reserve o endereço pelo DHCP do roteador e use uma rede privada confiável. Em troca permanente de IP, prefira restaurar a reserva. Se necessário reconfigure conscientemente conforme o guia, pois setup troca a CA e revoga sessões. Nunca aceite um aviso de certificado. Não há redirecionamento para HTTP.

No Android, permita execução em segundo plano e defina bateria sem restrições para Termux e Termux:Boot quando disponível. Um wake lock pode reduzir suspensões com custo de energia. O sistema pode congelar ou matar os dois processos. Nesse caso nenhum watchdog interno consegue atuar até o retorno do Termux. O boot é opcional e não substitui monitoramento externo. Verifique espaço livre, inclusive tamanho do service.log, que não tem rotação automática.
