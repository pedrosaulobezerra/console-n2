# 2. Casos de uso

Atores: **Admin**, **Operador**, **Leitor** (pessoas, pelo navegador), **Sistema** (worker do laboratório e reconciliação), **Cliente da API** (aplicação que usa o gateway com chave). Em todos os casos o backend confere sessão, CSRF e perfil antes de qualquer efeito, e registra o resultado na auditoria.

Convenção: **Pré** = precondições · **Fluxo** = fluxo principal · **Falha** = alternativa de falha · **Resultado** = resultado esperado · **Prova** = teste que exercita o caso.

---

## UC-01 Criar registro DNS (incremento 1)

- **Ator:** Operador ou Admin.
- **Pré:** sessão válida; BIND ativo; zona `empresa.test` carregada.
- **Fluxo:**
  1. Na aba DNS, o ator informa nome (`lab01`), tipo (`A`) e valor (`192.168.100.60`) e confirma no diálogo que mostra servidor, serviço e consequência.
  2. O backend valida nome, tipo, valor, TTL e duplicidade; cria a tarefa `solicitada` com `Idempotency-Key`.
  3. Gera a zona completa a partir do banco com serial maior e grava no staging.
  4. Chama `sudo -n console-dns-apply empresa.test <tarefa>`: `named-checkzone`, backup, instalação, `rndc reload`, conferência do SOA servido.
  5. Só com a confirmação do BIND grava a nova versão (`config_version`) e o registro; tarefa `concluida`.
- **Falha:** validação recusa (422) e nada é criado · `named-checkzone` recusa: o executor não instala e a zona antiga continua servida, tarefa `falha` · tempo esgotado: tarefa `desconhecido` e reconciliação pelo serial servido · outra operação em andamento: 409.
- **Resultado:** `dig lab01.empresa.test @192.168.100.10` no Ubuntu responde `192.168.100.60`; evento `dns` na auditoria.
- **Prova:** T-DNS-01, T-DNS-02, T-DNS-API.

## UC-02 Restaurar versão do DNS

- **Ator:** Admin (Operador e Leitor recebem 403).
- **Pré:** existe mais de uma versão.
- **Fluxo:** escolhe a versão na lista → confirma → backend reaplica o snapshot pelo mesmo caminho do UC-01 → nova versão com nota "restaurada da versão N".
- **Falha:** igual ao UC-01; a versão em uso não muda se a aplicação falhar.
- **Resultado:** os registros voltam ao estado da versão escolhida; histórico preservado (nada é apagado).
- **Prova:** T-DNS-API.

## UC-03 Reservar IP para um cliente (incremento 2)

- **Ator:** Operador ou Admin.
- **Pré:** Kea ativo na `enp0s8`; MAC do cliente conhecido (pela lista de concessões).
- **Fluxo:**
  1. Na aba DHCP, informa MAC, IP e nome.
  2. Backend valida: MAC unicast, IP na sub-rede 192.168.100.0/24, fora da faixa dinâmica (.100–.150) e da infraestrutura (.10), sem duplicidade e sem conflito com concessão ativa de **outro** cliente.
  3. Gera a configuração, `sudo -n console-dhcp-apply <tarefa>`: valida como `_kea` (`kea-dhcp4 -t`), backup, troca atômica, reinício, conferência do log (`DHCP4_CONFIG_COMPLETE`, `DHCP4_STARTED`) e do soquete :67.
  4. Nova versão gravada; tarefa `concluida`.
- **Falha:** conflito → 409 com o motivo · validação do Kea falha → reversão automática para a configuração anterior, tarefa `falha`.
- **Resultado:** o cliente recebe o IP reservado na **próxima renovação**; a concessão atual continua até lá (reserva ≠ concessão).
- **Prova:** T-DHCP-API, T-DHCP-01; T-DHCP-02 no cliente (pendente P1).

## UC-04 Migrar o cliente para DHCP e reverter

