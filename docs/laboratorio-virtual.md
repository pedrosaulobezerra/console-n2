# Laboratório Virtual sob demanda (incremento 3)

Projeto N2 de Redes II (IFCE) · console-n2 · versão do documento: 05/12/2026
Componentes: console Flask no Debian (`/api/lab`, worker, aba "Laboratórios") + agente no host Windows (`lab-agent`, VirtualBox 7.2) + Kea (IP pelo MAC) + imagem `BASE-LINUX-v1@base-v4` (Ubuntu 24.04, Xfce, xrdp).

## 1. Como funciona (resumo)

1. O operador pede uma instância na aba Laboratórios (imagem + perfil `pequeno` 1 vCPU/2 GiB ou `medio` 2 vCPU/3 GiB).
2. **Admissão** no backend, numa única transação serializada: valida perfil e imagem, aplica a `Idempotency-Key`, confere a **cota do usuário** e a **capacidade reservável do host** e grava instância + **reserva** + tarefa. Sem capacidade, recusa (507) antes de existir qualquer VM.
3. O **worker** (thread do console, estado todo no banco) leva a instância por `solicitada → em_criacao → iniciando → disponivel`:
   - `em_criacao`: `POST /instances` no agente (clone linkado do snapshot, rede interna "lab");
   - `iniciando`: ligar → **aguardar IP** (concessão ativa do Kea com o MAC do clone, via `console-dhcp-read`) → **personalizar** por SSH com chave dedicada (`sudo lab-personalize <nome>`, senha nova pelo stdin) → **aguardar a porta 3389** (duas conexões TCP seguidas);
   - só então `disponivel`, e só então o dono recebe IP, porta, usuário e senha.
4. `desligada`, `falha` (com motivo) e `em_exclusao → excluida` (libera a reserva) completam o ciclo.
5. A cada 30 s a **reconciliação** compara banco e host e corrige divergências (VM desligada ou ligada fora do console, VM sumida) e lista órfãs.

## 2. Provas de aceitação (05/12/2026, ambiente real)

| Prova | O que demonstra | Resultado | Evidência |
|---|---|---|---|
| T-VDI-01 | Agente: cria clone linkado com perfil, liga, desliga, exclui; base intacta | 18/18 | `C:\lab-agent\evidencias\T-VDI-01-agente-20261204-165231.txt` |
| T-VDI-02 | Provisionamento pelo console, prontidão verificada, dados de conexão só para o dono, métricas reais | 18/18 | `evidencias/T-VDI-02-20261205-193233.txt` |
| T-VDI-02 (manual) | Remmina no Ubuntu cliente abriu o desktop Xfce de `lab-...` em 192.168.100.101:3389 | OK | print do Remmina |
| T-VDI-03 | Cota, reserva transacional, capacidade, idempotência e autorização por perfil e por dono | 23/23 | `evidencias/T-VDI-03-20261205-195429.txt` |
| T-VDI-04 | Reconciliação banco×host, agente fora do ar, exclusão liberando recursos, reinício do console no meio do provisionamento | 20/20 | `evidencias/T-VDI-04-20261205-200229.txt` |
| Testes automatizados | Backend com agente simulado (estados, cota, concorrência, recuperação, segredos fora do log) | 27 passed | `tests/test_lab_backend.py` |

### Destaques de cada prova

- **T-VDI-02**: a sequência registrada no histórico é IP no Kea → personalização → porta 3389 → disponível; antes disso a rota de conexão responde 409. O IP do console confere com a concessão do Kea para o MAC, e a porta 3389 foi testada de forma independente pelo Debian. A senha nunca vai para a listagem, para o log ou para a evidência (só o tamanho).
- **T-VDI-03**: 2ª instância recusada pela cota (409); com a capacidade reduzida pelo Admin, pedido `medio` recusado (507) sem criar VM; de **duas admissões simultâneas**, exatamente uma foi aceita; mesma `Idempotency-Key` em outra operação = 409; Leitor recebe 403/404; Admin vê e opera todas as instâncias, mas **não recebe a senha** de instância alheia (403); religar não repete a personalização.
- **T-VDI-04**: VM desligada direto no agente → console marcou `desligada` sozinho; religada fora do console → `iniciando` e só voltou a `disponivel` depois de IP + 3389 (42 s); com o agente parado, o painel mostrou "inacessível" e capacidade "desatualizada" sem número inventado, e nenhum estado mudou; exclusão liberou a reserva (2048 → 0 MiB) e a RAM do host (+679 MB); **reinício do `console-n2` com a instância em `iniciando/ligar`** → o worker retomou do banco e ela ficou disponível 57 s depois, sem VM duplicada e sem falha no histórico.

