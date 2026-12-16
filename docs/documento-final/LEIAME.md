# Documento final N2 (LaTeX, abnTeX2)

- PDF compilado: `documento-final-n2.pdf` (124 páginas).
- Compilar: `latexmk -pdf main.tex` (TeX Live com texlive-publishers e texlive-lang-portuguese) ou subir a pasta no Overleaf (Overleaf usa a fonte newtx automaticamente; localmente, sem newtx, cai para TeX Gyre Termes).
- Estrutura: `main.tex` (capa, resumo, listas, siglas), `capitulos/01..22`, `figuras/` (diagramas em PDF gerados de `figuras/src/*.dot` e capturas do painel), `referencias.bib`.
- Texto em vermelho `[A preencher: ...]` marca o que ainda depende de informação do aluno (3 pontos: cap. 4, 5 e 14).
- Logo do IFCE: coloque `figuras/logo-ifce.png` e a capa passa a exibi-lo automaticamente.
