# lab-agent: agente do laboratório virtual (host Windows)

Serviço pequeno em Python (FastAPI + uvicorn) que roda no Windows, como o usuário dono das VMs, e controla o VirtualBox 7.2 pelo `VBoxManage.exe`. O backend do console (Debian) chama esta API pela rede host-only. Não existe operação de comando livre: só as rotas abaixo, cada uma com uma lista fixa de argumentos.

## Arquivos

| Arquivo | Para quê |
|---|---|
| `agent.py` | O agente (API, validação, chamadas ao VBoxManage, auditoria) |
| `lab-agent.config.example.json` | Configuração de exemplo (sem segredos) |
| `requirements.txt` / `requirements-dev.txt` | Dependências com versões fixas, inclusive as indiretas (as de dev incluem pytest) |
| `pytest.ini` | Configuração do pytest (esconde avisos de depreciação de bibliotecas) |
| `install.ps1` | Cria o `.venv`, instala, gera o token, confere VirtualBox e rede |
| `run.ps1` | Inicia o agente em primeiro plano |
| `firewall.ps1` | (Administrador) libera só o Debian `192.168.56.10` na porta 8765 |
| `tests/test_agent.py` | 35 testes pytest com VBoxManage simulado |
| `tests/T-VDI-01-agente.ps1` | Teste de aceitação real (cria, liga, desliga e apaga `lab-t01`) |

## Instalação e teste (PowerShell, usuário `pedro`, sem administrador)

**1. Copiar a pasta.** Coloque o conteúdo em `C:\lab-agent` (é o caminho que a config usa).
Esperado: `Get-ChildItem C:\lab-agent` mostra `agent.py`, `install.ps1` etc.
Voltar atrás: apagar `C:\lab-agent`.

**2. Conferir a sintaxe dos scripts sem executá-los.**
```powershell
cd C:\lab-agent
Get-ChildItem *.ps1, tests\*.ps1 | ForEach-Object {
  $e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile($_.FullName, [ref]$null, [ref]$e)
  "{0}: {1} erro(s)" -f $_.Name, $e.Count }
```
Esperado: `0 erro(s)` nos quatro arquivos. Se aparecer erro, cole a saída.

**3. Instalar e rodar os testes simulados.**
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Dev
```
Esperado: passos 1/7 a 7/7 sem erro vermelho; a linha `VirtualBox diz: Default machine folder: C:\Users\pedro\VirtualBox VMs` igual ao `vm_folder` da config; `OK: 192.168.56.1 existe na interface ...`; no fim `35 passed`.
Voltar atrás: `Remove-Item -Recurse -Force C:\lab-agent\.venv, C:\lab-agent\data`.

**4. Iniciar o agente** (deixe esta janela aberta):
```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1
```
Esperado: `lab-agent em http://192.168.56.1:8765 ...` e uma linha JSON `"evento": "inicio"`. Se o Windows perguntar sobre o firewall, pode **cancelar**; o passo 7 cria a regra certa (ver "Problemas comuns" se o Debian não alcançar).
Parar: `Ctrl+C`.

**5. Teste rápido em outra janela:**
```powershell
Invoke-RestMethod http://192.168.56.1:8765/health
$h = @{ Authorization = "Bearer " + [IO.File]::ReadAllText("C:\lab-agent\data\token.txt").Trim() }
Invoke-RestMethod http://192.168.56.1:8765/images -Headers $h | ConvertTo-Json -Depth 6
Invoke-RestMethod http://192.168.56.1:8765/host/metrics -Headers $h | ConvertTo-Json -Depth 4
```
Esperado: `status ok`; em `/images`, `snapshot_presente: true` e o conteúdo do `BASE-LINUX-v4.versao.txt`; métricas com RAM, CPU, disco e horário.

**6. Aceitação real T-VDI-01 (parte do agente).** Com o agente rodando e a VM base desligada:
```powershell
powershell -ExecutionPolicy Bypass -File .\tests\T-VDI-01-agente.ps1
```
Leva cerca de 2 minutos (90 s esperando o convidado iniciar). Esperado: todas as linhas `[OK]`, `RESULTADO: 18 de 18 verificacoes OK` e o arquivo `evidencias\T-VDI-01-agente-<data>.txt`. Ele apaga `lab-t01` no fim e confere que `BASE-LINUX-v1@base-v4` continua lá.
Se falhar no meio: `Invoke-RestMethod -Method Delete http://192.168.56.1:8765/instances/lab-t01 -Headers $h` limpa (inclusive clone pela metade).

