# Arquitetura

## Visão geral

```text
Cliente HTTP
    |
    v
FastAPI (src/my_agent/api.py)
    |-- ingestão --> Docling/carregadores --> chunks
    |-- embeddings ------------------------> AWS Bedrock
    |-- armazenamento ----------------------> PostgreSQL/pgvector
    `-- consulta ----------------------------> busca vetorial + Claude
```

Os fluxos são implementados principalmente por estes módulos:

| Módulo | Responsabilidade |
|---|---|
| `config.py` | Lê, valida e centraliza variáveis de ambiente |
| `api.py` | Define rotas FastAPI, upload, listagem, remoção e consulta |
| `auth.py` | Valida access tokens e vincula issuer e subject verificados |
| `ingestion.py` | Detecta formatos e cria documentos/chunks |
| `loaders.py` | Integra PDF e DOCX ao Docling |
| `chunker.py` | Agrupa unidades estruturais e aplica divisão com overlap |
| `db_control.py` | Mapeia SQLAlchemy, pgvector e operações de reindexação |
| `my_rag.py` | Conecta Bedrock, recuperação, agente e CLI |
| `tools/db_tools.py` | Implementa a ferramenta de busca por seção |

## Docling e LangChain

PDF e DOCX passam pelo `DocumentConverter` do Docling e pelo
`DoclingLoader` da integração LangChain. Os documentos usam metadados
`dl_meta`, como arquivo de origem, número de página e hierarquia `headings`.

Os CSVs, planilhas e Markdown não usam o Docling. Eles são convertidos
diretamente em objetos `langchain_core.documents.Document` e também passam pelo
mesmo chunker baseado em `RecursiveCharacterTextSplitter`.

## SQLAlchemy e pgvector

`EmbeddingDBControl` cria uma engine SQLAlchemy com o driver `psycopg`. A tabela
ORM usa `Vector(EMBEDDING_DIM)`, JSONB e uma restrição única por origem/chunk.

No modo vetorial, o vetor da pergunta é gerado por `BedrockEmbeddings` e
comparado por `embedding.cosine_distance(...)`.

## Alembic

As alterações do schema são versionadas em `alembic/versions`. O `env.py`
obtém a URL da configuração da aplicação e usa `Base.metadata` para detectar
mudanças no modelo durante a criação de novas revisões.

## AWS Bedrock

O boto3 cria o cliente de Bedrock Runtime. `BedrockEmbeddings` gera vetores;
`run_agent_loop` envia mensagens ao modelo Claude configurado e permite a
execução da ferramenta `search_by_sections`. A API mantém um runtime compartilhado
por meio de `lru_cache` e a dependência `Depends(get_runtime)`.

## Limites da implementação atual

- O isolamento SQL usa a identidade `(iss, sub)` validada; acesso direto ao
  banco e ao armazenamento precisa de controles próprios.
- Consultas e reindexação CLI comuns usam registros sem proprietário.
  A opção administrativa `--reset-and-index` apaga **todas** as linhas,
  inclusive as dos usuários da API.
- Upload, conversão, embedding e consulta executam na própria requisição.
- Não há fila ou worker assíncrono.
- PDF com OCR desativado pode não extrair texto de páginas compostas por imagem.
- O diretório de upload usa armazenamento local.
