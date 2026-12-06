# Desenho: backend dos Laboratórios Virtuais (console-n2)

Versão 0.2 (05/12/2026). Implementada; as perguntas abertas foram fechadas com os padrões propostos (seção 11). Depois de aprovado, vira `docs/lab-backend.md` no repositório e as decisões da seção 9 viram ADRs.

## 1. Visão geral

```
Navegador ──HTTP──> Flask (console-n2, consolesvc, Debian)
                      │  lab_routes.py  (blueprint /api/lab, perfis e dono)
                      │  lab_service.py (admissão, cota, reserva, estados)
                      │  lab_worker.py  (thread que avança os estados e reconcilia)
                      ├─ lab_agent_client.py ──HTTP+Bearer──> lab-agent (Windows, 192.168.56.1:8765) ──> VBoxManage
                      ├─ sudo -n console-dhcp-read leases ──> IP do clone pelo MAC (Kea)
                      ├─ TCP 192.168.100.x:3389 ──> prontidão do desktop (xrdp)
                      └─ ssh labadmin@IP "sudo /usr/local/sbin/lab-personalize <nome>" (senha via stdin)
```

Arquivos novos em `app/`: `lab_models.py`, `lab_agent_client.py`, `lab_readiness.py`, `lab_personalize.py`, `lab_service.py`, `lab_worker.py`, `lab_routes.py`. Arquivos existentes mudam pouco (script de patch): `main.py` (registrar o blueprint e iniciar o worker) e `app/audit.py` (ignorar o polling `/api/lab/status` e `/api/lab/capacity`, auditar `GET /api/lab/instances/<id>`). Nenhum sudoers novo: o leitor de concessões já é permitido.

## 2. Modelo de dados (SQLAlchemy, tabelas novas)

| Tabela | Campos principais | Observação |
|---|---|---|
| `lab_image` | id, codigo (`BASE-LINUX-v1@base-v4`), vm_base, snapshot, versao, sha256_disco, ativa | Uma linha no início (semeada). Catálogo versionado: nova versão = nova linha, a antiga fica `ativa=False` |
| `lab_profile` | id, nome (`pequeno`/`medio`), vcpus, memoria_mb, ativo | Semeado: pequeno 1/2048, medio 2/3072. Iguais aos do agente |
| `lab_quota` | user_id (único), max_instancias, max_vcpus, max_memoria_mb | Sem linha = padrão (1 instância, 2 vCPU, 3072 MiB). Admin altera |
| `lab_capacity` | id=1, vcpus, memoria_mb, instancias | Capacidade que o backend pode reservar no host. Padrão 3 vCPU, 5120 MiB, 2 instâncias |
| `lab_instance` | id, nome (`lab-<usuario>-<id>`), owner_id, image_id, profile_id, estado, etapa, mac, ip, senha_cifrada, personalizada, idem_key, idem_hash, erro, tentativas, prazo, criada_em, atualizada_em, pronta_em, excluida_em | Única por (owner_id, idem_key). `nome` único |
| `lab_reservation` | id, instance_id (único), user_id, vcpus, memoria_mb, ativa, criada_em, liberada_em | A reserva nasce na admissão e é liberada quando a instância chega a `excluida` |
| `lab_task` | id, instance_id, tipo (`criar`/`ligar`/`desligar`/`excluir`), estado (`solicitada`/`executando`/`concluida`/`falhou`/`cancelada`), user_id, usuario, origem (`api`/`reconciliacao`), idem_key, mensagem, datas | Mesmo ciclo das tarefas de DNS/DHCP, em tabela própria para não depender dos campos da `Task` existente. Única por (user_id, idem_key) |
| `lab_event` | id, momento, instance_id, tipo, usuario, de_estado, para_estado, detalhe | Histórico imutável (gatilhos SQLite impedem UPDATE/DELETE, como na `AuditEvent`). Eventos: admissao, estado, ip, personalizada, conexao_lida, falha, reconciliacao, reserva_liberada, cota_alterada, orfa_removida. Nunca guarda senha nem token |

