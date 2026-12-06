# ADR-GW-06: API e controlador sem acesso ao banco do console

- Status: aceita
- Data: 06/12/2026
- Contexto do projeto: serviço exclusivo Gateway de APIs (item 12), `docs/gateway-api.md`

## Contexto

Um defeito na API ou no controlador não pode expor o banco do console (usuários, auditoria).

## Decisão

API (`gwapi`) e controlador (`gwctl`) rodam com usuários próprios, sem shell, escutando só em `127.0.0.1`. A API lê apenas um instantâneo JSON do inventário DNS/DHCP que o console grava a cada 60 s; o controlador lê apenas `consumidores.json` (hashes).

## Alternativas consideradas

- API consultando o SQLite do console direto: ligaria a API ao esquema e às permissões do banco.

## Consequências

- T-GW-01: a API e o controlador não respondem pela rede.
- O inventário da API pode estar até 60 s atrasado (aceito).