**7. (Só quando o Debian for chamar o agente) Firewall,** em PowerShell **como Administrador**:
```powershell
powershell -ExecutionPolicy Bypass -File C:\lab-agent\firewall.ps1
```
Voltar atrás: `... firewall.ps1 -Remove`.

## API

Todas as rotas, menos `/health`, exigem `Authorization: Bearer <token>`. Respostas de erro: `{"erro": "<codigo>", "mensagem": "..."}`.

| Rota | O que faz |
|---|---|
| `GET /health` | `{"status":"ok","versao","horario"}` |
| `GET /host/metrics` | RAM livre/total, CPU %, disco C:, instâncias lab ligadas, limites, `origem` e `coletado_em` |
| `GET /images` | Imagem `BASE-LINUX-v1@base-v4`: existe, snapshots, conteúdo do arquivo de versão; perfis |
| `GET /instances` | Lista VMs `lab-*` registradas e pastas órfãs |
| `GET /instances/{nome}` | `estado`, `vmstate`, `provisionada`, `perfil`, `mac` (`08:00:27:ab:cd:ef`), `rede`, `memoria_mb`, `cpus` |
| `POST /instances` | Corpo `{"nome":"lab-...","perfil":"pequeno|medio"}`, cabeçalho opcional `Idempotency-Key`. 201 criada, 200 já existia igual |
| `POST /instances/{nome}/start` | Liga headless (recusa com 507 se faltar RAM: memória do perfil + `ram_reserve_mb`) |
| `POST /instances/{nome}/stop` | ACPI; depois de `stop_timeout_s` (60 s), poweroff. Campo `acao` diz o que aconteceu |
| `DELETE /instances/{nome}` | poweroff + `unregistervm --delete` + remove pasta órfã. Repetir devolve `removida:false` |

Estados devolvidos pelo agente: `desligada`, `ligada`, `iniciando`, `desligando`, `salva`, `pausada`, `abortada`, `incompleta` (clone registrado sem terminar a configuração) e `orfa` (pasta no disco sem VM registrada). "Ligada" não quer dizer "desktop pronto": a prontidão (IP pelo MAC no Kea + porta 3389) é do backend.

Códigos: 400 entrada inválida, 401 token, 403 origem não permitida, 404 não existe, 409 conflito (ocupado, perfil diferente, chave reusada com outro corpo, órfã), 413 corpo > 4 KB, 502 VBoxManage falhou (traz `stderr`), 504 timeout, 507 sem capacidade (limite de instâncias, disco ou RAM).

## Decisões (para os ADRs)

1. **Operações síncronas com timeout**, sem fila de tarefas no agente. Clone linkado leva segundos; o backend já tem `Task` com estados e só precisa esperar a resposta. Uma trava global serializa as operações de escrita (409 `ocupado` se esperar mais que `lock_wait_s`).
2. **Marcação de provisionamento por extradata** (`lab/provisioned=1`, `lab/profile`, `lab/created_at`), gravada por último. Sem ela a VM aparece como `incompleta`; um novo `POST` com o mesmo nome retoma a configuração e `DELETE` limpa. Pasta sem VM registrada aparece como `orfa`.
3. **Idempotência** pela `Idempotency-Key` (24 h, arquivo `data\idempotency.json`, mesma chave com corpo diferente = 409) e pelo nome (mesmo nome e perfil devolve a existente com 200).
4. **Clone com `--basefolder`** igual ao `vm_folder`, para a pasta ser previsível e o agente achar restos. Também `--nic3 none --nic4 none`, para garantir que só a rede interna "lab" fica ligada.
5. **Perfil `medio` sem acento** (nome usado em URL/JSON).
6. **`/health` sem token** (só informa versão e horário), mas ainda limitado à lista de clientes.
7. **`DELETE` idempotente**: devolve 200 com `removida:false` se não havia nada, para o backend poder repetir.
8. **Limites locais de segurança**: `max_instances` (2, pela RAM do host), `min_free_disk_gb` (15) e reserva de RAM ao ligar. A cota por usuário e a reserva transacional ficam no backend.
9. **HTTP sem TLS na rede host-only**, que só existe entre o host e as VMs; o token protege as operações. TLS é opcional (`ssl_certfile`/`ssl_keyfile`). Registre como risco aceito.
10. **Sem `guestproperty`**: a base não tem Guest Additions; o IP vem das concessões do Kea pelo MAC.
11. O agente roda como o usuário `pedro` (as VMs são registradas por usuário) e **nunca como administrador**.

