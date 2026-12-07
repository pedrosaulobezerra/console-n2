# 8. Implementação e configuração

Convenção dos comandos: **[Debian/pedro]** = terminal do Debian como `pedro` (com `sudo` quando indicado) · **[Windows/pedro]** = PowerShell do Windows sem administrador · **[Windows/Admin]** = PowerShell como Administrador · **[Ubuntu/vboxuser]** = terminal do cliente.

## 8.1 Organização do repositório

| Caminho | Conteúdo |
|---|---|
| `main.py` | ponto de entrada: app Flask, modelo `User`, login/logout, rotas da N1 (métricas, upload FTP, envio de e-mail, hostname), registro de todos os módulos |
| `app/` | backend (um par `*_service.py` regras + `*_routes.py` rotas por domínio) |
| `app/templates/` | frontend: `login.html`, `dashboard.html` e um par `_<aba>_section.html` + `_<aba>_script.html` por aba, incluídos por `{% include %}` |
| `app/static/` | Bootstrap 5, Chart.js e scripts da N1, servidos localmente (sem CDN) |
| `infra/` | executores (`console-dns-apply`, `sbin/console-svc`), `bind/`, `kea/`, `sudoers/`, `systemd/`, `lab-agent/` (agente do Windows), `lab-base/` (receita da imagem) |
| `gateway/` | réplicas (`render_nginx.py`, `gw.js`), controlador (`ctl/`), API (`api/`), executores (`sbin/`), unidades (`systemd/`), `logrotate/` e instaladores `instalar_gw_c1..c4` |
| `seguranca/`, `servicos/`, `usuarios/`, `tema/` | instaladores idempotentes dos pacotes de 06–07/12 (`--verificar` / aplicar / `--desfazer`), mantidos para reprodução |
| `tests/` | `test_*.py` (pytest, sem serviços reais), `T-*.py` e `*_integration.sh` (aceitação contra o ambiente real), `lab_cli.py`/`gw_cli.py` (clientes de teste), `gw_carga.py`/`gw_experimento.py` (experimento) |
| `evidencias/` | resultados com data e hora no nome; `exp/` com os CSV do experimento |
| `docs/`, `docs/adr/` | esta documentação |
| `.env.example`, `requirements.txt`, `.gitignore` | parâmetros fictícios, dependências fixadas, exclusões |

## 8.2 Módulos do backend

| Módulo | Responsabilidade |
|---|---|
| `app/db.py`, `app/models.py` | objeto `db`; `AuditEvent`, `Task`, `DnsRecord`, `ConfigVersion`, `DhcpReservation`; gatilhos de imutabilidade |
| `app/seguranca.py` | expiração (inatividade/absoluta), CSRF (token + origem), revogação no logout, `GET /api/sessao`, 401 JSON nas APIs, `no-store` |
| `app/painel_https.py` | `ProxyFix` só para 127.0.0.1, cookie `Secure` atrás do HTTPS, `CONSOLE_BIND` |
| `app/audit.py` | ganchos `before_request`/`after_request`, limite de login (5/10 min), `GET /api/audit` |
| `app/usuarios.py` | CRUD de usuários (Admin), migração da coluna `ativo` |
| `app/dns_service.py`, `app/dns_routes.py` | validação, geração da zona, serial, chamada do executor, versões, consulta |
| `app/dhcp_service.py`, `app/dhcp_routes.py` | validação de reservas, geração do JSON do Kea, leitura de concessões e log |
| `app/svc_service.py`, `app/svc_routes.py` | estado e saúde dos 5 serviços, ciclo de vida, logs, configuração versionada, teste SSH por chave, fila do Postfix |
| `app/modules/metrics.py` | CPU/RAM/disco (psutil), uptime, tempo de resposta HTTP do Apache |
| `app/modules/ftp_service.py`, `ftp_files.py`, `app/ftp_routes.py` | upload/listagem/download pelo FTP (`ftplib`) e conferência de hash pelo HTTP |
| `app/modules/email_service.py`, `app/mail_routes.py`, `app/mail_accounts.py` | envio SMTP + cópia em Enviados (IMAP), leitura das caixas por perfil |
| `app/modules/ssh_service.py` | troca de hostname (N1) com validação |
| `app/lab_models.py`, `lab_service.py`, `lab_routes.py` | catálogo, perfis, cotas, capacidade, admissão serializada, estados, conexão |
| `app/lab_worker.py` | thread que avança estados (tick 3 s) e reconcilia banco × host (30 s) |
| `app/lab_agent_client.py` | cliente HTTP do agente (token, timeouts, `Idempotency-Key`) |
| `app/lab_readiness.py`, `app/lab_personalize.py` | IP pelo MAC (concessões do Kea), porta 3389, personalização por SSH |
| `app/gw_models.py`, `gw_service.py`, `gw_routes.py` | planos, consumidores (hash), política, versões imutáveis, aplicação pelo executor, métricas |

