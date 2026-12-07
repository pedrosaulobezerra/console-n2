# ADR-05: Pilha Flask + SQLite + nginx

- Status: aceita · Data: 24/11/2026 (base), revista em 06/12/2026 (HTTPS) · Commits: `f105f8b`, `7bb0c3c`

## Contexto
O enunciado pede escolhas de linguagem, framework e banco justificadas. A base da N1 já existia em Flask. A VM Debian tem 2 vCPU e 2,5 GB, e roda também DNS, DHCP, e-mail, FTP e o gateway. As VMs da rede `lab` não têm Internet.

## Alternativas
- Linguagem/framework: Node.js + Express; Django; **Python + Flask**.
- Banco: PostgreSQL/MariaDB; **SQLite**.
- Servidor web na frente: Apache (já instalado, serve o site); **nginx** (já usado pelo gateway).

## Escolha
Python 3.13 + Flask 3.1 (Flask-Login, Flask-SQLAlchemy/SQLAlchemy 2.1), SQLite em `/var/lib/console-n2/data/console.db`, nginx 1.26 na porta 443 como proxy TLS. Dependências fixadas em `requirements.txt`.

## Justificativa
- Python tem na biblioteca padrão `ftplib`, `smtplib`, `imaplib`, `subprocess` com lista de argumentos e `ipaddress`; paramiko cobre SSH. Isso reduz dependências numa VM sem Internet.
- Flask é pequeno e explícito: cada rota mostra o decorador de perfil; Django traria admin, ORM e migrações próprias que o projeto não usa.
- SQLite não exige outro serviço nem senha, cabe na VM e aguenta o volume (≈ 3,6 mil eventos de auditoria em 1,6 MB). Gatilhos dão a imutabilidade da auditoria.
- nginx já estava no projeto (réplicas do gateway) com o certificado da CA cobrindo os 2 IPs; o painel foi para trás dele sem novo software.

## Consequências
- (+) Instalação curta (`python3 -m venv` + `pip install -r requirements.txt`), um arquivo de banco para backup.
- (−) SQLite serializa escritas: a admissão do laboratório usa trava em processo + `flock` + uma transação (não há `SELECT ... FOR UPDATE`).
- (−) O Flask roda com o servidor embutido atrás do nginx, com threads. Adequado ao laboratório; produção pediria gunicorn/uwsgi (limitação L2).
- (−) Sem Alembic: migrações aditivas na subida ([06-modelo-de-dados.md](../06-modelo-de-dados.md) §6.4).
