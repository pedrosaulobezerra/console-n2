# 4. Infraestrutura e máquinas virtuais

Dados levantados em 07/12/2026 com `diag-vbox.ps1` (Windows) e `diag-docs.sh` (Debian), ambos somente leitura.

## 4.1 Host físico e hipervisor

| Item | Valor |
|---|---|
| Sistema | Windows 11 Home Single Language |
| Processador | Intel Core i5-13420H (8 núcleos / 12 threads) |
| RAM | 15,7 GB |
| Disco C: | 399 GB usados, 77 GB livres |
| Hipervisor | Oracle VirtualBox 7.2.16 r174877 (`C:\Program Files\Oracle\VirtualBox\VBoxManage.exe`, fora do PATH) |
| Pasta das VMs | `C:\Users\pedro\VirtualBox VMs` |
| Agente do laboratório | `C:\lab-agent` (Python, FastAPI + uvicorn), escuta em `192.168.56.1:8765`; regra de firewall de entrada `lab-agent-8765` só para `192.168.56.10` |

## 4.2 Máquinas virtuais

| VM | Sistema | vCPU | RAM | Disco | Papel | Snapshots |
|---|---|---|---|---|---|---|
| `Debian` (hostname `servidor-debian`) | Debian GNU/Linux 13 (trixie), kernel 6.12.107 | 2 | 2560 MB | VDI dinâmico 20 GB (`/` 19 GB, 45% usado) | servidor gerenciado: serviços da base, BIND, Kea, gateway, console | `antes-dns-dhcp`, `dns-dhcp-ok` |
| `Ubuntu` (hostname `servidor-teste`) | Ubuntu 26.04 LTS (o tipo cadastrado no VirtualBox ainda diz 25.04, o que não afeta o convidado) | 2 | 2048 MB | VDI dinâmico 25 GB | cliente de teste: DHCP, DNS, navegador, Remmina, gerador de carga | `antes-dns-dhcp`, `dns-dhcp-ok` |
| `BASE-LINUX-v1` | Ubuntu Server 24.04 + Xfce + xrdp | 2 (o perfil do clone decide) | 2048 MB (idem) | VDI 20 GB, cadeia com SHA-256 em `infra/lab-base/BASE-LINUX-v4.versao.txt` | imagem-base desligada; só o snapshot `base-v4` é clonado | `antes-de-limpar`, `base-v1` … `base-v4` |
| `lab-<usuario>-<id>` | clone vinculado de `BASE-LINUX-v1@base-v4` | 1 ou 2 | 2048 ou 3072 MB | diferencial do clone | instância do laboratório criada pelo console | — |

A RAM do Debian é hoje 2,5 GB (era 4 GB em 02/12) e a do Ubuntu 2 GB (era 4 GB), o que deixa espaço no host para uma instância do laboratório. Uso medido no Debian em 07/12: 1,5 GB, com 0,95 GB disponíveis.

## 4.3 Redes, adaptadores e endereçamento

| Rede | Tipo VirtualBox | Sub-rede | Gateway / DHCP | Quem participa |
|---|---|---|---|---|
| NAT | `nat` | 10.0.2.0/24 | 10.0.2.2 (VirtualBox) | Debian (saída para atualizações) |
| `lab` | Rede interna (`intnet`) | 192.168.100.0/24 | sem gateway; **DHCP = Kea no Debian** (faixa .100–.150) | Debian, Ubuntu, clones do laboratório |
| host-only | `VirtualBox Host-Only Ethernet Adapter` | 192.168.56.0/24 | host 192.168.56.1; DHCP do VirtualBox ativo em .101–.254 (o Debian usa .10, fixo, fora da faixa) | Windows, Debian |

