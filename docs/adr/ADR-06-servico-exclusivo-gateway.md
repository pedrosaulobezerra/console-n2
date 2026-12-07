# ADR-06: Serviço exclusivo: Gateway de APIs com autenticação e cota global entre réplicas

- Status: aceita (validada pelo Prof. Matias) · Data: 06/12/2026 · Commits: `d6e470e`, `2ddebac`, `2dc886e`, `7bb0c3c`

## Contexto
O incremento 4 pede um serviço de rede exclusivo na turma, com utilidade empresarial, hipótese de desempenho, carga controlada, métricas e limites. Candidatos considerados: chrony (NTP), rsyslog central, Squid, e o item 12 da lista: *"Autenticação e cotas globais entre réplicas; demonstrar limite compartilhado e comportamento na falha do controlador"*.

## Alternativas
1. chrony ou rsyslog central: úteis, mas com pouca coisa a medir além de disponibilidade.
2. Squid: cache web exige Internet, que a rede `lab` não tem.
3. **Gateway de APIs com 2 réplicas, controlador de cota global e modo degradado (item 12).**

## Escolha
Opção 3. Duas réplicas nginx (`gw-a` :8443, `gw-b` :8444), controlador Python (`console-gw-ctl`, 127.0.0.1:9200) com balde global por cliente e cota diária persistida, API de serviços em 2 instâncias, gestão pelo console com versões imutáveis. Decisões internas em `ADR-GW-01` a `ADR-GW-07`.

## Justificativa (utilidade empresarial)
Empresas expõem APIs internas (inventário, estado de serviços) a vários sistemas. Um gateway centraliza chaves, revogação e limites por cliente. Com mais de uma réplica, o limite precisa ser global, senão cada réplica deixa passar o limite inteiro. Também é preciso decidir o que acontece quando o controlador cai: abrir com limite reduzido ou fechar. O experimento mede exatamente esses pontos.

## Consequências
- (+) Hipóteses H1–H4 atendidas: custo p95 ≤ 2 ms até 200 req/s; limite compartilhado 10,0 req/s (×20,0 sem cota global); 700 req/s sustentáveis; falha do controlador sem 5xx (`evidencias/T-GW-EXP-20261206-1747.md`).
- (+) Reaproveita o molde de executor e versões dos outros módulos; a réplica `gw-a` também passou a servir o painel em HTTPS.
- (−) Mais 5 unidades systemd e 2 usuários técnicos (`gwapi`, `gwctl`) numa VM de 2,5 GB.
- (−) No modo degradado a cota diária não é contada (risco aceito, limitado pela taxa ÷ 2).
