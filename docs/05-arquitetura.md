# 5. Arquitetura

## 5.1 Visão em camadas

| Camada | Tecnologia | Onde roda | Responsabilidade |
|---|---|---|---|
| Frontend | HTML + Bootstrap 5 + JavaScript puro + Chart.js (arquivos locais em `app/static/`) | navegador do Windows ou do Ubuntu | telas, polling de 4–5 s, confirmações, estados por texto; nenhuma regra de autorização |
| Proxy TLS | nginx 1.26 (réplica `gw-a`, porta 443) | Debian | HTTPS, cabeçalhos de segurança, `X-Forwarded-*` sobrescritos |
| Backend | Python 3.13 + Flask 3.1 + Flask-Login + Flask-SQLAlchemy | Debian, usuário `consolesvc`, `127.0.0.1:5000` | API JSON, sessão, CSRF, perfis, tarefas, versões, auditoria, worker do laboratório |
| Persistência | SQLite 3 (`/var/lib/console-n2/data/console.db`) | Debian | dados da aplicação (seção [06](06-modelo-de-dados.md)) |
| Executores | scripts Python/Bash root em `/usr/local/sbin/console-*`, um por domínio | Debian, chamados com `sudo -n` e `argv` fixo | validar e aplicar configuração em BIND, Kea, nginx/gateway e serviços da base, com backup e reversão |
| Agente remoto | Python + FastAPI + uvicorn (`lab-agent`) | Windows, usuário `pedro`, `192.168.56.1:8765` | operações fixas no VirtualBox (clonar, ligar, desligar, excluir, métricas do host) |
| Serviços gerenciados | Apache, vsftpd, Postfix, Dovecot, OpenSSH, BIND, Kea, gateway | Debian | os serviços reais |

Por que esta pilha (detalhes em [ADR-05](adr/ADR-05-pilha-flask-sqlite.md)): a base da N1 já era Flask; Python tem bibliotecas padrão para FTP, SMTP, IMAP e SSH (paramiko); SQLite não exige outro serviço numa VM de 2,5 GB e aguenta o volume do laboratório; o nginx do Debian já fazia TLS para o gateway.

## 5.2 Diagrama de componentes e fronteiras de confiança

```mermaid
flowchart TB
  subgraph Z0["Zona 0 · não confiável: navegador / clientes da API"]
    B["Navegador (JS do painel)"]
    C["Cliente da API (X-Api-Key)"]
  end
  subgraph Z1["Zona 1 · borda TLS (nginx, usuário www-data)"]
    P443["gw-a :443 painel"]
    G1["gw-a :8443"]
    G2["gw-b :8444"]
  end
  subgraph Z2["Zona 2 · aplicação sem privilégio (consolesvc / gwctl / gwapi)"]
    subgraph FLASK["console-n2 (Flask)"]
      SEG["seguranca.py<br/>sessão, CSRF, expiração"]
      AUD["audit.py<br/>ganchos + limite de login"]
      MOD["módulos: dns, dhcp, svc, lab, gw,<br/>ftp, mail, usuarios"]
      WK["lab_worker (thread)"]
    end
    CTL["console-gw-ctl :9200"]
    API["console-gw-api :9101/:9102"]
    DB[("SQLite")]
  end
  subgraph Z3["Zona 3 · root restrito (sudoers de comando único)"]
    XDNS["console-dns-apply"]
    XDHCP["console-dhcp-apply / -read"]
    XGW["console-gw-apply / -read / -chaves"]
    XSVC["console-svc"]
  end
  subgraph Z4["Zona 4 · host físico (rede host-only)"]
    AGT["lab-agent :8765 (token)"]
    VBX["VBoxManage"]
  end
  B -->|HTTPS + cookie Secure/HttpOnly/SameSite + X-CSRF-Token| P443 --> SEG
  C -->|HTTPS| G1 & G2
  G1 & G2 -->|auth_request| CTL
  G1 & G2 -->|proxy| API
  SEG --> AUD --> MOD --> DB
  WK --> DB
  MOD -->|"sudo -n <executor> <argv validado>"| XDNS & XDHCP & XGW & XSVC
  MOD -->|"HTTP + Bearer"| AGT --> VBX
  MOD -->|"GET /estado"| CTL
```

