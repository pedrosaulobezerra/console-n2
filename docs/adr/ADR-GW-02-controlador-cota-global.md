# ADR-GW-02: Controlador central para a cota global

- Status: aceita
- Data: 06/12/2026
- Contexto do projeto: serviço exclusivo Gateway de APIs (item 12), `docs/gateway-api.md`

## Contexto

Duas réplicas com `limit_req` deixariam passar o dobro do limite, porque cada processo nginx conta sozinho. É exatamente o que o item 12 pede para demonstrar (limite compartilhado).

## Decisão

Um **controlador** único (`console-gw-ctl`, Python só com biblioteca padrão, `127.0.0.1:9200`, usuário `gwctl`) que as duas réplicas consultam por `auth_request` a cada requisição. Ele guarda o balde de fichas global por cliente e o volume diário, persistido a cada 5 s. Responde só 204, 401 ou 403 (a réplica transforma 403 em 429).

## Alternativas consideradas

- Só `limit_req` no nginx: conta por réplica (é a contraprova do T-GW-07 e do P2).
- Redis + Lua: fora do Debian 13 (ver ADR-GW-01).
- Dividir o limite fixo entre as réplicas: desperdiça metade quando o tráfego vai todo para uma.

## Consequências

- T-GW-07 no Debian: 10,0 req/s aceitas com 20 req/s enviadas (10 em cada réplica); sem a cota global, 20,0 req/s. A mediana de 3 repetições (H2) está em `evidencias/T-GW-EXP-*.md`.
- Custo extra por requisição: uma consulta local com keep-alive (o p95 do controlador por passo está no relatório T-GW-EXP).
- O controlador vira ponto único de falha, tratado no ADR-GW-03.
