# Disponibilidade de bilhetes

Relatório de disponibilidade por zona para espetáculos da Ticketline.

```
python3 ticketline_check.py              # verifica os URLs de eventos.txt
python3 ticketline_check.py URL [URL...] # verifica só estes URLs
```

- `eventos.txt`: um URL por linha (página de evento ou de sessão da Ticketline). Linhas com `#` são ignoradas.
- Preços mostrados = valor facial (sem a taxa da Ticketline).
- Exit code: 0 = há lugares; 1 = tudo esgotado; 2 = erro ou URL não suportado.
- Sem dependências (só Python 3).

Blueticket não é suportado: as páginas estão atrás de uma fila Queue-it.

## Execução diária (GitHub Actions)

O workflow `.github/workflows/disponibilidade.yml` corre todos os dias às 09:34 UTC
e grava o resultado em `relatorio.md` (também visível no resumo de cada execução, no separador *Actions*).
Para correr à mão: *Actions* → *Disponibilidade de bilhetes* → *Run workflow*.
Se o script falhar (erro ou a Ticketline mudou a página), a execução fica a vermelho e o GitHub envia email.