| Máquina | Interface | Adaptador | MAC | IP | Observação |
|---|---|---|---|---|---|
| Debian | `enp0s3` | nic1 NAT | `08:00:27:28:fa:c9` | 10.0.2.15/24 (DHCP do NAT) | rota padrão via 10.0.2.2 |
| Debian | `enp0s8` | nic2 intnet `lab` | `08:00:27:f0:7a:0f` | **192.168.100.10/24** fixo | DNS, DHCP, serviços, gateway, painel |
| Debian | `enp0s9` | nic3 host-only | `08:00:27:71:c5:b5` | **192.168.56.10/24** fixo | painel pelo Windows; chamadas ao agente |
| Ubuntu | `enp0s3` | nic1 intnet `lab` | `08:00:27:39:31:b3` | **192.168.100.20** (reserva no Kea) | perfil NM `lab-dhcp`; reversão `lab-static` |
| Windows | host-only | — | — | 192.168.56.1/24 | agente :8765 |
| Clone do lab | nic1 intnet `lab` | — | novo a cada clone (`08:00:27:…`) | dinâmico .100–.150 | o console descobre o IP pelo MAC nas concessões do Kea |
| BASE-LINUX-v1 | nic1 NAT / nic2 intnet | — | `08:00:27:48:53:12` / `08:00:27:2e:2f:e9` | — | desligada; o clone recebe MAC novo |

**Nomes internos (zona `empresa.test`, servidor 192.168.100.10):** `ns1`, `site`, `mail`, `console` → .10; `ubuntu` → .20; MX `@` → `mail`; reversa `100.168.192.in-addr.arpa` com PTR de .10 e .20. O BIND escuta em `127.0.0.1` e `192.168.100.10` e só faz recursão para a rede interna. O próprio Debian resolve nomes externos pelos servidores do NAT (`/etc/resolv.conf`).

## 4.4 Portas e regras de acesso

| Porta | Serviço | Escuta em | Quem acessa |
|---|---|---|---|
| 22/tcp | OpenSSH 10.0 | todas | administração (só chave funciona; o PAM do Debian recusa senha) |
| 21/tcp | vsftpd 3.0.5 | todas | backend (upload) e clientes FTP |
| 25/tcp | Postfix 3.10 | todas | envio SMTP |
| 110, 143, 993, 995/tcp | Dovecot 2.4 | todas | leitura IMAP/POP |
| 53/tcp+udp | BIND 9.20 | 127.0.0.1, 192.168.100.10 | rede `lab` |
| 67/udp | Kea DHCPv4 2.6.3 | 192.168.100.10 (`enp0s8`) | rede `lab` |
| 80/tcp | Apache 2.4 | todas | site "Avaliação Redes II" e `/arquivos/` |
| **443/tcp** | **painel do console** (nginx, réplica a) | 192.168.56.10, 192.168.100.10 | navegador do Windows e do Ubuntu |
| 8443, 8444/tcp | réplicas do gateway `gw-a`, `gw-b` (nginx 1.26 + njs) | 192.168.56.10, 192.168.100.10 | clientes da API |
| 5000/tcp | Flask (console) | **127.0.0.1** | só o nginx |
| 9101, 9102/tcp | API de serviços (2 instâncias) | 127.0.0.1 | só as réplicas |
| 9200/tcp | controlador do gateway | 127.0.0.1 | réplicas e console |
| 953/tcp | `rndc` | 127.0.0.1 | executor DNS |
| 8765/tcp | agente do laboratório | 192.168.56.1 (Windows) | só o Debian (firewall + lista `allowed_clients` + token) |
| 3389/tcp | xrdp nos clones | IP do clone | Ubuntu cliente (Remmina) e verificação de prontidão |

Também escutam no Debian, sem relação com o projeto e fora do console: Samba (139/445), CUPS (631, só local) e Avahi (5353/udp), vindos da instalação com ambiente gráfico. Não são gerenciados nem usados.

## 4.5 Topologia, fluxos e dependências