Auditoria HTTP: os ganchos de `audit.py` já registram todo POST/PUT/DELETE em `/api/lab`; o patch acrescenta `GET /api/lab/instances/<id>` (inclui a leitura dos dados de conexão) aos GET auditados e tira o polling `/api/lab/status` e `/api/lab/capacity`.

## 3. Máquina de estados da instância

```
solicitada ──> em_criacao ──> iniciando ──> disponivel ⇄ desligada
     │              │             │             │           │
     └──────────────┴──────┬──────┴─────────────┴───────────┘
                           v
                         falha ──> em_exclusao ──> excluida (terminal, histórico)
   (qualquer estado não terminal) ──excluir──> em_exclusao
```

| Estado | Quem leva até ele | O que o worker faz | Saída |
|---|---|---|---|
| `solicitada` | admissão (POST) | nada além de passar adiante | `em_criacao` |
| `em_criacao` | worker | `POST /instances` no agente (com Idempotency-Key própria) e guarda o MAC | `iniciando` / `falha` |
| `iniciando` | worker, ou `ligar` | etapas: `ligar` (POST start) → `aguardando_ip` (concessão ativa com o MAC) → `personalizando` (só na 1ª vez) → `aguardando_rdp` (TCP 3389 aceita conexão 2 vezes seguidas, com 3 s de intervalo) | `disponivel` / `falha` (prazo de 10 min) |
| `disponivel` | worker | reconciliação a cada 30 s: se o host diz desligada, vai para `desligada` | `desligada` |
| `desligada` | `desligar` (POST stop no agente) ou reconciliação | nada | `iniciando` (ligar) |
| `falha` | qualquer etapa | guarda `erro` e `etapa`; não tenta de novo sozinho | `em_exclusao` |
| `em_exclusao` | `excluir` | `DELETE /instances/{nome}` no agente (idempotente) | `excluida` (libera reserva) |

Regras: "ligada" no agente não é "disponível"; só o worker põe `disponivel`, depois do teste da porta 3389. Os dados de conexão só saem em `disponivel`. O banco só muda de estado depois da resposta do agente (como no DNS/DHCP).

Recuperação: o estado e a etapa ficam no banco. Ao reiniciar o serviço, o worker retoma cada instância de onde parou; como o agente é idempotente (POST com o mesmo nome retoma um clone `incompleta`; DELETE repetido devolve `removida:false`), repetir uma etapa é seguro. Se o reinício pegar `personalizando`, a personalização roda de novo com uma senha nova; o `lab-personalize` da base (`03-preparar-clonagem.sh`) é idempotente (hostname, senha, chaves SSH novas, certificado do xrdp, reinicia o xrdp).

Reconciliação banco×host (no início e a cada 30 s): compara `GET /instances` do agente com o banco.
- No banco ativa, no host ausente: se estava `disponivel`/`desligada`/`iniciando`, vai para `falha` ("sumiu do host").
- No banco `disponivel`, no host desligada/abortada: vai para `desligada`.
- No banco `desligada`, no host ligada: vai para `iniciando` (etapa `aguardando_ip`) e refaz a prontidão.
- No host `incompleta` ou `orfa` sem linha ativa no banco: aparece no relatório como órfã; o Admin limpa com `DELETE /api/lab/orphans/<nome>`.
Cada divergência gera um evento de auditoria `lab.reconciliacao`.

## 4. Admissão, cota e reserva

