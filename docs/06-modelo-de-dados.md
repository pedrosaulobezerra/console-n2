# 6. Modelo de dados

## 6.1 Três tipos de dado, três donos

| Tipo | Onde fica | Dono / fonte da verdade | O console faz |
|---|---|---|---|
| **Dados da aplicação** | SQLite `/var/lib/console-n2/data/console.db` (consolesvc 750, 1,6 MB em 07/12/2026) | o console | lê e escreve pelo SQLAlchemy (consultas parametrizadas) |
| **Concessões DHCP** | `/var/lib/kea/kea-leases4.csv` (memfile do Kea) | o Kea | **só lê**, por `sudo -n console-dhcp-read leases` (vale a última linha de cada endereço). Nunca grava nem copia para o banco |
| **Configuração dos servidores** | arquivos em `/etc/bind/zones/`, `/etc/kea/kea-dhcp4.conf`, `/etc/console-gw/`, `/etc/ssh/sshd_config.d/00-console-n2.conf`, `/etc/vsftpd.conf`, `postconf`, `/etc/dovecot/conf.d/99-console-n2.conf` | o próprio serviço (é o que está rodando) | gera o conteúdo a partir do banco, aplica pelo executor e guarda uma **cópia** de cada versão aplicada em `config_version`/`gw_version`. Backups dos arquivos substituídos em `/var/lib/console-n2/backups/` (root 700) |

Consequência: se o banco se perder, os serviços continuam com a última configuração aplicada; o console perde o histórico, não a rede.

## 6.2 Diagrama de entidades

```mermaid
erDiagram
  USER ||--o{ TASK : "requested_by (nome)"
  USER ||--o{ AUDIT_EVENT : "username"
  USER ||--o| LAB_QUOTA : "user_id"
  USER ||--o{ LAB_INSTANCE : "owner_id"
  USER ||--o{ GW_CONSUMER : "owner_id"
  TASK ||--o| CONFIG_VERSION : "task_id"
  DNS_RECORD }o--|| CONFIG_VERSION : "snapshot por zona"
  DHCP_RESERVATION }o--|| CONFIG_VERSION : "snapshot da config"
  LAB_IMAGE ||--o{ LAB_INSTANCE : "image_id"
  LAB_PROFILE ||--o{ LAB_INSTANCE : "profile_id"
  LAB_INSTANCE ||--o| LAB_RESERVATION : "instance_id"
  LAB_INSTANCE ||--o{ LAB_TASK : "instance_id"
  LAB_INSTANCE ||--o{ LAB_EVENT : "instance_id"
  GW_PLAN ||--o{ GW_CONSUMER : "plano (nome)"
  GW_VERSION ||--o{ GW_TASK : "versao"
```

As ligações são lógicas (colunas com o id ou o nome), sem `FOREIGN KEY` declarada: o histórico (auditoria, eventos, versões) precisa sobreviver à remoção da entidade de origem.

## 6.3 Tabelas

