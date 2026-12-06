# Desenho: Gateway de APIs (serviço exclusivo, incremento 4)

Versão 1.0 (06/12/2026; commits 1 `d6e470e`, 2 `2ddebac` e 3 `2dc886e` aplicados; commit 4 com o experimento, o painel em HTTPS e esta documentação). **Aprovado pelo usuário e pelo Prof. Matias** (item 12 da lista de serviços exclusivos do enunciado: *"Autenticação e cotas globais entre réplicas; demonstrar limite compartilhado e comportamento na falha do controlador"*). As decisões da seção 10 estão detalhadas em `docs/adr/ADR-GW-01` a `07`; a ligação requisito → componente → teste → evidência → commit está em `docs/rastreabilidade-gateway.md`.

## 1. Resumo

1. **Plano de dados:** duas **réplicas** independentes do gateway (dois processos nginx separados: `gw-a` na porta 8443 e `gw-b` na 8444, HTTPS, nas redes `192.168.100.10` e `192.168.56.10`). As duas encaminham para uma **API de serviços da rede** que roda em 2 instâncias escondidas em `127.0.0.1` (9101/9102).
2. **Plano de controle:** um **controlador** (`console-gw-ctl`, `127.0.0.1:9200`) que as duas réplicas consultam a cada requisição. Ele confere a **chave de API** e aplica a **cota global** do cliente: limite de taxa (req/s) e volume diário (req/dia), **somados entre as réplicas**.
3. **Falha do controlador:** cada réplica tem um **modo degradado** já carregado, que entra sozinho quando o controlador não responde. Ele confere as chaves por uma cópia local (só os hashes) e aplica um **limite local de taxa/2**, para que a soma das duas réplicas nunca passe do limite global. O Admin pode trocar essa política para `fechado` (devolve 503).
4. **Plano de gestão:** o **console**, com a aba "Gateway", Admin/Operador/Leitor e auditoria. Ele gera a configuração do banco e aplica por um executor root restrito (`nginx -t`, reload, confirmação e reversão automática), no mesmo molde de DNS/DHCP.
5. **Experimento de carga controlada** a partir do Ubuntu: custo do gateway, limite compartilhado, capacidade e falha do controlador, com p50/p95/p99, taxa de erros e limites de parada.

## 2. Escolha de tecnologia

| Peça | Escolha | Por quê |
|---|---|---|
| Réplicas | **nginx** (pacote Debian 13) + **njs** (`libnginx-mod-http-js`, também no Debian 13) | ~10–20 MB por réplica; `auth_request`, `limit_req`, `upstream` com failover, log JSON com tempos, `nginx -t` e reload sem derrubar conexões |
| Controlador | **Python, só biblioteca padrão** (~25 MB) | Os contadores globais precisam de um lugar só. O `limit_req` do nginx conta só dentro do próprio processo, então duas réplicas com `limit_req` deixariam passar o dobro. Isso é exatamente o problema que o item 12 pede para demonstrar |
| API de serviços | Python, só biblioteca padrão, 2 instâncias | Somente leitura, sem dependências, dá o tempo de serviço controlado do experimento |
| Descartados | Kong/APISIX (precisam de PostgreSQL/etcd, centenas de MB), Redis + OpenResty (o módulo Lua não está no Debian 13), gateway todo em Python (seria o gargalo do experimento) | |

## 3. Arquitetura

```
 Ubuntu (192.168.100.20) / Windows (192.168.56.1)
          │ HTTPS                      │ HTTPS
          v                            v
   gw-a :8443 (nginx)           gw-b :8444 (nginx)          ← réplicas independentes (PLANO DE DADOS)
   │  1. auth_request ────┐     │  1. auth_request ────┐
   │                      v     │                      v
   │            console-gw-ctl 127.0.0.1:9200           ← controlador (PLANO DE CONTROLE)
   │            chaves (hash) · token bucket global por cliente · cota diária
   │            204 ok | 401 chave inválida | 403→429 limite | sem resposta → modo degradado
   │  2. proxy_pass                │  2. proxy_pass
   v                               v
   upstream svc: console-gw-api@9101 , @9102 (127.0.0.1)

 console-n2 (Flask) ── gera config do banco → staging → sudo -n console-gw-apply <id>   (PLANO DE GESTÃO)
                    ── sudo -n console-gw-read metrics|log
                    ── GET 127.0.0.1:9200/estado (contadores globais, modo)
```