**Regras em cada fronteira**

| Fronteira | Controle |
|---|---|
| Z0 → Z1 | só HTTPS (TLS 1.2+), certificado da CA do projeto; HTTP do painel não existe; cabeçalhos `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, HSTS |
| Z1 → Z2 | o Flask só escuta em 127.0.0.1; `ProxyFix` aceita `X-Forwarded-*` só vindo de 127.0.0.1 e o nginx os sobrescreve (o IP da auditoria não é forjável) |
| dentro de Z2 | toda rota exige sessão, perfil (`papeis`, `_exigir`, `_require`, `autorizar`) e, em escrita, token CSRF + Origin/Referer do próprio painel; expiração por inatividade e absoluta; logout revoga a sessão no servidor |
| Z2 → Z3 | `sudo -n` com uma linha por executor em `/etc/sudoers.d/console-n2`; o executor revalida tudo (lista permitida de zonas, serviços, ações, faixas numéricas), lê arquivos do staging sem seguir links e nunca monta shell com texto do usuário |
| Z2 → Z4 | HTTP na rede host-only, token Bearer de 256 bits, lista `allowed_clients`, firewall do Windows só para 192.168.56.10; o agente aceita só operações fixas em VMs com prefixo `lab-` (ADR-03) |
| Z2 → serviços | FTP/SMTP/IMAP com credenciais do `/etc/console-n2.env`; SSH por chave Ed25519 com `StrictHostKeyChecking=yes` (servidor) ou `accept-new` por instância (clones, ADR-L5 em `laboratorio-virtual.md`) |

## 5.3 Diagrama de implantação

```mermaid
flowchart LR
  subgraph W["Windows 11 (host)"]
    VB["VirtualBox 7.2.16"]
    LA["C:\\lab-agent (uvicorn) :8765"]
  end
  subgraph D["VM Debian 13 · 2 vCPU · 2,5 GB"]
    U1["systemd: console-n2 (consolesvc)<br/>/opt/console-n2/venv/bin/python3 main.py"]
    U2["systemd: console-gw@a, console-gw@b (nginx)"]
    U3["systemd: console-gw-ctl (gwctl), console-gw-api@9101/9102 (gwapi)"]
    U4["systemd: named, kea-dhcp4-server, apache2, vsftpd, postfix, dovecot, ssh"]
    F1["/var/lib/console-n2/{data,staging,backups,keys}"]
    F2["/etc/console-n2.env (root 600)"]
  end
  subgraph UB["VM Ubuntu 26.04 · 2 vCPU · 2 GB"]
    N["Firefox, dig, Remmina, gw_carga.py"]
  end
  subgraph CL["VMs lab-* (clones)"]
    X["xrdp :3389, lab-personalize"]
  end
  VB --- D & UB & CL
  LA --> VB
```

## 5.4 Fluxo padrão de uma alteração (DNS, DHCP, gateway, serviços)

```mermaid
sequenceDiagram
  participant N as Navegador
  participant F as Flask
  participant DB as SQLite
  participant X as Executor root
  participant S as Serviço
  N->>F: POST/PUT + X-CSRF-Token + Idempotency-Key
  F->>F: sessão, CSRF, origem, perfil
  F->>F: valida entrada (lista permitida, faixa)
  F->>DB: Task "solicitada" (mesma chave → mesma tarefa)
  F->>F: trava do serviço (ocupada → 409)
  F->>DB: Task "em_execucao"
  F->>X: sudo -n console-<x> <argv> (timeout)
  X->>X: valida com a ferramenta do serviço, backup
  X->>S: aplica e recarrega
  X->>S: confere (SOA, log do Kea, nginx -t, banner, sshd -T)
  alt confirmado
    X-->>F: OK
    F->>DB: nova ConfigVersion + dados + Task "concluida"
  else falhou
    X->>S: restaura o backup
    X-->>F: erro
    F->>DB: Task "falha" (banco de dados sem mudança)
  else tempo esgotado
    F->>DB: Task "desconhecido" → reconciliação pelo estado servido
  end
  F-->>N: tarefa + resultado (auditoria registrada no after_request)
