# Rastreabilidade: Gateway de APIs (serviço exclusivo, item 12)

Requisito → componente → teste → evidência → commit. As evidências ficam em `evidencias/` com data e hora no nome; o experimento, em `evidencias/exp/`.

| ID | Requisito | Componente | Teste | Evidência | Commit |
|---|---|---|---|---|---|
| GW-R01 | Duas réplicas independentes do gateway com HTTPS pela CA do projeto | `console-gw@a` (8443) e `@b` (8444), `gateway/render_nginx.py`, CA em `/etc/console-gw/publico/ca.crt` | T-GW-01 | `T-GW-01-*.txt` | `d6e470e` |
| GW-R02 | Rotas da API de serviços, 404/405 em JSON, balanceamento entre 2 instâncias, `X-Request-Id`, log JSON | `gateway/api/console_gw_api.py` (9101/9102), upstream `svc` | T-GW-01, pytest `test_gw_render.py` | `T-GW-01-*.txt` | `d6e470e` |
| GW-R03 | API e controlador inacessíveis pela rede | usuários `gwapi`/`gwctl`, escuta em `127.0.0.1` (ADR-GW-06) | T-GW-01 | `T-GW-01-*.txt` | `d6e470e` |
| GW-R04 | Autenticação por chave de API; chave só como hash e fora de logs | `console-gw-ctl` (`/v1/decidir`), `gw.js` (degradado), ADR-GW-04 | T-GW-02, T-GW-05 P9 | `T-GW-02-*.txt`, `T-GW-05-*.txt` | `2ddebac` |
| GW-R05 | Revogação vale nas 2 réplicas em menos de 5 s | executor + reload do controlador e das réplicas | T-GW-02 A5 | `T-GW-02-*.txt` | `2ddebac` |
| GW-R06 | **Cota global entre réplicas** (taxa + rajada) | balde global no controlador, ADR-GW-02 | T-GW-07, T-GW-EXP H2 | `T-GW-07-*.txt`, `T-GW-EXP-*.md` | `2ddebac`, commit 4 |
| GW-R07 | Cota diária somando as réplicas, preservada ao reiniciar o controlador | contadores persistidos em `/var/lib/console-gw-ctl` | T-GW-03 | `T-GW-03-*.txt` | `2ddebac` |
| GW-R08 | **Comportamento na falha do controlador** (parado e travado) sem 5xx e sem passar do limite global | modo degradado `local_dividido`, tempo máximo de 150 ms, política `fechado`, ADR-GW-03 | T-GW-08, T-GW-EXP H4 | `T-GW-08-*.txt`, `T-GW-EXP-*.md` | `2ddebac`, commit 4 |
| GW-R09 | Gestão pelo console com versões imutáveis e aplicação segura (validação, reload escalonado, reversão) | `app/gw_service.py`, `app/gw_routes.py`, `console-gw-apply`, ADR-GW-05 | T-GW-04, pytest `test_gw_backend.py` | `T-GW-04-*.txt`, `T-GW-BACK-*.txt` | `2dc886e` |
| GW-R10 | Papéis Admin/Operador/Leitor no backend e auditoria das ações e recusas | `app/gw_routes.py`, `app/audit.py` | T-GW-05 | `T-GW-05-*.txt` | `2dc886e` |
| GW-R11 | Métricas e log na aba (p50/p95/p99, custo do gateway, 2xx/401/429/5xx, degradado) | `console-gw-read`, aba Gateway | pytest `test_gw_read.py`, T-GW-05 P3 | `T-GW-BACK-*.txt` | `2dc886e` |
| GW-R12 | Resiliência sob carga: falha de instância e de réplica | upstream com failover, réplicas independentes | T-GW-06 | `T-GW-06-*.txt`, `exp/T-GW-06-*.csv.gz` | commit 4 |
| GW-R13 | Custo do gateway p95 ≤ 5 ms até 200 req/s (H1) | réplica + controlador | T-GW-EXP H1 (P1) | `T-GW-EXP-*.md`, `exp/P1-*/` | commit 4 |
| GW-R14 | Capacidade ≥ 300 req/s sustentável, gargalo identificado (H3) | todo o caminho; monitor de CPU por componente | T-GW-EXP H3 (P3) | `T-GW-EXP-*.md`, `exp/P3-*/`, `exp/monitor-*.csv` | commit 4 |
| GW-R15 | Experimento de carga controlada com taxa constante, critérios de parada e 3 repetições | `tests/gw_carga.py`, `tests/gw_experimento.py`, ADR-GW-07 | pytest `test_gw_experimento.py` | `T-GW-EXP-*.md` | commit 4 |
| SEG-R01 | Painel do console em HTTPS, cookies Secure/HttpOnly/SameSite, sem IP forjável na auditoria | bloco `painel` da réplica a (443), `app/painel_https.py` | T-SEG-HTTPS, pytest `test_painel_https.py` | `T-SEG-HTTPS-*.txt` | commit 4 |

Decisões: `docs/adr/ADR-GW-01` a `ADR-GW-07`. Desenho completo e resultados: `docs/gateway-api.md`.
