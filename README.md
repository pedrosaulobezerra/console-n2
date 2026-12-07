# Console integrado e serviços de rede (N2)

Projeto final N2 · Engenharia de Software · IFCE Campus Acopiara · Prof. Matias
**Responsável:** Pedro Bezerra · **Versão avaliada:** tag `entrega-final-n2` · **Apresentação:** 16/12/2026

## Problema

Um servidor Linux com site, FTP, e-mail e SSH costuma ser administrado por SSH como root, editando arquivos à mão, sem validação, sem registro de quem mudou o quê e sem caminho seguro de volta. Com DNS interno, DHCP, máquinas virtuais de laboratório e um serviço novo, um erro passa a derrubar a rede inteira.

Este projeto é um **console web único** que opera os serviços reais de um servidor Debian a partir do navegador de outra máquina. Toda alteração passa por perfil, validação, tarefa rastreável, verificação depois de aplicar e versão restaurável. A aplicação não roda como root e registra tudo numa auditoria imutável.

## Funcionalidades

| Área | O que faz |
|---|---|
| Acesso | login com HTTPS, perfis **Admin / Operador / Leitor** no backend, CSRF, expiração por inatividade (30 min) e absoluta (8 h), logout que revoga a sessão, limite de 5 tentativas em 10 min |
| Visão geral | CPU, memória, disco, uptime e tempo de resposta HTTP, com horário da coleta e aviso de dados desatualizados |
| Serviços da base | Apache, vsftpd, Postfix, Dovecot e OpenSSH: estado e saúde, iniciar/parar/reiniciar com verificação, logs com filtro, uma configuração por serviço com versões, fila do Postfix, SSH por chave com recuperação armada |
| FTP e e-mail | upload com conferência de hash pelo Apache, listagem e download; envio SMTP, leitura IMAP e pasta Enviados |
| **DNS** (incremento 1) | BIND 9: zona `empresa.test` e reversa, registros pelo painel, validação, versões, restauração e consulta |
| **DHCP** (incremento 2) | Kea: concessões reais, reservas com validação de conflitos, versões, restauração e log |
| **Laboratório virtual** (incremento 3) | VMs sob demanda no VirtualBox: catálogo versionado, 2 perfis, cota, reserva de capacidade, clone automático, desktop RDP pronto verificado, recuperação e reconciliação |
| **Gateway de APIs** (incremento 4, serviço exclusivo) | 2 réplicas nginx com chave de API e **cota global** entre réplicas, modo degradado na falha do controlador, gestão com versões e experimento de carga (700 req/s sustentáveis) |
| Auditoria e usuários | auditoria persistente e imutável pelo painel; Admin cria usuários, define perfis, desativa e define senhas |

## Arquitetura resumida

```
Navegador (Windows 192.168.56.1 / Ubuntu 192.168.100.20)
   │ HTTPS 443
   v
nginx (réplica gw-a) ──> Flask console-n2 (consolesvc, 127.0.0.1:5000) ──> SQLite
                              │ sudo -n <executor> <argv validado>
                              ├──> console-dns-apply / console-dhcp-apply / console-svc / console-gw-apply ──> BIND, Kea, serviços, nginx
                              ├──> HTTP + token ──> lab-agent (Windows :8765) ──> VBoxManage ──> clones lab-*
                              └──> controlador do gateway (127.0.0.1:9200)
Clientes da API ──HTTPS 8443/8444──> gw-a / gw-b ──> controlador (cota global) ──> API de serviços (9101/9102)
```

Python 3.13 + Flask 3.1, SQLite, nginx 1.26, BIND 9.20, Kea 2.6, VirtualBox 7.2, Debian 13 e Ubuntu 26.04. Os detalhes estão em [docs/05-arquitetura.md](docs/05-arquitetura.md).

## Execução rápida

O passo a passo completo, com máquina e usuário de cada comando, está em [docs/10-implantacao.md](docs/10-implantacao.md). No Debian, como `pedro`:

```bash
git clone <URL deste repositório> /opt/console-n2 && cd /opt/console-n2 && git checkout entrega-final-n2
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/python -m pytest -q tests/                  # testes sem serviços reais
sudo install -m 600 .env.example /etc/console-n2.env   # depois preencha os valores reais
# usuário consolesvc, executores, sudoers, unidade systemd: docs/10-implantacao.md §10.3
sudo systemctl enable --now console-n2
```
Depois, abra `https://192.168.56.10/` no navegador.

## Testes

- **Automatizados:** `./venv/bin/python -m pytest -q tests/`. Em 07/12/2026 foram **106 passed**. O agente do Windows tem mais 35 testes.
- **Aceitação no ambiente real:** T-DNS-01/02, T-DHCP-01, T-VDI-01 a 04, T-GW-01 a 08, experimento T-GW-EXP (H1 a H4), T-SEG-HTTPS, T-SEG-02, T-SVC-01, T-AUD-01, T-DHCP-02, T-BASE-final e T-DEP. As evidências estão em [evidencias/](evidencias/) e os resultados em [docs/09-testes.md](docs/09-testes.md).

## Documentação

| Documento | Conteúdo |
|---|---|
| [01 Visão e requisitos](docs/01-visao-requisitos.md) | problema, escopo, RF/RNF com prioridade, critério e situação, pendências |
| [02 Casos de uso](docs/02-casos-de-uso.md) | 4 incrementos, auditoria e recuperação |
| [03 Rastreabilidade](docs/03-rastreabilidade.md) | requisito → componente → teste → evidência → versão |
| [04 Infraestrutura](docs/04-infraestrutura.md) | VMs, redes, MACs, IPs, portas, topologia, migração para DHCP, recriação |
| [05 Arquitetura](docs/05-arquitetura.md) | componentes, fronteiras de confiança, implantação, permissões, auditoria, segredos, recuperação |
| [06 Modelo de dados](docs/06-modelo-de-dados.md) | entidades, migrações, retenção |
| [07 API](docs/07-api.md) | contrato, erros, timeout, idempotência |
| [08 Implementação](docs/08-implementacao.md) | código, módulos, usuários técnicos, diretórios, unidades, parâmetros |
| [09 Testes](docs/09-testes.md) | plano e resultados |
| [10 Implantação](docs/10-implantacao.md) | clone limpo, atualização, backup, retorno, T-DEP |
| [11 Manual operacional](docs/11-manual-operacional.md) | iniciar/parar, logs, diagnóstico, recuperação, repetir testes |
| [Roteiro da apresentação](docs/roteiro-apresentacao.md) | 10 minutos, preparação, plano B e ensaio |
| [ADRs](docs/adr/) | ADR-01 a 06 (executor, DNS/DHCP, agente remoto, provisionamento, pilha, serviço exclusivo) e ADR-GW-01 a 07 |
| Módulos | [Laboratório](docs/laboratorio-virtual.md), [backend do lab](docs/lab-backend.md), [Gateway](docs/gateway-api.md), [API de serviços](docs/api-servicos.md) |

## Limitações e pendências

- **Provas finais concluídas em 07/12:** T-DHCP-02 7/7, T-BASE-final 12/12 e T-DEP 12/12.
- **Um servidor só:** há um único servidor gerenciado. O escopo do Operador por servidor já existe no código, mas só com `debian`.
- **Servidor web do Flask:** o Flask usa o servidor embutido atrás do nginx. Para produção, o indicado seria gunicorn.
- **Visão geral e journal:** a Visão geral ainda lê o journal geral. Por isso o `consolesvc` está nos grupos `adm` e `systemd-journal`.
- **Agente sem TLS:** o agente do laboratório usa HTTP com token, numa rede host-only isolada.
- **Capacidade do laboratório:** cabe cerca de 1 instância ligada por vez, por causa da RAM do host.

A lista completa está em [docs/01-visao-requisitos.md](docs/01-visao-requisitos.md) §1.9.

## Segredos

Não há senhas, tokens, chaves privadas, bancos ou discos de VM neste repositório. Os valores reais ficam em `/etc/console-n2.env` (root 600) e em `C:\lab-agent\data\` no Windows. O arquivo `.env.example` tem só valores fictícios.
