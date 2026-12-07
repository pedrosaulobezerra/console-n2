# ADR-03: Comunicação remota com o hipervisor por agente HTTP com token na rede host-only

- Status: aceita · Data: 04/12/2026 · Commits: `7587caa`, `7a445b2`

## Contexto
O laboratório cria VMs no VirtualBox do host Windows, mas o console roda dentro da VM Debian. O enunciado exige agente no host que não aceite shell livre, autenticação e rede de administração restrita.

## Alternativas
1. SSH do Debian para o Windows (OpenSSH Server) executando `VBoxManage`: o canal é um shell; montar a linha de comando com dados do usuário é injeção esperando para acontecer.
2. API web nativa do VirtualBox (`vboxwebsrv`, SOAP): expõe a API inteira do hipervisor, inclusive apagar qualquer VM; autenticação fraca por padrão.
3. **Agente próprio (Python + FastAPI) no Windows com poucas rotas fixas, token Bearer, só na interface host-only.**

## Escolha
Opção 3: `lab-agent` em `192.168.56.1:8765`, rodando como o usuário dono das VMs (`pedro`, sem administrador). Rotas: saúde, métricas do host, imagens, listar/ver/criar/ligar/desligar/excluir instâncias. Cada rota chama `VBoxManage.exe` com lista fixa de argumentos e só aceita nomes `lab-[a-z0-9-]`.

## Justificativa
- Superfície mínima: não existe rota genérica; a base `BASE-LINUX-v1` e as VMs `Debian`/`Ubuntu` não podem ser tocadas (prefixo obrigatório).
- Três barreiras: firewall do Windows só para 192.168.56.10, lista `allowed_clients` no agente e token de 256 bits (`C:\lab-agent\data\token.txt` no Windows e `LAB_AGENT_TOKEN` em `/etc/console-n2.env` no Debian, ambos fora do Git).
- O agente também reserva recursos do host (RAM livre mínima, disco mínimo, `max_instances`) e recusa com 507 antes de clonar.
- `Idempotency-Key` na criação e trava por nome tornam a repetição segura.

## Consequências
- (+) Testável com VBoxManage simulado (35 testes) e por aceitação real (T-VDI-01 18/18).
- (−) HTTP sem TLS: aceito porque a rede host-only só tem o Windows e o Debian; o agente suporta `ssl_certfile`/`ssl_keyfile` se for preciso.
- (−) O agente roda em primeiro plano (`run.ps1`); se a janela fechar, o painel mostra "agente inacessível" e nada muda de estado até ele voltar.