```

## 5.5 Matriz de permissões

Aplicada no backend a cada requisição; o frontend só esconde botões. ✓ = permitido, — = 403 (e a recusa é auditada), "próprio" = só recursos do usuário.

| Recurso / operação | Admin | Operador | Leitor |
|---|---|---|---|
| Visão geral, métricas, estado dos serviços | ✓ | ✓ | ✓ |
| Serviços: logs, configuração atual, versões, tarefas | ✓ | ✓ | ✓ |
| Serviços: iniciar, reiniciar | ✓ | ✓ (servidor do escopo) | — |
| Serviços: parar | ✓ | ✓ (exceto SSH) | — |
| Serviços: alterar e restaurar configuração | ✓ | — | — |
| SSH: teste por chave (operações fixas) | ✓ | ✓ | — |
| FTP: listar, baixar, verificar hash | ✓ | ✓ | ✓ |
| FTP: upload | ✓ | ✓ | — |
| E-mail: enviar, ler caixas | ✓ (3 caixas) | ✓ (3 caixas) | — (403) |
| DNS/DHCP: consultar registros, reservas, concessões, versões, logs | ✓ | ✓ | ✓ |
| DNS/DHCP: criar, alterar, remover registro/reserva; ver tarefas | ✓ | ✓ | — |
| DNS/DHCP: restaurar versão | ✓ | — | — |
| Laboratório: catálogo, capacidade | ✓ | ✓ | ✓ |
| Laboratório: pedir, ligar, desligar, excluir, ver conexão | ✓ (todas; senha só das próprias) | próprio | — |
| Laboratório: cotas, capacidade, reconciliar, remover órfãs | ✓ | — | — |
| Gateway: estado, métricas, rotas, planos, versões, logs, tarefas | ✓ | ✓ | ✓ |
| Gateway: consumidores (criar, revogar, listar), inventário | ✓ | ✓ | — |
| Gateway: planos, política de falha, aplicar, restaurar | ✓ | — | — |
| Auditoria | ✓ (todos) | próprio | — |
| Usuários (criar, perfil, ativar, senha) | ✓ | — | — |

## 5.6 Desenho da auditoria

- **O que entra:** login (sucesso, falha, 429), logout, toda requisição POST/PUT/DELETE, toda recusa 401/403/429, GETs sensíveis (`/api/audit`, download/verificação FTP, leitura de mensagem, dados de conexão do laboratório, logs de serviço). O polling de estado é ignorado para não inflar a tabela.
- **Campos:** horário UTC, `correlation_id` (o mesmo da tarefa), usuário, perfil, ação, recurso, resultado (`sucesso`/`recusado`/`falha`), status HTTP, IP de origem (do nginx, não forjável), detalhe JSON.
- **Sem segredos:** senhas, tokens, chaves de API e o token CSRF nunca vão para o detalhe; as recusas de CSRF registram só o motivo (`csrf_invalido`, `origem_invalida`). Gestão de usuários registra antes/depois sem senha.
- **Imutável pelo painel:** gatilhos SQLite `audit_event_sem_update` e `audit_event_sem_delete` recusam UPDATE e DELETE; o mesmo vale para `lab_event` e `gw_version`. Não existe rota de alteração.
- **Limite explicitado:** quem tem root no Debian pode apagar o arquivo do banco. A auditoria protege contra o uso do painel, não contra o administrador do sistema operacional; o backup diário (manual operacional §11.6) cobre perda acidental.
- **Retenção:** os eventos ficam no banco por **pelo menos 1 ano**. Em 07/12/2026 havia 3.635 eventos e o banco inteiro tinha 1,6 MB, então o volume não exige rotação durante o semestre. Arquivamento anual: com o console parado, o Admin exporta `audit_event` para `backups/auditoria-<ano>.sql.gz` (root 600) e só então, fora do painel, recria a tabela; o procedimento fica registrado no manual. Os logs dos serviços seguem a rotação do journald e do logrotate do Debian (`gateway/logrotate/console-gw` para as réplicas).

## 5.7 Armazenamento de segredos

| Segredo | Onde fica | Quem lê | Nunca vai para |
|---|---|---|---|
| `SECRET_KEY` do Flask (assina a sessão, deriva a chave Fernet das senhas do lab) | `/etc/console-n2.env` (root 600), carregado pelo systemd | processo `console-n2` | Git, log, frontend |
| Senhas iniciais dos usuários (`SEED_*_PASS`), FTP, caixas de e-mail (`MAIL_PASS_*`) | idem | idem | idem |
| Token do agente (`LAB_AGENT_TOKEN`) | idem no Debian; `C:\lab-agent\data\token.txt` no Windows | console e agente | Git, log, evidência |
| Senhas dos usuários do console | `user.password_hash` (Werkzeug, PBKDF2-SHA256 com salt) | — | — |
| Senha de cada instância do laboratório | `lab_instance.senha_cifrada` (Fernet) | só o dono, em `/connection`, com estado `disponivel` | listagens, logs, Admin de outra pessoa |
| Chaves de API do gateway | só o hash SHA-256 (`gw_consumer.hash`, `consumidores.json`); a chave aparece uma vez | controlador | banco, log, evidência |
| Chave SSH do console | `/var/lib/console-n2/keys/console-ssh/id_console` (consolesvc 600) | console | Git (`ssh_keys/` no `.gitignore`) |
| Chave privada TLS | `/etc/console-gw/tls/` (root 750) | nginx | Git |

`.env.example` traz só os **nomes** com valores fictícios. Antes de cada push, uma varredura procura arquivos e padrões de segredos no histórico ([10-implantacao.md](10-implantacao.md) §10.2).

## 5.8 Recuperação

| Falha | Como o sistema reage | Como o operador recupera |
|---|---|---|
| Configuração inválida (DNS, DHCP, gateway, serviço) | executor recusa antes de instalar ou restaura o backup | nada a fazer; tarefa `falha` mostra o motivo |
| Mudança válida mas indesejada | — | restaurar versão anterior pela aba (Admin) |
| Tempo esgotado no executor | tarefa `desconhecido` | reconciliação confere o estado servido; repetir com a mesma `Idempotency-Key` é seguro |
| Console reinicia no meio de um provisionamento | worker retoma do banco | nada (T-VDI-04: 57 s) |
| Agente do host fora do ar | painel marca "inacessível"; estados congelados | iniciar `run.ps1`; a reconciliação acerta o estado |
| Controlador do gateway fora | modo degradado `local_dividido` | `systemctl start console-gw-ctl` |
| SSH parado pelo console | timer religa em 10 min | ou iniciar pela aba Serviços |
| Perda de acesso ao painel | — | console da VM no VirtualBox (`pedro`), `systemctl status console-n2`, manual §11.5 |
| Banco corrompido | — | restaurar o backup diário; configurações dos servidores continuam válidas porque ficam nos próprios serviços |
| Desastre na VM | — | snapshot `dns-dhcp-ok` + repositório + [10-implantacao.md](10-implantacao.md) |

## 5.9 Decisões arquiteturais

| ADR | Decisão |
|---|---|
| [ADR-01](adr/ADR-01-executor-root-restrito.md) | Executores root restritos por domínio, via sudoers de comando único |
| [ADR-02](adr/ADR-02-dns-dhcp-banco-versoes.md) | DNS e DHCP: banco como fonte, configuração gerada inteira, versões com snapshot |
| [ADR-03](adr/ADR-03-agente-host-comunicacao-remota.md) | Comunicação remota com o hipervisor: agente HTTP com token na rede host-only |
| [ADR-04](adr/ADR-04-provisionamento-clone-vinculado.md) | Provisionamento por clone vinculado + prontidão verificada |
| [ADR-05](adr/ADR-05-pilha-flask-sqlite.md) | Pilha Flask + SQLite + nginx |
| [ADR-06](adr/ADR-06-servico-exclusivo-gateway.md) | Serviço exclusivo: Gateway de APIs com cota global |
| `ADR-GW-01` a `07` | decisões internas do gateway ([adr/](adr/)) |
| ADR-L1 a L5 | decisões internas do laboratório ([laboratorio-virtual.md](laboratorio-virtual.md) §3) |
