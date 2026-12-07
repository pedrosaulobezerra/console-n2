# 7. Contrato da API

Base: `https://192.168.56.10` ou `https://192.168.100.10` (painel) · todas as respostas em JSON (exceto `/`, `/login` e downloads).
Detalhe por módulo: Serviços em [api-servicos.md](api-servicos.md), Laboratório em [lab-backend.md](lab-backend.md) §5 (e a API do agente em `infra/lab-agent/README.md`), Gateway em [gateway-api.md](gateway-api.md) §3, §4 e §8.

## 7.1 Regras comuns

| Tema | Regra |
|---|---|
| **Autenticação** | sessão do Flask-Login por cookie `session` (`HttpOnly`, `Secure`, `SameSite=Lax`) obtida em `POST /login`. Sem sessão: rotas `/api/*` → **401** JSON (o painel redireciona para `/login?expirada=1`); páginas → redirecionamento ao login |
| **CSRF** | toda escrita (POST/PUT/PATCH/DELETE) autenticada e o próprio `POST /login` exigem o token: campo `csrf_token` no formulário de login ou cabeçalho `X-CSRF-Token` nas APIs (o token vem da `<meta name="csrf-token">` ou de `GET /api/sessao`). Além disso, `Origin`/`Referer` precisa ser o próprio painel. Falha → **403** `{"erro":"csrf_invalido"|"origem_invalida"}` (login: 400) e evento na auditoria |
| **Expiração** | 30 min sem interação (`SESSAO_INATIVIDADE_MIN`) ou 8 h desde o login (`SESSAO_ABSOLUTA_MIN`) → 401. O polling envia `X-Ociosidade: 1` e não renova a sessão |
| **Autorização** | perfil conferido em cada rota (matriz em [05-arquitetura.md](05-arquitetura.md) §5.5). Recusa → **403** e auditoria. Recurso de outro dono no laboratório → 404 (não revela que existe) |
| **Idempotência** | escritas aceitam `Idempotency-Key` (até 64 caracteres). Repetir a mesma chave devolve a **mesma tarefa**, sem executar de novo (200). No laboratório, a mesma chave com outro corpo → 409 `idempotencia_conflito` |
| **Concorrência** | uma operação por serviço de cada vez (trava em processo): outra em andamento → **409** |
| **Tarefas** | toda alteração de servidor cria uma tarefa antes de executar: `solicitada → em_execucao → concluida | falha | desconhecido` (no lab e no gateway: `executando`, `falhou`). A resposta traz `tarefa` (id) e `estado` |
| **Timeout** | executor DNS 60 s, DHCP 90 s, serviços até 150 s, gateway por etapa; agente do lab: leitura 10 s, ligar 90 s, parar 120 s, criar/excluir 330 s. Tempo esgotado → **504** com `estado: desconhecido`; o sistema reconcilia pelo estado servido (serial do SOA, unidade, VM). **Consulte a tarefa antes de repetir** |
| **Erros** | `{"error": "mensagem"}` nos módulos da N1/DNS/DHCP; `{"erro": "<codigo>", "mensagem": "..."}` nos módulos novos (lab, gateway, serviços, usuários). Códigos usados: 400 entrada malformada · 401 · 403 · 404 · 405 · 409 conflito/andamento/cota · 422 validação ou recusa do validador do serviço · 429 limite de login · 502 o serviço ou executor falhou (configuração anterior mantida) · 503 dependência indisponível · 504 tempo esgotado (desconhecido) · 507 capacidade insuficiente (lab) |
| **Limites** | login: 5 falhas por usuário ou IP em 10 min → 429; corpo JSON do gateway ≤ 4 KiB; paginação ≤ 100 (auditoria) ou ≤ 200 (logs) por página; filtro de log: texto fixo `[A-Za-z0-9 ._:@/=-]{0,40}` |
| **Cache** | respostas `/api/*` com `Cache-Control: no-store` |

## 7.2 Sessão, painel e usuários

| Método e rota | Perfis | Parâmetros | Respostas |
|---|---|---|---|
| `GET /login` | público | `?expirada=1` mostra aviso | 200 HTML |
| `POST /login` | público | form `username`, `password`, `csrf_token` | 302 → `/` · 200 "Credenciais inválidas" · 400 sem token · 429 |
| `POST /logout` | autenticado | `X-CSRF-Token` (form do botão Sair) | 302 → `/login`; sessão revogada no servidor (GET → 405) |
| `GET /api/sessao` | autenticado | — | 200 `{usuario, perfil, csrf, inatividade_min, absoluta_min, expira_inatividade_em, expira_absoluta_em}` |
| `GET /` | autenticado | — | 200 HTML do painel |
| `GET /api/metrics` | todos | — | 200 `{metrics: {cpu, mem_used_gb, mem_total_gb, disk_used_gb, disk_total_gb, uptime, http_latency_ms, http_code}, services: [...], logs: [...]}` (o horário da coleta é mostrado pelo painel) |
| `GET /api/usuarios` | Admin | — | 200 `{itens: [{id, usuario, perfil, ativo}], perfis}` |
| `POST /api/usuarios` | Admin | `{usuario, perfil, senha}` | 201 · 409 nome existente · 422 nome/senha/perfil inválidos |
| `PUT /api/usuarios/<id>` | Admin | `{perfil?, ativo?}` | 200 · 404 · 409 `proprio_acesso` / `ultimo_admin` · 422 |
| `POST /api/usuarios/<id>/senha` | Admin | `{senha}` | 200 · 404 · 422 |

