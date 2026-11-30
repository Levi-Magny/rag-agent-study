# Instalação

## Pré-requisitos

- Python 3.11 ou superior.
- [`uv`](https://docs.astral.sh/uv/) para ambiente e comandos.
- Docker com Docker Compose para o PostgreSQL com pgvector.
- Credenciais AWS com acesso aos modelos Bedrock configurados.

## Instalação local

Na raiz do repositório:

```bash
uv sync
test -e .env || cp .env.example .env
```

Revise o `.env` antes de continuar. O arquivo versionado `.env.example` contém
os valores de desenvolvimento; não coloque credenciais em arquivos versionados.

## Banco PostgreSQL

O Compose inicia o serviço `pgvector` com a imagem
`pgvector/pgvector:pg16`, persistência no volume `pgvector_data` e porta 5432
por padrão:

```bash
docker compose up -d pgvector
docker compose ps
```

Espere o serviço ficar `healthy` e aplique as migrações:

```bash
uv run alembic upgrade head
```

Com usuário e banco padrão, confirme a extensão:

```bash
docker exec rag-pgvector psql -U rag_user -d rag_db \
  -c "SELECT extname FROM pg_extension;"
```

Se alterou `POSTGRES_USER` ou `POSTGRES_DB`, use os valores configurados no
comando. A inicialização cria a extensão `vector`. Consulte
{doc}`banco-migracoes` para os detalhes das revisões Alembic.

## Iniciar a aplicação

```bash
uv run uvicorn my_agent.api:app --reload
```

A documentação interativa fica em `http://127.0.0.1:8000/docs` e a especificação
OpenAPI em `http://127.0.0.1:8000/openapi.json`.

## API e banco em containers

Com Docker Compose 2.24+, revise `.env` e inicie ambos:

```bash
docker compose --profile api up -d --build
docker compose --profile api logs api
```

A API estará em `http://127.0.0.1:8000/docs`; ela aguarda o banco e aplica as
migrações antes de aceitar requisições. O comando sem perfil continua subindo
apenas o banco. O build pode usar vários gigabytes. Configure Cognito e
credenciais Bedrock antes de usar as rotas; o `.env` não entra na imagem.

O diretório `UPLOAD_DIR` do host é montado no container e os dados do banco
permanecem no volume `pgvector_data`. A porta interna do banco é sempre 5432,
mesmo que a porta publicada no host seja diferente. `API_PORT` altera a porta
da API publicada em localhost. `UPLOAD_DIR` pode ser um caminho absoluto ou
relativo à raiz do projeto; mantenha-o protegido, gravável e fora do Git.
Faça backup do banco e dos uploads em conjunto. O banco registra caminhos
absolutos: alternar entre API local e container pode impedir a exclusão de
arquivos antigos. Planeje uma migração antes de alternar.

Credenciais temporárias `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` e
`AWS_SESSION_TOKEN` podem ser exportadas no shell ou definidas no `.env`.
Recrie o serviço após renová-las. Para montar o perfil do host somente para
leitura, configure `AWS_PROFILE`, autentique-se no host e execute:

```bash
docker compose -f docker-compose.yml -f docker-compose.aws.yml --profile api up -d --build
```

O arquivo adicional monta `~/.aws`; `AWS_SHARED_CREDENTIALS_DIR` aponta para
outra pasta existente. Perfis com ferramentas ou arquivos externos ao diretório
podem não funcionar. Veja `SETUP.md` na raiz para mais detalhes.

## Gerar esta documentação

As dependências de documentação estão no grupo `docs`:

```bash
uv sync --group docs
uv run sphinx-build -b html docs docs/_build/html
```

Abra `docs/_build/html/index.html`. Para uma referência limpa do resultado:

```bash
uv run sphinx-build -b html -W --keep-going docs docs/_build/html
```
