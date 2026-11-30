# My Agent

Agente de Retrieval-Augmented Generation (RAG) para consultar documentos PDF e DOCX com AWS Bedrock, Claude e PostgreSQL com pgvector. Ele transforma os arquivos em chunks estruturados, cria embeddings, persiste o resultado e recupera o contexto mais relevante antes de elaborar uma resposta.

## O que o agente faz hoje

- Recebe arquivos por uma API HTTP e oferece uma coleção padrão para indexação e consulta.
- Suporta CSV, DOCX, PDF, Markdown e planilhas Excel `.xls`, `.xlsx` e `.xlsm`.
- Preserva metadados estruturais fornecidos pelo conversor, como arquivo de origem, pagina e hierarquia de secoes.
- Agrupa unidades adjacentes da mesma secao e as divide em chunks configuraveis, com overlap em caracteres.
- Gera embeddings com Amazon Titan no AWS Bedrock e os armazena em PostgreSQL com a extensao pgvector.
- Substitui atomicamente os chunks de cada arquivo reindexado, evitando duplicatas para uma mesma origem.
- Recupera os chunks mais proximos de uma pergunta por distancia cosseno e tambem pode buscar chunks por titulo exato de secao.
- Envia o contexto recuperado ao Claude no Bedrock e permite que ele solicite a ferramenta de busca por secao durante a resposta.

## Componentes do pipeline

### Docling