- **Ator:** Admin (no Ubuntu cliente, com `sudo`).
- **Pré:** reserva do MAC `08:00:27:39:31:b3` → `192.168.100.20`; perfis NetworkManager `lab-dhcp` e `lab-static` existem.
- **Fluxo:** `sudo nmcli con up lab-dhcp` → cliente recebe .20, DNS 192.168.100.10 e domínio `empresa.test` → `resolvectl status` confirma.
- **Falha / reversão:** `sudo nmcli con up lab-static` volta ao IP fixo anterior sem depender do Kea.
- **Resultado:** cliente na rede por DHCP e resolvendo nomes internos.
- **Prova:** T-DHCP-cliente, T-DHCP-01-02. Procedimento em [04-infraestrutura.md](04-infraestrutura.md) §4.6.

## UC-05 Pedir uma instância de laboratório (incremento 3)

- **Ator:** Operador ou Admin (Leitor: 403).
- **Pré:** agente do host no ar; imagem `BASE-LINUX-v1@base-v4` ativa; cota e capacidade livres.
- **Fluxo:**
  1. Na aba Laboratórios, escolhe imagem e perfil (`pequeno` ou `medio`).
  2. **Admissão** numa transação serializada: valida, aplica `Idempotency-Key`, confere cota do usuário e capacidade reservável do host, grava instância + reserva + tarefa.
  3. O worker leva a instância por `solicitada → em_criacao` (agente cria clone vinculado do snapshot) `→ iniciando` (liga, espera IP do Kea pelo MAC, personaliza hostname/senha/chaves por SSH, espera a porta 3389 duas vezes seguidas) `→ disponivel`.
  4. Só então o dono vê IP, porta, usuário e senha e abre o desktop pelo Remmina no Ubuntu.
- **Falha:** cota estourada → 409 · sem capacidade → 507 **antes** de existir VM · prazo de 10 min sem IP ou sem RDP → `falha` com motivo, recursos parciais identificados e limpos · agente fora do ar → painel mostra "inacessível", nada muda de estado.
- **Resultado:** desktop Xfce acessível por RDP; histórico em `lab_event`; senha nunca listada nem logada.
- **Prova:** T-VDI-01, T-VDI-02, T-VDI-03.

## UC-06 Desligar, religar e excluir a instância

- **Ator:** dono da instância ou Admin.
- **Fluxo:** desligar → `desligada` (reserva mantida) · religar → `iniciando` sem nova personalização → `disponivel` · excluir → `em_exclusao` → agente apaga clone e disco → `excluida`, reserva liberada.
- **Falha:** exclusão falha no host → fica `em_exclusao` e a reconciliação tenta de novo; Admin pode remover órfãs.
- **Resultado:** RAM do host e reserva devolvidas (T-VDI-04: 2048 → 0 MiB reservados).
- **Prova:** T-VDI-03, T-VDI-04.

## UC-07 Emitir chave e consumir a API pelo gateway (incremento 4)

- **Ator:** Operador/Admin (emite a chave); Cliente da API (consome).
- **Pré:** réplicas `gw-a` (8443) e `gw-b` (8444), controlador e API ativos.
- **Fluxo:**
  1. Na aba Gateway, o ator cria um consumidor com plano (ex.: `padrao`, 10 req/s, rajada 20). A chave aparece **uma única vez**; o banco guarda só o hash.
  2. Uma nova versão imutável é aplicada pelo executor (`nginx -t`, reload escalonado a → b, confirmação, reversão se falhar).
  3. O cliente chama `https://192.168.100.10:8443/v1/...` com o cabeçalho `X-Api-Key`. Cada réplica consulta o controlador, que aplica a **cota global** somando as duas réplicas.
- **Falha:** chave inválida → 401 · acima da cota → 429 · controlador fora do ar → modo degradado (UC-08).
- **Resultado:** com 2× o limite dividido entre as réplicas, aceita só o limite global (10 req/s).
- **Prova:** T-GW-02, T-GW-04, T-GW-07, experimento H2.

## UC-08 Falha do controlador do gateway

- **Ator:** Sistema (Admin escolhe a política).
- **Fluxo:** o controlador para ou trava → cada réplica deixa de esperar após 150 ms → entra no modo `local_dividido` (confere a chave pela cópia local de hashes e aplica taxa/2 por réplica) → a soma nunca passa do limite global → ao voltar o controlador, as réplicas voltam ao modo normal sozinhas.
- **Alternativa:** política `fechado` → 503 enquanto o controlador estiver fora.
- **Resultado:** nenhum 5xx no modo `local_dividido`; limite respeitado.
- **Prova:** T-GW-08, experimento H4.

