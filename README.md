# Intervalo 5m • Polymarket em prática

**[C2-S2 · Resiliência transacional e evidências](C2_S2.md)** · **[Atualização supervisionada no Termux](C2_S2_TERMUX.md)**. Perfil já migrado em KILL. Mantenha o bloqueio, preserve os auxiliares do SQLite e valide primeiro em perfis descartáveis. A revisão não autoriza retomada da coleta. Consulte o parecer separado sobre a inicialização lenta antes de planejar uma janela física.

[C2-S1 · Encerramento supervisionado no Termux](C2_S1.md) permanece como referência da versão anterior. Não refaça a migração nem combine roteiros de versões diferentes.

**[C2 · Proteção do SQLite e isolamento dos WebSockets](PHASE630.md)** · [Procedimento de reintegração no Termux](C2_TERMUX.md) · [Emergência C1](PHASE631.md). Se você está recuperando o perfil danificado da 6.2, mantenha o serviço parado. Siga somente o procedimento C2 para esse incidente. Não execute setup, restauradores ou instruções de atualização das versões anteriores. O proprietário concluiu a reintegração em KILL e relatou uma parada incompleta.

**[Fase 6.2 · Ingestão integrada, auditoria e treinamento](PHASE62.md)** · [Atualizar e medir no Termux](PHASE62.md#termux). A validação física desta revisão está pendente.

**[Fase 6.1 · Correção de ingestão no Termux](PHASE61.md)** · Atualize antes de usar os especialistas. Confira o backup, os testes e os três ensaios de rede no relatório.

**[Fase 6 · Especialistas em carteira separada](PHASE6.md)** · [Backup, atualização e reversão no Termux](PHASE6.md#termux) · [Resultados Cloud](TEST_REPORT.md). Comece em Pausa e abra Agentes. A estratégia principal continua F5. Treinamento depende de amostras novas e rótulos oficiais.

**[Fase 5 · Estratégia adaptativa simulada](PHASE5.md)** · [Atualização no Termux](ANDROID_INSTALL.md) · [Resultados](TEST_REPORT.md). Sem entradas exploratórias na carteira principal. Perfis anteriores mantêm seus limites. Confira Configurações e Desempenho → Comparar estratégias. 97 testes físicos da F5 informados pelo proprietário.

**[Fase 4.1 · Resiliência do HTTPS](PHASE41.md)** · [Atualização Termux](ANDROID_INSTALL.md) · [Testes na Cloud](TEST_REPORT.md). O proprietário confirmou a Fase 4.1.1 no aparelho.

**[Fase 4 · Pesquisa de previsão e capital](PHASE4.md)** · Referência histórica do laboratório anterior à F5. [Atualizar pelo Termux](ANDROID_INSTALL.md#fase-4) · [Evidências](TEST_REPORT.md).

**[Fase 3.1 · Servidor Android](PHASE31.md)** · [Instalação e atualização com backup](ANDROID_INSTALL.md) · [Pesquisa quantitativa](PHASE3.md). HTTPS obrigatório, acesso privado por navegador e prática exclusiva.

Simulador local para mercados de cinco minutos de BTC, ETH, SOL, XRP, DOGE, HYPE e BNB. Interface em português. Somente consultas públicas e execuções fictícias. O sistema inicia encerrado. Sem chaves, assinatura, resgate, Redis, modelo pago ou Martingale. Não há implementação de modo real nesta versão.

**[Instalar pelo celular Android](ANDROID_INSTALL.md)** · [Guia de uso](USER_GUIDE.md) · [Status](DEVELOPMENT_STATUS.md)

Em uma cópia da branch bot-v2-development, com Python 3.11 ou posterior para os backups C2 (hashlib.file_digest):

```sh
bash install.sh
bash server.sh setup
# Instale o certificado público conforme o guia Android.
bash server.sh start
```

O padrão é https://127.0.0.1:8501 no mesmo dispositivo. Para dois aparelhos, configure o IP privado durante o setup conforme o guia Android. Selecione ativos em Configurações e pressione Iniciar. BTC é o ativo inicial. A prática agora dimensiona por risco e pode se abster. O painel é servido por Python e JavaScript local. Substitui o Streamlit para dispensar o conjunto de dependências nativas no Android. Os dados persistem em ~/.poly-practice/practice.sqlite.

## Desenvolvimento

- [Implementação e matriz de correções](IMPLEMENTATION_REPORT.md)
- [Testes e limites de evidência](TEST_REPORT.md)
- [Segurança](SECURITY_REPORT.md)
- [Mudanças](CHANGELOG.md)
- [Auditoria original](audit/AUDIT_REPORT.md)

Use `python -I -S run.py` para iniciar diretamente. O script antigo bot.py conserva metadados de compatibilidade para testes. Não inicie snapshots de auditoria com credenciais. As decisões são experimentais. Nenhuma rentabilidade foi demonstrada.