[Docling](https://github.com/docling-project/docling) faz a conversao estruturada dos arquivos de entrada. Em [src/my_agent/loaders.py](src/my_agent/loaders.py), `DocumentConverter` recebe opcoes especificas para PDF e DOCX, enquanto `DoclingLoader`, da integracao `langchain-docling`, transforma a saida em documentos compatíveis com LangChain.

O resultado inclui `dl_meta`, usado pelo projeto para preservar a origem, a pagina e os titulos hierarquicos (`headings`). OCR fica desabilitado na configuracao atual; portanto, PDFs que sejam apenas imagens precisam de uma configuracao adicional para extrair texto.

### LangChain

LangChain define o formato comum `Document` usado em todas as etapas. Os carregadores retornam documentos, [src/my_agent/chunker.py](src/my_agent/chunker.py) enriquece seus metadados e usa `RecursiveCharacterTextSplitter` para produzir os chunks finais, e [src/my_agent/db_control.py](src/my_agent/db_control.py) os reconstrói ao consultar a base.

A interface `Embeddings` permite que o controle de banco permaneça independente do provedor. A aplicacao concreta e `BedrockEmbeddings`, de `langchain-aws`, criada no fluxo principal em [src/my_agent/my_rag.py](src/my_agent/my_rag.py) para gerar vetores com o modelo configurado no ambiente.

### SQLAlchemy

[SQLAlchemy](https://www.sqlalchemy.org/) e a camada ORM entre a aplicacao e o PostgreSQL. `EmbeddingRow`, em [src/my_agent/db_control.py](src/my_agent/db_control.py), mapeia a tabela `embeddings`: texto do chunk, vetor pgvector, metadados `JSONB`, modelo utilizado e a identidade/ordem da origem.

`EmbeddingDBControl` cria a engine a partir das configuracoes centralizadas, abre sessoes para gravar e consultar dados e faz a reindexacao de cada arquivo dentro de uma transacao. Na recuperacao vetorial, a expressao `embedding.cosine_distance(...)` do tipo `Vector` do pgvector ordena os registros pelo vetor mais proximo.

### Alembic

[Alembic](https://alembic.sqlalchemy.org/) versiona o schema do banco que o SQLAlchemy usa. [alembic/env.py](alembic/env.py) obtém a URL de conexao do mesmo `Settings` da aplicacao e usa `Base.metadata` para que `alembic revision --autogenerate` compare os modelos ORM com o banco.

As revisoes em [alembic/versions](alembic/versions) criam a tabela e adicionam identidade de origem e proprietário. Registros existentes permanecem sem proprietário e não ficam disponíveis pela API.

## API

Para subir API e banco juntos em containers, configure `.env` e execute:

```bash
docker compose --profile api up -d --build
```

O comando antigo `docker compose up -d` continua subindo somente o banco.
Veja [SETUP.md](SETUP.md#api-e-banco-com-docker-compose) para credenciais AWS,
migrações e persistência de arquivos antes de usar a API em container.

Para executar a API localmente:

1. Instale as dependencias com [uv](https://docs.astral.sh/uv/):

```bash
uv sync
```

2. Configure as credenciais AWS e as variaveis de ambiente. Consulte [SETUP.md](SETUP.md) para criar o `.env`, iniciar o PostgreSQL/pgvector e aplicar as migracoes.

```python
UPLOAD_DIR=data/uploads
MAX_UPLOAD_SIZE_BYTES=26214400
```

3. Inicie a API:

```bash
uv run uvicorn my_agent.api:app --reload
```

O Swagger interativo fica em `http://127.0.0.1:8000/docs`. Os endpoints principais são:

- `POST /api/v1/documents` — envia um arquivo no campo multipart `file` e o indexa.
- `GET /api/v1/documents` — lista arquivos indexados.
- `DELETE /api/v1/documents/{id}` — remove os chunks de um arquivo.
- `GET`, `PUT` e `DELETE /api/v1/instructions` — consultam, substituem ou
  removem a instrução persistente do usuário autenticado.
- `GET /api/v1/models` — catálogo de modelos e preços verificados.
- `POST /api/v1/query` — recebe `{"question": "...", "k": 7}` e retorna a resposta, fontes e custo estimado (ou incompleto). Aceita `model_id` opcional do catálogo.
- `POST /api/v1/query/stream` — recebe a mesma requisição e transmite eventos SSE com texto, fontes e custo.
- `GET /api/v1/health` — verifica a conexao com PostgreSQL/pgvector.

Exemplo de consulta:

```bash
curl -H "Authorization: Bearer $ACCESS_TOKEN" -F "file=@/path/to/document.csv" http://127.0.0.1:8000/api/v1/documents
curl -H "Authorization: Bearer $ACCESS_TOKEN" -H "Content-Type: application/json" \
  -d '{"question":"O que os documentos dizem sobre o tema?","k":7}' \
  http://127.0.0.1:8000/api/v1/query
```

Para perguntas de acompanhamento, o cliente pode enviar `history` com pares
anteriores de mensagens `user` e `assistant`. O servidor não armazena a
conversa. Os limites configuráveis são estimativas, não limites exatos do
tokenizador do modelo; consulte [Uso da API](docs/uso-api.md) para o formato,
comportamento e limitações.

Cada usuário pode salvar uma instrução adicional para suas consultas,
inclusive streaming; ela não é uma seleção de arquivos. A busca continua
usando todos os documentos do usuário e pode não recuperar os arquivos citados
na instrução. Consulte [Uso da API](docs/uso-api.md#instruções-do-usuário).

Configure Cognito e acesse a API por rede privada/proxy conforme [autenticação](docs/autenticacao.md). Os arquivos ficam em `UPLOAD_DIR/_api_owned`, fora do controle de versão. O limite padrão é 25 MiB. Upload e consultas podem exceder timeouts; a consulta com streaming requer proxy sem buffering.

`CHUNK_SIZE` e `CHUNK_OVERLAP` sao medidos em caracteres. O overlap deve ser menor que o tamanho do chunk.

4. Reindexar somente os arquivos configurados, preservando outras origens:

```bash
uv run src/my_agent/my_rag.py --reindex
```

5. Apagar **todos** os embeddings e reindexar arquivos locais:

```bash
uv run src/my_agent/my_rag.py --reset-and-index
```

`--reset-and-index` apaga **todos os embeddings**, inclusive os de todos os
usuários da API, antes de reindexar. Os arquivos de upload da API não são
reindexados nem removidos do disco. Use apenas como administrador consciente
da perda de dados; prefira `--reindex` para substituir somente origens locais.

6. Consultar a base atual:

```bash
uv run src/my_agent/my_rag.py
```

## Documentação

A documentação completa em português pode ser gerada localmente com Sphinx:

```bash
uv sync --group docs
uv run sphinx-build -b html docs docs/_build/html
```

Em seguida, abra `docs/_build/html/index.html`.