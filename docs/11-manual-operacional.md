# 11. Manual operacional

Para quem opera o console no dia a dia. Comandos de terminal: **[Debian/pedro]** salvo indicação. `$vb` no Windows = `"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"`.

## 11.1 Ligar e desligar o ambiente

**Ligar** (nesta ordem):
1. **[Windows/pedro]** `& $vb startvm Debian --type headless` e aguardar ~1 min.
2. **[Windows/pedro]** agente do laboratório: `powershell -ExecutionPolicy Bypass -File C:\lab-agent\run.ps1` (deixar a janela aberta).
3. **[Windows/pedro]** `& $vb startvm Ubuntu` (cliente, quando for usar DNS/DHCP/RDP).
4. Navegador: `https://192.168.56.10/` (Windows) ou `https://192.168.100.10/` (Ubuntu).

**Desligar:** excluir ou desligar as instâncias do laboratório pela aba → fechar o agente (`Ctrl+C`) → **[Windows/pedro]** `& $vb controlvm Ubuntu acpipowerbutton` e `& $vb controlvm Debian acpipowerbutton`. Evite "salvar o estado" do Ubuntu (o terminal e a área de transferência travam ao voltar).

## 11.2 Iniciar, parar e reiniciar

| O quê | Pelo painel | Pelo terminal |
|---|---|---|
| Apache, vsftpd, Postfix, Dovecot, SSH | aba **Serviços** → botão (a tarefa só fica "concluída" se a verificação passar) | `sudo systemctl restart <unidade>` |
| Console | — | `sudo systemctl restart console-n2` |
| BIND / Kea | aplicar uma mudança pela aba reinicia/recarrega com validação | `sudo systemctl restart named` / `kea-dhcp4-server` |
| Gateway | aba **Gateway** → Aplicar (reload escalonado) | `sudo systemctl restart console-gw@a console-gw@b console-gw-ctl console-gw-api@9101 console-gw-api@9102` |
| Instância do laboratório | aba **Laboratórios** → Ligar/Desligar/Excluir | não use o VirtualBox direto; se usar, a reconciliação corrige em até 30 s |

**Parar o SSH pelo console** arma o timer `console-ssh-recupera`, que religa o SSH em 10 min. Para religar antes: aba Serviços → SSH → Iniciar.

## 11.3 Consultar logs

| Log | Pelo painel | Pelo terminal |
|---|---|---|
| Serviço da base | aba Serviços → Logs (filtro de texto, paginação) | `sudo journalctl -u <unidade> -n 100 --no-pager` |
| Console | — | `sudo journalctl -u console-n2 -n 100 --no-pager` |
| Kea | aba DHCP → Log | `sudo tail -n 100 /var/log/kea/kea-dhcp4.log` |
| BIND | — | `sudo journalctl -u named -n 100 --no-pager` |
| Gateway | aba Gateway → Log (JSON por requisição, sem chave) | `sudo tail -n 50 /var/log/console-gw/a.access.json` (painel: `painel.access.log`) |
| Agente do lab | janela do `run.ps1` (linhas JSON) | `C:\lab-agent\data\` |
| Quem fez o quê | aba **Auditoria** | `sudo sqlite3 /var/lib/console-n2/data/console.db "select ts,username,action,resource,result from audit_event order by id desc limit 20"` |

## 11.4 Diagnosticar falhas

| Sintoma | Verificar | Ação |
|---|---|---|
| Painel não abre (`https://…` recusa) | `systemctl is-active console-gw@a console-n2` | iniciar o que estiver parado; `sudo nginx -t -c /etc/console-gw/a/nginx.conf` |
| Painel mostra 502 | `systemctl status console-n2`; `journalctl -u console-n2 -n 50` | corrigir o erro do traceback; `sudo systemctl restart console-n2` |
| Erro 500 logo após aplicar um pacote | processo antigo ainda rodando | `sudo systemctl restart console-n2` |
| "Sessão expirada" ao clicar | 30 min sem interação ou 8 h de sessão | entrar de novo (a ação não foi executada) |
| 403 "csrf_invalido" | página aberta antes de um login/restart | recarregar com Ctrl+F5 |
| Login responde 429 | 5 falhas em 10 min (usuário ou IP) | esperar 10 min; conferir na Auditoria quem tentou |
| Aba marca "Dados desatualizados" | console ou serviço sem responder há 3 ciclos | ver o estado do `console-n2` e do serviço da aba |
| Tarefa ficou "desconhecido" | executor estourou o tempo | abrir a tarefa; conferir o estado real (aba ou `systemctl`); repetir com a mesma `Idempotency-Key` é seguro |
| Registro DNS não resolve no Ubuntu | `dig @192.168.100.10 nome.empresa.test`; serial na aba DNS | se o servidor responde e o cliente não, `resolvectl flush-caches` no Ubuntu |
| Cliente não pega IP | aba DHCP → Log; `systemctl is-active kea-dhcp4-server` | `sudo nmcli con up lab-static` no Ubuntu como contorno |
| Laboratório "agente inacessível" | janela do `run.ps1`; `Test-NetConnection 192.168.56.1 -Port 8765` no Windows | iniciar o agente; conferir a regra `lab-agent-8765` |
| Instância presa em "iniciando" | histórico da instância (etapa) | após 10 min vira "falha" com motivo; excluir e pedir de novo |
| Pedido do laboratório recusado com 507 | aba Laboratórios → Capacidade (RAM livre do host) | desligar o Ubuntu ou outra instância; perfil `pequeno` |
| Gateway responde 429 | plano do consumidor e contadores na aba | comportamento esperado acima da cota |
| Gateway em "degradado" | `systemctl is-active console-gw-ctl` | `sudo systemctl start console-gw-ctl` (volta ao normal sozinho) |

