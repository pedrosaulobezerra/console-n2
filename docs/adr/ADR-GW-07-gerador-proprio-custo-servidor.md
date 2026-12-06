# ADR-GW-07: Gerador de carga próprio, de taxa constante, e custo medido no servidor

- Status: aceita
- Data: 06/12/2026
- Contexto do projeto: serviço exclusivo Gateway de APIs (item 12), `docs/gateway-api.md`

## Contexto

Ferramentas como `ab` usam modelo fechado (N conexões em laço): quando o servidor atrasa, o gerador manda menos e o atraso some das medidas. O Ubuntu não tem internet para instalar k6 ou wrk.

## Decisão

`tests/gw_carga.py` (biblioteca padrão): **taxa constante** (modelo aberto), latência contada do instante agendado, vários processos e threads com keep-alive, CSV por requisição e critérios de parada. O **custo do gateway** é medido no servidor (`$request_time − $upstream_response_time` no log JSON), separado por passo pelas pausas do gerador.

## Alternativas consideradas

- `ab`/`wrk`: modelo fechado ou indisponíveis offline.
- Medir o custo só no cliente: mistura rede e TLS do Ubuntu com o gateway.

## Consequências

- Achou o atraso de ~40 ms por Nagle na API (corrigido no commit 4).
- Resolução de 1 ms no custo do servidor (limite do `$request_time` do nginx).
