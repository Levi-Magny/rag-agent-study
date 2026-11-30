# Banco e migrações

## Modelo armazenado

A tabela `embeddings` é mapeada pela classe `EmbeddingRow` em
`src/my_agent/db_control.py`. Cada linha contém:

- `id`: identificador UUID da linha;
- `source_id`: identidade estável da origem;
- `user_id`: par JSON compacto `[issuer, sub]` verificado; NULL para CLI;
- `owner_format`: marcador de versão do proprietário verificado;
- `chunk_index`: ordem do chunk dentro da origem;
- `chunk_content`: texto original do chunk;
- `embedding`: vetor pgvector com dimensão configurada;
- `metadata`: objeto JSONB com metadados do Docling ou dos carregadores;
- `model_used`: identificador do modelo de embeddings.

`source_id` e `chunk_index` têm restrição única. Isso permite substituir todos
os chunks de uma origem sem preservar índices antigos.

## Alembic

O código Alembic usa a mesma URL configurada em `Settings` e a metadata ORM para
autogeração. Os scripts existentes são:

- `c454d875ec54_create_embeddings_table`: cria a extensão `vector` e a tabela
  `embeddings`;
- `99d6bc53b244_add_embedding_source_identity`: adiciona `source_id`,
  `chunk_index`, índice e restrição única, e atribui identidades aos registros
  existentes.
- `a27e9e71b124_add_embedding_owner`: adiciona proprietário anulável e índice,
  sem atribuir registros existentes.
- `b462a41d9c31_add_owner_format`: acrescenta marcador anulável para distinguir
  identidades vinculadas a issuer das antigas identidades apenas por `sub`.
- `b098b02d3ec9_add_user_instructions`: cria a tabela de instruções
  persistentes, uma por identidade autenticada.

Antes do primeiro uso:

```bash
docker compose up -d pgvector
docker compose ps
```

Aguarde o serviço ficar `healthy` e execute:

```bash
uv run alembic upgrade head
```

Ao usar `docker compose --profile api up -d --build`, a API aplica as
migrações automaticamente após o banco ficar saudável e não inicia se elas
falharem. Faça backup antes de atualizar e evite migrações simultâneas por
várias réplicas. Para conferir falhas, use `docker compose --profile api logs api`.

Ao atualizar o projeto:

```bash
uv run alembic upgrade head
```

Para criar uma revisão após alterar o ORM:

```bash
uv run alembic revision --autogenerate -m "descrição da mudança"
uv run alembic upgrade head
```

Revise toda migração gerada antes de aplicá-la. Para desfazer uma revisão:

```bash
uv run alembic downgrade -1
```

A revisão de instruções recusa downgrade enquanto houver instruções salvas;
as revisões de proprietário recusam remoção enquanto houver linhas marcadas ou
com dono, respectivamente. Não resete o
banco para atualizar. Faça backup, aplique a migração e verifique
`uv run alembic current`. Dados antigos NULL e dados gravados anteriormente
com apenas `sub` não são visíveis pela API; não são atribuídos automaticamente.
Mesmo se o valor antigo coincidir com um identificador novo, falta o marcador
e o acesso é recusado. Para disponibilizá-los, um operador autorizado deve
decidir o dono e enviar novamente cada arquivo autenticado; registros antigos
continuam separados. Preserve backup e audite operações administrativas.

CLI consulta e substitui somente linhas NULL. **`--reset-and-index` apaga todas
as linhas, inclusive os documentos de todos os usuários da API**, antes de
reindexar. Não remove arquivos do disco. O reindex ignora
`UPLOAD_DIR/_api_owned`. Em colisão de caminho, a restrição única rejeita a
gravação ao invés de substituir dados de outro dono.

## Consultas e saúde

`EmbeddingDBControl` cria a engine SQLAlchemy e fornece:

- busca por distância cosseno;
- busca por títulos exatos em `section` ou `dl_meta.headings`;
- listagem e remoção de documentos;
- substituição transacional de uma origem;
- verificação da conexão e da extensão `vector`.

O endpoint `GET /api/v1/health` retorna indisponibilidade HTTP 503 quando o
PostgreSQL não está acessível ou a extensão não está instalada.