## 11.5 Recuperar acesso

| Situação | Procedimento |
|---|---|
| Esqueci a senha de um usuário | Admin → aba Usuários → Definir senha |
| Nenhum Admin consegue entrar | **[Debian/pedro]** roda um Python com o mesmo usuário e ambiente do serviço, sem expor segredos na linha de comando, e pede a nova senha sem eco: `sudo systemd-run --pty --wait -p User=consolesvc -p EnvironmentFile=/etc/console-n2.env -p Environment=LAB_WORKER=0 -p Environment=GW_INVENTARIO_LOOP=0 -p WorkingDirectory=/opt/console-n2 /opt/console-n2/venv/bin/python -c "from main import app,db,User; from werkzeug.security import generate_password_hash as g; import getpass; app.app_context().push(); u=User.query.filter_by(username='admin').first(); u.password_hash=g(getpass.getpass('nova senha: ')); u.ativo=True; db.session.commit(); print('ok')"` |
| Sem SSH no Debian | console da VM no VirtualBox (janela da VM) com `pedro`; ou esperar o timer de 10 min; ou `sudo systemctl start ssh` |
| Sem rede no Debian | console da VM; `ip -br addr`; `sudo systemctl restart networking` |
| Configuração de serviço quebrada fora do console | restaurar a última versão boa pela aba (Admin); ou copiar de `/var/lib/console-n2/backups/<serviço>/` e validar com a ferramenta do serviço |
| Tudo falhou | **[Windows/pedro]** `& $vb snapshot Debian restore dns-dhcp-ok` (volta ao estado de 02/12; reaplicar a tag e os pacotes depois) |

## 11.6 Restaurar configurações e rotina de backup

- **Pelo painel (preferido):** abas DNS, DHCP, Serviços e Gateway → Versões → Restaurar (Admin). A restauração passa pela mesma validação e gera versão nova.
- **Backup diário:** [10-implantacao.md](10-implantacao.md) §10.6 (banco + `/etc` relevante em `/var/backups/console-n2`, root 700).
- **Limpeza:** manter os 14 backups mais recentes do banco e os 20 mais recentes de cada pasta de `/var/lib/console-n2/backups/`: `sudo ls -1t /var/lib/console-n2/backups/dns | tail -n +21` mostra o que pode ser apagado.
- **Auditoria:** não apagar. Arquivamento anual conforme [05-arquitetura.md](05-arquitetura.md) §5.6.

## 11.7 Repetir os testes

| Teste | Comando **[Debian/pedro]** em `/opt/console-n2` | Precisa de |
|---|---|---|
| Unitários (todos) | `./venv/bin/python -m pytest -q tests/` | nada |
| Serviços | `./venv/bin/python tests/T-SVC-01-servicos.py` (responder `s` à pergunta do V7 para testar parar/iniciar o SSH) | senhas de admin/leitor |
| Sessão e CSRF | `./venv/bin/python tests/T-SEG-02-sessao-csrf.py` | idem |
| HTTPS | `./venv/bin/python tests/T-SEG-HTTPS-painel.py` | — |
| DNS | `bash tests/dns_api_integration.sh` · `sudo bash tests/dns_apply_integration.sh` | senha de admin |
| DHCP | `bash tests/dhcp_api_integration.sh` · `sudo bash tests/dhcp_apply_integration.sh` | idem |
| Laboratório | `./venv/bin/python tests/T-VDI-02-provisionamento.py`, `-03-`, `-04-` | agente no ar, RAM livre no host |
| Gateway | `./venv/bin/python tests/T-GW-0N-*.py` (1 a 8) | consumidores de teste |
| Experimento | `tests/gw_experimento.py` (ver `docs/gateway-api.md` §7) | Ubuntu como gerador |
| Reprodução | `bash tests/T-DEP-clone-limpo.sh` | internet pelo NAT (pip) |

Cada script grava `evidencias/<ID>-<data>.txt`. Antes de commitar uma evidência, confira que não há senha nem token no arquivo (`grep -iE "senha|token|pass" evidencias/<arquivo>`).
