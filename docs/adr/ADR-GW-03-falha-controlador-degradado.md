# ADR-GW-03: Falha do controlador: modo degradado com taxa/2 por réplica

- Status: aceita
- Data: 06/12/2026
- Contexto do projeto: serviço exclusivo Gateway de APIs (item 12), `docs/gateway-api.md`

## Contexto

Se o controlador parar ou travar, o gateway não pode ficar fora do ar nem deixar passar mais que o limite global.

## Decisão

Cada réplica já tem carregado um **modo degradado**: confere a chave por um mapa local de hashes (njs) e aplica `limit_req` com **taxa/2 e rajada/2** do plano (`local_dividido`, padrão), então a soma das duas nunca passa do limite global. O tempo máximo de espera pelo controlador é 150 ms. O Admin pode trocar para `fechado` (503); `local_cheio` (limite inteiro em cada réplica) existe só para a demonstração.

## Alternativas consideradas

- Falhar fechado sempre: derruba o serviço inteiro por causa de uma peça de controle.
- Falhar aberto sem limite: qualquer chave válida passa sem controle.
- Controlador replicado com consenso: complexo demais para 2 vCPU e o prazo.

## Consequências

- T-GW-08 no Debian: parado, cerca de 5 req/s por réplica e 0 respostas 5xx; travado, p95 de 155 a 162 ms sem 5xx; `fechado` devolve 503. Os tempos de troca e de volta (H4) estão em `evidencias/T-GW-EXP-*.md`.
- Durante a falha o volume diário não é contado (aceito e documentado).
- Revogar uma chave continua valendo com o controlador fora, porque o executor atualiza também o mapa local.
