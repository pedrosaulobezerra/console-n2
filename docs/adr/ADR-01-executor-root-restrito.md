# ADR-01: Executores root restritos via sudoers de comando único

- Status: aceita · Data: 30/11/2026 (revista em 07/12/2026) · Commits: `ea835df`, `1528da9`, `ce0c864`, `2dc886e`, `8d61bfd`

## Contexto
O console precisa mudar zonas do BIND, a configuração do Kea, o nginx do gateway e serviços do systemd, tudo arquivos e ações de root. O enunciado proíbe rodar a aplicação como root, `sudo` irrestrito e campo livre que execute comando. A aplicação é web e recebe dados de usuários.

## Alternativas
1. Rodar o Flask como root: simples, mas qualquer falha na aplicação vira controle total do servidor.
2. Agente SSH (o console conecta por SSH como root e roda comandos): exige chave de root, mantém o shell como interface e depende do próprio SSH, que também é um serviço gerenciado.
3. Dar ao usuário técnico grupos e permissões de escrita em `/etc/bind`, `/etc/kea` etc.: espalha privilégio e não valida nada antes de aplicar.
4. **Executores pequenos, um por domínio, chamados por `sudo -n` com uma linha por executor no sudoers.**

## Escolha
Opção 4. Executores em `/usr/local/sbin`: `console-dns-apply`, `console-dhcp-apply`, `console-dhcp-read`, `console-gw-apply`, `console-gw-read`, `console-gw-chaves`, `console-svc`. O Flask roda como `consolesvc` (sem shell) e grava propostas no staging (`/var/lib/console-n2/staging`, consolesvc 750).

## Justificativa
- Cada executor revalida tudo por lista permitida (zonas, interface, serviços, ações, faixas numéricas), lê o staging sem seguir links, valida com a ferramenta do próprio serviço (`named-checkzone`, `kea-dhcp4 -t` como `_kea`, `nginx -t`, `sshd -t`, `postfix check`, `doveconf -n`), faz backup, aplica, confere o resultado e reverte sozinho se falhar.
- Nenhum texto do usuário chega a um shell: `subprocess.run([...])` com lista de argumentos; o Python dos executores roda com `-I`.
- O sudoers fica auditável numa leitura: `sudo -l -U consolesvc` mostra exatamente o que a aplicação pode fazer.
- Controlar o SSH pelo executor local não depende do canal SSH (requisito 5.3).

## Consequências
- (+) Uma falha no Flask dá, no máximo, o poder de pedir as operações permitidas, que ainda passam por validação.
- (+) O mesmo molde (tarefa → staging → executor → confirmação → versão) serviu para DNS, DHCP, gateway e serviços.
- (−) Cada domínio novo exige um executor e uma linha no sudoers, instalados como root (scripts `instalar_*_root.sh`).
- (−) Resta `hostnamectl set-hostname *` herdado da N1 (com validação RFC 1123 no backend); candidato a virar operação do `console-svc`.
