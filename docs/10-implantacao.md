# 10. Implantação, versões e retorno

## 10.1 Versões de referência (07/12/2026)

| Componente | Versão |
|---|---|
| Debian | 13 (trixie), kernel 6.12.107 |
| Python | 3.13.5 (venv em `/opt/console-n2/venv`) |
| Dependências Python | `requirements.txt` (Flask 3.1.3, Werkzeug 3.1.9, Flask-Login 0.6.3, Flask-SQLAlchemy 3.1.1, SQLAlchemy 2.1.6, psutil 7.2.2, requests 2.34.2, paramiko 5.1.0, cryptography 50.0.2, pytest 9.1.1 e as indiretas) |
| nginx / njs | 1.26.3 / `libnginx-mod-http-js` 0.8.9 |
| BIND | 9.20.30 · Kea 2.6.3 · Apache 2.4.68 · vsftpd 3.0.5 · Postfix 3.10.13 · Dovecot 2.4.1 · OpenSSH 10.0p1 |
| VirtualBox | 7.2.16 · agente: `infra/lab-agent/requirements.txt` |
| Versão implantada | tag **`entrega-final-n2`** (commit registrado no README e no pacote de entrega) |

## 10.2 Antes de publicar: varredura de segredos

**[Debian/pedro]**, em `/opt/console-n2`:
```bash
git ls-files | grep -iE '(^|/)\.env$|\.pem$|\.key$|id_rsa|id_ed25519|\.db$|token' || echo "nenhum arquivo suspeito rastreado"
git log --all --name-only --format= | sort -u | grep -iE '(^|/)\.env$|\.pem$|\.key$|id_rsa|id_ed25519|console\.db|token\.txt' || echo "historico limpo"
git grep -nIE "(PASS|PASSWORD|SENHA|TOKEN|SECRET)[A-Z_]*[\"']?\s*[:=]\s*[\"'][^\"' ]{6,}" -- . ':!*.example' ':!*.md' || echo "sem atribuicoes suspeitas"
```
Esperado: as três mensagens "nenhum/limpo/sem". Se um segredo já entrou no histórico, ignorar o arquivo não basta: trocar o segredo (senha, token do agente, `SECRET_KEY`) e só então publicar.

## 10.3 Implantação a partir de clone limpo (servidor novo)

Pré-requisito: Debian 13 com as interfaces da [04-infraestrutura.md](04-infraestrutura.md) §4.8 e os pacotes do sistema instalados.

| # | Onde / quem | Comando | Esperado |
|---|---|---|---|
| 1 | Debian/pedro | `sudo git clone <URL> /opt/console-n2 && sudo chown -R pedro: /opt/console-n2 && cd /opt/console-n2 && git checkout entrega-final-n2` | árvore na tag |
| 2 | Debian/pedro | `python3 -m venv venv && ./venv/bin/pip install -r requirements.txt` | `Successfully installed ...` |
| 3 | Debian/pedro | `./venv/bin/python -m pytest -q tests/` | todos passam (106 em 07/12) |
| 4 | Debian/root | `sudo useradd -r -s /usr/sbin/nologin -d /var/lib/console-n2/home consolesvc` · `sudo install -d -o root -m 755 /var/lib/console-n2` · `sudo install -d -o consolesvc -g consolesvc -m 750 /var/lib/console-n2/{data,staging}` · `sudo install -d -m 700 /var/lib/console-n2/backups/{dns,dhcp,svc}` · `sudo install -d -o consolesvc -g consolesvc -m 700 /var/lib/console-n2/{home,keys}` | diretórios criados |
| 5 | Debian/root | `sudo install -m 600 -o root -g root .env.example /etc/console-n2.env` e preencher conforme [08-implementacao.md](08-implementacao.md) §8.6 | arquivo 600 sem valores fictícios |
| 6 | Debian/root | instalar executores: `sudo install -m 755 infra/console-dns-apply infra/sbin/console-svc /usr/local/sbin/` (e os de DHCP/gateway pelos instaladores) | `ls -l /usr/local/sbin/console-*` |
| 7 | Debian/root | `sudo visudo -cf infra/sudoers/console-n2 && sudo install -m 440 infra/sudoers/console-n2 /etc/sudoers.d/console-n2` | `parsed OK` |
| 8 | Debian/root | BIND e Kea: copiar `infra/bind/*` e `infra/kea/kea-dhcp4.conf`; `named-checkconf`; `sudo runuser -u _kea -- kea-dhcp4 -t /etc/kea/kea-dhcp4.conf`; reiniciar `named` e `kea-dhcp4-server` | validações OK, serviços ativos |
| 9 | Debian/root | gateway e painel HTTPS: em ordem, `sudo bash gateway/instalar_gw_c1.sh`, `instalar_gw_c2.sh`, `instalar_gw_c3_root.sh` e `instalar_gw_c4_root.sh` (CA, réplicas, controlador, API, executores, painel na 443). Os `instalar_gw_c3.py`/`c4.py` só remendam o `main.py` e, num clone da tag, respondem "já aplicado" | `systemctl is-active console-gw@a console-gw@b console-gw-ctl` = active |
| 10 | Debian/root | serviços da base pelo console: `sudo bash servicos/instalar_servicos_root.sh` (executor `console-svc`, linha no sudoers, chave SSH e `known_hosts`) | `OK` |
| 11 | Debian/root | unidade: copiar `console-n2.service` (ExecStart `/opt/console-n2/venv/bin/python3 /opt/console-n2/main.py`, `Restart=always`) e `infra/systemd/console-n2-override.conf` para `console-n2.service.d/override.conf`; `sudo systemctl daemon-reload && sudo systemctl enable --now console-n2` | `active (running)`; banco e tabelas criados na 1ª subida; usuários semeados |
| 12 | Windows/pedro | agente: `infra/lab-agent/README.md` passos 1–7; copiar o token para `LAB_AGENT_TOKEN` e reiniciar o console | `GET /health` = ok |
| 13 | qualquer navegador | `https://192.168.56.10/` (importar `https://192.168.56.10:8443/gw/ca.crt` como CA confiável) | login; trocar as senhas semeadas pela aba Usuários |