**Rotas públicas** (as mesmas nas duas réplicas):

| Rota | Chave | Destino |
|---|---|---|
| `GET /gw/health` | não | a réplica (vivo + versão da configuração) |
| `GET /gw/ca.crt` | não | certificado público da CA da empresa.test |
| `GET /v1/eco?atraso_ms=N` | sim | resposta com atraso controlado (0–200 ms): alvo do experimento |
| `GET /v1/servicos` | sim | estado de named, kea, postfix, dovecot, vsftpd, ssh, apache2, console-n2 |
| `GET /v1/inventario/dns`, `/dhcp` | sim | instantâneo JSON que o console grava a cada mudança |
| outras | — | 404 JSON; método diferente de GET → 405 JSON |

## 4. Autenticação e cota global

**Chave de API:** `gw_<prefixo 8>_<32 aleatórios>`. Aparece **uma vez** na criação. O banco guarda prefixo + SHA-256. O console publica `consumidores.json` (hash → cliente, plano) para o controlador e, para o modo degradado, um mapa hash → cliente em cada réplica. Nenhum arquivo, log ou evidência contém a chave.

**Caminho normal** (por requisição): a réplica faz `auth_request` ao controlador (localhost, keep-alive, tempo máximo de 150 ms). O controlador calcula o hash da chave e procura o cliente. Depois tira 1 ficha do **balde global** do cliente (taxa + rajada do plano) e soma 1 no **volume diário**. Respostas:
- `204`, com `X-Gw-Cliente` e `X-Gw-Restante`;
- `401` (chave inválida);
- `403` com `X-Gw-Motivo: taxa|cota_diaria`, que a réplica converte em **429** JSON com `Retry-After`.

O volume diário vai para disco a cada 5 s, então sobrevive a um reinício do controlador (perde no máximo 5 s de contagem).

**Planos** (aprovados):

| Plano | Taxa global | Rajada | Volume/dia | Uso |
|---|---|---|---|---|
| `padrao` | 10 req/s | 20 | 50 000 | clientes comuns |
| `alto` | 100 req/s | 50 | 1 000 000 | integrações |
| `demo` | 10 req/s | 10 | 100 | demonstrar a cota diária na apresentação |
| `experimento` | 1000 req/s | 200 | sem limite | só para o teste de capacidade, desativado fora dele |

Requisições **sem** chave: 20 req/s por IP em cada réplica, para proteger o controlador. Tentativas com chave inválida aparecem nos contadores do controlador (`invalidas`).

## 5. Comportamento na falha do controlador

| Situação | Como a réplica percebe | O que acontece (política padrão `local_dividido`) |
|---|---|---|
| Controlador parado (`systemctl stop`) | conexão recusada, na hora | modo degradado: chave conferida pelo mapa local; limite local = **taxa global ÷ 2** por réplica (padrao: 5 req/s em cada), então a soma continua ≤ 10 req/s; o volume diário não é contado (risco aceito, limitado pela taxa); log marca `"modo":"degradado"` |
| Controlador travado (`kill -STOP`) | tempo de espera de 150 ms | igual ao anterior, mas cada requisição espera até 150 ms antes de cair no degradado (medido em H4). Ao destravar, o controlador ainda processa as consultas que ficaram na fila, então o contador pode subir um pouco mais que o real (efeito pequeno, aceito) |
| Controlador volta | a próxima consulta responde | volta ao modo normal na mesma hora; o balde recomeça cheio e o volume diário continua do disco |
| Política `fechado` (Admin escolhe) | igual | 503 `controlador_indisponivel` para tudo em `/v1`, ou seja, segurança acima de disponibilidade |
| Política `local_cheio` (só no experimento) | igual | cada réplica aplica o limite **inteiro**, o que mostra o problema: o cliente consegue 2× o limite |
| Réplica parada | o cliente não conecta | a outra réplica continua; a cota global não muda (o controlador é único) |
| Revogar chave com o controlador fora | — | também vale, porque o executor atualiza o mapa local das réplicas |

