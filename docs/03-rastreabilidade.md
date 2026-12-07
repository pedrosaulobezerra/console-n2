# 3. Rastreabilidade

Requisito → componente → teste → evidência → versão. Os requisitos estão em [01-visao-requisitos.md](01-visao-requisitos.md). Evidências em `evidencias/` (nome com data e hora). A coluna **versão** é o commit que introduziu o comportamento; a versão avaliada é a tag `entrega-final-n2`, que contém todos eles. A rastreabilidade detalhada do serviço exclusivo, com 16 linhas, está em [rastreabilidade-gateway.md](rastreabilidade-gateway.md).

| Requisito | Componente | Teste | Evidência | Versão |
|---|---|---|---|---|
| RF-AUT-01 login sem detalhar erro | `main.py` (`login`), `app/seguranca.py`, `login.html` | T-SEG-02 S1, S2 | `T-SEG-02-20261207-084340.txt` | `63bd736` |
| RF-AUT-02 logout invalida a sessão | `app/seguranca.py` (`encerrar_sessao`, tabela `sessao_revogada`) | T-SEG-02 S8 | `T-SEG-02-20261207-084340.txt` | `63bd736` |
| RF-AUT-03 sessão expirada não executa ação | `app/seguranca.py` (`_antes`), `_csrf.html` (401 → login) | T-SEG-02 S9, `test_seguranca.py` | `T-SEG-02-20261207-084340.txt` | `63bd736` |
| RF-USR-01 gestão de usuários | `app/usuarios.py`, `_usr_*.html`, coluna `user.ativo` | `test_usuarios.py` (7) | saída do pytest (diag de 07/12: 106 passed) | `00d9ea2` |
| RF-PERM-01 perfis no backend | `papeis()` (DNS/DHCP), `role_required`, `_exigir` (gateway), `_require` (lab), `autorizar()` (serviços) | T-AUD-01, T-GW-05, T-VDI-03, T-SVC-01 V2 | `T-AUD-01.txt`, `T-GW-05-*.txt`, `T-VDI-03-*.txt`, `T-SVC-01-*.txt` | `ea835df`, `2dc886e`, `7a445b2`, `8d61bfd` |
| RF-MON-01 visão geral com origem, unidade e horário | `app/modules/metrics.py`, `dashboard.html` | conferência no navegador | captura da Visão geral (apresentação) | `f105f8b`, `00d9ea2` |
| RF-MON-02 dados desatualizados | `dashboard.html` (`__falhasMetricas`), partials de cada aba | conferência: parar `console-n2` por 15 s | captura (apresentação) | `3c4adfb`, `00d9ea2` |
| RF-SVC-01 estado e saúde | `app/svc_service.py` (`estado_servico`), `/api/svc/status` | T-SVC-01 V1 | `T-SVC-01-20261207-085355.txt` | `8d61bfd` |
| RF-SVC-02 ciclo de vida com verificação | `infra/sbin/console-svc acao`, `svc_service.operar` | T-SVC-01 V3 | `T-SVC-01-20261207-085355.txt` | `8d61bfd` |
| RF-SVC-03 logs por serviço | `console-svc logs`, `/api/svc/<svc>/logs` | T-SVC-01 V4 | `T-SVC-01-20261207-085355.txt` | `8d61bfd` |
| RF-SVC-04 configuração versionada | `console-svc config`, `config_version (service='svc')` | T-SVC-01 V5, V6a–c | `T-SVC-01-20261207-085355.txt` | `8d61bfd` |
| RF-FTP-01 upload/listagem/download/hash | `main.py` (`/api/ftp/upload`), `app/ftp_routes.py`, `app/modules/ftp_service.py` | T-BASE (migração) | `T-BASE-migracao.txt` | `8a0a735` |
| RF-MAIL-01 SMTP, IMAP, Enviados | `app/modules/email_service.py`, `app/mail_routes.py`, `app/mail_accounts.py` | T-BASE-final B5, B6 | `T-BASE-final-20261207-103542.txt` | `f105f8b`, `b07f015` |
| RF-MAIL-02 fila do Postfix | `svc_service.fila_postfix` (`postqueue -j`) | conferência no navegador | captura (apresentação) | `00d9ea2` |
| RF-SSH-01 teste por chave com host verificado | `svc_service.testar_ssh`, `/var/lib/console-n2/keys/console-ssh/known_hosts` | T-SVC-01 V5 (nova conexão) | `T-SVC-01-20261207-085355.txt` | `8d61bfd` |
| RF-SSH-02 `MaxAuthTries` validado | `console-svc config ssh` (`sshd -t`, `sshd -T`) | T-SVC-01 V5 | `T-SVC-01-20261207-085355.txt` | `8d61bfd` |
| RF-SSH-03 recuperação independente do SSH | timer `console-ssh-recupera` | T-SVC-01 V7 | `T-SVC-01-20261207-085355.txt` | `8d61bfd` |
| RF-DNS-01 CRUD de registros | `app/dns_service.py`, `app/dns_routes.py`, `_dns_*.html` | T-DNS-01, T-DNS-API, T-BASE-final D1–D3 | `T-BASE-final-20261207-103542.txt`, `T-DNS-01-console.txt`, `T-DNS-01-auditoria.json`, `T-DNS-API.txt` | `dd897b1`, `c3c876e`, `58e6d95` |
| RF-DNS-02 zona inválida recusada | `infra/console-dns-apply` (`named-checkzone`, reversão) | T-DNS-02 (`tests/dns_apply_integration.sh`) | `T-DNS-02.txt` | `ea835df` |
| RF-DNS-03 versões e restauração | `config_version (service='dns')`, `/api/dns/restore` | T-DNS-API | `T-DNS-API.txt` | `dd897b1` |
| RF-DHCP-01 concessões e reservas | `console-dhcp-read leases`, `/api/dhcp/leases` | T-DHCP-01 | `T-DHCP-01-02.txt`, `T-DHCP-cliente.txt` | `6602412`, `ce0c864` |
| RF-DHCP-02 validação de reservas | `app/dhcp_service.py`, `console-dhcp-apply` (validação como `_kea`) | T-DHCP-API, T-DHCP-EXEC | `T-DHCP-API.txt`, `T-DHCP-EXEC.txt` | `ce0c864` |
| RF-DHCP-03 renovação no cliente; reserva ≠ concessão | Kea + aba DHCP | T-DHCP-02 cliente | `T-DHCP-02-20261207-094852.txt` | `b07f015` |
| RF-LAB-01 catálogo e perfis | `lab_image`, `lab_profile`, agente `/images` | T-VDI-02 | `T-VDI-02-20261205-193233.txt` | `7a445b2` |
| RF-LAB-02 clone automático com identidade | agente (`POST /instances`, clone vinculado), `app/lab_personalize.py` | T-VDI-01, T-VDI-02 | `T-VDI-01-agente-20261204-165231.txt`, `T-VDI-02-20261205-193233.txt` | `7587caa`, `7a445b2` |
| RF-LAB-03 cota e reserva | `app/lab_service.py` (admissão serializada) | T-VDI-03, `test_lab_backend.py` | `T-VDI-03-20261205-195429.txt` | `7a445b2` |
| RF-LAB-04 prontidão RDP | `app/lab_readiness.py` (Kea + 3389) | T-VDI-02 | `T-VDI-02-20261205-193233.txt` | `7a445b2` |
| RF-LAB-05 recuperação e reconciliação | `app/lab_worker.py` | T-VDI-04 | `T-VDI-04-20261205-200229.txt` | `7a445b2` |
| RF-GW-01..04 gateway | ver [rastreabilidade-gateway.md](rastreabilidade-gateway.md) | T-GW-01 a 08, T-GW-EXP | `T-GW-*.txt`, `T-GW-EXP-20261206-1747.md`, `exp/` | `d6e470e` a `7bb0c3c` |
| RF-AUD-01 auditoria | `app/audit.py`, `audit_event` + gatilhos | T-AUD-01, T-SEG-02 S7 | `T-AUD-01.txt`, `T-SEG-02-*.txt` | `ea835df` |
| RF-AUD-02 consulta por perfil | `/api/audit`, `_aud_*.html` | T-AUD-01 | `T-AUD-01.txt` | `ea835df`, `8d61bfd` |
| RNF-SEG-01 HTTPS e cookies | réplica `gw-a` :443, `app/painel_https.py` | T-SEG-HTTPS, `test_painel_https.py` | `T-SEG-HTTPS-20261206-154359.txt` | `7bb0c3c` |
| RNF-SEG-02 CSRF | `app/seguranca.py`, `_csrf.html` | T-SEG-02 S3–S7 | `T-SEG-02-20261207-084340.txt` | `63bd736` |
| RNF-SEG-03 expiração | `app/seguranca.py` | T-SEG-02 S9 | `T-SEG-02-20261207-084340.txt` | `63bd736` |
| RNF-SEG-04 hash e limite de login | `werkzeug.security`, `app/audit.py` (5 falhas/10 min) | T-BASE-final L1, A1 | `T-BASE-final-20261207-103542.txt` | `ea835df` |
| RNF-SEG-05 sem root, executores restritos | `infra/systemd/console-n2-override.conf`, `infra/sudoers/console-n2` | `sudo -l -U consolesvc` | diag de 07/12 (anexado à entrega) | `1528da9`, `8d61bfd` |
| RNF-CONF-01..03 validação, idempotência, desconhecido | `Task`, `Idempotency-Key`, travas por serviço | T-DNS-02, T-DHCP-EXEC, T-GW-04, T-VDI-03, T-SVC-01 | respectivos arquivos | vários |
| RNF-DES-01..02 desempenho do gateway | gateway + `tests/gw_carga.py` | T-GW-EXP H1, H3 | `T-GW-EXP-20261206-1747.md` | `7bb0c3c` |
| RNF-DES-03 tempo do laboratório | worker | T-VDI-02 (88 s) | `T-VDI-02-20261205-193233.txt` | `7a445b2` |
| RNF-MAN-01 clone limpo | este conjunto de docs, `requirements.txt` | T-DEP | `T-DEP-20261207-092732.txt` | `f3619f2` |

## Testes automatizados (regressão)

Rodam sem serviços reais, com banco temporário e executores/agente simulados: `./venv/bin/python -m pytest -q tests/`. Resultado em 07/12/2026 no Debian: **106 passed** em 18 s (`test_gw_*`, `test_lab_backend`, `test_painel_https`, `test_seguranca`, `test_svc`, `test_usuarios`). O agente do host tem 35 testes próprios em `infra/lab-agent/tests/test_agent.py`.
