# 1. Visão e requisitos

Projeto final N2 · Engenharia de Software · IFCE Campus Acopiara · Prof. Matias
Responsável: Pedro Bezerra · Versão do documento: 1.0 (07/12/2026) · Versão do sistema: tag `entrega-final-n2`

## 1.1 Problema

Uma pequena empresa (ou um laboratório de curso) mantém um servidor Linux com serviços básicos: site, FTP, e-mail e SSH. Hoje cada mudança exige entrar por SSH como root e editar arquivos à mão, sem registro de quem mudou o quê, sem validação antes de aplicar e sem caminho seguro de volta. Com DNS interno, DHCP, máquinas virtuais de laboratório e um serviço novo, o risco de um erro derrubar a rede cresce.

## 1.2 Público-alvo e perfis

| Perfil | Quem é | O que precisa |
|---|---|---|
| **Admin** | responsável pela infraestrutura | tudo: configurar serviços, restaurar versões, gerir usuários, cotas e capacidade |
| **Operador** | técnico de suporte | operar o dia a dia (registros DNS, reservas DHCP, iniciar/reiniciar serviços, pedir laboratórios, chaves do gateway) sem mudar configuração de servidor |
| **Leitor** | aluno, auditor, gestor | consultar estado, métricas e logs, sem alterar nada |

## 1.3 Objetivos

1. Um **console web único** para operar serviços reais de um servidor Debian a partir do navegador de outra máquina.
2. Toda alteração passa por **validação, tarefa rastreável, verificação depois de aplicar e versão restaurável**.
3. **Privilégio mínimo**: a aplicação não roda como root; o que precisa de root passa por executores restritos com lista permitida.
4. **Auditoria persistente e imutável** pelo painel, sem segredos.
5. Quatro incrementos sobre a base da N1: DNS interno, DHCP, laboratório virtual sob demanda e um serviço exclusivo (Gateway de APIs).

## 1.4 Escopo

**Dentro:** um servidor gerenciado (VM `Debian`), um cliente de teste (VM `Ubuntu`), o host Windows com VirtualBox (agente do laboratório), a rede interna `lab` 192.168.100.0/24 e a rede host-only 192.168.56.0/24.
**Fora:** vários servidores gerenciados ao mesmo tempo (o modelo de permissões já tem o campo de escopo, mas há um único servidor), publicação na Internet, alta disponibilidade do próprio console, IPv6.

## 1.5 Restrições

- Host físico: Core i5-13420H, 15,7 GB de RAM, disco limitado (~75 GB livres). Debian com 2 vCPU/4 GB.
- VMs da rede `lab` sem Internet; só pacotes do Debian 13.
- Sem painel pronto e sem iframe: frontend, backend e executores próprios.
- Prazo: apresentação em 16/12/2026, 10 minutos.

## 1.6 Funcionalidades existentes (N1) e incrementos (N2)

| Origem | Funcionalidade | Situação na N2 |
|---|---|---|
| N1 | Login, visão geral com CPU/RAM/disco/uptime, Apache, FTP (upload), e-mail (envio/Enviados), SSH (hostname) | preservado; ganhou HTTPS, CSRF, expiração e auditoria |
| N2 | Aba **Serviços**: estado, iniciar/parar/reiniciar com verificação, logs por serviço, 1 configuração por serviço com versões, SSH por chave | novo |
| N2 | Aba **Auditoria** e aba **Usuários** (Admin) | novo |
| Incremento 1 | **DNS** (BIND 9): zona `empresa.test` e reversa, CRUD de registros, versões, restauração, consulta | novo |
| Incremento 2 | **DHCP** (Kea): faixa, reservas, concessões, validação de conflitos, versões, log | novo |
| Incremento 3 | **Laboratório virtual** (VirtualBox): catálogo, perfis, cota, reserva, clone automático, prontidão RDP, recuperação | novo |
| Incremento 4 | **Gateway de APIs** (serviço exclusivo, item 12, aceito pelo professor): 2 réplicas nginx, cota global, modo degradado, experimento de carga | novo |