```mermaid
flowchart LR
  subgraph HOST["Host Windows 11 · 192.168.56.1"]
    NAV1["Navegador"]
    AG["lab-agent :8765<br/>FastAPI → VBoxManage"]
  end
  subgraph LAB["Rede interna lab · 192.168.100.0/24"]
    UB["Ubuntu cliente .20<br/>navegador, dig, Remmina, gerador"]
    CL["Clones lab-* .100–.150<br/>xrdp :3389"]
  end
  subgraph DEB["Debian · .10 (lab) · 192.168.56.10 (host-only)"]
    NG["nginx gw-a :443 painel<br/>gw-a :8443 / gw-b :8444"]
    FL["Flask console 127.0.0.1:5000<br/>usuário consolesvc"]
    EX["executores root<br/>/usr/local/sbin/console-*"]
    SVC["Apache :80 · vsftpd :21<br/>Postfix :25 · Dovecot :143<br/>OpenSSH :22"]
    DNS["BIND :53"]
    DHCP["Kea :67"]
    GW["controlador :9200<br/>API :9101/:9102"]
    DB[("SQLite<br/>console.db")]
  end
  NAV1 -- "HTTPS 443" --> NG
  UB -- "HTTPS 443 / 8443 / 8444" --> NG
  NG -- "HTTP local" --> FL
  NG -- "auth_request / proxy" --> GW
  FL --> DB
  FL -- "sudo -n (argv fixo)" --> EX
  EX --> DNS & DHCP & SVC & NG
  FL -- "HTTP + Bearer :8765" --> AG
  AG -- "clone, start, stop" --> CL
  UB -- "DNS 53 / DHCP 67" --> DNS & DHCP
  CL -- "DHCP 67" --> DHCP
  FL -- "SSH chave (personalização) / TCP 3389" --> CL
  UB -- "RDP 3389" --> CL
  FL -- "FTP 21 / SMTP 25 / IMAP 143" --> SVC
```

**Dependências entre serviços**

| Serviço | Depende de | Se faltar |
|---|---|---|
| Painel (443) | `console-gw@a` (nginx) e `console-n2` | sem painel; o Flask continua local em 127.0.0.1:5000 |
| Console (`console-n2`) | SQLite, `/etc/console-n2.env`, executores no sudoers | serviços continuam funcionando, só não são operados pelo painel |
| Laboratório | agente no Windows, Kea (IP pelo MAC), rede `lab`, imagem `base-v4` | aba mostra "agente inacessível"; nenhuma transição de estado é inventada |
| Clientes da rede `lab` | Kea (endereço), BIND (nomes) | o Ubuntu pode voltar ao perfil `lab-static` |
| Gateway | `console-gw-ctl` (cota) e `console-gw-api@9101/9102` | sem controlador → modo degradado; sem uma instância da API → failover para a outra |
| E-mail pelo console | Postfix + Dovecot + senhas em `/etc/console-n2.env` | envio/leitura retornam erro, o resto do painel segue |

## 4.6 Migração do cliente para DHCP, DNS interno e reversão

Executado no **Ubuntu**, usuário `vboxuser`, com `sudo`:

1. Antes: perfil `lab-static` (192.168.100.20 fixo). A reserva `08:00:27:39:31:b3 → 192.168.100.20` já existe no Kea (aba DHCP).
2. Migrar: `sudo nmcli con up lab-dhcp`.
3. Conferir: `ip -br addr` → `192.168.100.20/24`; `resolvectl status enp0s3` → `DNS Servers: 192.168.100.10`, `DNS Domain: empresa.test`; `getent hosts site.empresa.test` → `192.168.100.10` (evidência `evidencias/T-DHCP-cliente.txt`).
4. Reverter: `sudo nmcli con up lab-static` → volta ao IP fixo e ao DNS configurado à mão, sem depender do Kea.

## 4.7 Preservado, alterado e acrescentado desde a N1

| Tipo | Item |
|---|---|
| **Preservado** | Apache e o site "Avaliação Redes II"; vsftpd com `local_root=/srv/portal` e `/srv/portal/arquivos` (dono `ftpuser:www-data`, 755); Postfix/Dovecot com as contas de teste; OpenSSH; login e Visão geral do console |
| **Alterado** | console passou a rodar como `consolesvc` (antes `pedro`) e a escutar só em 127.0.0.1:5000 atrás do HTTPS (antes 0.0.0.0:5000 em HTTP); Ubuntu de IP fixo para DHCP com reserva; RAM do Debian 4 GB → 2,5 GB e do Ubuntu 4 GB → 2 GB; `MaxAuthTries`, `max_clients`, `message_size_limit` e `mail_max_userip_connections` passaram a ser geridos pelo console (drop-ins) |
| **Acrescentado** | BIND 9 (zonas `empresa.test` e reversa); Kea DHCPv4 na `enp0s8`; 3º adaptador host-only do Debian (`enp0s9`, 192.168.56.10) para o agente e o painel; nginx com 2 réplicas, controlador e API do gateway; executores `console-dns-apply`, `console-dhcp-apply`, `console-dhcp-read`, `console-gw-apply`, `console-gw-read`, `console-gw-chaves`, `console-svc`; VM `BASE-LINUX-v1` e agente no Windows; usuários técnicos `consolesvc`, `gwapi`, `gwctl` |

