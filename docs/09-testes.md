# 9. Plano e resultados dos testes

## 9.1 Estratégia

| Nível | O que cobre | Como roda | Onde |
|---|---|---|---|
| Unitário / componente | validação, autorização por perfil, CSRF, expiração, estados, cota, concorrência, idempotência, geração de configuração, segredos fora do log | pytest com banco temporário, executores e agente **simulados** (`tests/fake_lab_agent.py`, `monkeypatch`) | `tests/test_*.py` · agente: `infra/lab-agent/tests/test_agent.py` |
| Integração com executor | executor real contra o serviço real (zona inválida recusada, reversão) | shell no Debian | `tests/dns_apply_integration.sh`, `dhcp_apply_integration.sh` |
| Integração de API | API do console contra os serviços reais | shell/Python no Debian | `tests/dns_api_integration.sh`, `dhcp_api_integration.sh`, `tests/T-*.py` |
| Ponta a ponta | painel → servidor → efeito observado no cliente (Ubuntu, Remmina) | roteiro manual + scripts | `evidencias/T-DNS-01*`, `T-DHCP-cliente`, T-VDI-02 manual |
| Desempenho | gateway sob carga controlada (H1–H4) | `tests/gw_carga.py` no Ubuntu + `gw_experimento.py` | `evidencias/T-GW-EXP-*.md`, `evidencias/exp/` |

Mocks isolam os testes unitários, mas **não** substituem a demonstração: cada incremento tem prova no ambiente real. Cada script `T-*.py` grava a evidência com data, commit, host, ação e resultado por verificação.

**Como repetir** **[Debian/pedro]**, em `/opt/console-n2`:
```bash
./venv/bin/python -m pytest -q tests/                      # unitários (106 em 07/12, ~18 s)
./venv/bin/python tests/T-SVC-01-servicos.py               # aceitação de serviços (pede senhas)
./venv/bin/python tests/T-SEG-02-sessao-csrf.py            # sessão e CSRF
bash tests/dns_api_integration.sh                          # API DNS contra o BIND real
./venv/bin/python tests/T-VDI-02-provisionamento.py        # laboratório (agente no ar)
```
Os scripts de aceitação pedem as senhas no terminal (nunca por argumento) e gravam em `evidencias/`.

## 9.2 Resultados