## 7.3 Serviços da base, FTP, e-mail e SSH

| Método e rota | Perfis | Parâmetros | Respostas |
|---|---|---|---|
| `GET /api/svc/status` e demais `/api/svc/*` | ver [api-servicos.md](api-servicos.md) | | |
| `POST /api/ftp/upload` | Admin, Operador | multipart `file` (nome por `secure_filename`) | 200 `{success, integrity_verified, ...hashes do envio e da leitura pelo Apache}` · 400 · 502 falha no FTP |
| `GET /api/ftp/files` | todos | — | 200 lista de `/srv/portal/arquivos` via FTP |
| `GET /api/ftp/download?nome=` | todos | nome sem `/`, `\` ou controle | 200 arquivo · 400 · 404 |
| `GET /api/ftp/verify?nome=` | todos | idem | 200 hash pelo FTP e pelo HTTP do Apache |
| `POST /api/email/send` | Admin, Operador | `{sender, password, recipient, subject, body}`: a senha da caixa remetente é usada só para gravar a cópia em Enviados (IMAP) e não é guardada nem auditada; em branco, vale a senha `MAIL_PASS_*` da caixa já configurada no servidor (a mesma da leitura) | 200 `{smtp_sent, imap_stored}` |
| `GET /api/mailbox/accounts` | Admin, Operador | — | 200 caixas permitidas ao perfil · 403 Leitor. A leitura usa as senhas `MAIL_PASS_*` do `/etc/console-n2.env`: caixa sem senha configurada responde 502 |
| `GET /api/mailbox/messages?account=&folder=` | Admin, Operador | caixa da lista do perfil; `INBOX` ou `Sent` | 200 · 403 caixa fora do perfil |
| `GET /api/mailbox/message?account=&folder=&uid=` | Admin, Operador | idem + UID | 200 mensagem como texto (auditado) |
| `POST /api/ssh/hostname` | Admin | `{hostname}` (RFC 1123) | 200 · 400 nome inválido (operação da N1, via `sudo hostnamectl`) |

## 7.4 DNS (`/api/dns`)

| Método e rota | Perfis | Parâmetros | Respostas |
|---|---|---|---|
| `GET /status` | todos | — | 200 BIND ativo, serial servido × serial do banco, zonas |
| `GET /records?zona=` | todos | `empresa.test` (padrão) ou `100.168.192.in-addr.arpa` | 200 lista · 404 zona não gerenciada |
| `POST /records` | Admin, Operador | `{zona?, nome, tipo: A|AAAA|CNAME|MX|TXT|PTR, valor, ttl? 60–86400, prioridade? (MX)}` | 201 tarefa concluída · 200 repetição idempotente · 409 duplicado/andamento · 422 validação ou `named-checkzone` · 502 · 504 |
| `PUT /records/<id>` | Admin, Operador | mesmos campos | 200 · 403 registro protegido (`ns1`) · 404 · 409 · 422 · 502 · 504 |
| `DELETE /records/<id>` | Admin, Operador | — | 200 · 403 protegido · 404 · 409 · 502 · 504 |
| `GET /versions?zona=` | todos | — | 200 versões (número, serial, autor, nota, data) |
| `POST /restore` | Admin | `{zona?, versao}` | 200 nova versão · 404 versão · 422 · 502 · 504 |
| `GET /query?nome=&tipo=` | todos | nome DNS válido, tipo da lista | 200 resposta do BIND (consulta feita pelo servidor) · 422 |
| `GET /tasks`, `GET /tasks/<id>` | Admin, Operador | — | 200 · 404 |

## 7.5 DHCP (`/api/dhcp`)

| Método e rota | Perfis | Parâmetros | Respostas |
|---|---|---|---|
| `GET /status` | todos | — | 200 Kea ativo, interface, sub-rede, faixa, versão aplicada |
| `GET /leases` | todos | — | 200 concessões ativas (IP, MAC, nome, expira) lidas do CSV do Kea |
| `GET /reservations` | todos | — | 200 lista |
| `POST /reservations` | Admin, Operador | `{mac, ip, hostname?}` | 201 · 200 idempotente · 409 MAC/IP repetido, conflito com concessão ativa de outro cliente, andamento · 422 MAC inválido, IP fora da sub-rede, na faixa .100–.150 ou na infraestrutura (.10) · 502 · 504 |
| `PUT /reservations/<id>` | Admin, Operador | mesmos campos | 200 · 404 · 409 · 422 · 502 · 504 |
| `DELETE /reservations/<id>` | Admin, Operador | — | 200 · 404 · 409 · 502 · 504 (a concessão ativa continua até expirar) |
| `GET /config` | todos | — | 200 configuração aplicada (JSON do Kea) |
| `GET /versions` · `POST /restore {versao}` | todos · Admin | — | 200 · 404 · 422 · 502 · 504 |
| `GET /logs?pagina=&por_pagina=&filtro=` | todos | paginação e filtro de texto fixo | 200 linhas do log do Kea · 400 |
| `GET /tasks`, `GET /tasks/<id>` | Admin, Operador | — | 200 · 404 |

## 7.6 Laboratório (`/api/lab`) e agente do host

Contrato completo, estados e exemplos em [lab-backend.md](lab-backend.md) §3–§5. Resumo: `GET /status|catalog|capacity|instances|instances/<id>|instances/<id>/connection|tasks`, `POST /instances` (202, `Idempotency-Key`), `POST /instances/<id>/start|stop|password`, `DELETE /instances/<id>`, Admin: `GET /quotas`, `PUT /quotas/<uid>`, `PUT /capacity`, `POST /reconcile`, `DELETE /orphans/<nome>`. Códigos próprios: 409 `cota_excedida`/`estado_invalido`/`nao_disponivel`, 502 `agente_falhou`, 503 `agente_indisponivel`, 504 `agente_timeout`, 507 `capacidade_insuficiente`.

**Contrato remoto console → agente** (`http://192.168.56.1:8765`, `Authorization: Bearer <token>`, só o Debian): `GET /health` (sem token), `GET /host/metrics`, `GET /images`, `GET /instances`, `GET /instances/{nome}`, `POST /instances` (`Idempotency-Key`; clone vinculado do snapshot), `POST /instances/{nome}/start|stop`, `DELETE /instances/{nome}`. Nomes só `lab-[a-z0-9-]`; erros `{"erro","mensagem"}`; 401 token, 403 cliente fora da lista, 409 em uso, 507 sem RAM/disco no host. Todas as chamadas a `VBoxManage.exe` usam lista de argumentos, sem shell.