## UC-09 Operar um serviço da base

- **Ator:** Admin; Operador dentro do escopo (`ESCOPO_OPERADOR`, hoje `debian`).
- **Fluxo:** na aba Serviços, escolhe o serviço e a ação (iniciar, parar, reiniciar) → confirma → tarefa → `sudo -n console-svc acao <svc> <acao>` → o executor verifica estado e saúde (HTTP ou saudação TCP) → `concluida` só se confirmou.
- **Falha:** operação simultânea → 409 · serviço não sobe → `falha` com a saída do executor · tempo esgotado → `desconhecido`. Operador tentando parar o SSH → 403.
- **Resultado:** PID novo e saúde OK; evento na auditoria.
- **Prova:** T-SVC-01 V2, V3.

## UC-10 Alterar uma configuração de serviço (ex.: `MaxAuthTries`)

- **Ator:** Admin.
- **Fluxo:** informa o valor (1–10) → backup → drop-in `/etc/ssh/sshd_config.d/00-console-n2.conf` → `sshd -t` → reload → `sshd -T` confirma → nova conexão por chave → nova versão.
- **Falha:** fora da faixa → 422 · validação falha → arquivo anterior restaurado, tarefa `falha`.
- **Resultado:** valor aplicado e versão restaurável.
- **Prova:** T-SVC-01 V5, V6.

## UC-11 Recuperar o acesso SSH (recuperação)

- **Ator:** Admin; Sistema.
- **Fluxo:** antes de parar o SSH pelo console, o executor arma `console-ssh-recupera` (`systemd-run --on-active=600`) → se ninguém religar, o systemd religa o SSH em 10 min. O console não depende do SSH para operar o servidor (executor local).
- **Alternativas de recuperação de acesso:** console da VM no VirtualBox (usuário `pedro`); snapshot `dns-dhcp-ok`; restaurar versão de configuração pelo painel.
- **Prova:** T-SVC-01 V7. Procedimentos em [11-manual-operacional.md](11-manual-operacional.md).

## UC-12 Consultar a auditoria

- **Ator:** Admin (tudo), Operador (só as próprias ações). Leitor: 403 (e a recusa também é auditada).
- **Fluxo:** aba Auditoria → filtros por usuário, ação, resultado e período → paginação de até 100 por página.
- **Resultado:** eventos com horário, correlação, usuário, perfil, ação, recurso, resultado, status HTTP, IP de origem e detalhe sem segredos.
- **Falha:** parâmetros inválidos → 400. Tentativa de alterar/apagar evento no banco → o gatilho SQLite recusa.
- **Prova:** T-AUD-01, T-SEG-02 S7.

## UC-13 Gerir usuários

- **Ator:** Admin.
- **Fluxo:** aba Usuários → criar (nome `^[a-z][a-z0-9._-]{2,31}$`, senha ≥ 10 com letra e número, perfil) → mudar perfil → desativar/reativar → definir senha.
- **Falha:** nome repetido → 409 · senha fraca → 422 · desativar a si mesmo ou o último Admin → 409. Conta desativada perde a sessão na próxima requisição.
- **Resultado:** evento `usuarios` com antes/depois, sem senha.
- **Prova:** `tests/test_usuarios.py` (7 testes).

## UC-14 Recuperar provisionamento incompleto (recuperação)

- **Ator:** Sistema.
- **Fluxo:** o console reinicia com uma instância em `iniciando` → o worker lê o estado do banco e retoma da etapa gravada → a reconciliação (a cada 30 s) compara banco e host e corrige: VM desligada fora do console → `desligada`; religada fora → `iniciando` até IP + 3389; VM sumida → `falha`; pastas sem dono → listadas como órfãs.
- **Resultado:** sem VM duplicada e sem estado inventado (T-VDI-04: retomada em 57 s).
- **Prova:** T-VDI-04.