| ID | Requisito | Preparação | Passos (resumo) | Esperado | Obtido | Evidência |
|---|---|---|---|---|---|---|
| pytest | regressão de todos os módulos | venv | `pytest -q tests/` | tudo passa | **106 passed** (07/12) | saída no diag de 07/12 |
| T-BASE (migração) | RF-FTP-01, RF-MON-01 | console como `consolesvc` | upload pelo console, hash por FTP e HTTP | `success`, `integrity_verified` | OK (30/11, `1528da9`) | `T-BASE-migracao.txt` |
| T-AUD-01 | RF-AUD-01/02, RF-PERM-01 | usuários admin e leitor | leitor tenta upload; admin consulta auditoria | 403 e evento `recusado` | OK (30/11) | `T-AUD-01.txt` |
| T-DNS-01 | RF-DNS-01 | Ubuntu com DNS .10 | criar `lab01` A .60 pelo painel; `dig`/`getent` no Ubuntu; remover; consultar de novo | resolve; depois NXDOMAIN; eventos na auditoria | OK (02/12; refeito em 07/12 no T-BASE-final D1–D3) | `T-DNS-01-console.txt`, `T-DNS-01-auditoria.json`, `T-BASE-final-20261207-103542.txt` (`T-DNS-01.txt` ficou vazio no commit `58e6d95` e foi mantido como histórico) |
| T-DNS-02 | RF-DNS-02 | — | executor com zona inválida, serial menor, `$INCLUDE` | recusa sem tocar na zona servida | todos passaram | `T-DNS-02.txt` |
| T-DNS-API | RF-DNS-01/03, RNF-CONF-02 | — | CRUD, duplicado, protegido, idempotência, restauração | códigos esperados | 10/10 | `T-DNS-API.txt` |
| T-DHCP-EXEC | RF-DHCP-02 | — | executor com configuração inválida | recusa com etapa `validacao` | OK | `T-DHCP-EXEC.txt` |
| T-DHCP-API | RF-DHCP-02 | — | reservas fora da sub-rede, na faixa, duplicadas, conflito | 409/422 | OK | `T-DHCP-API.txt` |
| T-DHCP-01 | RF-DHCP-01 | Ubuntu em `lab-dhcp` | sem reserva recebe .100; com reserva, .20 | concessão e reserva | OK (25/11) | `T-DHCP-01-02.txt`, `T-DHCP-cliente.txt` |
| **T-DHCP-02 (cliente)** | RF-DHCP-03 | Ubuntu .20 | reserva .20→.21 e renovar; remover reserva sem renovar; reservar IP de concessão ativa; restaurar v1 | .21 após renovar; concessão continua; 409; volta a .20 | **OK 7/7 (07/12)** | `T-DHCP-02-20261207-094852.txt` |
| T-SEG-HTTPS | RNF-SEG-01 | painel atrás do nginx | TLS nos 2 IPs, cabeçalhos, cookie, porta 5000 fechada, XFF forjado | tudo conforme | 5/5 (06/12) | `T-SEG-HTTPS-20261206-154359.txt` |
| T-SEG-02 | RF-AUT-01..03, RNF-SEG-02/03 | pacote de segurança | S1–S9 (login com token, CSRF, origem, auditoria das recusas, logout por POST e revogação, expiração com relógio controlado) | tudo conforme | 9/9 (07/12) | `T-SEG-02-20261207-084340.txt` |
| T-SVC-01 | RF-SVC-01..04, RF-SSH-01..03 | pacote de serviços | V1 estado; V2 Leitor recusado; V3 reiniciar vsftpd; V4 logs e filtro inválido; V5 MaxAuthTries + nova conexão; V6a–c Postfix/Dovecot/vsftpd aplicar e restaurar; V7 parar/iniciar SSH com recuperação armada | tudo conforme | 9/9 (07/12) | `T-SVC-01-20261207-085355.txt` |
| Usuários | RF-USR-01 | pacote Usuários | `test_usuarios.py` + conferência no navegador | criar, perfil, desativar, autoproteção, auditoria sem senha | 7 passed + conferido (07/12) | pytest; commit `00d9ea2` |
| T-VDI-01 | RF-LAB-02 | agente no ar | criar, ligar, desligar, excluir `lab-t01` | base intacta | 18/18 (04/12) | `T-VDI-01-agente-20261204-165231.txt` |
| T-VDI-02 | RF-LAB-01/02/04, RNF-DES-03 | agente, Kea | pedido pelo console até `disponivel`; Remmina no Ubuntu | prontidão verificada, senha só para o dono | 18/18 (05/12), 88 s | `T-VDI-02-20261205-193233.txt` (e `-192535`: recusa correta por RAM) |
| T-VDI-03 | RF-LAB-03, RF-PERM-01 | — | cota, capacidade, admissões simultâneas, idempotência, perfis | 409/507/403 corretos | 23/23 (05/12) | `T-VDI-03-20261205-195429.txt` |
| T-VDI-04 | RF-LAB-05 | — | VM desligada/religada fora do console; agente parado; exclusão; reinício do console no meio | reconciliação e retomada | 20/20 (05/12) | `T-VDI-04-20261205-200229.txt` |
| T-GW-01 | RF-GW-01 | réplicas e API | TLS, rotas, 404/405, balanceamento, portas internas fechadas | conforme | 20/20 | `T-GW-01-20261206-124144.txt`, `T-GW-01-ubuntu-*` |
| T-GW-02 | RF-GW-01 | consumidor criado | chave válida/inválida, revogação < 5 s | conforme | 10/10 | `T-GW-02-20261206-133537.txt` |
| T-GW-03 | cota diária | plano `demo` | 100 aceitas, 101ª → 429, sobrevive ao reinício | conforme | 5/5 | `T-GW-03-20261206-124210.txt` |
| T-GW-04 (T-EXT-01) | RF-GW-04 | — | aplicar pelo console, configuração inválida recusada, reload escalonado, reversão | conforme | 9/9 | `T-GW-04-20261206-134045.txt` |
| T-GW-05 | RF-GW-04, RF-PERM-01 | 3 perfis | papéis e auditoria, chave fora dos logs | conforme | 9/9 | `T-GW-05-20261206-133535.txt` |
| T-GW-06 | resiliência | 100 req/s | derrubar instância 9102 e réplica b | sem perda fora da janela | 4/4 | `T-GW-06-20261206-154537.txt` |
| T-GW-07 | RF-GW-02 | plano `padrao` | 2× o limite dividido entre réplicas | aceita o limite global | 4/4 | `T-GW-07-20261206-124258.txt` |
| T-GW-08 (T-EXT-02) | RF-GW-03 | — | controlador parado e travado | degradado sem 5xx, taxa/2 por réplica | 11/11 | `T-GW-08-20261206-125113.txt` |
| T-GW-EXP | RNF-DES-01/02 | Ubuntu como gerador | P0–P4, 3 repetições | H1–H4 | H1–H4 atendem; 700 req/s | `T-GW-EXP-20261206-1747.md` |
| T-TEMA-01 | acessibilidade (tema escuro) | Chrome headless + axe | contraste nas abas | 0 violações | 25 OK (06/12) | `T-TEMA-01-20261206.txt` |
| **T-BASE-final** | regressão (RF-MAIL-01, RNF-SEG-04 e base) | todas as mudanças aplicadas | HTTP, FTP/publicação, SMTP/IMAP/Enviados após nova sessão, SSH, limite de login 429 | tudo preservado | **OK 12/12 (07/12)**; rodadas anteriores 10/12 (cópia em Enviados) e 11/12 (IP digitado errado no D2) mantidas como histórico | `T-BASE-final-20261207-103542.txt` |
| **T-DEP** | RNF-MAN-01 | pasta limpa no Debian | clone, venv, `pip install -r`, banco novo, subir em porta alternativa, saúde | sobe e responde | **OK 12/12 (07/12)** | `T-DEP-20261207-092732.txt` |

Correspondência com a tabela do enunciado (seção 11, optativa no S4): T-BASE → T-BASE + T-BASE-final; T-DNS-01/02 → T-DNS-01, T-DNS-02; T-DHCP-01/02 → T-DHCP-01, T-DHCP-02; T-EXT-01/02 → T-GW-04, T-GW-08; T-VDI-01..04 → idem; T-SEG → T-SEG-HTTPS, T-SEG-02, T-AUD-01; T-AUD → T-AUD-01; T-DEP → T-DEP.