## 1.7 Requisitos funcionais

Prioridade: **A** = obrigatório no enunciado, **M** = importante, **B** = desejável. Situação: **Atende** (com evidência), **Parcial**, **Pendente**. As evidências estão em `evidencias/` e a ligação completa em [03-rastreabilidade.md](03-rastreabilidade.md).

| ID | Requisito | Prior. | Critério de aceitação | Situação |
|---|---|---|---|---|
| RF-AUT-01 | Login com usuário e senha; erro sem detalhar o motivo | A | credencial errada mostra "Credenciais inválidas" sem dizer se o usuário existe | Atende (T-SEG-02 S1, S2) |
| RF-AUT-02 | Sair invalida a sessão no servidor | A | cookie antigo reaproveitado depois do logout recebe 401 | Atende (T-SEG-02 S8) |
| RF-AUT-03 | Sessão expirada volta ao login sem executar a ação | A | POST com sessão vencida → 401 e nada muda | Atende (T-SEG-02 S9) |
| RF-USR-01 | Admin cria usuários, define perfil, desativa/reativa e define senha | A | criar `teste1` (Leitor), desativar → login recusado; Admin não desativa a si mesmo nem o último Admin | Atende (`test_usuarios.py`, conferência no navegador) |
| RF-PERM-01 | Perfis Admin/Operador/Leitor aplicados no backend por requisição | A | Leitor recebe 403 em escrita e a recusa é auditada | Atende (T-SEG, T-GW-05, T-VDI-03) |
| RF-MON-01 | Visão geral: CPU, memória, disco, uptime, tempo de resposta HTTP, com origem, unidade e horário | A | cartões preenchidos; selo "coletado no servidor às HH:MM:SS (a cada 4 s)" | Atende |
| RF-MON-02 | Marcar dados desatualizados após 3 ciclos sem resposta | A | com o console parado, aviso "Dados desatualizados" e cartões em cinza | Atende (Visão geral, DNS, DHCP, Lab, Gateway, Serviços) |
| RF-SVC-01 | Listar serviços com estado ativo/inativo/falha/desconhecido e saúde da aplicação | A | `GET /api/svc/status` mostra os 5 serviços com sonda HTTP/TCP | Atende (T-SVC-01 V1) |
| RF-SVC-02 | Iniciar, parar e reiniciar com verificação posterior | A | tarefa só fica `concluida` se estado e saúde confirmarem | Atende (T-SVC-01 V3, V7) |
| RF-SVC-03 | Logs por serviço com filtro e paginação | A | filtro de texto fixo, 1–200 linhas por página | Atende (T-SVC-01 V4) |
| RF-SVC-04 | Uma configuração por serviço com faixa, validação, versão e restauração | A | valor fora da faixa → 422; restaurar versão gera versão nova | Atende (T-SVC-01 V5, V6) |
| RF-FTP-01 | Upload, listagem, download e verificação de hash pelo backend via FTP | A | arquivo enviado aparece em `/arquivos/` do Apache com hash igual | Atende (T-BASE-migracao) |
| RF-MAIL-01 | Enviar por SMTP, ler por IMAP, pasta Enviados, caixas por perfil | A | mensagem enviada aparece em Enviados após nova sessão | Atende (T-BASE-final B5, B6) |
| RF-MAIL-02 | Fila do Postfix visível | M | linha do Postfix mostra `fila: N mensagem(ns)` | Atende |
| RF-SSH-01 | Teste por chave com identidade do host verificada; operações predefinidas | A | `StrictHostKeyChecking=yes`, comandos fixos `hostname`, `uptime`, `disco`, `sessoes` | Atende (T-SVC-01 V5) |
| RF-SSH-02 | Alterar `MaxAuthTries` com validação de sintaxe e nova conexão | A | `sshd -t` antes; nova conexão por chave depois | Atende (T-SVC-01 V5) |
| RF-SSH-03 | Recuperação do SSH independente do canal SSH | A | parar o SSH arma timer que religa em 10 min | Atende (T-SVC-01 V7) |
| RF-DNS-01 | Criar, alterar e remover registros A, CNAME, MX, PTR, TXT pelo painel | A | registro novo resolve no Ubuntu (`dig`, `getent`) | Atende (T-DNS-01; refeito no T-BASE-final D1–D3) |
| RF-DNS-02 | Validar a zona antes de aplicar; recusar inválida sem tocar na válida | A | `named-checkzone` falha → zona antiga continua servida | Atende (T-DNS-02) |
| RF-DNS-03 | Versões e restauração (Admin) | A | restaurar versão N reaplica e gera versão nova | Atende (T-DNS-API) |
| RF-DHCP-01 | Listar concessões reais e reservas | A | aba mostra as concessões do CSV do Kea | Atende (T-DHCP-01) |
| RF-DHCP-02 | Criar/alterar/remover reserva com validação (MAC, sub-rede, fora da faixa e da infraestrutura, sem duplicidade, sem conflito com concessão ativa) | A | conflito recusado com 409 | Atende (T-DHCP-API) |
| RF-DHCP-03 | Cliente recebe o IP da reserva ao renovar; reserva ≠ concessão | A | Ubuntu .20→.21 ao renovar; remover a reserva não derruba a concessão ativa | Atende (T-DHCP-02 7/7) |
| RF-LAB-01 | Catálogo com imagem versionada e 2 perfis | A | `pequeno` 1 vCPU/2 GiB e `medio` 2 vCPU/3 GiB | Atende (T-VDI-02) |
| RF-LAB-02 | Criação automática da VM a partir da base, com identidade própria | A | clone vinculado com hostname, senha e chaves novos | Atende (T-VDI-01, T-VDI-02) |
| RF-LAB-03 | Cota por usuário e reserva de capacidade antes de criar | A | 2ª instância → 409; sem capacidade → 507 sem criar VM | Atende (T-VDI-03) |
| RF-LAB-04 | Disponível só com desktop pronto (RDP respondendo) | A | estado `disponivel` só após IP no Kea + porta 3389 | Atende (T-VDI-02) |
| RF-LAB-05 | Recuperação de provisionamento incompleto e reconciliação | A | reiniciar o console no meio → retoma sem VM duplicada | Atende (T-VDI-04) |
| RF-GW-01 | Duas réplicas do gateway com HTTPS e autenticação por chave de API | A | chave inválida → 401 nas duas réplicas | Atende (T-GW-01, T-GW-02) |
| RF-GW-02 | Cota global somada entre réplicas | A | 2× o limite dividido entre réplicas → aceita só o limite | Atende (T-GW-07, H2) |
| RF-GW-03 | Comportamento definido na falha do controlador | A | controlador parado → modo degradado sem 5xx e sem passar do limite | Atende (T-GW-08, H4) |
| RF-GW-04 | Gestão pelo console com versões e aplicação segura | A | `nginx -t`, reload escalonado, reversão | Atende (T-GW-04) |
| RF-AUD-01 | Auditoria de login, logout, escritas, recusas e leituras sensíveis | A | evento com usuário, perfil, ação, recurso, resultado, IP, correlação | Atende (T-AUD-01) |
| RF-AUD-02 | Consulta da auditoria por perfil (Admin tudo, Operador só as suas, Leitor não) | A | Leitor → 403 | Atende (T-AUD-01) |