| Tabela | Linhas (07/12) | Campos | Observação |
|---|---|---|---|
| `user` | 4 | id, username (único), password_hash, role (`Admin`/`Operador`/`Leitor`), ativo | modelo em `main.py`; senha só com hash |
| `audit_event` | 3.635 | id, ts, correlation_id, username, role, action, resource, result, http_status, source_ip, detail | **imutável** (gatilhos `audit_event_sem_update/_sem_delete`) |
| `sessao_revogada` | 6 | sid, revogada_em | sessões encerradas no logout; entradas mais velhas que a expiração absoluta (8 h) são apagadas sozinhas |
| `task` | 35 | id, kind (`dns.*`, `dhcp.*`, `svc.*`), resource, status, requested_by, correlation_id, idempotency_key (único), params, result, created_at, started_at, finished_at | estados `solicitada`, `em_execucao`, `concluida`, `falha`, `desconhecido` |
| `config_version` | 38 | id, service (`dns`/`dhcp`/`svc`), scope (zona, `kea`, `<svc>:<param>`), version, serial, content, snapshot, created_by, created_at, task_id, note | só cresce; restaurar cria versão nova |
| `dns_record` | 9 | id, zone, name, rtype, value, ttl, priority, created_by, created_at, updated_at | `ns1` protegido |
| `dhcp_reservation` | 1 | id, mac (único), ip (único), hostname, created_by, created_at, updated_at | reserva do Ubuntu .20 |
| `lab_image` | 1 | id, codigo, vm_base, snapshot, versao, sha256_disco, descricao, ativa, criada_em | `BASE-LINUX-v1@base-v4`; nova versão = nova linha |
| `lab_profile` | 2 | id, nome, vcpus, memoria_mb, ativo | `pequeno` 1/2048, `medio` 2/3072 |
| `lab_quota` | 1 | id, user_id (único), max_instancias, max_vcpus, max_memoria_mb, atualizada_em, atualizada_por | sem linha = padrão 1 instância, 2 vCPU, 3072 MiB |
| `lab_capacity` | 1 | id=1, vcpus, memoria_mb, instancias | capacidade reservável do host (Admin) |
| `lab_instance` | 6 | id, nome, owner_id, owner_nome, image_id, profile_id, estado, etapa, mac, ip, senha_cifrada, personalizada, idem_key, idem_hash, erro, tentativas, prazo, criada_em, atualizada_em, pronta_em, verificada_em, excluida_em | única por (owner_id, idem_key); senha com Fernet |
| `lab_reservation` | 6 | id, instance_id (único), user_id, vcpus, memoria_mb, ativa, criada_em, liberada_em | nasce na admissão, liberada em `excluida` |
| `lab_task` | 17 | id, instance_id, tipo, estado, user_id, usuario, origem (`api`/`reconciliacao`), idem_key, mensagem, criada_em, iniciada_em, concluida_em | |
| `lab_event` | 74 | id, momento, instance_id, tipo, usuario, de_estado, para_estado, detalhe | **imutável** (gatilhos); nunca guarda senha nem token |
| `gw_plan` | 4 | id, nome, taxa, rajada, dia, atualizado_em, atualizado_por | `padrao`, `alto`, `demo`, `experimento` |
| `gw_consumer` | 8 | id, nome, plano, prefixo, hash (único), ativa, owner_id, owner_nome, idem_key, criada_em, revogada_em, revogada_por | chave só como SHA-256 |
| `gw_setting` | 1 | id=1, politica (`local_dividido`/`fechado`/`local_cheio`), atualizado_em, atualizado_por | |
| `gw_version` | 24 | id, numero (único), instantaneo, nota, usuario, criada_em | **imutável** (gatilhos) |
| `gw_task` | 28 | id, tipo, estado, user_id, usuario, idem_key, alvo, versao, mensagem, criada_em, concluida_em | |

## 6.4 Migrações

O projeto não usa Alembic; as mudanças de esquema são **aditivas** e idempotentes, executadas na subida do console:

| Quando | Mecanismo | O que faz |
|---|---|---|
| sempre | `db.create_all()` em `main.py` (`init_db`), `lab_routes.ensure_schema`, `gw_routes.ensure_schema`, `seguranca.init_seguranca` | cria só as tabelas que faltam; nunca altera nem apaga |
| sempre | `create_triggers` em `models.py`, `lab_models.py`, `gw_models.py` | `CREATE TRIGGER IF NOT EXISTS` dos gatilhos de imutabilidade |
| primeira subida | `init_db` | semeia `admin`, `operador`, `leitor` com as senhas `SEED_*_PASS`; `seed_defaults` semeia perfis, imagem, capacidade e planos |
| commit `00d9ea2` | `app/usuarios.py` (`migrar`) | `ALTER TABLE "user" ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT 1` se a coluna faltar |

**Compatibilidade ao reverter:** como as migrações só acrescentam tabelas e colunas com valor padrão, uma versão anterior do código continua funcionando com o banco mais novo (ignora o que não conhece). Exemplo testado: `instalar_usuarios.py --desfazer` deixa a coluna `user.ativo`, e o código anterior sobe normalmente. Para voltar o banco também, restaurar o backup feito antes da atualização ([10-implantacao.md](10-implantacao.md) §10.5).

## 6.5 Retenção

| Dado | Retenção | Como |
|---|---|---|
| `audit_event`, `lab_event`, `gw_version` | ≥ 1 ano, sem apagar pelo painel | gatilhos; arquivamento anual manual ([05-arquitetura.md](05-arquitetura.md) §5.6) |
| `config_version` | toda a vida do sistema | é o histórico de restauração |
| `task`, `lab_task`, `gw_task` | toda a vida do sistema (volume pequeno) | consulta pelas abas (últimas 20) |
| `sessao_revogada` | 8 h | limpeza automática no logout |
| `lab_instance` excluída | fica como histórico com `excluida_em`; a senha cifrada é apagada na exclusão | |
| Concessões do Kea | política do Kea (`valid-lifetime` 3600 s; limpeza do memfile) | fora do console |
| Backups de arquivos (`backups/{dns,dhcp,svc}`; o gateway reverte pela versão anterior em `gw_version`) | manter as 20 últimas por serviço (limpeza manual, manual §11.6) | root 700 |
| Logs de serviço | journald e logrotate do Debian | fora do console |