Na mesma transação (trava de processo + `fcntl` em `data/lab-admission.lock` + um único `commit`):
1. Valida perfil e imagem ativos.
2. Idempotência: se já existe instância do usuário com a mesma `Idempotency-Key`, devolve a mesma (200). Mesma chave com corpo diferente: 409 `idempotencia_conflito`.
3. Cota do usuário: soma das reservas ativas dele + o perfil pedido ≤ `max_instancias`, `max_vcpus`, `max_memoria_mb`. Senão 409 `cota_excedida`.
4. Capacidade: soma de todas as reservas ativas + o perfil ≤ `lab_capacity`. Senão 507 `capacidade_insuficiente`.
5. Grava `lab_instance` (`solicitada`) + `lab_reservation` (ativa) + `lab_task` (`criar`). Commit. Responde 202.

A reserva continua enquanto a instância existir (inclusive desligada), assim ligar de novo nunca falha por falta de reserva. Ela é liberada só em `excluida`. Uma `falha` mantém a reserva até o dono excluir, para não sobrar disco ocupado sem contabilizar.

Reservado × consumido em `GET /api/lab/capacity`: "reservado" vem do banco (soma das reservas); "consumido" vem do agente (`GET /host/metrics`: RAM livre/total, CPU, disco, instâncias ligadas) com `origem` e `coletado_em`; se o agente não responder, o campo vem `null` com `desatualizado: true`, nunca um número inventado.

## 5. Contrato da API REST (`/api/lab`)

Erros sempre em `{"erro": "<codigo>", "mensagem": "..."}`. Sem sessão: 401. Escrita aceita `Idempotency-Key` (8 a 64 caracteres `[A-Za-z0-9_-]`).

| Método e rota | Admin | Operador | Leitor | Resposta |
|---|---|---|---|---|
| `GET /status` | sim | sim | sim | agente alcançável, versão, worker vivo, última reconciliação |
| `GET /catalog` | sim | sim | sim | imagens ativas (com versão e checagem no agente) e perfis |
| `GET /capacity` | sim | sim | sim | capacidade, reservado, consumido real do host, cota do usuário e uso |
| `GET /instances` | todas | só as suas | só as suas | lista, sem senha |
| `POST /instances` `{"perfil":"pequeno","imagem":"BASE-LINUX-v1@base-v4"}` | sim | sim | 403 | 202 nova; 200 repetição idempotente |
| `GET /instances/<id>` | qualquer | dono | dono | detalhe, sem senha |
| `GET /instances/<id>/connection` | só se dono | dono | dono | só em `disponivel`: `{protocolo:"rdp", host, porta:3389, usuario:"labadmin", senha, verificado_em}`; senão 409 `nao_disponivel` |
| `POST /instances/<id>/start` | qualquer | dono | 403 | 202 (de `desligada`) |
| `POST /instances/<id>/stop` | qualquer | dono | 403 | 202 (de `disponivel`/`iniciando`) |
| `DELETE /instances/<id>` | qualquer | dono | 403 | 202 (de qualquer estado não terminal) |
| `GET /tasks?instance=<id>` | todas | as suas | as suas | tarefas e estados |
| `GET /quotas`, `PUT /quotas/<user_id>` | sim | 403 | 403 | ver/alterar cota |
| `POST /reconcile` | sim | 403 | 403 | roda a reconciliação agora e devolve o relatório |
| `DELETE /orphans/<nome>` | sim | 403 | 403 | apaga VM `lab-*` órfã no host |

Instância de outro usuário: 404 `nao_encontrada` (não revela que existe). Códigos: 400 `entrada_invalida`, 401 `nao_autenticado`, 403 `sem_permissao`, 404 `nao_encontrada`, 409 `operacao_em_andamento` (já existe tarefa ativa na instância) / `estado_invalido` / `idempotencia_conflito` / `cota_excedida` / `nao_disponivel`, 502 `agente_falhou`, 503 `agente_indisponivel`, 504 `agente_timeout`, 507 `capacidade_insuficiente` (do backend ou repassado do agente).