## 1.8 Requisitos não funcionais

| ID | Requisito | Prior. | Critério | Situação |
|---|---|---|---|---|
| RNF-SEG-01 | HTTPS no painel; cookies HttpOnly, Secure, SameSite | A | HTTP 80 do painel não existe; cookie com as 3 flags | Atende (T-SEG-HTTPS 5/5) |
| RNF-SEG-02 | CSRF em toda escrita autenticada | A | POST sem token ou de outra origem → 403 auditado | Atende (T-SEG-02 S3–S7) |
| RNF-SEG-03 | Expiração por inatividade (30 min) e absoluta (8 h); polling não renova | A | `X-Ociosidade` não estende a sessão | Atende (T-SEG-02 S9) |
| RNF-SEG-04 | Senhas com hash; 5 falhas em 10 min → 429 | A | sexta tentativa recusada e auditada | Atende (T-BASE-final L1 e A1) |
| RNF-SEG-05 | Aplicação sem root; root só por executores de comando único no sudoers | A | `User=consolesvc`; `sudo -l -U consolesvc` lista só os executores | Atende |
| RNF-SEG-06 | Entradas por lista permitida; nenhum shell montado com texto do usuário | A | executores recebem `argv` validado; testes de injeção recusados | Atende (testes unitários de cada módulo) |
| RNF-SEG-07 | Segredos fora do Git, do frontend e dos logs | A | varredura do histórico antes do push; `.env.example` fictício | Atende (verificar de novo antes da tag) |
| RNF-CONF-01 | Configuração inválida nunca substitui a válida | A | validação pela ferramenta do serviço + reversão automática | Atende (DNS, DHCP, Gateway, Serviços) |
| RNF-CONF-02 | Repetição segura de solicitações (`Idempotency-Key`) e trava por serviço | A | mesma chave → mesma tarefa; operação simultânea → 409 | Atende |
| RNF-CONF-03 | Tempo esgotado vira estado `desconhecido` e é reconciliado, nunca "sucesso" | A | timeout no executor → `desconhecido` | Atende |
| RNF-USA-01 | Polling ≤ 5 s; estados por texto (não só cor); confirmação com servidor, serviço e consequência | A | selos com texto; diálogo de confirmação | Atende |
| RNF-DES-01 | Gateway: custo p95 ≤ 5 ms até 200 req/s | A | experimento H1 | Atende (p95 ≤ 2 ms) |
| RNF-DES-02 | Gateway: ≥ 300 req/s sustentáveis | A | experimento H3 | Atende (700 req/s) |
| RNF-DES-03 | Laboratório: pedido → desktop pronto em até 3 min no perfil pequeno | M | T-VDI-02 | Atende (88 s) |
| RNF-MAN-01 | Reproduzível a partir de clone limpo, com dependências fixadas | A | T-DEP | Atende (T-DEP 12/12) |
| RNF-MAN-02 | Documentação suficiente para outra pessoa operar | A | este conjunto de documentos | Atende |

