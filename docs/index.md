# My Agent

Documentação técnica do agente de Retrieval-Augmented Generation (RAG) deste
repositório. O projeto recebe documentos, gera embeddings com AWS Bedrock,
persiste os vetores no PostgreSQL com pgvector e usa Claude no Bedrock para
produzir respostas fundamentadas em contexto recuperado.

```{toctree}
:caption: Conteúdo
:maxdepth: 2

funcionamento
instalacao
configuracao
autenticacao
banco-migracoes
uso-api
arquitetura
```