## 4.8 Recriação das VMs

Todos os comandos em **PowerShell no Windows, usuário `pedro`** (sem administrador), salvo indicação. `$vb = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"`.

**Debian (servidor)**
1. Criar a VM com o ISO do Debian 13 (netinst, `debian-13.x-amd64-netinst.iso`, de `https://www.debian.org/distrib/`, conferindo o `SHA256SUMS` da mesma pasta):
   ```powershell
   & $vb createvm --name Debian --ostype Debian_64 --register
   & $vb modifyvm Debian --memory 2560 --cpus 2 --nic1 nat --nic2 intnet --intnet2 lab --nic3 hostonly --hostonlyadapter3 "VirtualBox Host-Only Ethernet Adapter"
   & $vb createmedium disk --filename "C:\Users\pedro\VirtualBox VMs\Debian\Debian.vdi" --size 20480
   & $vb storagectl Debian --name SATA --add sata
   & $vb storageattach Debian --storagectl SATA --port 0 --device 0 --type hdd --medium "C:\Users\pedro\VirtualBox VMs\Debian\Debian.vdi"
   ```
2. Instalar o Debian (hostname `servidor-debian`, usuário `pedro` com sudo). No Debian, fixar `enp0s8` = 192.168.100.10/24 e `enp0s9` = 192.168.56.10/24 sem gateway (`/etc/network/interfaces` ou NetworkManager).
3. Instalar os pacotes: `sudo apt install apache2 vsftpd postfix dovecot-imapd dovecot-pop3d openssh-server bind9 kea-dhcp4-server nginx libnginx-mod-http-js python3-venv git sqlite3`.
4. Aplicar as configurações versionadas: `infra/bind/*` em `/etc/bind/`, `infra/kea/kea-dhcp4.conf` em `/etc/kea/` e seguir [10-implantacao.md](10-implantacao.md) para o console e o gateway.

**Ubuntu (cliente)**
1. `& $vb createvm --name Ubuntu --ostype Ubuntu_64 --register`; `& $vb modifyvm Ubuntu --memory 2048 --cpus 2 --nic1 intnet --intnet1 lab --macaddress1 0800273931B3`. O MAC fixo mantém a reserva do Kea.
2. Instalar o Ubuntu Desktop 26.04 LTS; criar os perfis `lab-dhcp` (`nmcli con add type ethernet ifname enp0s3 con-name lab-dhcp ipv4.method auto`) e `lab-static` (`ipv4.method manual ipv4.addresses 192.168.100.20/24 ipv4.dns 192.168.100.10 ipv4.dns-search empresa.test`).
3. Instalar `remmina` e `dnsutils` (o cliente não tem Internet: instalar antes de mudar para a rede `lab`, ou usar um adaptador NAT temporário).

**BASE-LINUX-v1 (imagem do laboratório)**: receita em `infra/lab-base/`. ISO do Ubuntu Server 24.04 LTS em `C:\lab-vdi\iso` (de `https://releases.ubuntu.com/24.04/`, conferindo `SHA256SUMS`) → `01-criar-base.ps1` (instalação desatendida, pede a senha do `labadmin`) → no convidado, `02-preparar-desktop.sh` (Xfce + xrdp), `03-preparar-clonagem.sh` (`lab-personalize`, limpeza de identidade), `04`/`05`/`06-base-v*.sh` (chaves de host no 1º boot) → snapshot `base-v4` → registrar a cadeia e o SHA-256 no arquivo `.versao.txt`. Discos de VM nunca entram no Git.

**Agente**: copiar `infra/lab-agent` para `C:\lab-agent`, `install.ps1`, `run.ps1` e, como Administrador, `firewall.ps1` (passo a passo em `infra/lab-agent/README.md`).