**Bibliotecas** (versões exatas em `requirements.txt`): Flask 3.1.3, Werkzeug 3.1.9 (hash de senha PBKDF2), Flask-Login 0.6.3, Flask-SQLAlchemy 3.1.1 / SQLAlchemy 2.1.6, psutil 7.2.2 (métricas), requests 2.34.2 (sondas HTTP), paramiko 5.1.0 (SSH da N1), cryptography 50.0.2 (Fernet das senhas do lab), pytest 9.1.1 (testes). Agente do Windows: FastAPI + uvicorn (`infra/lab-agent/requirements.txt`). Gateway: só biblioteca padrão do Python + nginx/njs do Debian.

## 8.3 Usuários técnicos e permissões

| Usuário | Para quê | Grupos | Observação |
|---|---|---|---|
| `consolesvc` (uid 996) | processo do console | `consolesvc`, `adm`, `systemd-journal` | sem shell, home `/var/lib/console-n2/home`; os 2 grupos extras são só para a Visão geral ler o journal (limitação L4) |
| `gwapi` (995) | API de serviços do gateway | `gwapi` | escuta só em 127.0.0.1 |
| `gwctl` (994) | controlador do gateway | `gwctl` | lê `/etc/console-gw/consumidores.json` (root:gwctl 640) |
| `www-data` | réplicas nginx | — | |
| `_kea`, `bind` | Kea e BIND | — | o executor DHCP valida como `_kea` |
| `ftpuser` (1001) | conta FTP usada pelo console | `users` | dona de `/srv/portal/arquivos` (com `www-data`) |
| `labadmin` | conta nos clones do laboratório | — | senha nova por instância |

**sudoers** (`/etc/sudoers.d/console-n2`, root 440, cópia em `infra/sudoers/console-n2`):
```
consolesvc ALL=(root) NOPASSWD: /usr/local/sbin/console-dns-apply
consolesvc ALL=(root) NOPASSWD: /usr/bin/hostnamectl set-hostname *
consolesvc ALL=(root) NOPASSWD: /usr/local/sbin/console-dhcp-apply
consolesvc ALL=(root) NOPASSWD: /usr/local/sbin/console-dhcp-read
consolesvc ALL=(root) NOPASSWD: /usr/local/sbin/console-svc
```
Os executores do gateway (`console-gw-apply`, `console-gw-read`, `console-gw-chaves`) têm arquivo próprio instalado por `gateway/instalar_gw_c3_root.sh`.

## 8.4 Diretórios e arquivos de configuração