## 6. Hipóteses de desempenho (metas aprovadas)

Ambiente: Debian 2 vCPU / 4 GB, gerador no Ubuntu (2 vCPU), rede "lab", TLS com keep-alive, `/v1/eco?atraso_ms=10`, instâncias do laboratório desligadas.

- **H1 (custo):** até 200 req/s no total (metade em cada réplica), o tempo que o gateway acrescenta (`$request_time − $upstream_response_time`, já incluindo a consulta ao controlador) tem **p95 ≤ 5 ms**.
- **H2 (limite compartilhado):** um cliente `padrao` mandando 10 req/s em **cada** réplica (20 req/s no total, 2× o limite) tem **10 req/s ± 5% aceitas no total** (mais a rajada inicial), o resto recebe 429. Com a política `local_cheio`, o mesmo teste deixa passar **≈ 20 req/s**, e essa é a prova de que a cota é global.
- **H3 (capacidade):** taxa máxima sustentável (p95 ≤ 100 ms e erro < 1%) **≥ 300 req/s** somando as réplicas, com o gargalo identificado (esperado: controlador ou API em Python, não o nginx).
- **H4 (falha do controlador):** a 50 req/s:
  - (a) parado: **0 respostas 5xx**, troca para degradado em **< 1 s**, aceitas por cliente ≤ limite global;
  - (b) travado: **p95 ≤ 250 ms** e 0 respostas 5xx;
  - (c) religado: modo normal em **≤ 2 s**.

## 7. Experimento de carga controlada

**Ferramenta:** `gw_carga.py`, um gerador próprio (biblioteca padrão, roda no Ubuntu sem internet):
- usa **taxa constante (modelo aberto)** e pode dividir a carga entre as réplicas;
- grava cada requisição em CSV (início, latência, status, réplica, instância, modo);
- calcula p50/p95/p99, vazão obtida e taxa de erros.

Conferência cruzada com `ab` (já no Debian). No Debian rodam em paralelo `vmstat 1`, o `/estado` do controlador e o log JSON das réplicas (custo por requisição).

| Perfil | Carga | Duração | Prova |
|---|---|---|---|
| P0 base | 50 req/s direto na API (`127.0.0.1:9101`, no Debian) | 60 s | referência sem gateway |
| P1 degraus | 50 → 100 → 200 req/s, dividido entre a e b, plano `experimento` | 60 s cada | H1 |
| P2 limite compartilhado | 1 cliente `padrao`: 10 req/s em a + 10 req/s em b; repetir com `local_cheio` | 60 s cada | H2 |
| P3 rampa | 100, 200, 300, 400… req/s | 60 s cada, até parar | H3 |
| P4 falha do controlador | 50 req/s; `stop` aos 20 s, `start` aos 50 s; depois o mesmo com `kill -STOP`/`-CONT` | 80 s cada | H4 |
| P5 falha de instância/réplica | 100 req/s; para `console-gw-api@9102`, depois `console-gw@b` | 90 s | T-GW-06 |

Cada perfil roda 3 vezes e o relatório usa a mediana. **Critérios de parada** (o gerador aborta sozinho):
- erro > 5% por 10 s;
- p95 > 1 s;
- vazão obtida < 90% da pedida (medição inválida);
- RAM livre do Debian < 300 MB ou CPU > 95% por 15 s.

