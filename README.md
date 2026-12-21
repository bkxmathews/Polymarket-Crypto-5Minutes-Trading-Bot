# Intervalo 5m • Polymarket em prática

**[Fase 3](PHASE3.md)** · Compras V2 exclusivamente simuladas com orçamento fixo de US$ 1. Previsões em paralelo, saída antecipada experimental desligada por padrão. [Atualização Termux com backup](ANDROID_INSTALL.md#atualizar-para-a-fase-3) · [Métricas locais](http://127.0.0.1:8501/research).

Simulador local para mercados de cinco minutos de BTC, ETH, SOL, XRP, DOGE, HYPE e BNB. Interface em português. Somente consultas públicas e execuções fictícias. O sistema inicia encerrado. Sem chaves, assinatura, resgate, Redis, modelo pago ou Martingale. Não há implementação de modo real nesta versão.

**[Instalar pelo celular Android](ANDROID_INSTALL.md)** · [Guia de uso](USER_GUIDE.md) · [Status](DEVELOPMENT_STATUS.md)

Em uma cópia da branch bot-v2-development, com Python 3.10 ou posterior:

```sh
bash install.sh
bash start.sh
```

Acesse [127.0.0.1:8501](http://127.0.0.1:8501) no mesmo dispositivo. Selecione ativos em Configurações e pressione Iniciar. BTC é o ativo inicial e a stake é fixa em US$ 1. O painel é servido por Python e JavaScript local. Substitui o Streamlit para dispensar o conjunto de dependências nativas no Android. Os dados persistem em ~/.poly-practice/practice.sqlite.

## Desenvolvimento

- [Implementação e matriz de correções](IMPLEMENTATION_REPORT.md)
- [Testes e limites de evidência](TEST_REPORT.md)
- [Segurança](SECURITY_REPORT.md)
- [Mudanças](CHANGELOG.md)
- [Auditoria original](audit/AUDIT_REPORT.md)

Use `python -I -S run.py` para iniciar diretamente. O script antigo bot.py conserva metadados de compatibilidade para testes. Não inicie snapshots de auditoria com credenciais. As decisões são experimentais. Nenhuma rentabilidade foi demonstrada.