Exemplo:
```
POST /api/lab/instances   Idempotency-Key: aba-lab-7f3c9a21
{"perfil":"pequeno"}
202 {"instancia":{"id":3,"nome":"lab-pedro-3","estado":"solicitada","perfil":"pequeno",...},"tarefa":{"id":41,"estado":"solicitada"}}
```

## 6. Integrações

**Cliente do agente** (`lab_agent_client.py`, só biblioteca padrão `urllib`): URL em `LAB_AGENT_URL` (padrão `http://192.168.56.1:8765`), token em `LAB_AGENT_TOKEN` ou no arquivo `LAB_AGENT_TOKEN_FILE`, ambos em `/etc/console-n2.env` (root 600, lido pelo systemd). Timeouts: 10 s leitura, 330 s criação, 120 s parada, 60 s demais. Mapeia os erros do agente para os códigos da seção 5. O token nunca vai para log, exceção ou resposta.

**Prontidão** (`lab_readiness.py`): `sudo -n /usr/local/sbin/console-dhcp-read leases` (lista de argumentos, sem shell), filtra `mac` igual e `situacao` ativa, pega o IP mais recente; depois `socket.create_connection((ip, 3389), 3)`.

**Personalização** (`lab_personalize.py`): `ssh` do OpenSSH por lista de argumentos, sem shell local:
`ssh -F /dev/null -i /var/lib/console-n2/keys/provision_ed25519 -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=/var/lib/console-n2/keys/known_hosts.d/<nome> -o ConnectTimeout=8 labadmin@<ip> sudo /usr/local/sbin/lab-personalize <nome>`, com a senha no stdin. Cada clone gera chaves de host próprias no 1º boot (`lab-hostkeys.service`) e o `lab-personalize` gera de novo, então não há chave fixa para conferir: o backend confia na primeira conexão com cada clone (um known_hosts por instância, apagado na exclusão). A senha é gerada com `secrets` (20 caracteres de `[A-Za-z0-9@%+=_.-]`, com pelo menos um de cada classe), guardada cifrada (ver ADR 6) e nunca registrada.

## 7. Chave de provisionamento: do Windows para o Debian

1. Windows: `ssh-keygen -lf C:\lab-vdi\keys\provision_ed25519` e anote a impressão digital (SHA256:...).
2. Windows: `scp C:\lab-vdi\keys\provision_ed25519 pedro@192.168.56.10:/tmp/prov.key` (depois do 3º adaptador; ou pelo caminho de SSH que você já usa).
3. Debian: `sudo install -d -o consolesvc -g consolesvc -m 700 /var/lib/console-n2/keys` e `sudo install -o consolesvc -g consolesvc -m 600 /tmp/prov.key /var/lib/console-n2/keys/provision_ed25519` e `shred -u /tmp/prov.key`.
4. Debian: `sudo -u consolesvc ssh-keygen -lf /var/lib/console-n2/keys/provision_ed25519` deve mostrar a mesma impressão digital do passo 1.
5. Depois do T-VDI-02 passar, apague a cópia do Windows (`Remove-Item C:\lab-vdi\keys\provision_ed25519`) e guarde só a pública. A chave fica fora do repositório (`/var/lib`, não `/opt/console-n2`).
Voltar atrás: `sudo shred -u /var/lib/console-n2/keys/provision_ed25519`.

## 8. Worker

Uma thread `lab-worker` iniciada pelo `main.py`, com `app.app_context()`, laço de 3 s. Só uma por máquina: trava `fcntl` em `data/lab-worker.lock` (se o Flask recarregar ou um dia houver vários processos, só um avança estados). Cada passo é curto e idempotente; esperas longas (boot, IP, RDP) viram "volte daqui a 3 s", com `prazo` no banco. Uma instância nunca tem duas tarefas ativas (409 `operacao_em_andamento`).

## 9. Decisões (viram ADRs)