| Caminho | Dono / modo | Conteúdo |
|---|---|---|
| `/opt/console-n2` | pedro | clone do repositório + `venv/` |
| `/etc/console-n2.env` | root 600 | parâmetros e segredos (lido pelo systemd) |
| `/etc/systemd/system/console-n2.service` + `.service.d/override.conf` | root | unidade (cópia do override em `infra/systemd/`) |
| `/var/lib/console-n2/data` | consolesvc 750 | `console.db` e travas |
| `/var/lib/console-n2/staging` | consolesvc 750 | propostas de configuração lidas pelos executores |
| `/var/lib/console-n2/backups/{dns,dhcp,svc}` | root 700 | cópias dos arquivos substituídos |
| `/var/lib/console-n2/keys` | consolesvc 700 | chave SSH do console (`console-ssh/`) e chave de provisionamento do laboratório |
| `/usr/local/sbin/console-*` | root 755 | executores |
| `/etc/bind/named.conf.local`, `named.conf.options`, `/etc/bind/zones/db.*` | root/bind | DNS (modelos em `infra/bind/`) |
| `/etc/kea/kea-dhcp4.conf` | `_kea` 640 | DHCP (modelo em `infra/kea/`) |
| `/etc/console-gw/{a,b}/nginx.conf`, `gw.js`, `consumidores.json`, `gestao.json`, `tls/`, `publico/ca.crt` | root (`tls/` 750) | gateway e painel |
| `/var/lib/console-gw-ctl` | gwctl 750 | contadores diários persistidos |
| `/etc/ssh/sshd_config.d/00-console-n2.conf`, `/etc/dovecot/conf.d/99-console-n2.conf` | root | drop-ins geridos pelo `console-svc` |
| `C:\lab-agent\lab-agent.config.json`, `C:\lab-agent\data\token.txt` | pedro (Windows) | configuração e token do agente |

## 8.5 Unidades systemd

| Unidade | Usuário | Executa |
|---|---|---|
| `console-n2.service` | consolesvc | `/opt/console-n2/venv/bin/python3 /opt/console-n2/main.py` (`Restart=always`, `EnvironmentFile=/etc/console-n2.env`) |
| `console-gw@a`, `console-gw@b` | root → www-data | nginx com `/etc/console-gw/<r>/nginx.conf` (a: 443 + 8443; b: 8444) |
| `console-gw-ctl` | gwctl | controlador 127.0.0.1:9200 |
| `console-gw-api@9101`, `@9102` | gwapi | API de serviços |
| `console-ssh-recupera` (transitória) | root | religa o SSH 10 min depois de um "parar" pelo console |
| `named`, `kea-dhcp4-server`, `apache2`, `vsftpd`, `postfix`, `dovecot`, `ssh` | do Debian | serviços gerenciados |

O `nginx.service` padrão do Debian fica desativado: as réplicas têm unidades próprias.

## 8.6 Parâmetros (`/etc/console-n2.env`)

Copiar de `.env.example` e preencher **[Debian/pedro]**: `sudo install -m 600 -o root -g root .env.example /etc/console-n2.env && sudo nano /etc/console-n2.env`.

