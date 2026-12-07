# Roteiro da apresentação (10 minutos) e plano B

Apresentação em 16/12/2026. O painel é aberto no Windows (`https://192.168.56.10/`) e o Ubuntu cliente fica numa segunda janela. Nenhuma senha, token ou chave aparece na tela: logins são digitados com a tela do projetor congelada ou já feitos antes.

## 1. Roteiro cronometrado

| Tempo | Bloco | O que mostrar | O que dizer (essência) | Se der errado |
|---|---|---|---|---|
| 0:00–1:00 | Problema e proposta | README (seção Problema) | Servidor administrado por SSH como root, sem validação nem histórico. O console centraliza tudo com perfil, validação, verificação depois de aplicar, versão restaurável e auditoria, e a aplicação não roda como root. | — |
| 1:00–2:00 | Arquitetura | diagrama do README | nginx com HTTPS → Flask como `consolesvc` → executores de comando único no sudoers com `argv` validado. Laboratório pelo agente do Windows, gateway com 2 réplicas e controlador. | — |
| 2:00–3:00 | Acesso e perfis | painel já logado como Admin; aba Usuários; aba Visão geral com selo de coleta | Perfis no backend, CSRF, expiração 30 min/8 h, 5 falhas em 10 min → 429 (provado no T-BASE-final L1). Dados desatualizados ficam marcados. | prints de `T-SEG-02` e `T-BASE-final` |
| 3:00–4:00 | Serviços da base | aba Serviços: estado e saúde dos 5; reiniciar o Apache; logs com filtro; versões de uma configuração | A tarefa só fica "concluída" quando estado e saúde confirmam. Valor fora da faixa → 422. SSH parado arma recuperação em 10 min. | `T-SVC-01` 9/9 |
| 4:00–5:30 | **Incremento 1: DNS** | aba DNS: criar `demo` A 192.168.100.61; no Ubuntu `dig +short demo.empresa.test`; mostrar versões; remover | A zona passa por `named-checkzone` antes de aplicar; inválida nunca substitui a válida (T-DNS-02). Cada mudança gera versão restaurável. | `T-DNS-02`, `T-BASE-final` D1–D3 |
| 5:30–6:30 | **Incremento 2: DHCP** | aba DHCP: concessões reais do Kea; reservas; tentar reservar o IP do Ubuntu para outro MAC → 409 | Reserva ≠ concessão: o cliente só muda ao renovar (T-DHCP-02 7/7: .20 → .21 → .20). | `T-DHCP-02` |
| 6:30–8:00 | **Incremento 3: Laboratório** | aba Laboratórios: a instância **pré-criada** já `disponivel`; abrir o desktop pelo Remmina no Ubuntu; tentar pedir outra → recusa por cota (409) ou capacidade (507) | Admissão reserva capacidade antes de criar a VM; só fica disponível com IP no Kea e RDP respondendo (88 s medidos); reinício do console no meio retoma sem VM duplicada (T-VDI-04). | plano B §3 |
| 8:00–9:00 | **Incremento 4: Gateway** | aba Gateway: réplicas a/b, consumidores, contadores e log; resultados do experimento | Cota global somada entre réplicas; controlador parado → modo degradado sem 5xx e sem passar do limite; p95 ≤ 2 ms até 200 req/s; 700 req/s sustentáveis. | `T-GW-07`, `T-GW-08`, `T-GW-EXP` |
| 9:00–10:00 | Auditoria e engenharia | aba Auditoria (as ações feitas agora aparecem); GitHub: tag, `docs/03-rastreabilidade.md`, `evidencias/` | Cada requisito liga componente, teste, evidência e commit. 106 testes automatizados, T-DEP reproduz do zero (12/12), T-BASE-final 12/12. Limitações estão explícitas no README. | — |

Reserva de tempo: cada bloco tem ~10 s de folga. Se atrasar mais de 30 s até o Laboratório, pule o reinício do Apache e só mostre os estados.

## 2. Preparação

**Na véspera (15/12)**
1. Tirar snapshot das VMs Debian e Ubuntu (`pre-apresentacao`).
2. Rodar `tests/T-BASE-final.py` e conferir 12/12. Faça isso pelo menos 10 min antes de qualquer demonstração de login pelo IP 192.168.100.10, porque o passo L1 bloqueia esse IP por 10 min.
3. Gravar um vídeo de 10 min do roteiro inteiro (plano C).
4. Conferir que o registro `demo` não existe na zona e que a reserva do Ubuntu está em .20.

**No dia, 30 min antes**
1. Ligar o host na tomada, fechar programas pesados (o laboratório depende da RAM livre).
2. Subir Debian e Ubuntu, iniciar o agente do laboratório no Windows.
3. Conferir na aba Serviços os 5 serviços ativos e saudáveis, e no Gateway as 2 réplicas.
4. Criar a instância do laboratório (perfil `pequeno`) e esperar `disponivel`. Testar o Remmina uma vez.
5. Logar como Admin no painel (sem projetar), abrir as abas na ordem do roteiro e o terminal do Ubuntu.
6. Abrir no navegador, em abas separadas: README do GitHub, `docs/03-rastreabilidade.md`, pasta `evidencias/`.

## 3. Plano B

| Falha | Sinal | Ação imediata (≤ 30 s) |
|---|---|---|
| Instância do laboratório não fica pronta | presa em `iniciando` | mostrar o histórico de estados da instância e a evidência `T-VDI-02`/`T-VDI-04`; seguir o roteiro |
| Remmina não abre o desktop | erro de conexão RDP | mostrar o estado `disponivel` com IP e porta conferidos e o print do T-VDI-02 |
| Ubuntu não resolve o nome | `dig` vazio | `dig @192.168.100.10 demo.empresa.test` direto no servidor; depois `resolvectl flush-caches` |
| Painel não abre | navegador sem resposta | no Debian: `systemctl is-active console-n2 nginx`; `sudo systemctl restart console-n2` (sobe em ~3 s) |
| Login recusado com 429 | "muitas tentativas" | é o limite funcionando: usar a sessão já aberta (o limite vale por usuário e por IP por 10 min); por isso o login é feito antes de começar |
| Gateway sem resposta | réplicas em vermelho | mostrar o modo degradado e os resultados de `T-GW-08` e do experimento |
| VM ou host trava | sem resposta | voltar o snapshot `pre-apresentacao`; enquanto isso, passar o vídeo gravado (plano C) |
| Tudo indisponível | — | vídeo gravado + repositório no GitHub com docs e evidências |

## 4. Ensaio (14–15/12)

Cronometrar cada bloco duas vezes e anotar:

| Bloco | Meta | Ensaio 1 | Ensaio 2 | Ajuste |
|---|---|---|---|---|
| Problema e proposta | 1:00 | | | |
| Arquitetura | 1:00 | | | |
| Acesso e perfis | 1:00 | | | |
| Serviços da base | 1:00 | | | |
| DNS | 1:30 | | | |
| DHCP | 1:00 | | | |
| Laboratório | 1:30 | | | |
| Gateway | 1:00 | | | |
| Auditoria e engenharia | 1:00 | | | |
| **Total** | **10:00** | | | |

Depois do ensaio aprovado, criar e publicar a tag da versão avaliada (Debian, `pedro`, em `/opt/console-n2`):

```bash
git status --short                      # vazio
git tag -a entrega-final-n2 -m "Versao avaliada da N2 (apresentacao 16/12/2026)"
git push origin entrega-final-n2
git rev-parse --short entrega-final-n2  # anotar o hash no README, se quiser
```
