# Disponibilidade de bilhetes

Relatório de disponibilidade por zona para espetáculos da Ticketline.

```
python3 ticketline_check.py              # verifica os URLs de eventos.txt
python3 ticketline_check.py --no-save    # mostra a variação sem gravar o histórico
```

- `eventos.txt`: um URL por linha (página de evento ou de sessão da Ticketline). Linhas com `#` são ignoradas.
  Opcional: `URL | Nome curto` para dar nome ao espetáculo no relatório.
- `historico.json`: números de cada relatório (últimos 60), usados para mostrar a variação `(+n)`/`(−n)` face ao anterior.
- Preços mostrados = valor facial (sem a taxa da Ticketline).
- Exit code: 0 = há lugares; 1 = tudo esgotado; 2 = erro ou URL não suportado.
- Sem dependências (só Python 3).

Blueticket não é suportado: as páginas estão atrás de uma fila Queue-it.

## Histórico na nuvem

As tarefas agendadas não podem fazer push para o GitHub, por isso o histórico vive na base de dados
da página "Histórico de bilhetes" (https://claude.ai/artifact/R9gHcCz5ibhM97AEbogsfS), coleção `relatorios`.
Cada execução: lê o relatório mais recente para `anterior.json`, corre o script e grava `ultimo.json`
como novo documento (id = linha `DOC_ID:` da saída).

## BOL (www.bol.pt)

Usa o link da página "Escolha do Sector" (`/Comprar/Bilhetes/<evento>/<sessão>/Sectores`). O script conta os
lugares livres no mapa de cada sector; sectores sem mapa (plateia em pé, alguns balcões) só dizem
"disponível" ou "esgotado". Zonas de camarotes e de mobilidade condicionada são ignoradas (EXCLUDE_ZONES_RE no script). No resumo, espetáculos com mais de 4 zonas aparecem como total de lugares contados.

## SL Benfica (www.slbenfica.pt)

A compra está atrás de uma fila Queue-it, que não é contornada. O script lê só a lista pública
https://www.slbenfica.pt/pt-pt/bilhetes e indica o estado do jogo: "bilhetes à venda", "esgotado",
"exclusivo a sócios…", "mercado secundário" (só revenda de lugares libertados por sócios, que não se vê sem passar a fila), ou "sem botão de compra" (os jogos esgotados deixam de ter o botão). Sem números.
