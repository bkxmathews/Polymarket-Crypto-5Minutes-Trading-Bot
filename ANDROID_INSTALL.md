# Android · instalação local de prática

O primeiro aparelho pode hospedar o processo e abrir o painel no próprio navegador. Use Termux atual do [F-Droid](https://f-droid.org/packages/com.termux/) ou do [projeto Termux](https://github.com/termux/termux-app#installation), sem misturar assinaturas das lojas. Use o diretório privado do Termux. Não coloque o banco em armazenamento compartilhado.

Em um novo diretório no Termux, cole o bloco abaixo. Se o fork for privado, use o acesso GitHub autorizado do próprio aparelho. Nenhum segredo da Polymarket é necessário.

```sh
pkg update
pkg install -y python git
cd "$HOME"
git clone --single-branch -b bot-v2-development https://github.com/bkxmathews/Polymarket-Crypto-5Minutes-Trading-Bot.git poly-practice
cd poly-practice
uname -m
bash install.sh && bash start.sh
```

Abra **http://127.0.0.1:8501** no navegador do mesmo aparelho. Para retomar em outro dia, execute `cd ~/poly-practice && bash start.sh`. Para testes mínimos, use `python -m unittest tests.test_market tests.test_ledger tests.test_integrated`. Não instale requirements-dev.txt no celular. O legado de desenvolvimento depende de Nautilus e pacotes nativos sem garantia de wheel Android.

## Limites da verificação

O runtime usa Python 3.10+ com ssl, sqlite3, decimal, threading e fcntl no Android. Nenhum wheel ARM64 de terceiros é necessário para o painel. O instalador verifica o interpretador local. Linux x86_64 e viewport de celular testados. Não houve execução em aparelho Android, Bionic ou Termux ARM64 real. Confirme se a compilação local oferece SQLite, certificados TLS, travas e gravação em HOME. Não desative validação TLS. Se o Android suspender ou matar o aplicativo, as consultas param. Mantenha Termux ativo, considere termux-wake-lock durante o uso e termux-wake-unlock ao concluir, com atenção a bateria e temperatura. Não é um serviço 24/7.

## Segundo celular e hospedagem alternativa

Servidor restrito ao loopback. Para ver a mesma sessão pelo segundo celular, pode-se usar OpenSSH no Termux pela mesma rede privada confiável. No primeiro instale openssh, autentique por chave pública, desabilite senha e só então inicie sshd na porta padrão 8022. No segundo, com cliente SSH e chave autorizada, use `ssh -NT -L 8501:127.0.0.1:8501 -p 8022 USUARIO@IP_PRIVADO_DO_PRIMEIRO`. Abra o mesmo endereço local no segundo. Não exponha a porta HTTP à internet.

Alternativa se o telefone não conseguir manter o processo ativo: servidor Linux próprio com disco persistente, Python 3.10+, usuário dedicado e acesso SSH por chave. Execute o mesmo clone e start.sh na sessão remota, por exemplo em tmux. No Termux use `ssh -NT -L 8501:127.0.0.1:8501 USUARIO@SERVIDOR`. O navegador continua usando localhost. Hospedagem externa e disponibilidade permanente não foram contratadas nem verificadas.

## Atualizar a instalação após o primeiro teste Android

Pare o servidor no Termux com Ctrl+C. Na mesma instalação, execute:

```sh
cd ~/poly-practice && git pull --ff-only origin bot-v2-development && bash start.sh
```

Reabra http://127.0.0.1:8501. O banco em ~/.poly-practice permanece no lugar. A revisão adiciona uma tabela de diagnósticos e um índice. Se o intervalo salvo for 8 s, pause e ajuste para 5 s no painel. Consulte [diagnóstico de cotações](ANDROID_DIAGNOSTICS.md). Não apague o banco e não substitua alterações locais à força caso o Git recuse a atualização.

## Atualizar para a Fase 3

A versão anterior passou no teste físico informado pelo usuário com Python 3.14.11, SQLite e túnel SSH. A Fase 3 usa apenas biblioteca padrão e precisa de nova validação física. No primeiro aparelho, pare o servidor com Ctrl+C. O bloco faz uma cópia SQLite privada antes da atualização e interrompe em caso de falha.

```sh
cd ~/poly-practice && (
  set -e
  umask 077
  test "$(git branch --show-current)" = bot-v2-development
  python - <<'PY'
import sqlite3, pathlib, time
p = pathlib.Path.home()/".poly-practice"/"practice.sqlite"
if p.is_file():
    b = p.with_name("backup-" + str(time.time_ns()) + ".sqlite")
    with sqlite3.connect(p.as_uri()+"?mode=ro", uri=True) as src, sqlite3.connect(b) as dst:
        src.backup(dst)
        if dst.execute("pragma integrity_check").fetchone()[0] != "ok":
            raise SystemExit("Backup inválido")
    print(b)
PY
  git pull --ff-only origin bot-v2-development
  python -m unittest tests.test_market tests.test_ledger tests.test_integrated tests.test_phase3
  bash start.sh
)
```

Mantenha o túnel atual e recarregue o navegador. Verifique histórico, saldo e modo. Se a configuração anterior tiver outra stake, pause e salve 1. Para apenas coletar, use Pausar. Para simular, use Iniciar. Mantenha a saída experimental desligada no primeiro teste. Veja [Fase 3](PHASE3.md). Não rode uma versão antiga sobre o banco atualizado com vendas.