## Debian: 3º adaptador host-only (documentação, não fazer ainda)

O Debian precisa de um IP fixo em `192.168.56.0/24` para alcançar `192.168.56.1:8765`. Usamos `192.168.56.10`, fora da faixa do DHCP do VirtualBox (`.101–.254`).

1. Desligue o Debian (`sudo poweroff`) e confira: `& $vbm showvminfo Debian --machinereadable | Select-String VMState` mostra `poweroff` (com `$vbm = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"`).
2. Veja o nome exato do adaptador: `& $vbm list hostonlyifs` (procure `IPAddress: 192.168.56.1`; normalmente `VirtualBox Host-Only Ethernet Adapter`).
3. `& $vbm modifyvm Debian --nic3 hostonly --hostonlyadapter3 "VirtualBox Host-Only Ethernet Adapter"`
4. Ligue o Debian. Em `ip -br link` deve aparecer uma interface nova (provavelmente `enp0s9`).
5. Descubra quem gerencia a rede: `ls /etc/network/interfaces.d/; nmcli -t general 2>/dev/null`. Com ifupdown:
   ```bash
   sudo tee /etc/network/interfaces.d/enp0s9 >/dev/null <<'EOF'
   auto enp0s9
   iface enp0s9 inet static
       address 192.168.56.10/24
   EOF
   sudo ifup enp0s9
   ```
   Sem `gateway` (a rota padrão continua no NAT). Com NetworkManager: `sudo nmcli con add type ethernet ifname enp0s9 con-name hostonly ipv4.method manual ipv4.addresses 192.168.56.10/24 ipv6.method disabled`.
6. No Windows, rode o passo 7 (firewall). No Debian: `curl -s http://192.168.56.1:8765/health` deve devolver `{"status":"ok",...}`.
7. O token vai para `/etc/console-n2.env` como `LAB_AGENT_TOKEN=...` (root 600), nunca no Git.

Voltar atrás: desligue o Debian e rode `& $vbm modifyvm Debian --nic3 none`; apague `/etc/network/interfaces.d/enp0s9` (ou `sudo nmcli con delete hostonly`).

## Problemas comuns

- **Muitos testes falham com `TypeError: get_logger() ...`**: uma dependência indireta foi atualizada (o `opentelemetry-api` 1.46 quebra o FastAPI 0.165.1). Todas as versões estão fixas em `requirements.txt`; não instale pacotes no `.venv` fora dele. Para refazer: `Remove-Item -Recurse -Force .\.venv` e `install.ps1 -Dev`. Exige Python 3.11 ou mais novo.

- **`error while attempting to bind on address ('192.168.56.1', 8765)`**: a interface host-only não está com esse IP. `Get-NetIPAddress -IPAddress 192.168.56.1` e `& $vbm list hostonlyifs`.
- **O Debian não alcança, mas o teste no Windows funciona**: firewall. Se você clicou em "Cancelar" no aviso do Windows, ele pode ter criado regras de **bloqueio** para `python.exe`, que vencem a liberação. `firewall.ps1` avisa; remova-as em "Windows Defender Firewall > Regras de Entrada".
- **`/instances` vazio mas a VM existe**: o agente está rodando com outro usuário do Windows. Rode como `pedro`.
- **`stop` sempre cai em poweroff**: o convidado ainda não tinha terminado de iniciar ou não trata ACPI. Para o teste, aumente `-BootWait`.
- **Auditoria**: `Get-Content C:\lab-agent\data\logs\audit.jsonl -Tail 20`. Cada requisição e cada chamada ao VBoxManage gera uma linha; o token nunca aparece.
