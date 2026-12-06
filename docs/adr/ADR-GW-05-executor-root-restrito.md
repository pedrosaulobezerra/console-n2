# ADR-GW-05: Configuração gerada do banco e aplicada por executor root restrito

- Status: aceita
- Data: 06/12/2026
- Contexto do projeto: serviço exclusivo Gateway de APIs (item 12), `docs/gateway-api.md`

## Contexto

O console roda como `consolesvc`, sem root. Mudar a configuração do nginx e do controlador exige root, e um erro não pode derrubar o gateway.

## Decisão

O banco do console é a fonte da verdade. Cada mudança gera um staging JSON em `/var/lib/console-n2/staging/` e chama `sudo -n /usr/local/sbin/console-gw-apply <tarefa>`, o **único** comando de escrita liberado no sudoers (mais o leitor `console-gw-read`). O executor confere dono, tamanho e campos por lista permitida, gera a configuração, roda `nginx -t`, troca os arquivos de forma atômica, recarrega o controlador e as réplicas uma de cada vez confirmando a versão, e **reverte sozinho** se algo falhar. O banco só grava a versão `c<N>` (imutável) se o servidor confirmar.

## Alternativas consideradas

- Dar ao console permissão de escrita nos arquivos do nginx: qualquer falha no console viraria root no gateway.
- Aplicar à mão pela linha de comando: sem auditoria nem papéis.

## Consequências

- T-GW-04: entrada inválida recusada sem gerar versão; staging fora da lista recusado; réplica falhando no meio reverte e o banco não muda; reload escalonado sem perder requisições.
- A reversão só responde depois que as réplicas confirmam a versão anterior (correção feita no commit 3).
