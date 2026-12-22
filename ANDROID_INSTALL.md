# Android • servidor de prática 6

**[Fase 6.2 · Ingestão integrada, auditoria e treinamento](PHASE62.md)** · [Atualizar e medir no Termux](PHASE62.md#termux). A validação física desta revisão está pendente.

**[Fase 6.1 · Correção de ingestão no Termux](PHASE61.md)** · Atualize antes de usar os especialistas. Confira o backup, os testes e os três ensaios de rede no relatório.

O aparelho 1 executa Termux, Python e o banco privado. O aparelho 2 só precisa do navegador após instalar uma vez o certificado público. A senha é exclusiva do painel. Nunca use senha financeira, frase de recuperação ou chave de carteira.

## Fase 6

Para o servidor que já executa 624088b, siga [backup, atualização, comparação de canais e reversão](PHASE6.md#termux). O painel Agentes diferencia as fontes. Sem o marcador enabled o modo HTTP permanece disponível. O laboratório pode se abster indefinidamente se os dados forem insuficientes. A aprovação física da Fase 5 não valida esta atualização.

## Fase 5

Partindo de 1221583, pare com `cd ~/poly-practice && bash server.sh stop`. Use o [procedimento de atualização e backup SQLite](#atualização-termux-com-backup). Não execute setup nem repair-tls com o certificado válido. Se os testes passarem, execute `bash server.sh start && sleep 7 && bash server.sh status` e atualize a página no segundo aparelho. O servidor inicia com a prática parada ou pausada conforme recuperação. KILL é preservado.

O saldo anterior permanece na carteira principal. O histórico de oito perdas informado pelo usuário não foi copiado para a Cloud. No servidor, `python -I -S tools/audit_positions.py --official` confere os registros com dados públicos sem modificar o banco. Para consultar sem rede, retire --official.

Confira os tetos gravados em Configurações antes de iniciar. Um perfil com US$ 1 por ordem inclusive taxas pode continuar sem entradas. Consulte [regras, fórmulas e limites F5](PHASE5.md). Para observar dados e treinar sem comprar, use Pausar. O botão Comparar estratégias em Desempenho consulta as carteiras de pesquisa na sessão autenticada.

## Correção 4.1.1 para Termux sem os.link

Para quem está em `2dcfd53` com backup verificado e serviço parado, use o bloco seguinte no servidor. Se o serviço estiver ativo, pare antes com `bash server.sh stop`. Mantenha o projeto e o perfil no armazenamento privado do Termux.

```sh
cd ~/poly-practice &&
test "$(git branch --show-current)" = bot-v2-development &&
git pull --ff-only origin bot-v2-development &&
git rev-parse HEAD &&
bash install.sh &&
python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6 tests.test_ingestion tests.test_phase62 &&
bash server.sh start &&
sleep 7 &&
bash server.sh status
```

A verificação do instalador usa uma chave descartável. A instalação não precisa trocar a CA ou reconfigurar a senha. A suíte tem 97 testes. Um teste de criação de link simbólico pode aparecer como ignorado se o Python não expuser os.symlink. Esse recurso só monta a condição de teste. Nenhum teste exige os.link.

Confira HTTPS confirmado e o modo. O segundo aparelho continua no mesmo endereço HTTPS. Se ocorrer um erro, mantenha os arquivos de chave e trava, consulte `tail -n 40 ~/.poly-practice/service.log` e não compartilhe segredos. O arquivo health.key.lock permanecer no disco é normal. Apenas a trava do sistema operacional indica ocupação. [Diagnóstico e evidências](TEST_REPORT.md).

## Fase 4.1

Para atualizar o servidor em df18559, use `cd ~/poly-practice && bash server.sh stop`. Confirme “Serviço parado”. Se o processo antigo ainda estiver ativo, não inicie uma segunda cópia. Siga o [bloco de backup, pull e testes](#atualização-termux-com-backup). Depois execute o bloco abaixo.

```sh
cd ~/poly-practice &&
git rev-parse HEAD &&
bash server.sh start &&
sleep 7 &&
bash server.sh status
```

Confira HTTPS confirmado e o modo. Abra o mesmo endereço no segundo Android. Não repita setup ou repair-tls em um perfil válido. A interface pode ser recuperada sem interromper RUN. Após reinício do motor confira PAUSE ou o estado anterior de segurança. Não rearme uma emergência para testar. Consulte o [guia de diagnóstico e limites do Android](PHASE41.md).

## Correção TLS para instalações da Fase 4

**O pacote openssl-tool é obrigatório no Termux.** Ele fornece o executável openssl usado na emissão e nos testes. A biblioteca OpenSSL do módulo ssl do Python pode ter uma versão diferente. O instalador mostra ambas.

Para atualizar a partir de 1c510c3, confira o relógio automático e o IP do servidor. Encerre o modo manual com Ctrl+C ou execute `cd ~/poly-practice && bash server.sh stop`. Faça o [backup e a atualização](#atualização-termux-com-backup). O bloco abaixo repete os testes com avisos visíveis se você já fez o pull e instalou openssl-tool.

```sh
cd ~/poly-practice &&
bash install.sh &&
python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6 tests.test_ingestion tests.test_phase62 &&
bash server.sh repair-tls
```

A suíte agora contém 97 testes. Os certificados dos testes são temporários. A falha anterior dos testes, por si só, não indica que o certificado instalado precise ser trocado.

- **TLS estrito válido** significa que o perfil existente foi preservado. Não reinstale a CA.
- **Nova CA** significa que a cadeia anterior era incompatível ou incompleta. Execute `bash server.sh export-ca` e [transfira e instale apenas o novo certificado público](#configurar-o-acesso-uma-vez). Confira a impressão digital e remova a CA antiga dos aparelhos que a instalaram. O nome do novo arquivo é diferente. O IP, a senha, as sessões válidas e o histórico são preservados. Não ignore avisos TLS.
- Se o servidor nunca foi configurado, use a seção de configuração inicial. Para mudança de IP ou troca de senha, use setup em vez do reparo. Setup revoga as sessões existentes.
- Se a emissão ou validação falhar, não inicie o servidor nem apague arquivos. A configuração ativa permanece intacta. Confira data, hora, instalação do openssl-tool e a mensagem de erro.

Quando a cadeia estiver validada, execute `bash server.sh start && bash server.sh status`. Abra o endereço HTTPS configurado e confira saldo, histórico e modo. O reparo não altera o estado de emergência. Consulte o [relatório de compatibilidade](ANDROID_TLS_FIX.md).

## Antes de começar

- Use Wi-Fi de confiança nos dois aparelhos. Confira no Android o IPv4 do servidor. Neste exemplo ele é 192.168.1.8. Se possível, reserve esse endereço no DHCP do roteador. Não habilite encaminhamento de portas, DMZ, proxy público ou túnel para a internet. Evite rede de convidados com isolamento de clientes.
- Mantenha o Termux atual. Para instalação nova, use [Termux do F-Droid](https://f-droid.org/packages/com.termux/). Para inicialização automática, instale também [Termux:Boot](https://f-droid.org/packages/com.termux.boot/) da mesma origem e assinatura do Termux e **abra o complemento uma vez**. Não desinstale o Termux existente. Isso pode apagar seus dados.
- Pare o servidor anterior com Ctrl+C se estiver em primeiro plano. Em atualizações posteriores use `cd ~/poly-practice && bash server.sh stop`. No segundo aparelho pode encerrar o túnel antigo.
- Confira data e hora automáticas nos dois telefones. Use armazenamento privado do Termux, fora de Downloads, para o código e o SQLite.

## Atualização Termux com backup

Use este bloco na instalação existente. Ele faz um backup independente do SQLite antes de atualizar. Se ocorrer erro, interrompa e confira a mensagem. Não force a troca de branch nem apague o banco.

```sh
cd ~/poly-practice && (
  set -e
  umask 077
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
  python -W always::ResourceWarning -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3 tests.test_server tests.test_phase4 tests.test_resilience tests.test_android_key tests.test_phase5 tests.test_android_quotes tests.test_phase6 tests.test_ingestion tests.test_phase62
)
```

O banco continua em ~/.poly-practice/practice.sqlite. Os testes usam diretórios temporários. O teste do supervisor interrompe processos de teste próprios. O motor em PAUSE pode consultar cotações públicas. Não instale requirements-dev.txt no telefone.

### Somente na primeira instalação sem banco anterior

```sh
pkg update && pkg install -y python git openssl-tool
cd "$HOME" && git clone --single-branch -b bot-v2-development https://github.com/bkxmathews/Polymarket-Crypto-5Minutes-Trading-Bot.git poly-practice
cd ~/poly-practice && bash install.sh
```

## Configurar o acesso uma vez

No aparelho servidor, substitua o endereço caso tenha mudado.

```sh
cd ~/poly-practice
bash server.sh setup 192.168.1.8
```

Digite e confirme uma senha exclusiva de 14 a 128 caracteres. Ela não aparece na tela. Guarde a impressão digital SHA-256 exibida. Sem IP, `bash server.sh setup` seleciona **somente 127.0.0.1**. Cada nova execução de setup troca o certificado e invalida as sessões. Não repita a configuração a cada inicialização.

Para compartilhar o certificado público, execute `termux-setup-storage` se ainda não autorizou o armazenamento. Aguarde a permissão do Android e execute

```sh
bash server.sh export-ca
```

1. Abra Downloads e transfira apenas o arquivo **Practice-….crt** que acabou de ser indicado. Use compartilhamento direto entre os dois aparelhos identificados, por exemplo Quick Share. Nunca transfira a pasta privada, server.key, access.json ou os bancos.
2. No segundo Android procure em Configurações por **Instalar certificado**. Em geral fica em Segurança → Criptografia e credenciais → Instalar certificado → Certificado de CA. Escolha o arquivo transferido. Pode ser necessário desbloquear o aparelho. A instalação concede confiança local a uma autoridade. Só instale a que você gerou e transferiu diretamente. Confira nome e impressão digital com o primeiro aparelho nos detalhes da CA quando disponíveis.
3. O navegador precisa aceitar as CAs do usuário. Se uma política corporativa impedir o uso, a conexão não foi validada. Não aceite avisos de certificado, não habilite HTTP e não informe senha em página com erro de segurança. A chave da CA é temporária e removida na configuração normal. A chave do servidor fica privada.
4. Para usar o navegador também no aparelho 1, instale nele a mesma CA e use o endereço configurado. No modo LAN não há um segundo listener localhost. No modo local use https://127.0.0.1:8501.

## Iniciar e manter em segundo plano

No Termux do aparelho 1, após instalar e abrir Termux:Boot, execute

```sh
cd ~/poly-practice
bash server.sh enable-boot
bash server.sh start
bash server.sh status
```

O primeiro comando de serviço grava ~/.termux/boot/50-poly-practice. Para usar sem Termux:Boot, pule enable-boot. Start inicia o supervisor separado do terminal. Status mostra as travas, o endereço e as últimas mensagens. Supervisor e processo devem aparecer como True após a inicialização. Status também testa HTTPS local com autenticação independente. Confira o acesso pelo navegador do outro celular.

No aparelho 2, abra **https://192.168.1.8:8501/** com o IP configurado. Entre, confira histórico, saldo e estado. Adicione à tela inicial. Use o mesmo perfil normal do navegador. O relatório está em **https://192.168.1.8:8501/research**. Após sete dias ou logout é necessário entrar de novo. Limpar cookies ou navegar em modo privado também pode encerrar a sessão.

**Ligar o servidor e iniciar operações são ações distintas.** Após interrupção em RUN, o sistema volta em PAUSE e requer Iniciar pelo painel. Encerrado continua encerrado. Emergência exige Desarmar e depois Iniciar. Fechar o navegador ou sair da sessão não para o motor.

### Controles do servidor

|Necessidade|Comando no Termux do servidor|
|---|---|
|Verificar|bash server.sh status|
|Iniciar ou reativar após parada voluntária|bash server.sh start|
|Parar e impedir que o próximo boot reative o serviço|bash server.sh stop|
|Desinstalar apenas o script de boot|bash server.sh disable-boot|
|Executar manualmente em primeiro plano, sem supervisor|bash start.sh|
|Examinar o histórico do serviço|tail -n 40 ~/.poly-practice/service.log|

Não abra duas instâncias. Não execute o modo manual junto com o supervisionado. Se o IP mudar, a senha for esquecida, o telefone cliente for perdido ou o certificado do servidor se aproximar de 365 dias, pare o serviço, repita setup e export-ca, remova a CA antiga dos aparelhos e instale a nova. Depois use start. O setup não apaga a carteira simulada. Em atualizações comuns com o mesmo IP, basta stop, backup, pull, testes e start.

## Teste físico de aceitação

1. Confirme que o navegador do aparelho 2 abre o painel por HTTPS sem alerta e que uma aba privada não acessa /state ou /research sem login.
2. Em Pausar, confira o horário das cotações. Feche o navegador, aguarde dois minutos e reabra. Confira se foram gravadas leituras durante a ausência.
3. Acione emergência intencionalmente, confira o IP e o identificador de auditoria em Logs. Reinicie o aparelho 1 sem usar server.sh stop. Desbloqueie-o uma vez, aguarde o Wi-Fi e abra o favorito no aparelho 2. Confirme o estado de emergência antes de qualquer desarme.
4. Se não abrir, confira IP, relógio, certificado, isolamento de clientes, permissões de início automático e status no Termux. O supervisor aguarda o IP configurado e limita os reinícios técnicos. Se o Android encerrou todo o Termux, inicie o serviço manualmente.

Dependendo do fabricante, permita funcionamento em segundo plano e retire restrições de bateria do Termux e de Termux:Boot. Durante testes prolongados, termux-wake-lock pode reduzir suspensão de CPU. Libere com termux-wake-unlock. Monitore consumo, bateria e temperatura. Isso não impede o Android de encerrar processos ou restringir Wi-Fi. O servidor não oferece garantia 24/7.

## Fase 4

Em instalações antigas, valide a cadeia com o procedimento de correção TLS antes de iniciar. A senha, o endereço HTTPS e o script de boot continuam os mesmos. Pare o serviço com `cd ~/poly-practice && bash server.sh stop`. Faça o [backup e a atualização](#atualização-termux-com-backup). Depois execute

```sh
cd ~/poly-practice
bash server.sh start
bash server.sh status
```

Consulte /research na mesma sessão do navegador. Os novos dados estão em phase4. Pausar permite coletar sem criar novas compras. Iniciar permite as compras fictícias F5 e as comparações separadas do laboratório. Nenhuma carteira usa dinheiro real.

### Medição opcional do aparelho

Com o serviço parado, execute `python -I -S tools/phase4_probe.py 22` no diretório do projeto. Faz 22 ciclos com os sete ativos e um banco descartável. Verifique seconds, mean_cycle_s, max_cycle_s, errors, integrity e metrics.phase4.mean_decision_ms. Não estabelece meta de frequência. Observe a temperatura e o consumo de bateria. Depois reative o serviço com `bash server.sh start`.

### WebSocket opcional e experimental

Por padrão permanecem as consultas HTTP e não há pacote obrigatório novo. O conector opcional usa websockets 15.0.1. Os hosts públicos não puderam ser validados no Cloud. Use apenas para ensaio com o serviço parado. Se o pacote não puder ser instalado no seu Android, mantenha HTTP.

```sh
cd ~/poly-practice
pkg install -y python-pip
dest="$HOME/.poly-practice/stream"
mkdir -p "$dest"
WEBSOCKETS_NO_EXTENSIONS=1 python -m pip install --no-deps --target "$dest" websockets==15.0.1 &&
touch "$dest/enabled" &&
bash server.sh start
```

Sem o marcador enabled o motor não carrega o pacote opcional. Para voltar ao padrão, pare o serviço, renomeie o marcador com `mv ~/.poly-practice/stream/enabled ~/.poly-practice/stream/disabled` e execute `bash server.sh start`. Confira latest, chart.source, latency_ms e errors do relatório. Na F6, o conector multiplexa uma conexão Binance e outra de notificações CLOB. A atualização HTTP dos livros é separada por ativo. Comece com BTC. As restrições de rede, bateria e suspensão do Android continuam aplicáveis.