**Métricas:** vazão pedida × obtida, p50/p95/p99 no cliente, custo do gateway p50/p95 (servidor), taxas de 2xx/401/429/5xx, CPU/RAM de nginx, controlador e API, divisão entre réplicas e instâncias, tempo em modo degradado.

## 8. Integração com o console

**Arquivos novos:** `app/gw_models.py`, `app/gw_service.py`, `app/gw_routes.py` (`/api/gw`), `_gw_section.html`, `_gw_script.html`, `/usr/local/sbin/console-gw-apply` e `console-gw-read`.

**Dados:**
- `gw_plan`: nome, taxa, rajada, volume/dia;
- `gw_consumer`: nome, plano, prefixo, hash, ativa, dono, datas;
- `gw_setting`: política de falha;
- reaproveita `Task` e `ConfigVersion` (serviço `gateway`).

**Executor `console-gw-apply <id>`:**
1. aceita só os arquivos da lista: `a/nginx.conf`, `b/nginx.conf`, `gw.js`, `consumidores.json`;
2. recusa `include`, `listen` e `proxy_pass` fora da lista permitida;
3. roda `nginx -t` nas duas réplicas e faz backup;
4. faz a troca atômica e recarrega o controlador;
5. faz o **reload escalonado**: a, confere `/gw/health` com a versão nova, depois b;
6. se algo falhar, reverte tudo.

**Leitor `console-gw-read`:** `metrics <janela_s>` junta os logs das duas réplicas; `log <pagina> <por_pagina> [filtro]` mostra o log com filtro e paginação.

| `/api/gw/...` | Admin | Operador | Leitor |
|---|---|---|---|
| `GET status` (réplicas, controlador, API, versão do banco × servida), `metrics`, `plans`, `routes`, `settings`, `versions` | sim | sim | sim |
| `GET logs` | sim | sim | sim (sem IP de origem) |
| `GET consumers` (com uso global de cada um) | todos | os seus | 403 |
| `POST consumers` (chave mostrada uma vez; plano `experimento` só Admin) / `DELETE consumers/<id>` | sim / qualquer | sim / os seus (alheio = 404) | 403 |
| `PUT plans/<nome>`, `PUT settings` (política de falha), `POST restore`, `POST apply` (reaplicar) | sim | 403 | 403 |
| `GET tasks` | todas | as suas | as suas |
| `POST inventario` (grava o instantâneo agora; também roda sozinho a cada 60 s) | sim | sim | 403 |

**Versões:** as aplicadas pelo console se chamam `c1, c2, …` e ficam numa tabela imutável. A ferramenta `console-gw-chaves` continua existindo só para testes e emergência; o que ela aplica recebe `g<n>` e a aba mostra **divergência** até o Admin clicar em "Reaplicar configuração".

**Auditoria:** os ganchos atuais registram todo POST/PUT/DELETE e as recusas. O patch tira o polling (`/api/gw/status`, `/api/gw/metrics`) e audita `GET /api/gw/consumers`.

**Aba "Gateway":**
- cartões das réplicas a/b e do controlador (ativo, versão, modo normal/degradado);
- uso global por cliente (req/s agora, volume do dia × cota);
- métricas dos últimos 5 min, a cada 5 s, com aviso de dados desatualizados;
- clientes/chaves, planos, política de falha, log e versões.

**Painel atrás do HTTPS** (aprovado): no commit 4, a réplica a também publica o painel em HTTPS no `192.168.56.10`. A porta é a 443 se estiver livre, senão a 9443. O Flask passa a usar `ProxyFix` e cookie `Secure`.

## 9. Testes e evidências

