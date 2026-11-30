# Setup do banco vetorial (PostgreSQL + pgvector)

Este guia prepara o banco local usado pelo agente. Ele assume que Python 3.11+, [uv](https://docs.astral.sh/uv/) e Docker Compose estao instalados. Os comandos devem ser executados na raiz do repositorio.

## 1. Configurar o ambiente

Crie o arquivo local de configuracao a partir do exemplo versionado:

```bash
test -e .env || cp .env.example .env
```

Revise `.env` antes de continuar. Para uma instalacao local, os valores padrao do banco funcionam sem alteracao. Configure `AWS_PROFILE` ou as credenciais AWS equivalentes e, quando necessario, ajuste `AWS_REGION`, `BEDROCK_MODEL_ID` e `EMBEDDING_MODEL_ID`.

O modelo padrao continua sendo Claude Haiku 4.5. Opcionalmente, para usar
Claude Sonnet 4.6 como padrao nas consultas, configure:

```dotenv
BEDROCK_MODEL_ID=us.anthropic.claude-sonnet-4-6
```

O acesso depende das permissoes e disponibilidade da conta AWS. A API e o
CLI tambem permitem escolher o modelo por consulta; consulte
[modelos e precos](docs/uso-api.md#modelos-e-preços).

O `.env` nao deve ser commitado: ele pode conter credenciais e configuracoes da maquina. O `.env.example` e seguro para versionamento e documenta apenas valores de desenvolvimento.

## 2. Subir e verificar o container

```bash
docker compose up -d
docker compose ps
```

O servico `pgvector` usa a imagem `pgvector/pgvector:pg16`, persiste seus dados no volume Docker `pgvector_data` e expoe a porta `5432` somente em `127.0.0.1` por padrao. Defina `POSTGRES_PORT` no `.env` para usar outra porta. Na primeira inicializacao de um volume novo, [docker/init-pgvector.sql](docker/init-pgvector.sql) cria a extensao `vector`. A restricao de rede nao criptografa a conexao com o banco.

Espere o estado do servico ficar `healthy` e valide a extensao:

```bash
docker exec rag-pgvector psql -U rag_user -d rag_db -c "SELECT extname FROM pg_extension;"
```

A extensao `vector` deve aparecer no resultado. Com as configuracoes padrao, a URL que a aplicacao monta e:

```
postgresql+psycopg://rag_user:rag_password@localhost:5432/rag_db
```

## 3. Migrações de schema (Alembic)

O schema do banco (extensão `vector` + tabela `embeddings`) é versionado com Alembic em [alembic/versions](alembic/versions). `EmbeddingDBControl` não cria mais tabelas automaticamente — é preciso aplicar as migrações antes do primeiro uso:

```bash
uv run alembic upgrade head
```

Execute o comando novamente ao atualizar para uma versao com novas migracoes. A revisao de identidade de origem preenche registros existentes e habilita a recarga idempotente: ao ingerir o mesmo arquivo, seus vetores anteriores sao removidos e substituidos na mesma transacao.

## 4. Configuracao de chunks

Os valores abaixo são opcionais no `.env` e são medidos em caracteres:

```dotenv
CHUNK_SIZE=2000
CHUNK_OVERLAP=300
```

O overlap deve ser menor que o tamanho do chunk. O carregamento agrupa as unidades estruturais adjacentes do Docling antes da divisao final, para que esses parametros tambem tenham efeito quando o documento contiver muitos paragrafos curtos.

## 5. Uploads e API

Os arquivos enviados ficam no diretorio `UPLOAD_DIR` (padrao `data/uploads`). Ajuste o limite por arquivo se necessario:

```dotenv
UPLOAD_DIR=data/uploads
MAX_UPLOAD_SIZE_BYTES=26214400
```

Depois de aplicar as migracoes, inicie o servidor local:

```bash
uv run uvicorn my_agent.api:app --reload
```

Ou execute API e banco em containers como explicado a seguir.

Configure o Cognito conforme [autenticação](docs/autenticacao.md). Abra `http://127.0.0.1:8000/docs`, clique em Authorize e forneça o access token para gerenciar e consultar seus documentos.

O upload indexa durante a requisição, sem fila. Use rede privada/proxy, armazenamento protegido e timeouts adequados; há detalhes e limites de segurança na documentação.

## API e banco com Docker Compose

Requer Docker Compose 2.24 ou superior. A partir da raiz, revise `.env` sem
sobrescrevê-lo. Configure Cognito, região e credenciais Bedrock; então:

```bash
docker compose --profile api up -d --build
docker compose --profile api ps
docker compose --profile api logs api
```

O build instala as dependências fixadas em `uv.lock`, incluindo Docling e
PyTorch; pode demorar e usar vários gigabytes. A API fica em
`http://127.0.0.1:8000/docs` (`API_PORT` altera a porta do host). O banco e a
API ficam publicados apenas em localhost. O fluxo existente
`docker compose up -d` continua iniciando somente `pgvector`.
O processamento de documentos pelo Docling pode baixar modelos no primeiro
uso e requer acesso à rede; o cache não é persistido entre recriações.

O Compose usa o `.env` para configurar o serviço, sem copiá-lo para a imagem.
`POSTGRES_USER`, `POSTGRES_PASSWORD` e `POSTGRES_DB` devem coincidir para os
dois serviços. No container, `POSTGRES_HOST=pgvector` e `POSTGRES_PORT=5432`
são impostos pelo Compose; `POSTGRES_PORT` no `.env` altera somente a porta
publicada no host, usada pela API local. Credenciais de inicialização do
PostgreSQL só são aplicadas quando o volume é criado; alterar o `.env` depois
não altera usuários, senhas ou banco existentes.
Atualmente a aplicação monta a URL do banco sem escapar os componentes; use
credenciais sem caracteres reservados de URL, como `@`, `:`, `/` e `%`.

O serviço espera o banco ficar saudável, executa `alembic upgrade head` e só
então inicia a API. Em falha da migração, consulte os logs: a API não inicia.
Faça backup antes de atualizar e não inicie múltiplas réplicas concorrentes
enquanto elas puderem migrar o mesmo banco. O healthcheck do PostgreSQL não
garante que as migrações ou credenciais estejam corretas.

`UPLOAD_DIR` no `.env` é um caminho no host (relativo à raiz do projeto ou
absoluto), montado em `/app/data/uploads` no container; o padrão é
`data/uploads`. Mantenha esse diretório protegido, gravável e fora do Git, mesmo
ao personalizá-lo. Os uploads sobrevivem à recriação do container; o banco
persiste no volume `pgvector_data`. Faça backup dos dois em conjunto. O
processo da API no container roda como root e pode criar arquivos de propriedade
de root no host; ajuste a política de acesso conforme necessário. Caminhos
absolutos dos arquivos são registrados no banco: alternar entre API local e
container ou mudar o caminho interno pode impedir a exclusão de arquivos
anteriores. Preserve o modo e os caminhos ou planeje uma migração de dados.
Não use `docker compose down -v` se precisar preservar o banco.

### Credenciais AWS no container

Use uma identidade com acesso Bedrock. Credenciais temporárias exportadas no
shell (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`) ou
fornecidas no `.env` são repassadas ao container; recrie o serviço após
renová-las. Variáveis são visíveis a administradores do Docker; não as coloque
no código ou na imagem. Credenciais via IAM role também dependem da
disponibilidade do provedor de credenciais dentro do ambiente do container.

Para usar um perfil local, faça login/renove as credenciais no host, configure
`AWS_PROFILE` no `.env` e monte a pasta AWS somente para leitura:

```bash
docker compose -f docker-compose.yml -f docker-compose.aws.yml --profile api up -d --build
```

O arquivo adicional monta `~/.aws`; `AWS_SHARED_CREDENTIALS_DIR` pode apontar
para outra pasta existente no host. Renove sessões SSO no host. Perfis que usam
`credential_process`, arquivos externos ou ferramentas instaladas apenas no
host podem não funcionar no container. Consulte
[configuração](docs/configuracao.md#aws-bedrock) e
[autenticação](docs/autenticacao.md).

Ao alterar o modelo ORM em [src/my_agent/db_control.py](src/my_agent/db_control.py), por exemplo ao incluir colunas ou alterar `EMBEDDING_DIM`, gere uma nova revisao e revise o arquivo antes de aplica-la:

```bash
uv run alembic revision --autogenerate -m "descrição da mudança"
uv run alembic upgrade head
```

Para reverter a última migração:

```bash
uv run alembic downgrade -1
```

## Problemas comuns no WSL

Esta secao so se aplica quando o daemon Docker roda dentro do WSL. Com Docker Desktop e integracao WSL habilitada, inicie o Docker Desktop no Windows e use `docker version` para conferir que as secoes `Client` e `Server` aparecem.

### O socket `/var/run/docker.sock` nao existe

Quando `docker compose up -d` retorna `failed to connect to the docker API`, o daemon nao esta em execucao. Em distribuicoes WSL sem systemd, tente:

```bash
sudo service docker start
docker version
```

### `ulimit: error setting limit (Invalid argument)`

O script `/etc/init.d/docker` pode falhar ao ajustar limites que o kernel WSL rejeita. Inicie o daemon diretamente e valide-o:

```bash
sudo -b sh -c 'dockerd > /tmp/dockerd.log 2>&1'
docker version
```

Se o daemon nao iniciar, consulte o motivo antes de tentar o Compose:

```bash
tail -n 100 /tmp/dockerd.log
```

### `iptables failed (exit status 4)` ou `CHAIN_ADD failed`

Alguns ambientes WSL nao oferecem os modulos necessarios para `iptables-nft`. Troque para o modo legacy, reinicie o daemon e repita a validacao:

```bash
sudo update-alternatives --set iptables /usr/sbin/iptables-legacy
sudo update-alternatives --set ip6tables /usr/sbin/ip6tables-legacy
sudo pkill dockerd
sudo -b sh -c 'dockerd > /tmp/dockerd.log 2>&1'
docker version
```

### `permission denied` ao executar `docker`

O daemon esta disponivel, mas o usuario atual nao tem permissao para acessar o socket. Adicione-o ao grupo `docker`, abra um novo terminal ou execute `newgrp docker` para atualizar a sessao:

```bash
sudo usermod -aG docker "$USER"
```

> Em WSL sem systemd, o `dockerd` precisa ser iniciado novamente apos reiniciar a distribuicao.