1. **Worker em thread com estado no banco**, em vez de fila externa (Celery/Redis): poucas instâncias, um processo, e a recuperação vira o mesmo laço.
2. **Reserva até a exclusão**, não até desligar: ligar nunca falha por reserva; custo é capacidade presa em VM desligada, aceitável com cota de 1 por usuário.
3. **Admissão serializada por trava + transação única** no SQLite, em vez de `SELECT ... FOR UPDATE` (não existe no SQLite).
4. **Personalização por SSH com chave dedicada**, porque a base não tem Guest Additions; o único comando é `sudo lab-personalize <nome>`, a senha vai por stdin (não aparece em `ps` nem em log).
5. **Confiança na primeira conexão (TOFU) por instância** para a chave de host SSH: cada clone gera chaves próprias, então não há chave conhecida de antemão. Risco aceito: a conexão é só na rede interna "lab", que não tem saída e onde só ficam o Debian, o Ubuntu cliente e os clones.
6. **Senha da instância guardada cifrada** com Fernet (`cryptography`, já no venv), com chave derivada por HKDF do `SECRET_KEY` (ou de `LAB_SECRET_KEY`, se existir). Só o dono a vê, só em `disponivel`, com `Cache-Control: no-store`, e a leitura fica registrada.
7. **Conexão por IP**, sem registro DNS automático da instância (simplicidade; pode ser incremento).
8. **Nome da instância gerado pelo backend** (`lab-<usuario>-<id>`, minúsculas, cabe na regra do agente `^lab-[a-z0-9-]{1,30}$`); o usuário não digita nome.
9. **Leitor vê catálogo, capacidade e só as próprias instâncias**; não cria. Admin vê e opera todas, mas a senha só aparece para o dono.
10. **Sem sudoers novo**: o backend usa o `console-dhcp-read` já permitido; o SSH é feito como `consolesvc` sem privilégio local.

## 10. Testes automatizados (sem VirtualBox)

`tests/test_lab_backend.py` (pytest) sobe um agente simulado em memória e substitui leitor de concessões, teste de porta e SSH por dublês. Casos: criação feliz até `disponivel`; idempotência (mesma chave = mesma instância; corpo diferente = 409); cota excedida; capacidade insuficiente; duas admissões concorrentes que não estouram a capacidade; dono × outro usuário (404) × Leitor (403) × Admin; dados de conexão só em `disponivel`; "ligada mas sem 3389" não vira `disponivel`; prazo vira `falha`; reinício no meio (`em_criacao`, `personalizando`) retoma; reconciliação (sumiu do host, desligada fora do console, órfã); agente fora do ar (503) sem mudar o banco; token e senha nunca aparecem nos logs capturados.

## 11. Perguntas fechadas (padrões adotados; mudam por variável de ambiente ou pela API de cotas)

1. Capacidade reservável do host: 3 vCPU, 5120 MiB, 2 instâncias (`LAB_CAP_VCPUS`, `LAB_CAP_MEM_MB`, `LAB_CAP_INSTANCES`; valem só na 1ª criação da tabela).
2. Cota padrão: 1 instância, 2 vCPU, 3072 MiB por usuário; o Admin muda com `PUT /api/lab/quotas/<user_id>`.
3. Prazo de prontidão: 10 min (`LAB_READY_TIMEOUT_S`).
4. `lab-personalize`: lido em `C:\lab-vdi\base\03-preparar-clonagem.sh`; aceita hostname `^[a-z][a-z0-9-]{1,30}$` e a senha numa linha do stdin; é idempotente. A imagem é Ubuntu 24.04 server + Xfce + xrdp.

Outras decisões tomadas na implementação: 11. **Rotas em `/api/lab`** (singular), para não colidir com o `/api/labs` que já existe no `main.py`. 12. **Perfil do usuário lido por adaptador** (`role`/`perfil`/`papel`), e perfil desconhecido vale como Leitor. 13. **Exclusão cancela a tarefa em andamento** (criar/ligar), para o dono nunca ficar preso esperando o prazo.