## 7.7 Gateway

**Gestão pelo console** (`/api/gw`): `GET /status|metrics|routes|plans|settings|versions|logs|tasks` (todos); `GET|POST /consumers`, `DELETE /consumers/<id>`, `POST /inventario` (Admin, Operador); `PUT /plans/<nome>`, `PUT /settings`, `POST /apply`, `POST /restore` (Admin). Erros `{"erro","mensagem"}`.

**API pública** nas réplicas `https://<IP>:8443` e `:8444`: `GET /gw/health`, `GET /gw/ca.crt` (sem chave); `GET /v1/eco?atraso_ms=0..200`, `GET /v1/servicos`, `GET /v1/inventario/dns|dhcp` com cabeçalho `X-Api-Key`. Respostas: 401 chave inválida, **429** com `Retry-After` acima da cota, 503 `controlador_indisponivel` (política `fechado`), 404/405 JSON. Cabeçalhos de resposta `X-Request-Id`, `X-Gw-Replica`, `X-Gw-Modo` (`normal`/`degradado`).

## 7.8 Auditoria

| Método e rota | Perfis | Parâmetros | Respostas |
|---|---|---|---|
| `GET /api/audit` | Admin (todos), Operador (só os próprios) | `pagina`, `por_pagina` (1–100), `usuario` (Admin), `acao`, `resultado`, `desde`, `ate` (ISO 8601) | 200 `{eventos, total, pagina}` · 400 parâmetro inválido · 403 Leitor |

## 7.9 Exemplo completo (criar registro DNS)

```http
POST /api/dns/records HTTP/1.1
Host: 192.168.56.10
Origin: https://192.168.56.10
Cookie: session=...
X-CSRF-Token: 6f1c...
Idempotency-Key: dns-lab01-20261207
Content-Type: application/json

{"nome": "lab01", "tipo": "A", "valor": "192.168.100.60", "ttl": 300}
```
```http
HTTP/1.1 201 Created
{"tarefa": 36, "estado": "concluida", "mensagem": "Zona aplicada e confirmada pelo BIND.", "serial": 2026120701}
```
Repetir o mesmo pedido com a mesma `Idempotency-Key` → `200` com a mesma tarefa 36, sem nova aplicação.
