# ADR-04: Provisionamento por clone vinculado de snapshot e prontidão verificada

- Status: aceita · Data: 05/12/2026 · Commits: `7587caa`, `7a445b2` · Ver também ADR-L1 a L5 em `docs/laboratorio-virtual.md`

## Contexto
Cada pedido precisa virar uma VM nova, com identidade própria, em poucos minutos, num host com ~77 GB livres e 15,7 GB de RAM. "VM ligada" no VirtualBox chega cerca de 80 s antes de o desktop estar pronto.

## Alternativas
1. Clone completo da imagem (`clonevm --mode all`): 20 GB e minutos de cópia por instância.
2. Instalação desatendida a cada pedido (`VBoxManage unattended`): 10–20 min por instância.
3. **Clone vinculado (`clonevm --snapshot base-v4 --options link`) de uma imagem-base desligada e versionada, personalizado no primeiro boot.**

## Escolha
Opção 3. A imagem `BASE-LINUX-v1@base-v4` (Ubuntu Server 24.04 + Xfce + xrdp) tem receita em `infra/lab-base/` e cadeia de discos com SHA-256 em `BASE-LINUX-v4.versao.txt`. O clone ganha MAC novo, entra na rede `lab`, recebe IP do Kea e é personalizado por SSH com chave dedicada (`sudo lab-personalize <nome>`: hostname, senha nova pelo stdin e chaves de host novas; o `machine-id` é zerado na base e gerado no 1º boot de cada clone). Só é `disponivel` com concessão ativa do Kea para o MAC **e** duas conexões TCP seguidas à 3389.

## Justificativa
- O clone vinculado fica pronto em cerca de 3 s e ocupa só o diferencial.
- A imagem versionada é o catálogo: nova versão = novo snapshot + nova linha em `lab_image`; as instâncias antigas continuam presas ao snapshot antigo.
- A prontidão verificada evita entregar dados de conexão de um desktop que ainda não existe (T-VDI-02: 88 s do pedido ao desktop pronto).

## Consequências
- (+) Rápido, barato em disco, reproduzível pela receita.
- (−) A base não pode ser apagada nem ter o snapshot removido enquanto houver clones (o agente confere `snapshot_presente`).
- (−) A chave de host do clone é aceita na primeira conexão (`accept-new`, um `known_hosts` por instância); risco aceito numa rede interna sem saída (ADR-L5).