| Variável | Obrigatória | Exemplo fictício / padrão | Como preencher |
|---|---|---|---|
| `SECRET_KEY` | sim | — | `python3 -c "import secrets;print(secrets.token_hex(32))"` |
| `DATABASE_URL` | sim | `sqlite:////var/lib/console-n2/data/console.db` | caminho do banco |
| `SEED_ADMIN_PASS`, `SEED_OPERADOR_PASS`, `SEED_LEITOR_PASS` | na 1ª subida | `troque` | senhas iniciais (≥ 10, letra e número); trocar depois pela aba Usuários |
| `FTP_HOST`, `FTP_USER`, `FTP_PASS`, `FTP_REMOTE_DIR`, `HTTP_BASE` | sim | `192.168.100.10`, `ftpuser`, `troque`, `arquivos`, `http://192.168.100.10/arquivos` | conta FTP do portal |
| `MAIL_PASS_PEDRO`, `MAIL_PASS_SUPORTE`, `MAIL_PASS_ALUNO` | para o e-mail | `troque` | senhas das caixas de teste (`pedro@`, `suporte@`, `aluno@seusite.com`) |
| `LAB_AGENT_URL` | para o lab | `http://192.168.56.1:8765` | endereço do agente |
| `LAB_AGENT_TOKEN` (ou `LAB_AGENT_TOKEN_FILE`) | para o lab | — | conteúdo de `C:\lab-agent\data\token.txt` |
| `LAB_CAP_VCPUS`, `LAB_CAP_MEM_MB`, `LAB_CAP_INSTANCES` | não | 3, 5120, 2 | capacidade inicial reservável (depois o Admin muda pela aba) |
| `LAB_READY_TIMEOUT_S`, `LAB_TICK_S`, `LAB_RECONCILE_S` | não | 600, 3, 30 | prazos do worker |
| `LAB_KEY_DIR`, `LAB_SECRET_KEY` | não | `/var/lib/console-n2/keys`, = `SECRET_KEY` | chave de provisionamento; chave Fernet própria |
| `SESSAO_INATIVIDADE_MIN`, `SESSAO_ABSOLUTA_MIN` | não | 30, 480 | expiração da sessão |
| `CONSOLE_BIND` | não | `127.0.0.1` | interface do Flask (não expor sem o nginx) |
| `CONSOLE_SERVIDOR`, `CONSOLE_SERVIDOR_ROTULO`, `ESCOPO_OPERADOR` | não | `debian`, `Debian • 192.168.100.10`, `debian` | servidor gerenciado e escopo do Operador (lista separada por vírgula) |
| `CONSOLE_SSH_KEY`, `CONSOLE_SSH_KNOWN_HOSTS`, `CONSOLE_SSH_ALVO` | não | `/var/lib/console-n2/keys/console-ssh/id_console`, `…/known_hosts`, `pedro@127.0.0.1` | teste SSH por chave |

## 8.7 Laboratório: agente, catálogo, perfis, cotas, estados, identidade e recuperação

| Tema | Implementação |
|---|---|
| Agente do host | `infra/lab-agent/agent.py` (FastAPI) em `C:\lab-agent`; `install.ps1` cria o venv e o token; `run.ps1` inicia; `firewall.ps1` (Admin) abre a 8765 só para 192.168.56.10 |
| Catálogo | `lab_image`: `BASE-LINUX-v1@base-v4` (Ubuntu Server 24.04 + Xfce + xrdp), versão e SHA-256 da cadeia de discos; nova versão = novo snapshot + nova linha |
| Perfis | `pequeno` 1 vCPU / 2048 MiB e `medio` 2 vCPU / 3072 MiB (iguais no banco e no `lab-agent.config.json`) |
| Cotas | `lab_quota` por usuário; sem linha = 1 instância, 2 vCPU, 3072 MiB; Admin altera pela aba |
| Capacidade | `lab_capacity` (padrão 3 vCPU, 5120 MiB, 2 instâncias) + limites físicos do agente (`max_instances` 2, `ram_reserve_mb` 512, `min_free_disk_gb` 15) |
| Estados | `solicitada → em_criacao → iniciando (ligar, aguardando_ip, personalizando, aguardando_rdp) → disponivel ⇄ desligada`; `falha`; `em_exclusao → excluida` |
| Identidade dos clones | nome `lab-<usuario>-<id>`, MAC novo do VirtualBox, IP do Kea, hostname, senha do `labadmin` e chaves de host novas pelo `lab-personalize`; `machine-id` gerado no 1º boot |
| Política de dados | senha cifrada (Fernet) só para o dono em `disponivel`, apagada na exclusão; eventos imutáveis em `lab_event`; nenhum dado do usuário fica na imagem-base; a exclusão apaga o disco diferencial |
| Recuperação de tarefas | o estado e a etapa ficam no banco; ao reiniciar, o worker retoma; tarefas `executando` sem progresso até o prazo (10 min) viram `falha` com motivo e liberam recursos parciais; a reconciliação lista e permite remover órfãs (Admin) |