| Teste | Prova | Commit |
|---|---|---|
| T-GW-01 roteamento e réplicas | TLS válido pela CA nas 2 réplicas, rotas, 404/405 JSON, balanceamento 9101/9102, `X-Request-Id`, `X-Api-Key` removida, log JSON, API inacessível pela rede, falha de instância e de réplica | 1 |
| T-GW-02 autenticação | sem chave/chave falsa 401, válida 200, revogada → 401 em < 5 s, chave fora de log/config/auditoria | 2 |
| T-GW-03 cota diária | plano `demo`: a 101ª requisição (somando a e b) recebe 429 `cota_diaria`; continua valendo depois de reiniciar o controlador | 2 |
| T-GW-07 limite compartilhado | 2× o limite dividido entre a e b: total aceito ≈ limite; com `local_cheio` ≈ 2× | 2 |
| T-GW-08 falha do controlador | parado e travado: sem 5xx, modo degradado com taxa/2 por réplica, chave inválida continua 401; `fechado` → 503; volta ao normal | 2 |
| T-GW-04 aplicação segura | versão nova pelo console, config inválida recusada sem derrubar, restauração, reload escalonado sem erro sob carga | 3 |
| T-GW-05 papéis e auditoria | Leitor/Operador recebem 403 onde devem, Operador não vê clientes alheios, eventos na auditoria | 3 |
| T-GW-06 resiliência sob carga | P5 com CSV: instância 9102 fora sem 5xx, volta em segundos; réplica b fora sem afetar a a; b volta e o fim fica limpo | 4 |
| T-GW-EXP-H1..H4 | experimento da seção 7 (`gw_carga.py` no Ubuntu, `gw_experimento.py` no Debian), relatório com mediana de 3 repetições | 4 |
| T-SEG-HTTPS | painel em HTTPS nos 2 IPs (TLS 1.2+), cabeçalhos de segurança, cookie Secure/HttpOnly/SameSite, porta 5000 fechada para a rede, `X-Forwarded-For` forjado não chega à auditoria | 4 |
| pytest | gerador de config (com o painel), balde/cota do controlador, parser de métricas, papéis, painel HTTPS, análise do experimento | 1 a 4 |

## 10. Decisões (viram ADRs)

1. **nginx + njs** para as réplicas (leve, empacotado, `auth_request`/`limit_req` nativos).
2. **Controlador central para a cota global**, consultado por `auth_request`, em vez de limite só no nginx (que conta por processo) ou Redis + Lua (fora do Debian).
3. **Falha do controlador = degradado com taxa/2 por réplica (`local_dividido`)**, configurável para `fechado`: o serviço continua sem nunca passar do limite global; o volume diário fica sem contagem durante a falha.
4. **Chave só como hash**, conferida pelo controlador e, no degradado, pelo njs.
5. **Configuração gerada do banco e aplicada por executor root restrito**, com reload escalonado e reversão.
6. **API e controlador sem acesso ao banco do console** (usuários `gwapi` e `gwctl`, só `127.0.0.1`).
7. **Gerador de carga próprio, de taxa constante**, e **custo medido no servidor** pelo log.

## 11. Riscos

| Risco | Mitigação |
|---|---|
| As VMs dividem o processador do Windows | instâncias do laboratório desligadas, 3 repetições, mediana |
| Controlador em Python vira gargalo em H3 | é um resultado válido; se ficar abaixo de 300 req/s, registrar e explicar (o desenho permite trocar a implementação) |
| Gerador satura antes do gateway | "vazão obtida < 90% = inválido", vários processos, conferência com `ab` |
| `auth_request` converte códigos diferentes de 401/403 em 500 | o controlador só usa 204/401/403; o 500 é tratado como "controlador indisponível" |
| Prazo (apresentação em 16/12) | 4 commits com data, documentação em paralelo |

## 12. Perguntas fechadas

1. O Prof. Matias aceitou o Gateway de APIs (item 12).
2. O painel vai atrás do HTTPS do gateway (commit 4).
3. As instâncias do laboratório podem ficar desligadas nas medições.
4. Os planos e as metas das hipóteses foram aprovados.
5. A apresentação é em **16/12/2026**.