### Medições

| Medida | Valor | Fonte |
|---|---|---|
| Pedido → `disponivel` (perfil pequeno) | 88 s | T-VDI-02, `E1` |
| ↳ admissão → clone linkado criado | 3 s → 6 s (clone em ~3 s) | linha do tempo T-VDI-02 |
| ↳ comando de ligar → IP no Kea (boot + DHCP) | 6 s → ~63 s (~57 s) | linha do tempo T-VDI-02 |
| ↳ IP no Kea → desktop pronto na 3389 (personalização + xrdp) | 26 s (22:32:03Z → 22:32:29Z) | T-VDI-02, após `E2` |
| VM ligada (comando) → desktop pronto | ~82 s (6,0 s → 87,7 s) | linha do tempo T-VDI-02 |
| Religar sem nova personalização (senha mantida) | confirmado (1 personalização no histórico) | T-VDI-03, `Z8` |
| Religada fora do console → disponível | 42 s | T-VDI-04, `C4` |
| Retomada após reinício do console → disponível | 57 s | T-VDI-04, `R2` |
| Detecção de VM desligada fora do console | 24 s (reconciliação a cada 30 s) | T-VDI-04, `C1` |
| RAM livre do host: antes → com 1 instância ligada | 3138 → 2447 MB (−691 MB) | T-VDI-02, `M1` |
| RAM livre do host: antes → depois da exclusão | 2101 → 2780 MB (+679 MB) | T-VDI-04, `D4` |
| Exclusão pelo console | 6 s | T-VDI-04, `D1` |

Observação: a instância de 2 GiB "consome" menos RAM do host do que o perfil (cerca de 0,7 GB medidos) porque o VirtualBox só ocupa a memória que o convidado de fato usa. Por isso o console mostra **reservado** (contrato, banco) separado de **consumido** (medição real do host).

Linha do tempo completa do T-VDI-02: solicitada 0,0 s · em_criacao/clonar 3,0 s · iniciando/ligar 6,0 s · aguardando_ip 15,1 s · personalizando 63,4 s · aguardando_rdp 81,6 s · disponível 87,7 s. A maior parte do tempo é o boot do convidado até pedir DHCP; por isso "VM ligada" no VirtualBox chega ~80 s antes de o desktop estar pronto, o que justifica a verificação da porta 3389 (ADR-L2).

## 3. Decisões de projeto (ADRs)

**ADR-L1: Reserva de capacidade na admissão, mantida até a exclusão.** A admissão reserva vCPU e memória do perfil na mesma transação que cria a instância (trava de processo + `flock` + um commit; o SQLite não tem `SELECT ... FOR UPDATE`). A reserva continua com a VM desligada e só é liberada em `excluida`. *Consequência*: ligar nunca falha por reserva; o custo é capacidade presa em VM desligada, aceitável com cota de 1 por usuário. Provado em T-VDI-03 (K1, K3).

**ADR-L2: "Disponível" só com a porta 3389 respondendo.** VM ligada não é desktop pronto. O worker exige concessão ativa do Kea para o MAC, personalização concluída e duas conexões TCP à 3389. Os dados de conexão só saem nesse estado. Provado em T-VDI-02 (E2, R1, R2) e T-VDI-04 (C3, C4).