**Teste de saúde** **[Debian/pedro]**:
```bash
systemctl is-active console-n2 console-gw@a named kea-dhcp4-server apache2 vsftpd postfix dovecot ssh
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:5000/login          # 200
curl -s -o /dev/null -w "%{http_code}\n" --cacert /etc/console-gw/publico/ca.crt https://192.168.56.10/login   # 200
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:5000/api/metrics    # 401 (sem sessão)
```

## 10.4 Atualização

**[Debian/pedro]**:
1. Backup (§10.6) e anotar a versão atual: `git -C /opt/console-n2 rev-parse --short HEAD`.
2. `cd /opt/console-n2 && git fetch --tags && git checkout <nova-tag>`.
3. `./venv/bin/pip install -r requirements.txt` (só se o arquivo mudou: `git diff <antiga> <nova> --stat -- requirements.txt`).
4. `./venv/bin/python -m py_compile main.py app/*.py && ./venv/bin/python -m pytest -q tests/`.
5. Se executores ou sudoers mudaram (`git diff --stat <antiga> <nova> -- infra gateway/sbin`): reinstalar como root e `visudo -cf`.
6. `sudo systemctl restart console-n2` e o teste de saúde.

As migrações do banco rodam sozinhas na subida e são aditivas ([06-modelo-de-dados.md](06-modelo-de-dados.md) §6.4).

## 10.5 Retorno à versão anterior

1. `cd /opt/console-n2 && git checkout <tag-ou-commit-anterior>`.
2. Executores: se a versão nova trouxe executor novo, ele pode ficar (só é chamado pelo código novo); se mudou um existente, reinstalar o da versão anterior.
3. `sudo systemctl restart console-n2` e teste de saúde.
4. **Banco:** a versão anterior funciona com o banco mais novo porque as mudanças só acrescentam tabelas/colunas com valor padrão (exemplo: coluna `user.ativo` do commit `00d9ea2`). Para voltar também os dados, parar o console e restaurar o backup do banco feito no passo 1 da atualização.
5. Configurações de servidor (zonas, Kea, gateway, serviços) **não** voltam com o código: restaurar a versão desejada pelas abas, que reaplicam com validação.

Pacotes aplicados por instalador (segurança, serviços, usuários) também têm `--desfazer`, que restaura os arquivos `.bak-*` (ver `APLICAR-*.md` de cada pacote).

## 10.6 Backup

**[Debian/pedro]**, diário ou antes de cada atualização:
```bash
ts=$(date +%Y%m%d-%H%M%S); sudo install -d -m 700 /var/backups/console-n2
sudo sqlite3 /var/lib/console-n2/data/console.db ".backup '/var/backups/console-n2/console-$ts.db'"
sudo tar czf /var/backups/console-n2/config-$ts.tgz /etc/console-n2.env /etc/bind /etc/kea /etc/console-gw /etc/sudoers.d/console-n2 /etc/ssh/sshd_config.d /etc/dovecot/conf.d/99-console-n2.conf /etc/vsftpd.conf
sudo ls -lh /var/backups/console-n2 | tail -3
```
Os backups ficam root 700 (têm segredos) e **nunca** vão para o Git. Snapshot do VirtualBox antes de mudanças grandes: **[Windows/pedro]** `& $vb snapshot Debian take "antes-<mudanca>"`.

## 10.7 Evidência de reprodução (T-DEP)

O script `tests/T-DEP-clone-limpo.sh` refaz a implantação numa **pasta isolada** do Debian, sem tocar no console em produção:

1. clona o repositório (o remoto do GitHub ou o local) em `/tmp/t-dep-<data>` e confere que nenhum `.env`, banco ou chave veio junto;
2. cria um venv novo e instala `requirements.txt`;
3. compila todos os módulos e roda o pytest;
4. gera um ambiente temporário (segredos aleatórios, banco SQLite novo, worker do laboratório e laço do gateway desligados) e sobe o console em `127.0.0.1:5055`;
5. confere a saúde: `/login` 200, login com o Admin semeado (com token CSRF), `/api/sessao` 200, `/api/metrics` 200, tabelas criadas;
6. grava `evidencias/T-DEP-<data>.txt` com commit, versões e resultado, e apaga a pasta.

**O que ele valida:** o código da tag instala e sobe do zero, com as dependências fixadas, banco novo e migrações automáticas.
**O que continua manual** (documentado em §10.3): pacotes do sistema, BIND, Kea, gateway/CA, executores e sudoers como root, agente do Windows e a criação das VMs (§4.8).