## 13. Plano em 4 commits

| Commit | Datas | Conteúdo | Provas |
|---|---|---|---|
| **1. Plano de dados** | 06–07/12 | nginx em 2 réplicas, TLS com CA própria, API de serviços em 2 instâncias, rotas, log JSON, systemd, logrotate | T-GW-01, pytest do gerador |
| **2. Controlador e cota global** | 08–09/12 | `console-gw-ctl`, chaves, balde global, cota diária, modo degradado (njs + `limit_req`), políticas de falha, ferramenta provisória de chaves | T-GW-02, 03, 07, 08, pytest do controlador |
| **3. Console** | 10–11/12 | modelos, `/api/gw`, executor e leitor, sudoers, aba "Gateway", auditoria, instantâneo do inventário | T-GW-04, 05, pytest |
| **4. Experimento, HTTPS e documentação** | 12–13/12 | `gw_carga.py`, perfis P0–P5, relatório H1–H4, painel atrás do HTTPS, `docs/gateway-api.md`, ADRs, rastreabilidade | T-GW-06, T-GW-EXP, T-SEG (HTTPS) |
| — | 14–15/12 | documentação geral, README, tag, T-DEP, ensaio da apresentação | |

## 14. Implementação do commit 4 (o que o experimento e o painel mudaram)

**Onde roda cada perfil.** P1 e P3 (até centenas de req/s) rodam no Ubuntu com `tests/gw_carga.py`, para o gerador não disputar CPU com o gateway. P0, P2 e P4 rodam no Debian com `tests/gw_experimento.py servidor`: são taxas baixas (até 50 req/s), precisam de `sudo` no instante certo (parar/travar o controlador, trocar a política) e o P0 precisa de `127.0.0.1`. P5 é o `T-GW-06`.

**Custo no servidor sem depender de relógio.** O gerador do Ubuntu deixa 6 s sem tráfego entre um passo e outro. O relatório separa os passos no log JSON das réplicas por essas pausas e liga cada bloco ao passo do resumo pela contagem de requisições. Assim o custo (`$request_time − $upstream_response_time`) e a CPU do monitor (`gw_experimento.py monitor`, lida de `/proc`) ficam por passo, mesmo que os relógios do Ubuntu e do Debian não batam.

**Achado do experimento: atraso de ~40 ms (Nagle).** Nos primeiros testes, metade das respostas levava ~50 ms em vez de ~11 ms. Causa: a API (`http.server`) manda cabeçalho e corpo em duas escritas; com o algoritmo de Nagle ligado, a segunda espera o ACK atrasado do nginx na conexão keep-alive. Correção: `disable_nagle_algorithm = True` na API e no controlador. Depois disso: p95 de ~11,5 ms de 100 a 600 req/s no ambiente de teste.

**Painel atrás do HTTPS.** A réplica a publica o painel em `https://192.168.56.10/` e `https://192.168.100.10/` (porta 443, mesmo certificado do gateway, que já tem os 2 IPs). O Flask passa a escutar só em `127.0.0.1:5000` (`CONSOLE_BIND` no `/etc/console-n2.env` muda isso, para voltar atrás sem mexer no código). Os cabeçalhos `X-Forwarded-*` só são aceitos quando a conexão vem do próprio servidor, e o nginx sobrescreve todos eles; assim ninguém forja o IP da auditoria nem finge HTTPS. O cookie de sessão sai com `HttpOnly` e `SameSite=Lax` sempre e com `Secure` em toda resposta por HTTPS (o `Secure` é posto no WSGI porque o Flask grava o cookie de sessão depois dos `after_request`). Os testes que rodam no próprio Debian continuam usando `http://127.0.0.1:5000`.

**Fora do escopo do gateway** (seguem na lista geral de segurança do projeto): CSRF, expiração de sessão por inatividade e servidor WSGI de produção.