**ADR-L3: Worker em thread com estado no banco, em vez de fila externa.** Cada passo é curto e idempotente; esperas viram "tente de novo em 3 s" com prazo (10 min). A recuperação de provisionamento incompleto é o próprio laço lendo o banco depois de um reinício; uma trava de arquivo garante um único worker. Provado em T-VDI-04 (R1 a R4).

**ADR-L4: Personalização por SSH com chave dedicada.** A base não tem Guest Additions. O console (usuário `consolesvc`, sem sudo local) entra como `labadmin` com a chave `provision_ed25519`, que mora só no Debian (`/var/lib/console-n2/keys`, 600), e executa apenas `sudo /usr/local/sbin/lab-personalize <nome>`; a senha vai pelo stdin (não aparece em `ps` nem em log).

**ADR-L5: Chave de host SSH aceita na primeira conexão, um known_hosts por instância.** Cada clone gera chaves de host próprias no 1º boot e o `lab-personalize` gera de novo, então não existe chave conhecida de antemão. O console aceita a primeira (`accept-new`) num arquivo por instância, apagado na exclusão. *Risco aceito*: a rede "lab" é interna, sem saída, só com Debian, Ubuntu cliente e clones.

**ADR-L6: Senha da instância gerada pelo backend e guardada cifrada.** 20 caracteres de `[A-Za-z0-9%+=_.-]`, sem os ambíguos `l I 1 O 0 o` nem `@` (descoberto no 1º teste real: a senha foi digitada com "1" no lugar de "l"). Cifrada com Fernet (chave derivada por HKDF do `SECRET_KEY`); só o dono a vê, só em `disponivel`, com `Cache-Control: no-store`, e a leitura é registrada. Há "Nova senha" para o dono.

**ADR-L7: Duas camadas de limite de capacidade.** O backend controla a capacidade **reservável** (contrato: 2 instâncias, 3 vCPU, 5 GiB; Admin ajusta) e a cota por usuário; o agente controla a capacidade **física** no momento de ligar (RAM livre ≥ memória do perfil + folga `ram_reserve_mb`, hoje 512 MB). Se o host não tiver RAM, o agente recusa (507) e a instância vai para `falha` com o motivo, em vez de o Windows entrar em swap. Os roteiros conferem a RAM antes de começar.

**ADR-L8: Agente sem comando livre, HTTP com token na rede host-only.** O agente só aceita rotas fixas com nomes `lab-*`, chama o `VBoxManage` por lista de argumentos, responde só para 192.168.56.10 e exige token Bearer (em `/etc/console-n2.env`, root 600). Sem TLS na rede host-only (risco aceito, TLS é opcional na config).

**ADR-L9: Autorização no backend por perfil e por dono.** Leitor lê catálogo e capacidade; Operador cria e opera as próprias; Admin vê e opera todas, ajusta cota e capacidade, reconcilia e remove órfãs, mas não recebe senhas alheias. Instância de outro usuário responde 404 (não revela que existe).

**ADR-L10: Histórico do laboratório imutável.** Tabela `lab_event` com gatilhos SQLite que impedem UPDATE/DELETE (mesmo padrão da auditoria), além dos ganchos de `audit.py` para toda escrita em `/api/lab` e para a leitura dos dados de conexão.

## 4. Limitações conhecidas

- **RAM do host** (15,7 GB com Debian 4 GB e Ubuntu cliente 2 GB ligados): na prática cabe **uma** instância ligada por vez; o perfil `medio` (3 GiB) só liga com o Windows bem aliviado. O limite físico é do agente (`max_instances` 2, folga de RAM).
- **Cota padrão de 1 instância por usuário** e capacidade reservável de 2 instâncias; ajustáveis pelo Admin, mas limitadas pela RAM real.
- Acesso RDP só a partir da rede "lab" (Ubuntu cliente); o Windows não alcança as instâncias.
- Conexão por IP; sem registro DNS automático das instâncias.
- HTTP sem TLS no painel e na rede host-only (o HTTPS do painel está nas pendências de segurança).
- Uma `falha` não é refeita sozinha: o dono exclui e pede de novo.
- O worker roda dentro do processo do console (servidor de desenvolvimento do Flask); com WSGI de vários processos, a trava de arquivo mantém um só worker.

