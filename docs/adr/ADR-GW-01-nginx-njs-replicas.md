# ADR-GW-01: nginx + njs nas réplicas do gateway

- Status: aceita
- Data: 06/12/2026
- Contexto do projeto: serviço exclusivo Gateway de APIs (item 12), `docs/gateway-api.md`

## Contexto

O item 12 pede duas réplicas de gateway com autenticação e cota. O Debian tem 2 vCPU e 4 GB, e já roda DNS, DHCP, e-mail, FTP, o console e o laboratório. Não há internet nas VMs para baixar pacotes de fora do Debian.

## Decisão

Usar dois processos **nginx** independentes (`console-gw@a` na 8443 e `console-gw@b` na 8444), do pacote do Debian, com o módulo **njs** (`libnginx-mod-http-js`) só para calcular o hash da chave no modo degradado.

## Alternativas consideradas

- Kong ou APISIX: precisam de PostgreSQL ou etcd e ocupam centenas de MB.
- OpenResty (nginx + Lua): o módulo Lua não está no Debian 13.
- Gateway escrito em Python: seria o gargalo do experimento e teria que reimplementar TLS, keep-alive e failover.

## Consequências

- ~10 a 20 MB por réplica; `auth_request`, `limit_req`, upstream com failover, log JSON com tempos e `nginx -t` prontos.
- Reload sem derrubar conexões, usado na aplicação escalonada (T-GW-04 V6).
- A lógica de cota fica fora do nginx (ADR-GW-02), porque o `limit_req` conta por processo.
