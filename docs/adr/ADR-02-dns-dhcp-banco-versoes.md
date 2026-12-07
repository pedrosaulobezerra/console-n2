# ADR-02: DNS e DHCP com banco como fonte, configuração gerada inteira e versões com snapshot

- Status: aceita · Data: 30/11/2026 · Commits: `dd897b1`, `ce0c864`

## Contexto
Registros DNS e reservas DHCP mudam com frequência e por mais de uma pessoa. Uma zona ou um `kea-dhcp4.conf` inválido derruba a resolução ou a distribuição de endereços da rede `lab` inteira. O enunciado pede validação, restauração e que configuração inválida nunca substitua a válida.

## Alternativas
1. Editar o arquivo em produção linha a linha (inserir/apagar o registro no texto da zona).
2. Atualização dinâmica: `nsupdate` (DDNS) no BIND e `kea-ctrl-agent`/hooks de reservas no Kea.
3. **Banco como fonte: o console guarda registros e reservas, gera o arquivo inteiro a cada mudança, valida, aplica e guarda o arquivo aplicado como versão.**

## Escolha
Opção 3, para os dois serviços. O banco só muda **depois** de o serviço confirmar (SOA servido com o serial novo; log `DHCP4_CONFIG_COMPLETE` + `DHCP4_STARTED` + soquete :67). Cada aplicação gera uma linha em `config_version` com o conteúdo e o snapshot dos registros. Restaurar = aplicar o snapshot antigo pelo mesmo caminho, criando versão nova.

## Justificativa
- Gerar inteiro evita estados intermediários e edição frágil de texto; a validação vê o arquivo exato que vai rodar.
- DDNS deixaria a zona com journal (`.jnl`) e conteúdo que não está em nenhum arquivo legível; o hook de reservas do Kea (`host_cmds`) não está no pacote do Debian e exigiria banco de reservas separado.
- Restaurar pelo mesmo caminho testa a versão antiga com o validador atual e mantém o histórico linear.
- Concessões **não** entram no banco: são do Kea e são só lidas (reserva ≠ concessão).

## Consequências
- (+) Arquivo servido = última versão aplicada; diferença entre versões é legível.
- (+) Falha no meio: o arquivo antigo continua servido e o banco não muda; tempo esgotado vira `desconhecido` e reconcilia pelo serial.
- (−) Cada mudança recarrega a zona ou reinicia o Kea (≈ 1–3 s). Aceitável no volume do laboratório.
- (−) Mudança manual direta no arquivo é sobrescrita na próxima aplicação pelo console; o manual operacional manda alterar só pelo painel.
- (−) Validar o Kea como root falha por causa do AppArmor e das permissões de `/etc/kea` (`_kea:_kea 750`); por isso a validação roda como `_kea` (`runuser -u _kea -- kea-dhcp4 -t`).