## 5. Roteiro de demonstração (cerca de 3 minutos)

Antes: Debian, Ubuntu cliente e `run.ps1` ligados; nenhuma instância ativa; RAM livre do Windows acima de 2,7 GB (veja em Capacidade).

1. **Painel como operador → Laboratórios.** Mostrar o agente "acessível", o worker "ativo", a capacidade com *reservado* × *consumido* e a cota. (15 s)
2. **Solicitar instância `pequeno`.** Ler a confirmação (reserva, clone linkado). Mostrar que o *reservado* subiu na hora, antes de a VM existir. (20 s)
3. **Acompanhar os estados** na tabela: Em criação → Iniciando (ligando, aguardando IP no Kea, personalizando, aguardando a porta 3389). Frase-chave: *"ligada não é pronta: só libero a conexão quando o desktop responde na 3389"*. Enquanto espera, mostrar a aba DHCP com a concessão do MAC do clone. (1 a 2 min)
4. **Disponível → Conectar → Copiar** a senha; no Ubuntu, Remmina RDP no IP → desktop Xfce. (30 s)
5. **Autorização**: entrar como leitor (sem botões, sem a instância) e citar o 403 do admin para a senha alheia (T-VDI-03). (15 s)
6. **Excluir** como operador; mostrar *reservado* voltando a 0 e a RAM livre do host subindo. (20 s)
7. Fechar citando o T-VDI-04: reinício do console no meio do provisionamento, retomada em 57 s, sem VM duplicada.

Plano B se a RAM faltar: mostrar a `falha` com o motivo "capacidade_insuficiente: X MB livres, precisa de Y" (é o comportamento correto) e as evidências T-VDI-02 a 04.

## 6. Rastreabilidade

| Requisito do enunciado | Componente | Teste | Evidência |
|---|---|---|---|
| Catálogo com imagem versionada e 2 perfis | `lab_image`, `lab_profile`, `GET /api/lab/catalog` | T-VDI-02 P2, P3 | T-VDI-02 |
| Criação automática a partir da base | agente `POST /instances` (clone linkado), worker | T-VDI-01, T-VDI-02 | T-VDI-01, T-VDI-02 |
| Cota por usuário | `lab_quota`, admissão | T-VDI-03 Q1 | T-VDI-03 |
| Reserva de capacidade antes de criar | `lab_reservation`, admissão transacional | T-VDI-02 A3; T-VDI-03 K1, K3 | T-VDI-02, T-VDI-03 |
| Idempotência | `Idempotency-Key` na admissão e nas operações | T-VDI-02 A2; T-VDI-03 I1, I2 | T-VDI-02, T-VDI-03 |
| Estados | `lab_instance.estado/etapa`, worker | T-VDI-02 E1, E2 | T-VDI-02 |
| Prontidão verificada | `lab_readiness` (Kea + TCP 3389) | T-VDI-02 E2, R1, R2; T-VDI-04 C3 | T-VDI-02, T-VDI-04 |
| Desktop remoto pelo cliente | xrdp na base + Remmina no Ubuntu | manual | print do Remmina |
| Recuperação de provisionamento incompleto | worker com estado no banco; agente retoma clone `incompleta` | T-VDI-04 R1 a R4; teste `reinicio_no_meio` | T-VDI-04 |
| Reconciliação banco × host | `reconcile()` a cada 30 s, `POST /api/lab/reconcile` | T-VDI-04 C1 a C4 | T-VDI-04 |
| Autorização por proprietário e perfil | `lab_routes` | T-VDI-03 Z1 a Z10 | T-VDI-03 |
| Auditoria | `audit.py` + `lab_event` imutável | testes `eventos_imutaveis`, `token_e_senha_nunca_nos_logs` | pytest |
| Métricas reais do host | agente `GET /host/metrics`, `GET /api/lab/capacity` | T-VDI-02 M1; T-VDI-04 A2, D4 | T-VDI-02, T-VDI-04 |
