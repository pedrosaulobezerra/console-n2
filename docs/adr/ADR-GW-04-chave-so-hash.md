# ADR-GW-04: Chave de API guardada só como hash

- Status: aceita
- Data: 06/12/2026
- Contexto do projeto: serviço exclusivo Gateway de APIs (item 12), `docs/gateway-api.md`

## Contexto

Uma chave vazada em banco, log, configuração ou evidência daria acesso a quem a lesse.

## Decisão

A chave (`gw_<prefixo 8>_<32 aleatórios>`) aparece **uma única vez** na criação. O banco guarda prefixo + SHA-256; o controlador e o mapa do degradado só conhecem o hash. A réplica remove `X-Api-Key` antes de repassar para a API.

## Alternativas consideradas

- Guardar a chave cifrada: a chave de cifra teria que estar no mesmo servidor.
- JWT assinado: revogação imediata exigiria lista de bloqueio, e a cota global precisa do controlador de qualquer jeito.

## Consequências

- T-GW-02 A6/A7 e T-GW-05 P9: a chave não aparece em logs, configuração, contadores, auditoria nem journal.
- Chave perdida não se recupera: cria-se outra e revoga-se a antiga.
