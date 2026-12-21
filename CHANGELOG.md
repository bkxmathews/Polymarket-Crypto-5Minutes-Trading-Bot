# Linha de desenvolvimento V2

**[Fase 3](PHASE3.md)** · Compras V2 exclusivamente simuladas com orçamento fixo de US$ 1. Previsões em paralelo, saída antecipada experimental desligada por padrão. [Atualização Termux com backup](ANDROID_INSTALL.md#atualizar-para-a-fase-3) · [Métricas locais](http://127.0.0.1:8501/research).

Partida em audit-complete, 03fea3a. A auditoria original permanece em audit/.

- A/B — removidos executores reais, resgate, patches de envio e controlador Redis. Desassociado .env do índice da branch. Testes antigos adaptados ao executor assíncrono.
- C–F — descoberta pública, identidade por token, diário SQLite, reservas, proteção de risco e liquidação exclusivamente por vencedor.
- G/H — política determinística, replay, painel local móvel, trava de processo, controles e telemetria.
- I/J — instalação leve, testes integrados e relatórios. Não há migração automática do histórico antigo ou de configurações financeiras.

## Revisão das cotações após uso em Termux

- Coleta concorrente dos dois livros, agendamento entre inícios e padrão de 5 s para configurações novas.
- Revalidação dupla para divergência de referência antiga, quantidade mínima do livro e histórico com validade própria.
- Diagnóstico de preço, latência, níveis, recusas e recuperação de preço inicial em registros antigos. [Relatório](ANDROID_DIAGNOSTICS.md).
