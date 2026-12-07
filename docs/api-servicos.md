# API dos serviços da base (`/api/svc`)

Módulo: `app/svc_routes.py` (rotas) e `app/svc_service.py` (regras), com o executor root restrito `/usr/local/sbin/console-svc` (fonte em `infra/sbin/console-svc`), autorizado por uma linha própria no `/etc/sudoers.d/console-n2`.

Serviços permitidos: `apache2`, `vsftpd`, `postfix`, `dovecot`, `ssh`. Qualquer outro nome dá 404. As ações permitidas são `start`, `stop` e `restart`. Nenhuma entrada do usuário chega a um shell: o executor recebe uma lista de argumentos validados por lista permitida ou por faixa numérica.

Autenticação por sessão do painel. As escritas exigem o cabeçalho `X-CSRF-Token` (ver `app/seguranca.py`). O cabeçalho opcional `Idempotency-Key` (até 64 caracteres) faz uma repetição devolver a mesma tarefa sem executar de novo. O corpo das escritas leva `"servidor": "debian"`, e o backend confere esse servidor contra o escopo do perfil.

| Método e rota | Perfis | Descrição | Respostas |
|---|---|---|---|
| `GET /api/svc/status` | todos | Estado de cada serviço (`ativo`, `inativo`, `falha`, `iniciando`, `parando` ou `desconhecido`), PID, horário da última subida, saúde da aplicação (sonda HTTP ou saudação TCP com tempo em ms), última tarefa e, no SSH, se a recuperação está armada. Mostra também a origem da medida e o horário da coleta. | 200, 401 |
| `GET /api/svc/<serviço>/logs?pagina=&por_pagina=&filtro=` | todos | Linhas do journal da unidade, mais recentes primeiro. `por_pagina` vai de 1 a 200. O filtro é texto fixo de até 40 caracteres `[A-Za-z0-9 ._:@/=-]`, sem expressão regular. Logs tratados como texto. | 200, 400, 404, 502, 504 |
| `POST /api/svc/<serviço>/acao` `{"servidor","acao"}` | Admin, Operador (no escopo `ESCOPO_OPERADOR`) | Ciclo de vida com verificação posterior. A tarefa só fica `concluida` se o estado e a saúde confirmarem. Parar o SSH é só para Admin e arma antes o timer `console-ssh-recupera`, que religa o SSH em 10 min. | 200 (concluída ou desconhecida), 400, 403, 404, 409 (operação em andamento), 502 (falha), 504 (timeout: resultado desconhecido) |
| `GET /api/svc/<serviço>/config` | todos | Valor aplicado, faixa, efeito e versões. A versão 1 é o estado encontrado no servidor. | 200, 404, 502 |
| `PUT /api/svc/<serviço>/config` `{"servidor","valor"}` | Admin | Altera um parâmetro: backup, validação pela ferramenta do serviço, aplicação, verificação e reversão automática se falhar. Cria uma versão nova. No SSH, testa também uma nova conexão por chave. | 200, 403, 404, 409, 422 (fora da faixa ou recusado pela validação), 502, 504 |
| `POST /api/svc/<serviço>/config/restaurar` `{"servidor","versao"}` | Admin | Reaplica o valor de uma versão anterior pelo mesmo caminho e gera uma versão nova. | iguais às do PUT, mais 404 se a versão não existir |
| `GET /api/svc/tarefas` | todos (o Admin também vê a saída do executor) | Últimas 20 tarefas `svc.*`, com estado `solicitada`, `em_execucao`, `concluida`, `falha` ou `desconhecido`. | 200 |
| `GET /api/svc/ssh/operacoes` | todos | Operações SSH predefinidas e as impressões digitais das chaves de host conhecidas. | 200 |
| `POST /api/svc/ssh/testar` `{"servidor","operacao"}` | Admin, Operador | Conecta por chave Ed25519 (`BatchMode`, `StrictHostKeyChecking=yes`, `known_hosts` gerado das chaves de host locais) e executa um comando fixo: `hostname`, `uptime`, `disco` ou `sessoes`. | 200, 403, 400, 502 |

**Parâmetros editáveis:**

| Serviço | Parâmetro | Faixa | Validação e aplicação |
|---|---|---|---|
| ssh | `MaxAuthTries` | 1 a 10 | drop-in `/etc/ssh/sshd_config.d/00-console-n2.conf`, `sshd -t`, `reload`, `sshd -T`, saudação na porta 22 e nova conexão por chave |
| vsftpd | `max_clients` | 0 a 500 (0 = sem limite) | linha em `/etc/vsftpd.conf`, `restart` e saudação `220` na porta 21. O vsftpd não tem validador, então a prova é subir e responder |
| postfix | `message_size_limit` | 1 MiB a 100 MiB (em bytes) | `postconf -e`, `postfix check`, `reload`, `postconf -h` e saudação `220` na porta 25 |
| dovecot | `mail_max_userip_connections` (IMAP) | 1 a 100 | drop-in `/etc/dovecot/conf.d/99-console-n2.conf`, `doveconf -n`, `reload`, `doveconf -f protocol=imap -h` e `* OK` na porta 143 |

Os backups ficam em `/var/lib/console-n2/backups/svc/<arquivo>.<tarefa>` (root, 700). As versões ficam na tabela `config_version` (`service='svc'`, `scope='<serviço>:<parâmetro>'`).

**Controle independente do canal SSH:** o console não usa SSH para administrar o próprio servidor. Ele chama o executor local via `sudo` restrito, então iniciar um SSH parado funciona pelo painel. Como segunda proteção, parar o SSH arma antes um timer transitório do systemd (`console-ssh-recupera.timer`) que religa o serviço em 10 minutos. O painel mostra se a recuperação está armada, e iniciar o SSH a desarma. A contingência manual é o console da VM no VirtualBox.
