# Named queries

Cada arquivo `.sql` desta pasta é uma *named query* (o mesmo conceito das Named
Queries do Ignition): SQL puro, com parâmetros nomeados no formato `%(nome)s`,
carregado e executado por `repair/services/queries.py`.

Regras para manter o SQL portável entre SQLite e PostgreSQL:

- `%` literal é escrito `%%` (o Python formata os parâmetros);
- datas chegam prontas do Python (início/fim do dia já no fuso da planta),
  então nenhuma função de data específica de banco é usada;
- listas (`IN (%(origins)s)`) são expandidas pelo runner, que também cria o
  parâmetro `<nome>_count` com o tamanho da lista;
- booleanos são comparados com `TRUE`/`FALSE`;
- colunas devolvidas em MAIÚSCULAS e conferidas contra `repair/data/contracts.json`.
