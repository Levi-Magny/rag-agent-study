# Configuração

As configurações são validadas por `Settings` em `src/my_agent/config.py`.
Valores são lidos do ambiente e de `.env`, por meio de Pydantic Settings.

## Autenticação Cognito

| Variável | Padrão | Uso |
|---|---|---|
| `COGNITO_ISSUER` | vazio | Issuer HTTPS exato do user pool |
| `COGNITO_CLIENT_ID` | vazio | ID do app client público |
| `COGNITO_AUDIENCE` | não definido | Exige `aud` correspondente quando definido |

Sem issuer e client ID válidos, as rotas de dados permanecem fechadas.
Se audience não estiver definido, tokens com `aud` são rejeitados.
Consulte [autenticação](autenticacao.md).

## AWS Bedrock

| Variável | Padrão | Uso |
|---|---|---|
| `AWS_PROFILE` | vazio | Perfil boto3 opcional |
| `AWS_REGION` | `us-east-1` | Região dos serviços Bedrock |
| `BEDROCK_MODEL_ID` | modelo Claude Haiku configurado | Modelo usado para respostas |
| `EMBEDDING_MODEL_ID` | `amazon.titan-embed-text-v2:0` | Modelo usado para embeddings |
| `EMBEDDING_DIM` | `1024` | Dimensão dos vetores no banco |

Configure `AWS_PROFILE` ou credenciais AWS equivalentes disponíveis ao boto3.
No Compose, credenciais temporárias podem ser passadas pelo ambiente ou `.env`;
perfis locais exigem a montagem opcional descrita em
{doc}`instalacao`.
`BEDROCK_MODEL_ID` continua sendo o padrão; a API e a CLI permitem escolher um
perfil do catálogo por consulta. O preço só é calculado quando região, modelos
e contagens forem conhecidos. Consulte [modelos e custos](uso-api.md#modelos-e-preços).
Se alterar `EMBEDDING_DIM`, ele precisa coincidir com o modelo escolhido e o
tipo `Vector` da tabela.

## Divisão em chunks

| Variável | Padrão | Uso |
|---|---|---|
| `CHUNK_SIZE` | `2000` | Tamanho máximo, em caracteres |
| `CHUNK_OVERLAP` | `300` | Sobreposição, em caracteres |

`CHUNK_OVERLAP` precisa ser menor que `CHUNK_SIZE`. Os valores são usados tanto
pela API quanto pelos comandos de reindexação.

## Conversa e contexto

| Variável | Padrão | Uso |
|---|---|---|
| `HISTORY_TOKEN_BUDGET` | `2048` | Estimativa máxima do histórico retido |
| `CONTEXT_TOKEN_BUDGET` | `12000` | Estimativa compartilhada para chunks iniciais e resultados de ferramentas |

Ambos aceitam inteiros não negativos; zero desativa o respectivo conteúdo
(avisos de ferramentas ainda podem ser enviados). A estimativa usa bytes UTF-8,
não tokens reais, e não limita o prompt completo. Veja [Uso da API](uso-api.md)
para exemplos, contabilidade, logs e limitações.

## Uploads

| Variável | Padrão | Uso |
|---|---|---|
| `UPLOAD_DIR` | `data/uploads` | Diretório de arquivos armazenados pela API |
| `MAX_UPLOAD_SIZE_BYTES` | `26214400` | Limite por arquivo (25 MiB) |

Uploads bem-sucedidos são armazenados em `_api_owned` e subdiretórios com UUID. Os arquivos
devem ser mantidos fora do controle de versão.
No Compose, `UPLOAD_DIR` identifica o diretório no host montado em
`/app/data/uploads`; consulte {doc}`instalacao`
antes de alternar entre execução local e em container.

## PostgreSQL

| Variável | Padrão | Uso |
|---|---|---|
| `POSTGRES_USER` | `rag_user` | Usuário do banco |
| `POSTGRES_PASSWORD` | `rag_password` | Senha do banco |
| `POSTGRES_HOST` | `localhost` | Host da aplicação |
| `POSTGRES_PORT` | `5432` | Porta publicada |
| `POSTGRES_DB` | `rag_db` | Nome do banco |

A aplicação monta uma URL SQLAlchemy compatível com psycopg:

```text
postgresql+psycopg://USUARIO:SENHA@HOST:PORTA/BANCO
```

No serviço Compose `api`, host e porta internos são fixados como
`pgvector:5432`. `POSTGRES_PORT` configura apenas a porta publicada no host.