## 1.9 Pendências e limitações (mantidas explícitas)

| # | Item | Impacto | Plano |
|---|---|---|---|
| P1 | T-DHCP-02 no cliente | **concluído em 07/12**: 7/7 | `T-DHCP-02-20261207-094852.txt` |
| P2 | T-BASE-final (regressão completa) | **concluído em 07/12**: 12/12 na rodada limpa; as rodadas anteriores ficaram no histórico (cópia em Enviados corrigida, IP digitado errado no D2) | `T-BASE-final-20261207-103542.txt` |
| P3 | T-DEP em clone limpo | **concluído em 07/12**: 12/12 | `T-DEP-20261207-092732.txt` |
| L1 | Um único servidor gerenciado | o escopo do Operador por servidor existe no código (`ESCOPO_OPERADOR`), mas só há `debian` | documentado |
| L2 | Flask roda com o servidor embutido atrás do nginx (HTTPS) | adequado ao laboratório; produção pediria gunicorn | documentado |
| L3 | SQLite | uma escrita por vez; suficiente para o volume do laboratório; admissão do lab usa trava + `flock` | ADR-05 |
| L4 | Visão geral ainda lê as últimas linhas do journal geral (por isso `consolesvc` está nos grupos `adm` e `systemd-journal`) | concessão de leitura mais ampla que o necessário | os logs por serviço já usam o executor restrito; retirar os grupos é trabalho futuro |
| L5 | Agente do laboratório fala HTTP com token na rede host-only, sem TLS | rede isolada do host; token só em arquivo local | ADR-03 |
| L6 | Laboratório limitado pela RAM do host: cerca de 2 instâncias pequenas | capacidade reservável configurada pelo Admin | documentado |
| L7 | Auditoria sem rotação automática | crescimento lento (centenas de KB) | retenção em [05-arquitetura.md](05-arquitetura.md) §5.6 |
